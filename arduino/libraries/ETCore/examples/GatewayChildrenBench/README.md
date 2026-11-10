# Synthetic gateway child bench

This example exercises the new child-envelope contract. It controls no real
sensor, relay, valve, cover, lock or climate equipment. Values are explicitly
synthetic. Do not install it over working gateway firmware.

Set your own Wi-Fi and site key locally. Invalid keys leave the bench stopped;
there is no plaintext fallback. A single `select.option` child reports low/high
and accepts validated child commands through the parent `bridge.gateway`.

Reference build: ESP32 Wrover Module, ESP32 Arduino core 3.3.6, DIO/80 MHz,
Minimal SPIFFS. Compile evidence is retained separately; no hardware test or
upload is claimed. Install the matching repository ETCore and crypto libraries
and ArduinoJson. No external pins or additional hardware are used.

See `docs/native-device-contracts.md` in the repository for the envelope schema.
