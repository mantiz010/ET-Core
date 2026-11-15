# Handover: ET-Core battery / deep-sleep devices

Written 15 November 2026 by Claude for Codex. Read this before touching the branch.

## Where it is

- Worktree: `~/ha-work/etcore-sleepy-20261115`
- Branch: `feature/sleepy-devices`, based on `origin/main` (0.4.7, 389123f)
- Not pushed. Not installed anywhere. Not run on hardware.
- `git log origin/main..HEAD` shows everything on it.

Do not work in `~/projects/ET-Core`: that checkout is the old `core-fixes` branch
(0.4.3) and holds the owner's uncommitted work (`ETCore.h`, `examples/RFScanner`).
Leave it alone. `feature/mqtt-replacement-next`
(`~/ha-work/etcore-next-offline-20261110`) is separate unreleased work with its own
rules in `OFFLINE-DEVELOPMENT.md`; this branch does not include it.

## Owner's instruction

"yes and ask before updating if it brakes stuff" (15 Nov 2026). So:

- Ask the owner before anything that updates Home Assistant (172.168.1.8), the
  Arduino library copy in `~/Arduino/libraries` (Kate builds with it; it is still
  0.4.3), or any device.
- No push, no HA install, no OTA without a yes.
- The C3 test board (`hwtest1`, 172.168.1.112) may only be flashed after the owner
  agrees to this test; no other device, ever.

## What was built

SDK only. The hub and the Home Assistant integration are unchanged, and it works
against the released 0.4.7 hub.

| Piece | Where |
|---|---|
| `setSleepInterval(s)`, `waitForHub(ms)`, `sleepFor(s, ms)`, `wokeFromSleep()` | `arduino/libraries/ETCore/src/ETCore.h` / `.cpp` |
| `ETCoreSleepState` + `etcoreSleepLoad/Save`, `etcoreDeepSleep` (RTC memory on ESP32, weak defaults elsewhere) | same files, top of `ETCore.cpp` |
| Simulator deep sleep (state file, process exit = sleep) | `sim/host/sleep_hooks.cpp`, `sim/device_sim.cpp` (`ETCORE_SIM_SLEEP`, `ETCORE_SIM_RTC`, `ETCORE_SIM_VALUE`, `ETCORE_SIM_NOSYNC`, `ETCORE_SIM_SLEEP_TIMEOUT_MS`) |
| Tests | `sim/test_sleepy.py` (9) |
| Examples | `examples/SleepySoilMoisture`, `examples/SleepyDoorContact` |
| Protocol text | `spec/protocol-v1.md`, "Sleeping (battery) devices" |

How it works:

1. `setSleepInterval(s)` before `begin()` sets the lease TTL to `3*s + 10` (max
   65535), so the hub keeps the device online while it sleeps.
2. `sleepFor()` saves session, boot id, `seq`, last command `seq` and hub address
   to RTC memory, then deep-sleeps. `begin()` on a deep-sleep wake restores them
   and wipes the saved copy at once, so a `seq` is never used twice. Any other
   reset starts a new session and is challenged as usual.
3. A wake sends no hello. Its lease carries `"nohub": true` (to the remembered hub
   address), which makes the existing hub answer with a unicast announce. That
   answer is the "heard you" (`_hubConfirmed`, set in `_learnHub`).
4. After a hub restart the answer carries a challenge: the device sends a hello,
   then its reading again (the sync handler, or the library's cached copy of the
   last `sendState`, up to 512 bytes).
5. No answer within the limit (default 1500 ms): sleep anyway, forget the hub
   address, search by multicast next wake.

## Verify

    sh sim/run-tests.sh          # 51 tests, about 3.5 minutes; all passed on 15 Nov

Compile check used (compile only):

    L=$(pwd)/arduino/libraries
    arduino-cli compile --fqbn esp32:esp32:esp32 --library $L/ETCore \
      --library $L/ETChaCha20Poly1305 --library ~/Arduino/libraries/ArduinoJson \
      $L/ETCore/examples/SleepySoilMoisture

Passed for esp32, esp32c3 and esp32s3; `RelayOne` still compiles.

## Known limits

- Never run on a real chip. RTC restore, `esp_reset_reason()`, the wake-pin code
  in `SleepyDoorContact` (ext0 path and the C3 GPIO path) and real awake time are
  all unproven. Simulator awake time was about 30 ms; on hardware WiFi connect
  will dominate.
- The hub answers one `nohub` per device per second, so a second wake inside a
  second is delivered but not confirmed and waits out its limit
  (`test_second_wake_within_a_second_still_delivers`).
- Commands are not held for a sleeping device; they time out.
- A recorded announce of the same session could falsely confirm a wake (no data
  or command can be injected). Fix idea: keep the hub session and last announce
  `seq` in `ETCoreSleepState` and require a higher one.
- `ETCORE_LIBRARY_VERSION` is still 0.4.7; pick the version at release.
- `lease`/`hello` carry `"sleep": <seconds>`; the hub ignores it today.

## Next, in order

1. Hardware run on the C3 test board (owner's yes first): cold boot, ten wakes,
   HA restart between wakes, power cut; record awake ms per wake.
2. Held commands: hub keeps the newest command per setting for a device whose
   lease has `sleep`, and sends it right after the wake lease. This changes the
   HA integration, so it needs the owner's yes before install. Write the failing
   simulator test first.
3. Panel: show "sleeps N s, last seen" for devices with `sleep`.
4. Kate: battery projects currently use ET-Bus; switch them to ET-Core only after
   step 1 passes and the new library is in `~/Arduino/libraries`.
5. Merge with `feature/mqtt-replacement-next`: `ETCore.cpp` is untouched there, so
   only `sim/device_sim.cpp` and `sim/test_etcore.py` neighbours may conflict.

## House rules that apply

- One change per commit, with a simulator test that fails first.
- WiFi and key placeholders stay at the top of each example `.ino`; no secrets
  file, and never commit a real key or password.
- Use `sh sim/run-tests.sh` (it picks a free port); do not stop another Home
  Assistant instance to free a port.
