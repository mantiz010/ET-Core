# ET-Core Starter · 1.0.0-beta.1

[Watch the 60-second demo](https://electronicstech.co.nz/start) · [Volunteer for the five-person test](https://electronicstech.co.nz/start#beta)

Use one spare classic ESP32 Dev Module with 4 MB flash and a USB data cable. The same [sketch](ET_Starter/ET_Starter.ino) runs all ten builds. The installer stores one profile per board. Start with Wi-Fi signal to check discovery without wiring.

1. Back up Home Assistant and the board. Use a test installation of [ET-Core 0.5.0](https://github.com/mantiz010/ET-Core/releases/tag/v0.5.0). Extract etcore-ha.zip into /config/custom_components/etcore and restart HA. Add ET-Core in Settings → Devices & services. Keep UDP 5560. Use the same 64-character hex network key on the board and integration. Keep the existing key if adding to a configured network.
2. Disconnect peripherals. Open the chosen installer in desktop Chrome or Edge. Flash the bare board once, then save that project's settings over USB. Choose the same serial port each time. Use password-protected 2.4 GHz Wi-Fi on the same LAN as HA. A public starter requires no tester account.
3. Unplug USB. Wire the selected project to labelled pins. Use 3.3 V logic, USB power only and short leads. Never connect a powered circuit to a dry input. Reconnect USB. Check ET-Core → Devices for the device and the Encrypted indicator.
4. To change projects, unplug power, remove old parts, reconnect the bare board, open another project's link and repeat step 2's settings only. Old settings survive reflashing. Changing profile creates a new device ID. Clear old entries separately if desired.

The browser sends settings directly to the trusted board. It does not authenticate the board. Settings are stored in ordinary NVS. Use Clear settings to remove the active configuration and fully erase flash before transfer to a new owner. Keep passwords, network keys and tester keys private.

The [Web Serial setup source](kit.js) shows the settings exchange and local checks. It is a module from the installer and depends on the installer page for its controls.

## Build locally

Compile ET_Starter with Arduino-ESP32 3.3.11, ESP32 Dev Module, 4 MB, default partition layout. Install ETCore and ETChaCha20Poly1305 from v0.5.0 plus ArduinoJson 7.4.3, DHT sensor library 1.3.9, Adafruit Unified Sensor 1.1.15, OneWire 2.3.8, DallasTemperature 3.8.0 and BH1750 1.1.4. WiFi, Wire and Preferences are part of the ESP32 core.

    arduino-cli compile --fqbn esp32:esp32:esp32 ET_Starter

USB settings use 115200 baud. The unconfigured device waits for setup. After uploading locally, use the matching project's setup step. The web installer checks the target and image before writing. The bare board may briefly run an old profile after flashing. Keep peripherals disconnected until configuration is complete.

## Ten builds

### 1. Wi-Fi signal

See how strong your Wi-Fi is at the workbench. A classic 4 MB ESP32 Dev Module and a USB data cable. No sensor needed.

![Wi-Fi signal connections](wiring/signal.svg)

Look for a signal in dBm in Home Assistant. Move the board and wait ten seconds. A value closer to zero means a stronger signal.

[Open Wi-Fi signal setup](https://files.electronicstech.co.nz/install?kit=signal)

### 2. Desk LED

Turn a small light on and off from Home Assistant. One red LED and a 330 Ω resistor. Put the resistor in series with the long leg.

![Desk LED connections](wiring/led.svg)

Toggle Desk LED in Home Assistant. It starts off after a restart.

[Open Desk LED setup](https://files.electronicstech.co.nz/install?kit=led)

### 3. Push button

Use a single press to start an automation. One normally open momentary button. On a four-leg button choose contacts that connect only while pressed.

![Push button connections](wiring/button.svg)

Hold the button down. The binary sensor should turn on until you release it. Use the off-to-on transition as a trigger.

[Open Push button setup](https://files.electronicstech.co.nz/install?kit=button)

### 4. Door contact

Show whether a cupboard door is open. A dry reed switch that closes when a magnet is near, plus a magnet. Use a loose contact with no external voltage.

![Door contact connections](wiring/door.svg)

Place the magnet against the switch. Check for closed, then move the magnet away and check for open.

[Open Door contact setup](https://files.electronicstech.co.nz/install?kit=door)

### 5. Dimmable LED

Use the brightness slider to dim a reading light prototype. One red LED with a 330 Ω series resistor. Use a single indicator LED.

![Dimmable LED connections](wiring/dimmer.svg)

Turn on the light, then drag brightness from low to high. The LED should brighten smoothly as you move the slider.

[Open Dimmable LED setup](https://files.electronicstech.co.nz/install?kit=dimmer)

### 6. RGB lamp

Pick a colour, then watch the light breathe. A common-cathode RGB indicator LED and three separate 330 Ω resistors. Check the leg order on your LED’s data sheet.

![RGB lamp connections](wiring/rgb.svg)

Choose red, green and blue in turn. Select breathe, adjust effect speed, then select solid to hold the colour.

[Open RGB lamp setup](https://files.electronicstech.co.nz/install?kit=rgb)

### 7. Rotary dial

Read a physical knob as a changing voltage. A 10 kΩ linear potentiometer. The centre wiper goes to GPIO34, an input-only ADC1 pin.

![Rotary dial connections](wiring/dial.svg)

Turn slowly. The reading updates about once a second. The ends can clip on this ADC, so use it as a relative control.

[Open Rotary dial setup](https://files.electronicstech.co.nz/install?kit=dial)

### 8. Room climate

Read temperature and relative humidity together. A bare DHT22 and a 10 kΩ pull-up resistor between 3V3 and DATA. Check pin labels and leave NC unconnected.

![Room climate connections](wiring/climate.svg)

Wait ten seconds. Look for both °C and percent humidity. If either is missing, unplug USB and check the pull-up.

[Open Room climate setup](https://files.electronicstech.co.nz/install?kit=climate)

### 9. Temperature probe

Track a temperature change as you warm a probe. A three-wire DS18B20. Add a 4.7 kΩ pull-up resistor between 3V3 and DQ. Check the pinout for your part.

![Temperature probe connections](wiring/probe.svg)

Warm the probe between your fingers. The temperature in °C should rise over the next few readings.

[Open Temperature probe setup](https://files.electronicstech.co.nz/install?kit=probe)

### 10. Light meter

Find the brightest spot on your desk. A 3.3 V compatible BH1750 breakout with I²C pull-ups to 3V3. Use address 0x23 with ADDR low.

![Light meter connections](wiring/lux.svg)

Cover the sensor. After ten seconds, check that the lux reading drops. Uncover it and check again.

[Open Light meter setup](https://files.electronicstech.co.nz/install?kit=lux)

Compiled for the classic ESP32. Physical hardware validation is pending. Check the [DevKitC pin reference](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32/esp32-devkitc/user_guide.html) and your component data sheets before wiring.

## Published USB image

The [merged installer image](https://files.electronicstech.co.nz/starter.bin) contains the bootloader, partition table and application. Prefer the web installer so the board checks run and settings sectors are skipped. See [software notices](THIRD-PARTY.txt).

- Starter 1.0.0-beta.1 · 1041536 bytes
- SHA-256 `ca7f7c74864e8fbfeff7abd7f98835c396dde20fc4003a0e799ba08d0b4ca3b1`
- Exact Arduino build target `esp32:esp32:esp32:UploadSpeed=921600,CPUFreq=240,FlashFreq=80,FlashMode=qio,FlashSize=4M,PartitionScheme=default,DebugLevel=none,PSRAM=disabled,LoopCore=1,EventsCore=1,EraseFlash=none,JTAGAdapter=default,ZigbeeMode=default`
