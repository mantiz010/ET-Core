# Firmware and library compatibility view

Open ET-Core → Health & security → Firmware & compatibility.

The view compares each device’s reported `hello.lib` against the checked project SDK reference, currently 0.5.0. Application firmware (`hello.fw`) is shown separately. This is a version comparison, not a device-specific firmware catalogue or an assertion that all features work.

- Older versions prompt review; they do not trigger flashing or claim an update is mandatory.
- Matching versions do not prove feature support, board compatibility or image suitability.
- Newer versions are not automatically recommended for downgrade.
- Missing, malformed and prerelease versions remain unclassified.
- Gateway children do not inherit their gateway’s firmware/library version.
- Offline devices show last-reported metadata, not current compatibility.
- OTA is reported ready/not ready only when `hello.ota.ready` is explicitly boolean. Missing metadata means **Not reported**, even if the old hub tracker defaults to false. An advertised ready flag is not an upload test.

Opening this view sends no firmware requests or device commands. A device-specific image, backup, target validation and separate update workflow are still required before flashing.

The reference is a checked source version, not an online latest-release lookup. When maintaining it, review the matching SDK source and adjust the comparison tests; do not infer a minimum supported version from the reference.

Validation: `node tests/ui/test_firmware_compatibility.cjs`. Browser checks cover mobile/tablet cards, device detail navigation, and read-only behaviour. The existing seconds-based uptime display is preserved.
