# OTA workflow candidate

**Status: offline-tested operator workflow; not installed in Home Assistant and not hardware-upload tested.** The dashboard remains read-only. No live device has been flashed for this change.

The current devices' `ota.ready` reports are insufficient to enable this workflow. Do not fill missing hardware facts with guesses or infer a board from its name. Existing manual ArduinoOTA may work, but this manager deliberately blocks until the required authenticated target contract is present.

## What it does

1. Inspect one application `.bin`: ESP header, supported chip ID, exact segment boundaries, XOR checksum, appended SHA256 and application descriptor. Reject bootloaders, partition tables, merged flash images, appended signatures, corrupt/truncated files and oversized images.
2. Read the authenticated target through the existing Home Assistant diagnostic API. Resolve exactly one gateway/device; no IP scan or UDP broadcast.
3. Compare the exact reviewed board ID, chip/revision, flash capacity, OTA slot capacity and partition-table SHA256. Match the application descriptor to the reviewed build manifest. Secure boot, encrypted flash and anti-rollback images are blocked in this initial workflow.
4. Save the full-flash backup and image locally with private permissions. Require a matching backup receipt identifying the device/hardware and verified readback SHA256. This verifies artifact consistency; it cannot retroactively prove an external backup tool's claim. Obtain the receipt from a trusted backup/readback procedure.
5. Produce a 15-minute review plan bound to device identity, hub, IP, boot, image hash, target version and backup hash. Preparation sends no device commands.
6. Upload only when the operator confirms that exact SHA256 and supplies the password at a hidden prompt. Recheck target and staged bytes immediately before the upload. Lock the local store against concurrent processes. No automatic retry or downgrade fallback.
7. Wait for authenticated ET-Core reports with the same hardware identity, a new boot and the expected firmware version. Transfer acceptance alone is not success. A missing reboot is **unconfirmed**; a different version is **failed**. Verification establishes reported reboot/version, not physical flash readback.
8. Persist progress/outcome. On manager restart, unfinished operations become **interrupted**, never silently resumed. A new attempt requires a new review. Cancel is supported before starting; interrupting an upload is not a rollback.

## Transport boundary

The first transport is ArduinoOTA from Arduino-ESP32 3.3.1+ using SHA256 password/challenge authentication. Legacy MD5 authentication and unauthenticated listeners are rejected. The network code is based on the locally inspected 3.3.11 `espota.py` and `ArduinoOTA.cpp` protocol.

**ArduinoOTA does not encrypt the firmware bytes.** ET-Core status and reboot verification still use the encrypted ET-Core hub. Use this uploader only over a trusted LAN or protected tunnel. No claim of end-to-end encrypted firmware delivery is made. Secure-boot signature support and encrypted OTA transport need separate implementation and validation.

The module does not alter bootloaders, partitions, NVS, calibration or eFuses, and does not perform automatic recovery/rollback. Keep the verified backup independently available if power or networking fails during an update.

## Required hello metadata

These fields must come from the running device and exact reviewed build configuration, not an upload form guessing hardware:

```json
{
  "fw": "bench-firmware-1",
  "hardware_id": "unique-chip-identity",
  "hardware": {
    "board_id": "reviewed-board-profile-id",
    "chip_id": 9,
    "revision": 0,
    "flash_bytes": 4194304,
    "slot_bytes": 1048576,
    "partition_sha256": "<64 lowercase hex characters>",
    "secure_boot": false,
    "flash_encryption": false
  },
  "ota": {
    "type": "arduino",
    "ready": true,
    "password_protected": true,
    "auth": "sha256",
    "port": 3232
  }
}
```

Numbers above are illustrative, not settings for an arbitrary ESP32-S3. `slot_bytes` is the available application update partition, not free flash. Revision uses `major * 100 + minor`. The board profile must bind the exact FQBN/menu options, flash/PSRAM layout and wiring contract in the build system. These facts are not all detectable from an image alone.

## Package and backup receipts

Build manifest `etcore-ota-package/v1` fields: `board_id`, `partition_sha256`, `image_sha256`, `app_version`, `project`, `etcore_firmware`. `app_version` and `project` must match the binary descriptor; `etcore_firmware` is the expected application `hello.fw` after reboot. They may differ; record them from a reviewed build. A hash is not a signature or proof of publisher authenticity.

Backup receipt `etcore-flash-backup/v1` fields: `device_id`, `hardware_id`, `flash_bytes`, `sha256`, `readback_verified: true`. The saved backup must match the full flash size and digest. Neither receipt contains an OTA password or ET-Core encryption key.

## Operator tool (Linux)

`python3 tools/ota_manager.py --help`

- `inspect IMAGE`: local binary validation only.
- `status`: read the saved local plan journal, without network activity.
- `--ha-url ORIGIN --token-file PRIVATE_FILE prepare DEVICE IMAGE MANIFEST BACKUP RECEIPT`: read HA diagnostics and stage a review.
- `--ha-url ORIGIN --token-file PRIVATE_FILE upload PLAN --confirm-sha256 HASH`: explicit upload and reboot verification. Password is prompted, not passed as an argument or persisted.
- `cancel PLAN`: cancel an unstarted review.

Use `--store DIRECTORY` before the action to select a private journal directory. Token files must be mode 600; raw token text or a JSON object with `ha_token` is supported. Use the exact trusted HA origin; redirects are refused. Standard TLS certificate checking is retained. No production addresses or credentials are built in.

Do not expose this operator CLI as an unauthenticated web endpoint. Dashboard upload controls, authenticated upload staging and device-side metadata reporting are subsequent integration work; the tested modules provide their transport and validation foundation.

## Validation

- `python3 tests/test_ota_workflow.py`: image validation, mismatches, missing metadata, staged-file changes, backup binding, expiry, cancellation, target changes, version/reboot outcomes, restart recovery and secret redaction.
- `python3 tests/test_ota_transport.py`: real loopback UDP/TCP fake ESP32, independent SHA256 challenge check, complete upload, fragmented result, wrong password, unauthenticated/legacy peer, dropped connection, early success, rejection and timeout. No LAN traffic.
- `python3 tests/test_ota_manager.py`: diagnostic identity/authentication adapter and fail-closed behavior for current limited metadata.

The validator also accepted existing ESP32 and ESP32-S3 application artifacts in read-only checks. This does not establish physical board compatibility or successful hardware upload.

Image layout reference: [Espressif firmware image format](https://docs.espressif.com/projects/esptool/en/latest/esp32/advanced-topics/firmware-image-format.html).
