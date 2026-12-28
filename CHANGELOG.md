# Changelog

## 0.5.0 — 2026-12-27

One release that brings together every ET-Core branch since 0.4.7. Before
this, the work lived on 13 separate branches and the Home Assistant
integration in use was a hand-merged copy that matched none of them.

### Arduino SDK
- **Restart on request** (from 0.4.8): encrypted `{"_sys":"restart"}` command.
  The board acks, says bye, stays silent for 300 ms, then restarts.
  `allowRemoteRestart(false)` opts out. The hello advertises the `restart` feature.
- **Battery / deep sleep** (preview): `setSleepInterval()`, `sleepFor()`,
  `waitForHub()`. The session survives deep sleep in RTC memory, and the wake is
  confirmed with a fresh token. Examples SleepySoilMoisture and SleepyDoorContact.
- **Held commands for sleeping devices** (new in 0.5.0): Home Assistant keeps a
  command for a battery device that is asleep and sends it when the device next
  wakes. The wake answer says how many are coming, and the device stays awake for
  them. Up to 8 per device, 24 h at most; otherwise the command fails with a reason.
  The panel shows how many are waiting.
- **Thread transport** (preview): encrypted OpenThread adapter (`ETCoreThread.h`)
  for ESP32-C6/H2, plus encrypted Thread OTA receiver.
- **OTA metadata** helper (`ETCoreOTAInfo.h`) for the WiFi OTA dashboard.
- ETCoreWiFiManager 1.1.0: build-time test defaults; leaves setup mode when the
  saved WiFi comes back.
- Examples: ESP32 pin fix (they had ESP32-C3 pins), C3 OTA starter 1.2 (no OTA
  password), C5 starter, H2 Thread firmware, RF24 and ESP-NOW gateways,
  GatewayChildrenBench, 100 Home Assistant project blueprints.

### Home Assistant integration
- ESP-NOW bridge lights: the 39 RGB effects (with speed and a second colour) that were added straight to the live Home Assistant on 24 December are now in the release, so installing 0.5.0 keeps them. The ElectronicsTech brand icons are back in the integration folder.
- Restart history per board (planned / without warning / while HA was off),
  a "keeps restarting" problem at 3 unplanned restarts in 24 h, and the Restart button.
- Device health profiles (Automatic, Wired, Wi-Fi, Sleep-capable, Unknown).
- Thread OTA update dialog with per-attempt history and verified rollback.
- **New since prod's copy:** reviewed WiFi OTA dashboard ("Review an update"):
  checks image, manifest and backup receipt before anything is sent.
- Firmware compatibility view now compares against SDK 0.5.0.
- Panel redesign for sleeping boards: each card shows a wake countdown and an
  8-pin header that fills as commands are held. The device drawer lists each
  held command, how long it has waited, missed wakes and when it gives up.
  The diag now carries `held` per device (cmd_id, class, age, wakes; no payload values).
- The WiFi update dialog is now four steps (board, files, check, confirm and
  upload). The ids and rules the browser test checks are unchanged.
- Entity migration dialog, gateway children and routing, recorder history.

### Other
- SMS Control Center app and integration (native HA events, no MQTT).
- Isolated capacity simulator; 2,000-device result recorded.

### Compatibility
- The wire protocol is unchanged for existing boards. Sleep, Thread and restart
  are new opt-in features. Older boards keep working and show as an older
  library in the compatibility view; they do not need reflashing.
- 0.5.0 boards work with pre-0.5.0 hubs: the 0.5.0 SDK against the hub that was on prod
  (6cce0c4) passes the core, sleep and restart suites (66 tests). Such a hub does
  not hold commands for sleeping boards.
- `downloads/C6.zip`, `T.zip` (SDK 0.4.9-alpha.1) and `C6OTA.zip` (0.4.9-alpha.3) keep
  the SDK copy they were hardware-tested with; they are not rebuilt on 0.5.0.
- Examples ESPNowBridge, HydroBucket, RF24Gateway and SMSGateway need their
  `.example` secrets file copied first; with it they compile on 0.5.0.
- Branches merged as superseded (their content was already in, in a newer
  form): feature/sleepy-devices, feature/native-media-player-runtime-backup.
