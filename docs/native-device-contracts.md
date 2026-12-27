# Native device contracts (offline candidate)

These additions are development source, not deployed firmware. Existing direct
entity IDs remain unchanged. New entities require a valid hello; supported
operations come only from advertised capabilities, and state comes from reports.
No actuator may treat an acknowledged command as proof of physical completion.

## Direct entities

Hello metadata always includes `name`, `fw` and `capabilities` (string array).

| Class | Capabilities / commands | Reported fields | Extra hello metadata |
|---|---|---|---|
| `button.action` | `press`: `{op:press}` | no optimistic physical result | none |
| `select.option` | `select`: `{op:select,option:...}` | `option`, nullable | unique `options`, 1–32 strings |
| `text.value` | `set_value`: `{op:set_value,value:...}` | `value`, nullable | `min_length`, `max_length`, 0–255 characters |
| `cover.position` | `open`, `close`, `stop`, `position` | `position` integer 0–100, `state` open/closed/opening/closing/stopped | none |
| `lock.door` | `lock`, `unlock`, optional latch `open` | locked/unlocked/locking/unlocking/jammed/open in `state` | PIN transport is deliberately unsupported |
| `climate.thermostat` | `temperature`, `hvac_mode` | `current_temperature`, `target_temperature`, `hvac_mode`, `hvac_action` | `hvac_modes`, `min_temp`, `max_temp`, `temp_step`, `temperature_unit` C/F |

Commands use the capability name as `op`; cover position includes `position`,
climate mode includes `mode`, climate target includes `temperature`. Numeric
limits reject booleans and nonfinite values. Text rejects control characters and
is bounded both by character count and the encrypted packet budget. No fields
represent passwords or access codes. Unsupported climate ranges, humidity,
presets and cover tilt are not advertised.

## Gateway children

Only authenticated, replay-checked `bridge.gateway` state envelopes are routed.
A gateway's lease never advances a child's last reading timestamp.

Discovery state payload:

```json
{"kind":"child_hello","child":{"id":"room","name":"Synthetic room selector","class":"select.option","stale_after":30,"capabilities":["select"],"options":["low","high"]}}
```

Reading state payload:

```json
{"kind":"child_state","child_id":"room","values":{"option":"low"}}
```

Commands go to the gateway class with the payload:

```json
{"op":"child_command","child_id":"room","class":"select.option","command":{"op":"select","option":"high"}}
```

The outer transport supplies `cmd_id` and replay protection. Gateways must
validate the child ID, class and inner command; forward it only to the intended
node; and publish a child state after its outcome is known. A positive transport
acknowledgement means receipt, not physical completion. Gateways must suppress
repeated physical actions for duplicate command IDs using the SDK contract.

Child identity uses a length-prefixed parent ID to avoid namespace collisions.
A gateway has at most 64 children; reports have at most 32 scalar metrics. Parent
reboot invalidates cached readings until fresh child reports arrive. Removing a
parent removes child routing records. Discovery does not silently change a
child's class. Retained readings remain unavailable after their freshness limit.

## Health evidence

`gateway_offline`, `transport_offline`, `stale_reading`, `command_failed` and
`unknown` are distinct. `wifi_disconnected` requires an explicit boolean report;
missing datagrams alone do not establish its cause. Newer command outcomes take
precedence over late results from older commands.

## Firmware and migration management

Admin-only websocket endpoints: `etcore/firmware` and `etcore/migration`.
Migration supports list/prepare/apply/rollback, with an explicit confirmation,
registry conflict checks and a persisted pre-mutation journal. It does not alter
firmware, MQTT YAML or retained broker discovery. Recorder-aware handover
anchors the original state/statistics metadata IDs on the canonical entity ID;
candidate history is retained under a unique archive name rather than deleted.
Renames execute on the recorder thread with a saved journal and verified outcome.
Preserving
an entity ID preserves references; entity registry identities stay associated
with their original integrations. Third-party integrations may need a separate
reviewed reload and physical verification.

Firmware hello metadata includes `ota: {ready: true}` only when an update slot,
credentials and OTA listener are actually ready. `track_update` records a
reviewed update ID, target version and image SHA256; it does not upload or fetch
an arbitrary URL. Installation remains an explicitly authorised OTA operation.
`ota_status` state reports require the active request ID and monotonic progress.
Success requires a new boot reporting the requested version. An interrupted or
failed operation is not silently retried.
