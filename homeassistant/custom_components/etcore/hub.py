from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import json
import logging
import socket
import time
from typing import Any, Callable

from homeassistant.core import HomeAssistant

from .const import (
    ANNOUNCE_INTERVAL,
    CONF_PORT,
    CONF_PSK_HEX,
    DEFAULT_LEASE_TTL,
    LEASE_SWEEP_INTERVAL,
    MULTICAST_GROUP,
    PORT,
)

try:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except Exception:
    ChaCha20Poly1305 = None

_LOGGER = logging.getLogger(__name__)

# The command seq is saved ahead in blocks, so after a restart (or a crash) the hub
# continues above anything it may already have sent. Devices drop commands whose seq
# is not higher than the last one, so a seq that went backwards would lock them out.
CMD_SEQ_BLOCK = 1000

# Commands are resent if no ack arrives in time (spec: 300 ms, 2 retries).
ACK_TIMEOUT = 0.3
# Thread fragmentation can exceed the normal command retry horizon.
# Three attempts at 1.5s still settle before the OTA coordinator's 8s deadline.
THREAD_OTA_ACK_TIMEOUT = 1.5
CMD_RETRIES = 2
# Battery devices: a command for one that is asleep waits here until it wakes.
HELD_MAX = 8                  # per device; the oldest is dropped (and fails) past this
HELD_MAX_AGE = 24 * 3600      # seconds; an older held command fails instead
HELD_MAX_WAKES = 3            # wakes a held command may be offered on before it fails
AWAKE_WINDOW = 1.0            # a sleeper last heard longer ago than this is asleep

# A misconfigured device repeats the same failure with every packet; log it once
# per device per window and report how many were held back.
WARN_WINDOW = 300.0

# A new device session is challenged at most this often (seconds), and has this
# long to answer.
CHALLENGE_INTERVAL = 1.0
CHALLENGE_TTL = 10


class _HubProtocol(asyncio.DatagramProtocol):
    def __init__(self, hub: "EtCoreHub") -> None:
        self._hub = hub

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        self._hub._handle_datagram(data, addr)


EVENT_LOG_SIZE = 500


def _new_stats() -> dict[str, Any]:
    return {"rx": 0, "cmds": 0, "acked": 0, "failed": 0,
            "ack_ms_last": None, "ack_ms_sum": 0.0, "ack_ms_max": 0.0}


def _small(payload: dict[str, Any]) -> Any:
    """A payload for the event log, cut short if a device sends something huge."""
    try:
        text = json.dumps(payload, separators=(",", ":"), default=str)
    except Exception:
        return {}
    return payload if len(text) <= 800 else {"_truncated": text[:800]}


def _event_payload(dev_class: str, payload: dict[str, Any]) -> Any:
    # Signed stream URLs and spoken text are needed by the device, not event logs.
    if dev_class == "media_player.audio":
        payload = dict(payload)
        for key in ("url", "text"):
            if key in payload:
                payload[key] = "<redacted>"
    if dev_class == "firmware.ota" and "data" in payload:
        payload = dict(payload)
        payload["data"] = "<firmware chunk omitted>"
    return _small(payload)


class EtCoreHub:
    def __init__(
        self,
        hass: HomeAssistant,
        config: dict[str, Any] | None = None,
        counter_store: Any = None,
        reboot_store: Any = None,
    ):
        self.hass = hass
        self._psk = self._parse_psk((config or {}).get(CONF_PSK_HEX))
        self._ciphers: dict[str, Any] = {}
        self._port = int((config or {}).get(CONF_PORT) or PORT)
        # Key for multicast announces. The label starts with a 0 byte, which no
        # device id can contain, so it can never equal a device key.
        self._site_key = hashlib.sha256(self._psk + b"\0etcore-announce").digest() if self._psk else None
        self._src_ip_cache: dict[str, tuple[str, float]] = {}
        self._hub_session = os.urandom(7)
        self._ch_secret = os.urandom(32)  # per hub run: old runs' challenges are void
        self._transport: asyncio.DatagramTransport | None = None
        # Experimental, opt-in IPv6 unicast. Thread discovery is a separate layer.
        self._transport6: asyncio.DatagramTransport | None = None
        self._enable_ipv6 = bool((config or {}).get("enable_ipv6", False))
        self._ipv6_bind = str((config or {}).get("ipv6_bind", "::"))
        self._tasks: list[asyncio.Task] = []
        self._devices: dict[str, dict[str, Any]] = {}
        self._message_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._status_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._events: list[dict[str, Any]] = []
        self._event_n = 0
        self._bad_sources: dict[str, dict[str, Any]] = {}
        self._removed_listeners: list[Callable[[str], None]] = []  # running number, so the panel can ask for "events since n"
        self._rx_count = 0
        self._decrypt_fail_count = 0
        self._replay_count = 0
        self._unproven_count = 0
        self._nohub_count = 0
        self._warned: dict[str, tuple[float, int]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._held: dict[str, list[dict[str, Any]]] = {}  # dev_id -> commands waiting for a wake
        self.held_max_age = HELD_MAX_AGE
        self.held_flush_delay = 0.0  # tests: a slow HA between the wake answer and the commands
        self._cmd_fail_count = 0
        self._seq = 0
        self._announce_seq = 0
        # Object with async_load() -> int and async_save(int); see __init__.py.
        self._counter_store = counter_store
        # Restart history per board (reboots.py); saved by _reboot_saver when it changes.
        from .reboots import RebootLog
        self.reboots = RebootLog()
        self._reboot_store = reboot_store
        self._seq_reserved = 0
        from .gateway_router import GatewayRouter
        self.children = GatewayRouter(self, self._deliver_message, time.monotonic)
        self.firmware = {}
        self._state_received_mono = {}
        self._last_command_result = {}

    @property
    def port(self) -> int:
        return self._port

    @property
    def psk_hex(self) -> str:
        return self._psk.hex() if self._psk else ""

    @property
    def devices(self) -> dict[str, dict[str, Any]]:
        return {**self._devices, **self.children.devices}

    def register_listener(self, cb: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        self._message_listeners.append(cb)
        # The hub starts before the platforms, and a device can answer the start-up
        # announce before a platform listens. Hand the new listener what is already
        # known (hello, then the last state) so no entity misses it.
        for dev in list(self.devices.values()):
            if not dev.get("name"):
                continue
            base = {"v": 1, "id": dev["id"], "class": dev.get("class"), "boot": dev.get("boot"), "_replay": True}
            self.hass.add_job(cb, {**base, "type": "hello", "payload": dict(dev.get("hello") or {"name": dev["name"]})})
            if isinstance(dev.get("state"), dict):
                self.hass.add_job(cb, {**base, "type": "state", "payload": dict(dev["state"])})

        return lambda: self._message_listeners.remove(cb) if cb in self._message_listeners else None

    def register_removed_listener(self, cb: Callable[[str], None]) -> Callable[[], None]:
        self._removed_listeners.append(cb)
        return lambda: self._removed_listeners.remove(cb) if cb in self._removed_listeners else None

    def forget_device(self, dev_id: str) -> bool:
        """Drop a device (removed in HA). If it is still out there it comes back
        as new with its next packet, and the platforms create fresh entities."""
        if dev_id in self.children.routes:
            self.children.forget(dev_id)
            for cb in list(self._removed_listeners):cb(dev_id)
            return True
        if dev_id not in self._devices:
            return False
        for child_id in self.children.forget_gateway(dev_id):
            for cb in list(self._removed_listeners):cb(child_id)
        self.firmware.pop(dev_id,None)
        self.reboots.forget(dev_id)
        self._held.pop(dev_id, None)
        self._state_received_mono.pop(dev_id,None)
        self._last_command_result.pop(dev_id,None)
        self._devices.pop(dev_id)
        for cmd_id, pend in list(self._pending.items()):
            if pend["dev_id"] == dev_id:
                if pend["timer"]:
                    pend["timer"].cancel()
                self._pending.pop(cmd_id, None)
        self._add_event({"dir": "hub", "type": "removed", "id": dev_id})
        for cb in list(self._removed_listeners):
            cb(dev_id)
        return True

    def register_status_listener(self, cb: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        self._status_listeners.append(cb)
        return lambda: self._status_listeners.remove(cb) if cb in self._status_listeners else None

    async def async_start(self) -> None:
        if self._counter_store is not None:
            self._seq = int(await self._counter_store.async_load() or 0) & 0xFFFFFFFF
            self._seq_reserved = self._seq + CMD_SEQ_BLOCK
            await self._counter_store.async_save(self._seq_reserved)
        if self._reboot_store is not None:
            try:
                self.reboots.restore(await self._reboot_store.async_load())
            except Exception:  # a broken history file must never stop the hub
                _LOGGER.exception("ET-Core restart history could not be read; starting a new one")
        loop = asyncio.get_running_loop()
        # Event-loop UDP (no executor thread blocked in recvfrom).
        self._transport, _ = await loop.create_datagram_endpoint(
            lambda: _HubProtocol(self), sock=self._build_socket()
        )
        if self._enable_ipv6:
            sock6 = None
            try:
                sock6 = self._build_ipv6_socket()
                self._transport6, _ = await loop.create_datagram_endpoint(
                    lambda: _HubProtocol(self), sock=sock6
                )
            except Exception:
                if sock6 is not None:
                    sock6.close()
                self._transport.close()
                self._transport = None
                raise
        self._tasks.append(self.hass.loop.create_task(self._lease_sweeper()))
        self._tasks.append(self.hass.loop.create_task(self._announcer()))
        if self._reboot_store is not None:
            self._tasks.append(self.hass.loop.create_task(self._reboot_saver()))

    async def _reboot_saver(self) -> None:
        while True:
            await asyncio.sleep(60)
            await self._save_reboots()

    async def _save_reboots(self) -> None:
        if self._reboot_store is None or not self.reboots.dirty:
            return
        try:
            await self._reboot_store.async_save(self.reboots.export())
        except Exception:
            self.reboots.dirty = True
            _LOGGER.exception("ET-Core restart history could not be saved")

    async def async_stop(self) -> None:
        if getattr(self, "thread_ota", None):
            await self.thread_ota.close()
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
        await self._save_reboots()
        for pend in self._pending.values():
            if pend["timer"]:
                pend["timer"].cancel()
        self._pending.clear()
        if self._transport:
            self._transport.close()
            self._transport = None

        if self._transport6:
            self._transport6.close()
            self._transport6 = None

    def _build_ipv6_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            # Separate families avoid IPv4-mapped source addresses and key ambiguity.
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((self._ipv6_bind, self._port))
            sock.setblocking(False)
            return sock
        except Exception:
            sock.close()
            raise

    def _build_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except Exception:
            pass
        sock.bind(("", self._port))
        mreq = socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton("0.0.0.0")
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.setblocking(False)
        _LOGGER.info("ET-Core hub listening UDP *:%s mcast=%s", self._port, MULTICAST_GROUP)
        return sock

    def _send_raw(self, data: bytes, addr: tuple) -> None:
        transport = self._transport6 if ":" in addr[0] else self._transport
        if transport:
            transport.sendto(data, addr)

    def _handle_datagram(self, data: bytes, addr: tuple) -> None:
        try:
            msg = json.loads(data.decode("utf-8"))
        except Exception:
            return

        if not isinstance(msg, dict) or msg.get("v") != 1:
            return
        if msg.get("type") == "announce":
            return  # our own multicast coming back, or another hub

        msg["_src_ip"] = addr[0]
        if not self._decode_payload(msg):
            return  # counted inside: decrypt failure, replay or unproven session
        self._rx_count += 1
        self._record_message(msg, addr[0])
        self._remember_event(msg)

        if msg.get("type")=="state":self._state_received_mono[msg["id"]]=time.monotonic()
        self._track_firmware(msg)
        self.children.receive(msg)
        self._deliver_message(msg)

    def _track_firmware(self, msg: dict[str, Any]) -> None:
        if not msg.get("_encrypted"):
            return
        from .firmware_status import FirmwareStatus
        dev_id=msg.get("id")
        payload=msg.get("payload")
        if not dev_id or not isinstance(payload,dict):return
        try:
            if msg.get("type")=="hello":
                ota=payload.get("ota")
                if ota is None:ota={"ready":False}
                if not isinstance(ota,dict):return
                info=self._devices.get(dev_id,{})
                tracker=self.firmware.get(dev_id) or FirmwareStatus()
                tracker.hello(version=payload.get("fw"),boot=info.get("boot"),ota_ready=ota.get("ready",False))
                self.firmware[dev_id]=tracker
            elif msg.get("type")=="state" and payload.get("kind")=="ota_status":
                tracker=self.firmware.get(dev_id)
                if tracker is not None:tracker.report(payload.get("request_id"),phase=payload.get("phase"),progress=payload.get("progress"),failure_code=payload.get("failure_code"))
        except ValueError:
            _LOGGER.debug("Rejected malformed firmware status for %s",dev_id)

    def _deliver_message(self, msg: dict[str, Any]) -> None:
        # Straight to the entities (all @callback, and this runs in the event loop):
        # hass.add_job would wake the loop through its pipe and inspect the
        # callback on every packet.
        for cb in list(self._message_listeners):
            try:
                cb(msg)
            except Exception:  # noqa: BLE001 - one bad platform must not stop the others
                _LOGGER.exception("ET-Core listener failed")

    def _parse_psk(self, value: Any) -> bytes | None:
        psk = str(value or "").strip()
        if not psk:
            return None
        try:
            raw = bytes.fromhex(psk)
        except ValueError:
            _LOGGER.warning("ET-Core PSK is not valid hex; encrypted packets disabled")
            return None
        if len(raw) != 32:
            _LOGGER.warning("ET-Core PSK must be 32 bytes / 64 hex chars; encrypted packets disabled")
            return None
        return raw

    @staticmethod
    def _aad(mtype: str, dev_id: str, seq: Any) -> bytes:
        """Envelope fields bound into the encryption (must match ETCore::_aad)."""
        try:
            seq_n = int(seq)
        except (TypeError, ValueError):
            seq_n = -1
        return f"v1|{mtype}|{dev_id}|{seq_n}".encode("utf-8")

    def _warn_limited(self, key: str, msg: str, *args: Any) -> None:
        now = time.monotonic()
        last, held = self._warned.get(key, (0.0, 0))
        if last and now - last < WARN_WINDOW:
            self._warned[key] = (last, held + 1)
            return
        self._warned[key] = (now, 0)
        if held:
            msg += " (%d more like this since the last warning)"
            args = (*args, held)
        _LOGGER.warning(msg, *args)

    def _key_for(self, dev_id: str) -> bytes | None:
        if not self._psk:
            return None
        return hashlib.sha256(self._psk + dev_id.encode("utf-8")).digest()

    def _cipher_for(self, dev_id: str) -> Any:
        """The device's cipher, kept: building one costs ~50 us per packet."""
        cipher = self._ciphers.get(dev_id)
        if cipher is None:
            key = self._key_for(dev_id)
            if not key or ChaCha20Poly1305 is None:
                return None
            if len(self._ciphers) >= 256:  # ids come from packets: keep it bounded
                self._ciphers.clear()
            cipher = self._ciphers[dev_id] = ChaCha20Poly1305(key)
        return cipher

    def _decode_payload(self, msg: dict[str, Any]) -> bool:
        payload = msg.get("payload")
        if not isinstance(payload, dict) or payload.get("_enc") != 1:
            # With a PSK set every device packet must be encrypted (hello too, so a
            # forged one cannot rename a device); a plaintext one could come from
            # anyone, or from a device that has no key.
            if self._psk:
                dev_id = str(msg.get("id") or "")
                if dev_id and dev_id != "hub":
                    self._warn_limited(f"plain:{dev_id}",
                                       "ET-Core %s sent %s without encryption (no key on the device?); ignored",
                                       dev_id, msg.get("type"))
                self._decrypt_fail_count += 1
                self._note_bad_source(msg, "no_encryption")
                return False
            return True
        dev_id = str(msg.get("id") or "")
        cipher = self._cipher_for(dev_id)
        if cipher is None:
            self._warn_limited(f"nokey:{dev_id}", "ET-Core encrypted payload from %s ignored: crypto not configured", dev_id)
            self._decrypt_fail_count += 1
            self._note_bad_source(msg, "hub_has_no_key")
            return False
        stage = "envelope"
        try:
            nonce = base64.b64decode(str(payload.get("n") or ""), validate=True)
            ct = base64.b64decode(str(payload.get("ct") or ""), validate=True)
            tag = base64.b64decode(str(payload.get("tag") or ""), validate=True)
            if len(nonce) != 12 or len(tag) != 16 or nonce[0] != 1:
                raise ValueError("bad nonce or tag")
            aad = self._aad(str(msg.get("type") or ""), dev_id, msg.get("seq"))
            stage = "authentication"
            plain = cipher.decrypt(nonce, ct + tag, aad)
            stage = "payload"
            # Legacy ArduinoJson sends some C0 characters literally inside strings.
            # Only tolerate these AFTER AEAD authentication; structural JSON errors,
            # invalid UTF-8 and non-object payloads still fail. Re-serialization by
            # Python escapes the characters correctly without discarding SMS content.
            payload = json.loads(plain.decode("utf-8"), strict=False)
            if not isinstance(payload, dict):
                raise ValueError("payload is not an object")
            # Replay check: nonce bytes 1-7 are the device's per-boot session and
            # seq (authenticated via AAD) must keep rising within a session.
            session = nonce[1:8].hex()
            seq = int(msg.get("seq") or 0)
            dev = self._devices.setdefault(dev_id, {"id": dev_id})
            if dev.get("rx_session") == session:
                if seq <= int(dev.get("rx_seq") or 0):
                    self._replay_count += 1
                    return False
            elif not self._session_proven(dev, session, payload, msg.get("_src_ip")):
                return False
            dev["rx_session"] = session
            dev["rx_seq"] = seq
            msg["payload"] = payload
            msg["_encrypted"] = True
            return True
        except Exception as exc:
            self._decrypt_fail_count += 1
            why = {"envelope": "invalid_envelope", "authentication": "authentication_failed", "payload": "invalid_payload"}[stage]
            self._note_bad_source(msg, why)
            self._warn_limited(f"dec:{dev_id}", "ET-Core rejected packet for %s (%s): %s", dev_id, why, exc.__class__.__name__)
            return False

    def _note_bad_source(self, msg: dict[str, Any], why: str) -> None:
        """Remember which address sends packets we cannot accept, so the panel can
        say "172.168.1.50 (relay7) has the wrong key" instead of a bare counter."""
        ip = str(msg.get("_src_ip") or "?")
        now = time.time()
        src = self._bad_sources.get(ip)
        if src is None:
            if len(self._bad_sources) >= 64:  # keep the 64 most recent
                oldest = min(self._bad_sources, key=lambda k: self._bad_sources[k]["last"])
                self._bad_sources.pop(oldest)
            src = self._bad_sources[ip] = {"ip": ip, "count": 0, "first": now}
        src["count"] += 1
        src["last"] = now
        src["id"] = str(msg.get("id") or "")
        src["why"] = why

    def _session_proven(self, dev: dict[str, Any], session: str, payload: dict[str, Any], ip: Any) -> bool:
        """A session this hub has not seen yet must prove it is live, not recorded.

        Packets recorded during an earlier boot decrypt fine and carry another
        session, so on their own they could keep a dead device "online". The hub
        sends the new session a challenge (unicast announce, bound to the session
        by _ds); only a packet that carries it back starts the session.

        The challenge is computed, not stored: time + HMAC(per-run secret, device,
        session, time), valid for CHALLENGE_TTL; a session that was replaced is
        retired for good. So recordings of many old boots
        cannot push the real one out of a table, and each session has its own
        rate limit, so a flood of them cannot use up the real session's turn.
        """
        # A session that was live and then replaced (the device rebooted) never
        # starts again: its own recorded packets may still carry a valid challenge.
        retired: list[str] = dev.setdefault("retired", [])
        if session not in retired and self._check_challenge(dev["id"], session, payload.get("ch")):
            dev.pop("challenged", None)
            if dev.get("rx_session"):
                retired.append(dev["rx_session"])
                del retired[:-8]
            return True
        self._unproven_count += 1
        now = time.monotonic()
        sent: dict[str, float] = dev.setdefault("challenged", {})
        if ip and now - sent.get(session, -CHALLENGE_INTERVAL) >= CHALLENGE_INTERVAL:
            sent.pop(session, None)
            sent[session] = now
            while len(sent) > 16:  # forgetting one only means it may be asked again sooner
                sent.pop(next(iter(sent)))
            dev["told_hub_at"] = time.time()
            # Always ask for a hello: a new session is a reboot (often an OTA), and
            # its boot hello was dropped above, so fw/effects would stay stale.
            self._send_announce(str(ip), hello=True, dev_id=dev["id"],
                                ds=session, ch=self._make_challenge(dev["id"], session, int(now)),
                                wake=payload.get("wake"))
        return False

    def _make_challenge(self, dev_id: str, session: str, t: int) -> str:
        t &= 0xFFFFFFFF
        mac = hmac.new(self._ch_secret, f"{dev_id}|{session}|{t}".encode(), hashlib.sha256).hexdigest()[:16]
        return f"{t:08x}{mac}"

    def _check_challenge(self, dev_id: str, session: str, ch: Any) -> bool:
        if not isinstance(ch, str) or len(ch) != 24:
            return False
        try:
            t = int(ch[:8], 16)
        except ValueError:
            return False
        if not 0 <= int(time.monotonic()) - t <= CHALLENGE_TTL:
            return False
        return hmac.compare_digest(ch, self._make_challenge(dev_id, session, t))

    def _encode_payload(self, dev_id: str, seq: int, payload: dict[str, Any]) -> dict[str, Any]:
        cipher = self._cipher_for(dev_id)
        if cipher is None:
            return payload

        # Address the command to the device's current boot: a recorded command
        # replayed after the device rebooted no longer matches and is dropped.
        payload = dict(payload, _ds=str((self._devices.get(dev_id) or {}).get("rx_session") or ""))

        nonce = bytearray(12)
        nonce[0] = 2
        nonce[1:8] = self._hub_session
        nonce[8] = seq & 0xFF
        nonce[9] = (seq >> 8) & 0xFF
        nonce[10] = (seq >> 16) & 0xFF
        nonce[11] = (seq >> 24) & 0xFF
        plain = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        out = cipher.encrypt(bytes(nonce), plain, self._aad("cmd", dev_id, seq))
        return {
            "_enc": 1,
            "alg": "C20P1305",
            "n": base64.b64encode(bytes(nonce)).decode("ascii"),
            "ct": base64.b64encode(out[:-16]).decode("ascii"),
            "tag": base64.b64encode(out[-16:]).decode("ascii"),
        }

    def _record_message(self, msg: dict[str, Any], ip: str) -> None:
        dev_id = str(msg.get("id") or "")
        if not dev_id or dev_id == "hub":
            return

        mtype = str(msg.get("type") or "")
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
        now = time.time()

        dev = self._devices.setdefault(dev_id, {"id": dev_id})
        was_online = bool(dev.get("online", False))

        # Tell a device where the hub is when it says hello (it just booted) or the
        # first time this hub run hears it, so it can switch to unicast without
        # waiting for the next periodic announce. If we do not know its name yet,
        # ask for a hello in the same unicast and keep asking every 10 s: multicast
        # (the start-up announce) is often lost on WiFi.
        told = float(dev.get("told_hub_at") or 0)
        want_hello = mtype != "hello" and not dev.get("name")
        lost = bool(payload.get("nohub")) and now - told >= 1.0  # device lost track of us
        if lost:
            self._nohub_count += 1
        if (mtype == "hello" and now - told >= 1.0) or not told or lost or (want_hello and now - told >= 10.0):
            dev["told_hub_at"] = now
            self._expire_held(dev_id)
            held = len(self._held.get(dev_id) or ()) if not payload.get("sleeping_for") else 0
            self._send_announce(ip, hello=want_hello, dev_id=dev_id, wake=payload.get("wake"), held=held)
        # With a PSK only authenticated packets get this far.
        changes = self.reboots.changes
        restart = self.reboots.observe(dev_id, msg.get("boot"), now, dev)
        # Only on the packet that changed the log: HA's delayed save is a debounce,
        # so asking again on every following lease would push the write back forever.
        if self.reboots.changes != changes and self._reboot_store is not None and hasattr(self._reboot_store, "async_delay_save"):
            # Rare (a restart or a new board), so save soon rather than wait for the
            # 60 s timer: a restart missed by an HA restart would be counted twice.
            self._reboot_store.async_delay_save(self.reboots.export, 5)
        if restart is not None:
            dev.pop("bye_at", None)  # one bye explains one restart, not a boot loop after it
            self._add_event({"dir": "hub", "type": "restarted", "id": dev_id,
                             **{k: v for k, v in restart.items() if k != "ts"}})
            self.hass.bus.async_fire("etcore_device_restarted", {"id": dev_id, **restart})
        dev["class"] = msg.get("class") or dev.get("class")
        dev["boot"] = msg.get("boot") or dev.get("boot")
        dev["last_addr"] = ip
        dev["last_seen"] = now
        stats = dev.setdefault("stats", _new_stats())
        stats["rx"] += 1
        if mtype == "state":
            dev["state"] = payload
            dev["state_ts"] = now

        if mtype == "hello":
            dev["name"] = payload.get("name", dev_id)
            dev["fw"] = payload.get("fw")
            dev["features"] = payload.get("features", [])
            effects = payload.get("effects")
            dev["effects"] = [str(e) for e in effects] if isinstance(effects, list) else []
            # The whole hello (minus the challenge) for the platforms: switch
            # lists, fan presets, sensor metadata, model, ...
            dev["hello"] = {k: v for k, v in payload.items() if k != "ch"}

        # Sleep metadata is advisory; the authenticated lease still decides offline.
        if mtype == "hello" or (mtype == "lease" and "sleep" in payload):
            interval = payload.get("sleep", 0)
            if isinstance(interval, int) and not isinstance(interval, bool) and 0 <= interval <= 0xFFFFFFFF:
                dev["sleep_interval"] = interval
                if not interval:
                    dev.pop("sleep_until", None)
        if mtype == "lease" and dev.get("sleep_interval"):
            sleeping_for = payload.get("sleeping_for")
            if isinstance(sleeping_for, int) and not isinstance(sleeping_for, bool) and 0 <= sleeping_for <= 0xFFFFFFFF:
                dev["sleep_until"] = now + sleeping_for if sleeping_for else None

        if mtype == "ack":
            msg["_ack_ms"] = self._handle_ack(dev_id, payload)

        if mtype == "lease":
            ttl = int(payload.get("ttl") or DEFAULT_LEASE_TTL)
            dev["lease_ttl"] = max(2, ttl)
            dev["lease_expires"] = now + dev["lease_ttl"]
            dev["rssi"] = payload.get("rssi")
            dev["uptime"] = payload.get("uptime")
            dev["uptime_at"] = now

        if mtype in ("lease", "state", "hello") and self._held.get(dev_id) and not self._is_asleep(dev):
            # A battery device just woke: send what was waiting for it.
            if self.held_flush_delay:
                self.hass.loop.call_later(self.held_flush_delay, self._flush_held, dev_id)
            else:
                self._flush_held(dev_id)

        if mtype in ("lease", "state", "hello"):
            # Any authenticated packet of the live session shows the device is up.
            # After a reboot the challenge is answered with a hello, not a lease, so
            # without this the old boot's expired lease marks it offline a moment later.
            if mtype == "hello" and payload.get("ttl"):
                dev["lease_ttl"] = max(2, int(payload.get("ttl") or DEFAULT_LEASE_TTL))
            dev["lease_expires"] = max(float(dev.get("lease_expires") or 0),
                                       now + float(dev.get("lease_ttl") or DEFAULT_LEASE_TTL))
            dev["online"] = True
            if not was_online:
                self._fire_status(dev_id, "online")

        # The device reports a problem (sendError): log it, rate-limited, and fire
        # an event automations can use.
        if mtype == "error":
            code = str(payload.get("code") or "error")
            message = str(payload.get("message") or "")
            self._warn_limited(f"err:{dev_id}:{code}", "ET-Core device %s reports %s: %s", dev_id, code, message)
            self.hass.bus.async_fire("etcore_device_error", {"id": dev_id, "code": code, "message": message})
            dev["last_error"] = {"code": code, "message": message, "ts": now}

        # A planned restart (OTA, reboot): offline now, not when the lease runs out.
        # Only an authenticated bye of the current session with a rising seq gets here.
        if mtype == "bye":
            dev["bye_at"] = now
            dev["lease_expires"] = now
            if was_online:
                dev["online"] = False
                self._fire_status(dev_id, "bye")

    async def _announcer(self) -> None:
        # First announce asks every device for a hello (names after an HA restart).
        self._send_announce(MULTICAST_GROUP, hello=True)
        while True:
            await asyncio.sleep(ANNOUNCE_INTERVAL)
            self._send_announce(MULTICAST_GROUP, hello=False)
            self._announce_ipv6_peers()

    def _announce_ipv6_peers(self) -> None:
        """Refresh known awake IPv6 peers without relying on IPv4 multicast.

        Only already-proven, online peers receive a per-device encrypted
        announcement. Sleeping peers are contacted at their normal wake.
        """
        if not self._enable_ipv6 or not self._transport6 or not self._psk:
            return
        for dev_id, dev in tuple(self._devices.items()):
            target = dev.get("last_addr")
            if (not dev.get("online") or not dev.get("rx_session")
                    or dev.get("sleep_interval") or not isinstance(target, str)
                    or ":" not in target):
                continue
            self._send_announce(target, hello=False, dev_id=dev_id)

    def _source_ip(self, target: str) -> str:
        """The address our packets to target leave from (what the device sees)."""
        now = time.monotonic()
        hit = self._src_ip_cache.get(target)
        if hit and now - hit[1] < 60:
            return hit[0]
        family = socket.AF_INET6 if ":" in target else socket.AF_INET
        s = socket.socket(family, socket.SOCK_DGRAM)
        try:
            s.connect((target, self._port))  # no packet is sent; the kernel picks the route
            ip = s.getsockname()[0]
        finally:
            s.close()
        self._src_ip_cache[target] = (ip, now)
        return ip

    def _send_announce(self, target: str, *, hello: bool, dev_id: str | None = None,
                       ds: str | None = None, ch: str | None = None, wake: Any = None,
                       held: int = 0) -> None:
        """Multicast (dev_id None, site key) or unicast to one device (its key).

        With a PSK the payload is encrypted and carries the hub's own address, so
        a device only follows an announce that really came from this hub; a
        unicast one also carries _ds, the device's current session.
        """
        if not self._transport:
            return
        self._announce_seq = (self._announce_seq + 1) & 0xFFFFFFFF
        seq = self._announce_seq
        to = dev_id or "hub"
        try:
            payload: dict[str, Any] = {"hello": hello, "hub": self._source_ip(target)}
            if dev_id and isinstance(wake, str) and len(wake) == 16 and all(c in "0123456789abcdef" for c in wake):
                payload["wake"] = wake
            if dev_id and held:
                payload["held"] = held  # commands follow: a battery device stays awake for them
            key = self._key_for(dev_id) if dev_id else self._site_key
            if key and ChaCha20Poly1305 is not None:
                if dev_id:
                    payload["_ds"] = ds or str((self._devices.get(dev_id) or {}).get("rx_session") or "")
                if ch:
                    payload["ch"] = ch
                nonce = bytes([3]) + self._hub_session + seq.to_bytes(4, "little")
                out = ChaCha20Poly1305(key).encrypt(
                    nonce, json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                    self._aad("announce", to, seq))
                payload = {
                    "_enc": 1,
                    "alg": "C20P1305",
                    "n": base64.b64encode(nonce).decode("ascii"),
                    "ct": base64.b64encode(out[:-16]).decode("ascii"),
                    "tag": base64.b64encode(out[-16:]).decode("ascii"),
                }
            msg = {"v": 1, "type": "announce", "id": to, "class": "hub", "seq": seq, "payload": payload}
            self._send_raw(json.dumps(msg, separators=(",", ":")).encode("utf-8"), (target, self._port))
        except OSError as exc:
            _LOGGER.debug("ET-Core announce to %s failed: %s", target, exc)

    async def _lease_sweeper(self) -> None:
        while True:
            await asyncio.sleep(LEASE_SWEEP_INTERVAL)
            now = time.time()
            for dev_id, dev in list(self._devices.items()):
                if not bool(dev.get("online", False)):
                    continue
                expires = float(dev.get("lease_expires") or (dev.get("last_seen", 0) + DEFAULT_LEASE_TTL))
                if now > expires:
                    dev["online"] = False
                    self._fire_status(dev_id, "offline")

            for child_id in self.children.refresh():
                info=self.children.devices[child_id]
                status={'id':child_id,'online':info['online'],'reason':info['health_reason']}
                for callback in list(self._status_listeners):
                    try:callback(status)
                    except Exception:_LOGGER.exception("ET-Core child status listener failed")

    def _fire_status(self, dev_id: str, reason: str) -> None:
        dev = self._devices.get(dev_id) or {}
        # Recent online/offline changes, for "this device keeps dropping out".
        changes = dev.setdefault("status_changes", [])
        changes.append(time.time())
        del changes[:-30]
        status = {
            "id": dev_id,
            "online": bool(dev.get("online", False)),
            "reason": reason,
            "last_seen": float(dev.get("last_seen") or 0),
            "last_addr": dev.get("last_addr"),
        }
        self.hass.bus.async_fire("etcore_device_status", status)
        self._add_event({
            "dir": "hub",
            "type": "status",
            "id": dev_id,
            "status": "online" if status["online"] else "offline",
            "reason": reason,
        })
        for cb in list(self._status_listeners):
            self.hass.add_job(cb, status)

    def _add_event(self, event: dict[str, Any]) -> None:
        self._event_n += 1
        event["n"] = self._event_n
        event.setdefault("ts", time.time())
        self._events.append(event)
        if len(self._events) > EVENT_LOG_SIZE:
            del self._events[: len(self._events) - EVENT_LOG_SIZE]

    def _remember_event(self, msg: dict[str, Any]) -> None:
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
        event = {
            "dir": "rx",
            "type": str(msg.get("type") or ""),
            "id": str(msg.get("id") or ""),
            "class": str(msg.get("class") or ""),
            "seq": msg.get("seq"),
            "encrypted": bool(msg.get("_encrypted", False)),
            "src": msg.get("_src_ip"),
            "payload": _event_payload(str(msg.get("class") or ""), payload),
        }
        if msg.get("_ack_ms") is not None:
            event["ack_ms"] = msg["_ack_ms"]
        self._add_event(event)

    def get_diag_snapshot(self, since: int | None = None) -> dict[str, Any]:
        """since=None: the last 50 events, newest first (old shape).
        since=n: every kept event after n, oldest first, for a live log."""
        devices = []
        now = time.time()
        for dev in self._devices.values():
            item = dict(dev)
            item["age"] = round(now - float(dev.get("last_seen") or now), 3)
            item["expires_in"] = round(float(dev.get("lease_expires") or now) - now, 3)
            item["sleep_interval"] = int(dev.get("sleep_interval") or 0)
            item["held_commands"] = self.held_count(str(dev.get("id") or ""))
            item["held"] = self.held_summary(str(dev.get("id") or ""))
            sleep_until = dev.get("sleep_until")
            item["next_report_in"] = round(float(sleep_until) - now, 3) if sleep_until else None
            if not dev.get("online"):
                item["sleep_state"] = "offline"
            elif sleep_until:
                item["sleep_state"] = "sleeping" if now < float(sleep_until) else "awaiting_report"
            else:
                item["sleep_state"] = "awake"
            stats = dict(dev.get("stats") or _new_stats())
            stats["ack_ms_avg"] = round(stats["ack_ms_sum"] / stats["acked"], 1) if stats["acked"] else None
            item["stats"] = stats
            from .device_health import health
            stale=(dev.get("hello") or {}).get("stale_after")
            if type(stale) not in (int,float) or not 1<=stale<=86400:stale=None
            wifi=(dev.get("state") or {}).get("wifi_connected")
            if not isinstance(wifi,bool):wifi=None
            result=health(now=time.monotonic(),online=bool(dev.get("online")),
                          last_reading=self._state_received_mono.get(dev["id"]),stale_after=stale,
                          wifi_connected=wifi,command_failed=self._last_command_result.get(dev["id"],(0,True))[1] is False)
            item["health_reason"]=result.reason.value
            item["reading_age"]=result.age

            if tracker:=self.firmware.get(dev["id"]):
                item["firmware_status"]={"version":tracker.current_version,"ota_ready":tracker.ota_ready,
                                         "phase":tracker.phase,"progress":tracker.progress,"failure_code":tracker.failure_code}
            item["restarts"] = self.reboots.summary(dev["id"], now)
            item["changes_10min"] = sum(1 for t in dev.get("status_changes") or [] if now - t < 600)
            item.pop("status_changes", None)
            devices.append(item)
        self.children.refresh()
        for child in self.children.devices.values():
            item=dict(child)
            gateway,child_id=self.children.routes[child['id']]
            health=self.children.registries[gateway].children[child_id].status(time.monotonic(),bool(self._devices.get(gateway,{}).get('online')))
            item['age']=health.age;item['health_reason']=health.reason.value
            devices.append(item)
        devices.sort(key=lambda d: str(d.get("id") or ""))
        return {
            "ok": True,
            "sleep_protocol": 2,  # per-wake token echo and explicit sleep intent
            "encrypted": bool(self._psk),
            "rx_count": self._rx_count,
            "decrypt_failures": self._decrypt_fail_count,
            "replays_dropped": self._replay_count,
            "unproven_dropped": self._unproven_count,
            "hub_searches_answered": self._nohub_count,
            "commands_failed": self._cmd_fail_count,
            "commands_pending": len(self._pending),
            "commands_held": sum(len(q) for q in self._held.values()),
            "devices": devices,
            "events": (list(reversed(self._events[-50:])) if since is None
                       else [e for e in self._events if e["n"] > since]),
            "event_n": self._event_n,
            "bad_sources": sorted(self._bad_sources.values(), key=lambda x: -x["last"]),
            "hub_session": self._hub_session.hex(),
            "port": self._port,
        }

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFFFFFF
        if self._seq == 0:
            self._seq = 1
        # Save the next block when this one is half used, so the (async) save is
        # done long before the seq could reach the saved value.
        if self._counter_store is not None and self._seq >= self._seq_reserved - CMD_SEQ_BLOCK // 2:
            self._seq_reserved = self._seq + CMD_SEQ_BLOCK
            self.hass.loop.create_task(self._counter_store.async_save(self._seq_reserved))
        return self._seq

    def send_command(self, dev_id: str, dev_class: str, payload: dict[str, Any]) -> str | None:
        """Send a command and keep resending until the device acks it.

        The hub assigns cmd_id. A resend uses a new seq (devices drop old ones) but
        the same cmd_id, which the device recognises and only acks again.
        """
        if dev_id in self.children.routes:
            self.children.send_command(dev_id,dev_class,payload)
            return
        if not self._transport:
            return
        if not (self._devices.get(dev_id) or {}).get("last_addr"):
            return
        cmd_id = str(self._next_seq())
        if self._is_asleep(self._devices[dev_id]):
            self._devices[dev_id].setdefault("stats", _new_stats())["cmds"] += 1
            self._add_event({"dir": "tx", "type": "command", "id": dev_id, "class": dev_class,
                             "cmd_id": cmd_id, "held": True, "payload": _event_payload(dev_class, payload)})
            self._hold(dev_id, dev_class, dict(payload, cmd_id=cmd_id), cmd_id, time.monotonic(), 0)
            return cmd_id
        self._pending[cmd_id] = {
            "dev_id": dev_id,
            "class": dev_class,
            "payload": dict(payload, cmd_id=cmd_id),
            "tries": 0,
            "timer": None,
            "t0": time.monotonic(),
            "ack_timeout": (THREAD_OTA_ACK_TIMEOUT
                if dev_class == "firmware.ota" and
                   (self._devices[dev_id].get("hello") or {}).get("transport") == "thread"
                else ACK_TIMEOUT),
        }
        self._devices[dev_id].setdefault("stats", _new_stats())["cmds"] += 1
        self._add_event({"dir": "tx", "type": "command", "id": dev_id, "class": dev_class,
                         "cmd_id": cmd_id, "payload": _event_payload(dev_class, payload)})
        self._transmit(cmd_id, first=True)
        return cmd_id

    def _is_asleep(self, dev: dict[str, Any]) -> bool:
        """A battery device that said it is sleeping, or has not been heard for a moment."""
        if not dev.get("sleep_interval"):
            return False
        if dev.get("sleep_until"):
            return True
        return time.time() - float(dev.get("last_seen") or 0) > AWAKE_WINDOW

    def held_count(self, dev_id: str) -> int:
        return len(self._held.get(dev_id) or ())

    def held_summary(self, dev_id: str) -> list[dict[str, Any]]:
        """What the panel may show about held commands: no payload values."""
        now = time.monotonic()
        return [{"cmd_id": item["cmd_id"], "class": item["class"],
                 "held_s": round(now - item["held_at"], 1),
                 "expires_in": round(max(0.0, self.held_max_age - (now - item["held_at"])), 1),
                 "wakes": item["wakes"], "max_wakes": HELD_MAX_WAKES}
                for item in self._held.get(dev_id) or ()]

    def _hold(self, dev_id: str, dev_class: str, payload: dict[str, Any], cmd_id: str,
              t0: float, wakes: int) -> None:
        queue = self._held.setdefault(dev_id, [])
        queue.append({"class": dev_class, "payload": payload, "cmd_id": cmd_id,
                      "t0": t0, "held_at": time.monotonic(), "wakes": wakes})
        self._add_event({"dir": "hub", "type": "cmd_held", "id": dev_id, "class": dev_class,
                         "cmd_id": cmd_id, "waiting": len(queue)})
        while len(queue) > HELD_MAX:
            self._fail_held(dev_id, queue.pop(0), "held_queue_full")

    def _expire_held(self, dev_id: str) -> None:
        queue = self._held.get(dev_id)
        if not queue:
            return
        now = time.monotonic()
        keep = []
        for item in queue:
            if now - item["held_at"] > self.held_max_age:
                self._fail_held(dev_id, item, "held_expired")
            else:
                keep.append(item)
        if keep:
            self._held[dev_id] = keep
        else:
            self._held.pop(dev_id, None)

    def _fail_held(self, dev_id: str, item: dict[str, Any], reason: str) -> None:
        self._cmd_fail_count += 1
        self._record_command_result(dev_id, item["t0"], False)
        (self._devices.get(dev_id) or {}).setdefault("stats", _new_stats())["failed"] += 1
        self._add_event({"dir": "hub", "type": "cmd_failed", "id": dev_id, "class": item["class"],
                         "cmd_id": item["cmd_id"], "reason": reason})
        self.hass.bus.async_fire("etcore_command_failed", {
            "id": dev_id, "class": item["class"], "cmd_id": item["cmd_id"], "reason": reason,
            "payload": _event_payload(item["class"], {k: v for k, v in item["payload"].items() if k != "cmd_id"}),
        })

    def _flush_held(self, dev_id: str) -> None:
        """Send a woken device its held commands, oldest first, with their cmd_ids."""
        self._expire_held(dev_id)
        queue = self._held.pop(dev_id, None) or []
        for item in queue:
            cmd_id = item["cmd_id"]
            self._pending[cmd_id] = {
                "dev_id": dev_id, "class": item["class"], "payload": item["payload"],
                "tries": 0, "timer": None, "t0": item["t0"], "ack_timeout": ACK_TIMEOUT,
                "wakes": item["wakes"] + 1,
            }
            self._transmit(cmd_id)  # a fresh seq: others may have been used since it was held

    def _transmit(self, cmd_id: str, first: bool = False) -> None:
        pend = self._pending.get(cmd_id)
        if not pend or not self._transport:
            return
        dev_id = pend["dev_id"]
        ip = (self._devices.get(dev_id) or {}).get("last_addr")
        seq = int(cmd_id) if first else self._next_seq()
        msg = {
            "v": 1,
            "type": "cmd",
            "id": dev_id,
            "class": pend["class"],
            "seq": seq,
            "payload": self._encode_payload(dev_id, seq, pend["payload"]),
        }
        if ip:
            self._send_raw(json.dumps(msg, separators=(",", ":")).encode("utf-8"), (ip, self._port))
        pend["tries"] += 1
        pend["timer"] = self.hass.loop.call_later(pend.get("ack_timeout", ACK_TIMEOUT), self._ack_timeout, cmd_id)

    def _ack_timeout(self, cmd_id: str) -> None:
        pend = self._pending.get(cmd_id)
        if not pend:
            return
        if pend["tries"] <= CMD_RETRIES:
            self._transmit(cmd_id)
            return
        self._pending.pop(cmd_id, None)
        dev = self._devices.get(pend["dev_id"]) or {}
        if dev.get("sleep_interval") and pend.get("wakes", 0) < HELD_MAX_WAKES:
            # It fell asleep before acking: wait for the next wake instead of failing.
            self._hold(pend["dev_id"], pend["class"], pend["payload"], cmd_id, pend["t0"], pend.get("wakes", 0))
            return
        self._cmd_fail_count += 1
        self._record_command_result(pend["dev_id"],pend["t0"],False)
        (self._devices.get(pend["dev_id"]) or {}).setdefault("stats", _new_stats())["failed"] += 1
        self._add_event({"dir": "hub", "type": "cmd_failed", "id": pend["dev_id"], "class": pend["class"],
                         "cmd_id": cmd_id, "tries": pend["tries"]})
        self.hass.bus.async_fire("etcore_command_failed", {
            "id": pend["dev_id"], "class": pend["class"], "cmd_id": cmd_id,
            "payload": _event_payload(pend["class"], {k: v for k, v in pend["payload"].items() if k != "cmd_id"}),
        })
        self._warn_limited(f"cmdfail:{pend['dev_id']}",
                           "ET-Core command to %s not acknowledged after %d tries",
                           pend["dev_id"], pend["tries"])

    def _record_command_result(self, dev_id: str, started: float, success: bool) -> None:
        previous=self._last_command_result.get(dev_id)
        if previous is None or started>=previous[0]:self._last_command_result[dev_id]=(started,success)

    def _handle_ack(self, dev_id: str, payload: dict[str, Any]) -> float | None:
        """Settle a pending command; returns its round trip in ms when it is done."""
        cmd_id = str(payload.get("cmd_id") or "")
        pend = self._pending.get(cmd_id)
        if not pend or pend["dev_id"] != dev_id:
            return None
        if pend["timer"]:
            pend["timer"].cancel()
        if payload.get("ok") is False and payload.get("err") == "stale":
            # Our seq is behind what the device already accepted (HA restored from
            # a backup). The reply is authenticated, so jump above it and resend.
            last = int(payload.get("last_seq") or 0) & 0xFFFFFFFF
            if last >= self._seq:
                _LOGGER.info("ET-Core: %s reports seq %s ahead of the hub (%s); moving up",
                             dev_id, last, self._seq)
                self._seq = last
                self._seq_reserved = 0  # forces a save of a new block on the next seq
            if pend["tries"] <= CMD_RETRIES:
                self._transmit(cmd_id)
            else:
                pend["timer"] = self.hass.loop.call_later(0, self._ack_timeout, cmd_id)
            return None
        self._pending.pop(cmd_id, None)
        ms = round((time.monotonic() - pend["t0"]) * 1000, 1)
        stats = (self._devices.get(dev_id) or {}).setdefault("stats", _new_stats())
        self._record_command_result(dev_id,pend["t0"],True)
        stats["acked"] += 1
        stats["ack_ms_last"] = ms
        stats["ack_ms_sum"] += ms
        stats["ack_ms_max"] = max(stats["ack_ms_max"], ms)
        return ms
