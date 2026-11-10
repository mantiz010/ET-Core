# Offline MQTT replacement candidate review

Status: development candidate, not deployed or published. Owner instruction:
implement all five areas offline; do not update the sleeping owner's live system.
Branch: `feature/mqtt-replacement-next`.

| Requested area | Implementation | Offline evidence |
|---|---|---|
| Gateway children | bounded discovery, stable IDs, routed commands, independent freshness, parent reboot/removal handling | model/routing tests, encrypted C++/Python simulator round-trip and expiry |
| Safe migration | admin-only prepare/review/apply/rollback, pre-mutation journal, registry conflict checks, recorder metadata anchoring | actual HA registry test; queued SQLite state/statistics apply/rollback; storage/interruption/fault tests; browser confirmation tests |
| Firmware status | advertised readiness/version, matching request IDs, progress/failure, reboot/version confirmation | model and encrypted-message gate tests; admin API tests |
| Native platforms | cover, single-target climate, lock, button, select, text; capabilities and authoritative state | real HA 2026.11 API tests and lifecycle tests |
| Diagnostics | parent loss, transport loss, child freshness, explicit Wi-Fi evidence, ordered command results | health, routing and hub diagnostics tests |

Validation captured locally outside the public source tree:

- Python 3.14 / Home Assistant 2026.11.0: **63 tests passed**.
- Real encrypted SDK/hub simulator: **43 tests passed**, loopback only.
- Headless browser fixture: opening reads only; confirmation gates apply and
  rollback; no real service calls or external network requests.
- GatewayChildrenBench: exact ESP32-WROVER, DIO/80 MHz, Minimal SPIFFS; clean build
  passed with unchanged sketch source. 933096 program bytes, 66384 global bytes.
- Source diff whitespace and site-credential/LAN-address scans passed.

## Operational boundaries

No new code was installed in live Home Assistant, no hardware or network control
was performed, no OTA upload ran and no branch was pushed during this offline
objective. The bench firmware is synthetic and contains placeholders only.
Hardware acceptance and real system activation require a later reviewed session.

Migration does not rewrite MQTT YAML or retained discovery. The old declaration
and integration must be reviewed separately so they cannot reclaim an entity ID.
History metadata stays on the canonical ID; candidate history is retained under
an archive ID, not merged or deleted. Store the journal and a database backup.
A failed/interrupted recorder operation needs manual review rather than automatic
retry. Tests cover SQLite; other recorder backends still need validation before
activation on those backends.

Firmware management tracks a reviewed OTA operation and its outcome. It does not
fetch arbitrary firmware URLs, bypass compatibility checks or perform unattended
uploads. Actual upload tooling and credential handling remain separate. Tracking
state is currently scoped to the loaded hub; restarting HA during an outstanding
update requires re-establishing its reviewed tracking request.

The lock contract intentionally does not transport PINs. Climate support is a
single target with advertised modes/limits, not every manufacturer's HVAC feature.
Unsupported actions are rejected rather than guessed. See native-device-contracts.md.
