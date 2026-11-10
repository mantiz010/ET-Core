# Offline MQTT replacement development

Owner instruction, 10 November 2026: implement all five proposed improvements;
do not update the live system while the owner is asleep.

Work only in this isolated worktree. Do not deploy, restart Home Assistant,
control hardware, upload OTA, change network settings, publish or push changes.
Use synthetic fixtures and local test processes. Keep site-specific files and
credentials outside this repository. Live/hardware checks remain pending until
the owner resumes them.

Deliverables:
1. Generic gateway child schemas, entities and independently tracked freshness.
2. Reviewed migration plans with identity preservation, conflict checks, backups,
   an explicit apply step and rollback; no automatic registry mutations.
3. Firmware/OTA metadata and authenticated update outcomes; no arbitrary remote
   firmware URL or optimistic update success.
4. Native cover, climate, lock, button, select and text contracts/platforms with
   advertised capabilities, validation and authoritative reported state.
5. Health diagnostics distinguishing transport, gateway, child freshness and
   command failure without presenting lack of telemetry as proven Wi-Fi failure.

Verification: pure model tests, actual HA API tests in an isolated environment,
transport simulator tests, generic SDK compilation where firmware changes apply.
Document gaps honestly. No live integration or hardware acceptance claims.
