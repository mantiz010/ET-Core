#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include "ETCoreTransport.h"
#include <ETChaCha20Poly1305.h>

#define ETCORE_LIBRARY_VERSION "0.5.0"
#ifndef ETCORE_DEFAULT_PORT
#define ETCORE_DEFAULT_PORT 5560
#endif
#ifndef ETCORE_MAX_PLAIN
#define ETCORE_MAX_PLAIN 2048  // largest message a device sends (before encryption)
#endif
// Largest datagram the device accepts (a command or announce is well under 1 KB).
#ifndef ETCORE_MAX_PACKET
#define ETCORE_MAX_PACKET 1500
#endif
// Recent command ids remembered so a resend is acked again but not re-run.
#define ETCORE_CMD_HISTORY 4

// What a battery device keeps while it is in deep sleep, so the next wake carries
// on the same session instead of looking like a reboot. On the ESP32 it lives in
// RTC memory; the three functions below are the only platform-specific part.
struct ETCoreSleepState {
  uint32_t magic;
  uint32_t seq;
  uint32_t lastCmdSeq;
  uint8_t hubIp[4];
  uint8_t session[7];
  uint8_t hubKnown;
  char boot[17];
  uint32_t check;  // binds the state to this device id and key
};
bool etcoreSleepLoad(ETCoreSleepState& state);        // false unless this is a deep-sleep wake
void etcoreSleepSave(const ETCoreSleepState& state);
void etcoreDeepSleep(uint32_t seconds);               // does not return on real hardware

class ETCore {
public:
  typedef void (*CommandHandler)(const char* dev_class, JsonObject payload);
  typedef void (*SyncHandler)();
  typedef void (*HelloHandler)(JsonObject payload);

  ETCore();

  void begin(const char* device_id, const char* device_class, const char* device_name, const char* fw_version);
  void loop();
  void onCommand(CommandHandler cb);
  // Called when the hub asks for a hello (it just started or does not know us):
  // the sketch should send its current state with sendState().
  void onSync(SyncHandler cb);
  // Lets the sketch add fields to its hello, e.g. a light's "effects" list.
  void onHello(HelloHandler cb);

  bool enableEncryptionHex(const char* psk_hex);
  void disableEncryption();
  bool encryptionEnabled() const;
  bool hubConfirmed() const { return _hubConfirmed; }

  void sendHello();
  void sendLease();
  void sendState(JsonObject payload);
  void sendAck(const char* cmd_id, bool ok);
  // A problem the hub should log (rate-limited) and fire as etcore_device_error,
  // e.g. sendError("sensor", "CO2 sensor not found").
  void sendError(const char* code, const char* message = nullptr);

  // State helpers with the same payloads as ET-Bus:
  void sendSwitchState(bool on);                               // {"on"}
  void sendSwitchesState(const bool* states, uint8_t count);   // {"switches": {"1": .., "2": ..}}
  void sendRgbStateFx(bool on, uint8_t r, uint8_t g, uint8_t b, uint8_t brightness,
                      const char* effect, uint8_t speed);      // light.rgb
  void sendFanSpeed(bool on, uint8_t percent);                 // fan.speed
  void sendFanPreset(bool on, const char* preset);             // fan.preset
  void sendValue(float value, const char* unit = nullptr);     // sensor.<metric>: one value

  // Call just before a planned restart (OTA, ESP.restart()): the hub shows the
  // device offline at once instead of when its lease runs out.
  void sendBye();
  // Home Assistant's Restart button (encrypted boards only). On by default; call
  // allowRemoteRestart(false) before begin() for a board that must never restart remotely.
  void allowRemoteRestart(bool on);

  // UDP port (default ETCORE_DEFAULT_PORT, 5560); call before begin(). Must match
  // the port set in the Home Assistant integration.
  // Opt-in adapter: set before begin(), with encryption already configured.
  // Current adapters are always-awake; deep-sleep RTC state remains IPv4-only.
  bool setTransport(ETCoreTransport* transport);
  bool transportReady() const { return _transportReady; }
  uint32_t transportSendFailures() const { return _transportSendFailures; }
  void setPort(uint16_t port);
  uint16_t port() const { return _port; }

  void setLeaseInterval(uint32_t ms);
  void setLeaseTtl(uint16_t seconds);
  // With no authenticated packet from the hub for this long (default 100 s, a bit
  // over 3 hub announce periods) the device forgets the hub address and asks again
  // by multicast, so it finds Home Assistant again after it moved address.
  void setHubSilentTimeout(uint32_t ms);
  // Milliseconds since the last authenticated packet from the hub (announce or
  // command), counted from boot until the first one. A sketch can use it as an
  // end-to-end link check: WiFi can say connected while nothing gets through.
  uint32_t msSinceHub() const { return millis() - _lastHubRxMs; }

  // ---- Battery devices (deep sleep) --------------------------------------------
  // Call before begin(): the device normally sleeps this long between reports.
  // The hub then keeps it online while it sleeps and marks it offline only after
  // about three missed reports (lease TTL = 3 x seconds + 10; setLeaseTtl()
  // afterwards overrides it).
  void setSleepInterval(uint32_t seconds);
  // True when begin() carried on the session of the previous wake (no handshake).
  bool wokeFromSleep() const { return _resumed; }
  // Runs loop() until the hub has answered this wake and any handshake it asked
  // for is finished, or timeout_ms passed. True = the hub heard this wake.
  bool waitForHub(uint32_t timeout_ms = 1500);
  // Send the readings first, then call this: waits for the hub (waitForHub), saves
  // the session and deep-sleeps. seconds = 0 uses the sleep interval. A wake-up pin
  // the sketch enabled (esp_sleep_enable_ext0_wakeup, ...) still works.
  void sleepFor(uint32_t seconds = 0, uint32_t timeout_ms = 1500);

private:
  void _sendEnvelope(const char* type, JsonObject payload, bool multicast_fallback);
  void _sendStale(const char* cmd_id);
  void _learnHub(IPAddress ip);
  void _makeBootId();
  void _makeSessionNonce();
  bool _parseHex32(const char* hex, uint8_t out[32]);
  void _deriveKey();
  size_t _aad(const char* type, uint32_t seq, char* out, size_t out_len, const char* id = nullptr);
  bool _encryptPayload(const char* type, uint32_t seq, JsonObject plain, JsonObject out);
  bool _decryptPayload(const char* type, uint32_t seq, JsonObject wrapper, JsonDocument& out,
                       const uint8_t* key = nullptr, uint8_t direction = 2, const char* aad_id = nullptr);
  bool _decryptB64(const char* type, uint32_t seq, const char* n64, const char* c64, const char* t64,
                   JsonDocument& out, const uint8_t* key = nullptr, uint8_t direction = 2,
                   const char* aad_id = nullptr);
  bool _encryptB64(const char* type, uint32_t seq, JsonObject plain, char n64[24], const char** c64,
                   char t64[28]);
  bool _sendEncryptedFast(const char* type, JsonObject payload, IPAddress target);
  bool _scanCmd(char* buf, int len, const char** cls, uint32_t* seq, const char** n64,
                const char** c64, const char** t64);
  void _runCmd(const char* cls, uint32_t seq, const char* n64, const char* c64, const char* t64,
               JsonObject plain);
  void _handleAnnounce(JsonDocument& doc, uint32_t now);
  void _sessionHex(char out[15]);
  void _makeNonce(uint8_t direction, uint32_t seq, uint8_t nonce[12]);
  bool _b64encode(const uint8_t* in, size_t in_len, char* out, size_t out_len);
  bool _b64decode(const char* in, uint8_t* out, size_t out_len, size_t* written);

  // Network: on the ESP32 a plain lwIP socket (WiFiUDP copies every packet in and
  // out a byte at a time and splits sends over 1460 bytes); WiFiUDP elsewhere.
  void _netBegin();
  int _netRecv(char* buf, size_t max);
  void _netSend(IPAddress ip, const char* data, size_t len);
  IPAddress _rxFrom;
  ETCoreTransport* _externalTransport = nullptr;
  bool _transportReady = false;
  uint32_t _transportSendFailures = 0;
#if defined(ESP_PLATFORM)
  int _sock = -1;
#else
  WiFiUDP _udp;
#endif
  IPAddress _mcast;
  IPAddress _hubIp;
  bool _hubKnown = false;

  const char* _id = nullptr;
  const char* _class = nullptr;
  const char* _name = nullptr;
  const char* _fw = nullptr;

  uint16_t _port = ETCORE_DEFAULT_PORT;
  uint32_t _seq = 0;
  uint32_t _rxSeq = 0;
  uint32_t _lastCmdSeq = 0;
  char _boot[17] = {0};
  uint8_t _session[7] = {0};  // random per boot: nonce bytes 1-7
  uint32_t _lastLeaseMs = 0;
  uint32_t _lastHubRxMs = 0;
  uint32_t _hubSilentMs = 100000;
  struct CmdSeen { char id[24]; bool ok; };
  CmdSeen _cmdHist[ETCORE_CMD_HISTORY] = {};
  uint8_t _cmdHistNext = 0;
  char _curCmd[24] = {0};
  bool _curAcked = false;
  bool _curOk = true;
  uint32_t _sleepSec = 0;       // > 0: battery device
  char _wakeToken[17] = {0};  // fresh per wake, never restored from RTC
  uint32_t _sleepingFor = 0;  // explicit sleep intent in the final lease
  bool _resumed = false;        // this wake carried on a saved session
  bool _askHub = false;         // lease asks the hub to answer (wake confirmation)
  bool _hubConfirmed = false;   // an authenticated hub packet arrived this wake
  uint8_t _heldExpected = 0;    // commands the hub held for this wake (its answer says)
  uint8_t _cmdsThisWake = 0;    // new commands received since begin()
  bool _challenged = false;     // the hub made this wake prove itself
  char* _stateCache = nullptr;  // last sendState(), re-sent after a challenge
  uint32_t _sleepCheck(const ETCoreSleepState& st) const;
  bool _helloPending = false;
  uint32_t _helloDueMs = 0;
  uint32_t _leaseIntervalMs = 2000;
  uint16_t _leaseTtlSec = 6;

  bool _cryptoEnabled = false;
  uint8_t _psk[32] = {0};
  uint8_t _key[32] = {0};
  uint8_t _siteKey[32] = {0};  // hub multicast announces: sha256(psk || "\0etcore-announce")
  uint32_t _lastHelloReqMs = 0;
  bool _helloReqSeen = false;
  char _hubCh[33] = {0};  // last challenge from the hub, echoed in lease and hello

  bool _remoteRestart = true;
  bool _restartPending = false;
  uint32_t _restartAtMs = 0;
  void _restartNow();
  CommandHandler _cmdHandler = nullptr;
  SyncHandler _syncHandler = nullptr;
  HelloHandler _helloHandler = nullptr;
};
