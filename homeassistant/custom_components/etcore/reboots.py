"""Reboot history per device, from the boot id every packet already carries.

Firmware picks a random boot id at power-up and puts it in every packet, so a new
boot id on an authenticated packet means the board restarted. Nothing new is needed
on the device. A hello alone is not a reboot: after a Home Assistant restart every
board says hello again with its old boot id.

The last boot id is saved, so a restart that happens while Home Assistant is down
is still counted when the board is next heard. Saving is done on a timer by the
hub (leases arrive every few seconds, so a save per packet is wasteful).

Pure Python: no Home Assistant imports, so the simulator and unit tests use it as is.
"""
from __future__ import annotations

from typing import Any

KEEP = 20          # restarts kept per board
PLANNED_WINDOW = 120.0  # a bye this recent before the new boot makes it a planned restart


class RebootLog:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}
        self.dirty = False
        self.changes = 0  # bumped on every change; the hub asks for a save when it moves

    def restore(self, saved: Any) -> None:
        self.data = {}
        if not isinstance(saved, dict):
            return
        for dev_id, rec in saved.items():
            if not isinstance(dev_id, str) or not isinstance(rec, dict):
                continue
            boot = rec.get("boot")
            hist = [h for h in rec.get("history") or [] if isinstance(h, dict) and isinstance(h.get("ts"), (int, float))]
            count = rec.get("count")
            self.data[dev_id] = {
                "boot": boot if isinstance(boot, str) and boot else None,
                "count": count if isinstance(count, int) and count >= 0 else len(hist),
                "since": rec.get("since") if isinstance(rec.get("since"), (int, float)) else None,
                "history": hist[-KEEP:],
            }

    def observe(self, dev_id: str, boot: Any, now: float, dev: dict[str, Any]) -> dict[str, Any] | None:
        """Call for every authenticated packet BEFORE the hub stores its boot id and
        last_seen. Returns the new restart entry when the boot id changed."""
        if not isinstance(boot, str) or not boot:
            return None
        rec = self.data.get(dev_id)
        if rec is None:
            self.data[dev_id] = {"boot": boot, "count": 0, "since": now, "history": []}
            self.dirty = True
            self.changes += 1
            return None
        if rec.get("boot") == boot:
            return None
        if rec.get("boot") is None:
            rec["boot"] = boot
            self.dirty = True
            self.changes += 1
            return None
        last_seen = dev.get("last_seen")
        bye_at = dev.get("bye_at")
        entry: dict[str, Any] = {"ts": round(now, 1)}
        if isinstance(bye_at, (int, float)) and 0 <= now - bye_at <= PLANNED_WINDOW:
            entry["planned"] = True
        if isinstance(last_seen, (int, float)):
            entry["silent_for"] = round(max(0.0, now - last_seen), 1)
            uptime = dev.get("uptime")
            if isinstance(uptime, int) and not isinstance(uptime, bool) and uptime >= 0:
                # last uptime the old boot reported, plus the time since that lease
                entry["ran_for"] = uptime + int(max(0.0, last_seen - float(dev.get("uptime_at") or last_seen)))
        else:
            # first time this Home Assistant run hears it: it restarted while HA was off
            entry["while_ha_off"] = True
        rec["boot"] = boot
        rec["count"] = int(rec.get("count") or 0) + 1
        rec["history"] = (rec.get("history") or [])[-(KEEP - 1):] + [entry]
        self.dirty = True
        self.changes += 1
        return entry

    def forget(self, dev_id: str) -> None:
        if self.data.pop(dev_id, None) is not None:
            self.dirty = True
            self.changes += 1

    def summary(self, dev_id: str, now: float) -> dict[str, Any]:
        rec = self.data.get(dev_id) or {}
        hist = rec.get("history") or []
        return {
            "count": int(rec.get("count") or 0),
            "since": rec.get("since"),
            "last_24h": sum(1 for h in hist if now - h["ts"] <= 86400),
            "unplanned_24h": sum(1 for h in hist if now - h["ts"] <= 86400 and not h.get("planned")),
            "last": hist[-1] if hist else None,
            "history": list(reversed(hist)),
        }

    def export(self) -> dict[str, Any]:
        self.dirty = False
        return {k: dict(v, history=list(v.get("history") or [])) for k, v in self.data.items()}
