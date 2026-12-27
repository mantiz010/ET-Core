# ET-Core Protocol v1

## Transport

ET-Core uses UDP on a local LAN.

Default multicast group: `239.10.0.2`  
Default port: `5560`

Devices multicast `hello` and `lease` until they learn the hub address from an
authenticated `announce` or `cmd`; from then on everything goes unicast to the hub.
Library 0.3.0 / integration 0.3.0 speak this version of the spec; devices with
library 0.2.0 are not compatible (encrypted hello, authenticated announce, session
challenge, 7-byte session).

## Envelope

Every message is JSON with this envelope:

```json
{
  "v": 1,
  "type": "lease",
  "id": "relay4",
  "class": "switch.relay4",
  "boot": "8f12a0c4d91b3321",
  "seq": 42,
  "payload": {}
}
```

Fields:

- `v`: protocol version.
- `type`: `hello`, `lease`, `state`, `cmd`, `ack`, `error`, `bye` (device/hub) or `announce` (hub).
- `id`: stable device id.
- `class`: device class.
- `boot`: random boot id.
- `seq`: monotonic packet sequence for this boot.
- `payload`: message payload.

## Message Types

### hello

Sent after boot and when the hub asks for it (announce with `"hello": true`). With a
PSK the payload is encrypted like every other packet (shown decrypted here); it also
carries `ch` once the hub has challenged this boot. A sketch can add fields with
`onHello` (e.g. a light's `"effects": ["none", "blink"]`).

```json
{
  "v": 1,
  "type": "hello",
  "id": "relay4",
  "class": "switch.relay4",
  "boot": "8f12a0c4d91b3321",
  "seq": 1,
  "payload": {
    "name": "Relay Board 4",
    "fw": "relay4-1.0.0",
    "lib": "0.3.0",
    "features": ["lease", "ack", "state_on_change"],
    "channels": 4
  }
}
```

### lease

Small online proof. This replaces ping/pong.

```json
{
  "v": 1,
  "type": "lease",
  "id": "relay4",
  "class": "switch.relay4",
  "boot": "8f12a0c4d91b3321",
  "seq": 12,
  "payload": {
    "ttl": 6,
    "uptime": 120,
    "rssi": -62,
    "state_hash": "7c31a2b1"
  }
}
```

The hub marks the device unavailable when `now > last_lease + ttl`.

### state

Sent on state change and slow periodic refresh.

```json
{
  "v": 1,
  "type": "state",
  "id": "relay4",
  "class": "switch.relay4",
  "boot": "8f12a0c4d91b3321",
  "seq": 20,
  "payload": {
    "switches": {
      "1": true,
      "2": false,
      "3": false,
      "4": true
    }
  }
}
```

### cmd

Home Assistant to device.

```json
{
  "v": 1,
  "type": "cmd",
  "id": "relay4",
  "class": "switch.relay4",
  "seq": 100,
  "payload": {
    "cmd_id": "ha-1710000000-1",
    "switch_id": "1",
    "on": true
  }
}
```

### ack

Device confirms command.

```json
{
  "v": 1,
  "type": "ack",
  "id": "relay4",
  "class": "switch.relay4",
  "boot": "8f12a0c4d91b3321",
  "seq": 101,
  "payload": {
    "cmd_id": "ha-1710000000-1",
    "ok": true
  }
}
```

### bye

Device to hub, just before a planned restart (OTA, `ESP.restart()`): the sketch
calls `sendBye()`. The hub marks the device offline at once (status event reason
`"bye"`) instead of when its lease runs out. Encrypted like every packet; only a bye
of the device's current session with a rising `seq` counts, so a recorded one does
nothing. If the device carries on (e.g. the OTA failed) its next lease brings it
back online. A pulled plug sends nothing: the lease TTL covers that.

```json
{"v": 1, "type": "bye", "id": "relay4", "class": "switch.relay4", "boot": "...", "seq": 300,
 "payload": {"reason": "restart"}}
```

### error

Device to hub (`sendError(code, message)`), encrypted. The hub logs it (once per
device and code per 5 min) and fires `etcore_device_error` (`id`, `code`, `message`).

```json
{"v": 1, "type": "error", "id": "air1", "class": "sensor.air", "boot": "...", "seq": 40,
 "payload": {"code": "sensor", "message": "CO2 sensor not found"}}
```

### Device classes and payloads

Same as ET-Bus 1.7; see docs/porting-from-etbus.md for the table (switch,
switch.multi with `switches` / `switch_id`, light.rgb with `effects` / `speed`,
fan.speed, fan.preset with `presets`, sensor value and multi-reading styles).
Home Assistant creates a device's entities once it has its hello.

### announce

Hub to devices. Sent multicast when the hub starts (`"hello": true`) and then every
30 s (`"hello": false`), and unicast to a device when it says hello, is first
heard by this hub run (as the session challenge), or searches with `nohub`. Devices learn the hub address from it and send leases,
state and acks unicast from then on. Devices never answer a periodic announce; an
announce with `"hello": true` gets one `hello` back after a random delay (0-2 s for
multicast, 0-100 ms for unicast).
Multicast is often lost on WiFi (seen on the hardware test: an ESP32-C3 received no
multicast announce at all), so the hub also asks by unicast: the unicast announce it
sends on first contact carries `"hello": true` while it does not know the device's
name, repeated at most every 10 s until a hello arrives.
After answering an announce with `"hello": true` the library calls the sketch's
`onSync` handler, which should send the current `state`, so a restarted hub shows
the real state at once instead of a default until the next change or refresh.

Finding the hub again: a device that has heard nothing authenticated from the hub
(announce or command) for 100 s (`setHubSilentTimeout`) forgets the hub address,
sends its leases multicast again with `"nohub": true` in the (encrypted) lease, and
the hub answers that with a unicast announce (at most once per second per device).
This is how devices follow Home Assistant to a new address. Where multicast to
devices is lost (WiFi), a device whose hub sends it nothing does this once per
100 s: one multicast lease and one unicast announce.

Authentication (PSK set). The announce payload is encrypted like other payloads
but with direction byte `3` in the nonce (`nonce[1..7]` hub session, `nonce[8..11]`
the announce counter) and AAD `v1|announce|<id>|<seq>`:

- Multicast: envelope `id` is `"hub"`, key is the site key
  `sha256(psk || "\0etcore-announce")`. The label starts with a 0 byte, which no
  device id can contain, so no device key equals it.
- Unicast: envelope `id` is the target device, key is that device's key, and the
  payload carries `_ds` (the device's current session); other sessions ignore it.
- The payload carries `hub`: the address the hub sends from. A device only follows
  an announce that decrypts *and* whose `hub` equals the packet's source address, so
  a forged announce, or a genuine one recorded and re-sent from another address,
  cannot point devices elsewhere.
- Devices answer `"hello": true` at most once per 10 s (a replay from the hub's own
  address can do no more than that).
- With a PSK the device ignores plaintext announces. Without a PSK (not recommended)
  announces are plaintext and not authenticated.

```json
{"v": 1, "type": "announce", "id": "hub", "class": "hub", "seq": 7,
 "payload": {"_enc": 1, "alg": "C20P1305", "n": "...", "ct": "...", "tag": "..."}}
```
decrypted payload: `{"hello": false, "hub": "192.168.1.8"}` (unicast adds `"_ds"`).

### Sleeping (battery) devices

Experimental in SDK 0.4.8-beta.2; see [preview limits](../BATTERY-PREVIEW.md).

A device that deep-sleeps between reports uses the same messages; nothing new is
needed on the hub.

- It asks for a long lease: `ttl` = 3 x its sleep interval + 10 s (library
  `setSleepInterval()`, capped at 65535 seconds), so the hub keeps it online while it sleeps and marks it
  offline after about three missed reports. `lease` and `hello` also carry
  `"sleep": <seconds>` for display; a hub may ignore it.
- It keeps its session, `boot` id, `seq`, last command `seq` and the hub address
  through deep sleep (RTC memory on the ESP32). A wake therefore continues the same
  session with a rising `seq`: no challenge, no hello. The saved copy is wiped as
  soon as it is read and written again only just before the next sleep, so no
  `seq` is ever used twice. Any other reset (power loss, crash) starts a new
  session, which is challenged as usual.
- On begin, each wake sends a `lease` with `"nohub": true` straight to the
  remembered hub address, then the sketch sends its readings. The hub's answering unicast `announce` (authenticated,
  bound to the session by `_ds`) tells the device it was heard; it then sleeps.
  The hub answers at most once per device per second, so a second wake within a
  second is delivered but not confirmed.
- If the hub was restarted it challenges the session in that same `announce`; the
  device answers with a hello and sends its reading again (its sync handler, or the
  library's copy of the last `state` up to 512 bytes) before sleeping.
- No answer within the wait limit (default 1.5 s): the device sleeps anyway,
  forgets the hub address and searches by multicast on the next wake.
- SDK beta.2 adds `wake`, a fresh 16-character random hex token generated on each
  wake (not restored from RTC). Hello and lease carry it. The updated hub echoes
  it only in the unicast announce, inside encryption when a PSK is configured.
  Only a matching unicast echo confirms that wake; multicast and earlier-wake
  recordings do not. Older hubs still receive data but cannot confirm beta.2 wakes.
- Immediately before deep sleep, a final lease carries `sleeping_for` in seconds.
  Awake leases set this to zero. The transmit sequence is saved after this lease.
  The hub derives the expected next report from the receipt time and this duration.
  Report due is advisory; only the normal lease expiry makes the device offline.
- Held commands (SDK and hub 0.5.0): a command for a device that is asleep (its
  last lease carried `sleeping_for`, or it has not been heard for 1 s) is not sent.
  The hub keeps it, at most 8 per device for at most 24 h; past either limit the
  command fails with `reason` `held_queue_full` or `held_expired`. The unicast
  announce that answers a wake carries `"held": <n>` when n commands are waiting.
  The hub then sends them in order with their original `cmd_id` and new `seq`s,
  and the device stays awake until it has received n new commands (bounded by
  its wait limit). A held command that is still not acked is held again, for at
  most 3 wakes. A device without this support ignores `held` and lingers only
  30 ms, so it may miss commands that arrive later; those are held again.
- Wake confirmation does not acknowledge durable storage of each reading.

### Command delivery

- The hub assigns every command a unique `cmd_id` (any `cmd_id` from the caller is
  replaced).
- If no `ack` with that `cmd_id` arrives within 300 ms the hub resends, up to 2
  times. Each resend has a new `seq` and the same `cmd_id`.
- The device remembers its last 4 `cmd_id`s: a resend of one of them is acked again
  (with the original `ok`) but not executed again.
- The library sends `ack` (`ok: true`) after the sketch's command handler unless the
  sketch already called `sendAck(cmd_id, ...)` for that command (e.g. `ok: false`).
- After the last retry the hub fires `etcore_command_failed`
  (`id`, `class`, `cmd_id`, `payload`) and logs one warning.

## Security Rules

ET-Core crypto must not reuse an AEAD nonce for the same key.

Encrypted mode:

- Device key: `sha256(master_psk || device_id)`.
- Payload wrapper: `{ "_enc": 1, "alg": "C20P1305", "n": "...", "ct": "...", "tag": "..." }`.
- Nonce is 12 bytes and base64 encoded in `n`.
- `nonce[0]` is the direction: `1` device to hub, `2` hub to device (cmd), `3` hub announce.
- `nonce[1..7]` is fresh random session data generated at boot/start (56 bits).
- `nonce[8..11]` is the sender's monotonic sequence.
- Command counters are monotonic per hub boot/session.
- State counters are monotonic per device boot.
- With a PSK configured every packet a device sends is encrypted, `hello` included,
  and the hub drops plaintext ones (one rate-limited warning per device: usually a
  device without a key). So only a device holding its key can mark itself online,
  set its address, class or name, or report state.
- Associated data (AAD) for every encrypted payload is the UTF-8 string
  `v1|<type>|<id>|<seq>` taken from the envelope (for `cmd`, `id` is the target
  device). A packet whose `type`, `id` or `seq` was changed fails authentication.
- Devices drop commands with `seq` 0 or `seq` not greater than the last accepted one.
- Hub replay check: for each device the hub keeps the session (nonce bytes 1-7) and
  the last `seq`; an encrypted packet with the same session and a `seq` that is not
  higher is dropped.
- New sessions must prove they are live. A packet recorded during an *earlier* boot
  decrypts fine but carries another session, so the hub does not start a session it
  has not seen before (no online, no state, no address change) until the device
  echoes a challenge: the hub sends that session a unicast announce with
  `"ch": "<24 hex>"` (and `_ds` = that session), and the device puts `ch` in every
  `lease` and `hello` from then on and sends a `lease` at once (or the requested
  `hello`). Only a packet of that session carrying a valid `ch` starts it.
  - `ch` = 8 hex chars of hub time (seconds) + first 16 hex chars of
    HMAC-SHA256(per-hub-run secret, `<id>|<session>|<time>`). Valid for 10 s. It is
    computed, not stored, so recordings of many old boots cannot crowd out the real
    one; each session has its own rate limit (one challenge per second).
  - A session that was live and then replaced by a newer one is retired (the last 8
    per device) and never starts again, even with a still-valid `ch` in it.
  - Every device after a reboot, and every device after a hub restart, goes through
    this once (one extra round trip). A fresh challenge also bypasses the device's
    once-per-10-s limit on hello requests.
- The hub's command `seq` never goes backwards in normal use: it is saved in Home
  Assistant storage ahead of use in blocks of 1000 and continues from the saved value
  after a restart.
- Recovery when it does go back (HA restored from a backup, storage lost): an
  encrypted device that gets a genuine command for its current boot (decrypts, `_ds`
  matches) with a `seq` it has already passed does not run it and answers with an
  encrypted `ack` `{"cmd_id", "ok": false, "err": "stale", "last_seq": N}`. The hub
  moves its seq above N, saves a new block and resends. A replayed command only
  produces the same reply.
- Encrypted commands carry `_ds`: the target device's current session (nonce bytes
  1-7 of its own packets, 14 lowercase hex chars). Devices drop commands whose `_ds`
  is not their own session, so commands recorded before a device reboot are dead.
  The hub learns the session from the device's first encrypted packet after boot.

### Legacy string compatibility and rejection diagnostics

Receivers may accept raw C0 control characters *inside JSON strings* from legacy
ArduinoJson senders, but only after successful AEAD authentication. Preserve the
string value and escape it normally when serializing again. This compatibility
rule does not accept invalid UTF-8, malformed JSON structure, non-object payloads,
unauthenticated packets or replays.

Diagnostics distinguish invalid envelope format, failed authentication and invalid
message data. An authentication failure alone does not establish that a configured
key is wrong: the packet's claimed sender has not been authenticated. Peer library
versions are inventory information, not evidence of an available or required update.
