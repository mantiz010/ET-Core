#include "ETCore.h"

#include <mbedtls/base64.h>
#include <mbedtls/sha256.h>
#if defined(ESP_PLATFORM)
#include <lwip/sockets.h>
#include <fcntl.h>
#endif

// ---- deep sleep: what survives it, and how to enter it ---------------------------
#define ETCORE_SLEEP_MAGIC 0x45544353u  // "ETCS"
#ifndef ETCORE_SLEEP_STATE_CACHE
#define ETCORE_SLEEP_STATE_CACHE 512  // largest reading the library re-sends itself
#endif
#ifndef ETCORE_SLEEP_LINGER_MS
#define ETCORE_SLEEP_LINGER_MS 30     // stay awake this long after the hub answered
#define ETCORE_HELD_MAX 8             // most commands a hub holds for one wake (hub.py HELD_MAX)
#endif
#if defined(ESP_PLATFORM)
#include <esp_sleep.h>
#include <esp_system.h>
// RTC memory keeps its contents through deep sleep and is cleared by every other
// reset, so a crash or a power cut always starts a new session.
static RTC_DATA_ATTR ETCoreSleepState g_etcoreSleepState;
bool etcoreSleepLoad(ETCoreSleepState& state) {
  if (esp_reset_reason() != ESP_RST_DEEPSLEEP) return false;
  state = g_etcoreSleepState;
  return true;
}
void etcoreSleepSave(const ETCoreSleepState& state) { g_etcoreSleepState = state; }
void etcoreDeepSleep(uint32_t seconds) {
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
  esp_deep_sleep_start();
}
#else
// Other hosts (the simulator) supply their own; these keep nothing and only wait.
__attribute__((weak)) bool etcoreSleepLoad(ETCoreSleepState&) { return false; }
__attribute__((weak)) void etcoreSleepSave(const ETCoreSleepState&) {}
__attribute__((weak)) void etcoreDeepSleep(uint32_t seconds) { delay(seconds * 1000UL); }
#endif

// ---- JSON memory ----------------------------------------------------------------
// ArduinoJson asks the heap for every block and string; on an ESP32 that made
// reading a command ~290 us. All the library's documents live only while one
// message is handled (from loop()), so they share one static block that is handed
// back when each one goes out of scope: ~77 us. Spills to the heap when full.
#ifndef ETCORE_JSON_ARENA
#define ETCORE_JSON_ARENA 6144
#endif
namespace {
struct EtArena : ArduinoJson::Allocator {
  alignas(8) uint8_t buf[ETCORE_JSON_ARENA];
  size_t used = 0;
  uint8_t* last = nullptr;  // most recent block: can grow in place
  bool mine(void* p) const { return (uint8_t*)p >= buf && (uint8_t*)p < buf + sizeof(buf); }
  static size_t round8(size_t n) { return (n + 7) & ~(size_t)7; }
  void* allocate(size_t n) override {
    const size_t r = round8(n);
    if (used + r <= sizeof(buf)) {
      last = buf + used;
      used += r;
      return last;
    }
    return malloc(n);
  }
  void deallocate(void* p) override {
    if (p && !mine(p)) free(p);
  }
  void* reallocate(void* p, size_t n) override {
    if (!p) return allocate(n);
    if (!mine(p)) return realloc(p, n);
    uint8_t* q = (uint8_t*)p;
    if (q == last && (size_t)(q - buf) + round8(n) <= sizeof(buf)) {
      used = (size_t)(q - buf) + round8(n);
      return p;
    }
    const size_t had = (size_t)(buf + used - q);  // at most what follows p
    void* fresh = allocate(n);
    if (fresh) memcpy(fresh, p, had < n ? had : n);
    return fresh;
  }
};
EtArena g_arena;
// Gives back everything allocated since it was made. Declare it before the
// document, so the document is destroyed first.
struct ArenaScope {
  size_t mark;
  uint8_t* last;
  ArenaScope() : mark(g_arena.used), last(g_arena.last) {}
  ~ArenaScope() {
    g_arena.used = mark;
    g_arena.last = last;
  }
};
}  // namespace

ETCore::ETCore() : _mcast(239, 10, 0, 2), _hubIp(0, 0, 0, 0) {}

void ETCore::_makeBootId() {
  uint32_t a = micros();
  uint32_t b = millis();
#if defined(ARDUINO_ARCH_ESP32)
  a ^= esp_random();
  b ^= esp_random();
#endif
  snprintf(_boot, sizeof(_boot), "%08lx%08lx", (unsigned long)a, (unsigned long)b);
}

void ETCore::_makeSessionNonce() {
  // 56 random bits per boot, so two boots of one device (same key) practically
  // never share a nonce, even over many thousands of restarts.
  for (uint8_t i = 0; i < sizeof(_session); i++) _session[i] = (uint8_t)esp_random();
}

void ETCore::begin(const char* device_id, const char* device_class, const char* device_name, const char* fw_version) {
  _id = device_id;
  _class = device_class;
  _name = device_name;
  _fw = fw_version;
  if (_cryptoEnabled) _deriveKey();
  _resumed = false;
  _hubConfirmed = false;
  _heldExpected = 0;
  _cmdsThisWake = 0;
  _sleepingFor = 0;
  if (_sleepSec) snprintf(_wakeToken, sizeof(_wakeToken), "%08lx%08lx",
                          (unsigned long)esp_random(), (unsigned long)esp_random());
  _challenged = false;
  if (_sleepSec) {
    // A wake from deep sleep carries on the saved session: the hub sees the same
    // session with a rising seq and needs no new handshake. The saved copy is
    // wiped at once, so the same counters can never be used by two wakes.
    ETCoreSleepState st;
    if (etcoreSleepLoad(st) && st.magic == ETCORE_SLEEP_MAGIC && st.check == _sleepCheck(st)) {
      memcpy(_session, st.session, sizeof(_session));
      memcpy(_boot, st.boot, sizeof(_boot));
      _boot[sizeof(_boot) - 1] = 0;
      _seq = st.seq;
      _lastCmdSeq = st.lastCmdSeq;
      _hubKnown = st.hubKnown != 0;
      if (_hubKnown) _hubIp = IPAddress(st.hubIp[0], st.hubIp[1], st.hubIp[2], st.hubIp[3]);
      _lastHubRxMs = millis();
      _resumed = true;
    }
    memset(&st, 0, sizeof(st));
    etcoreSleepSave(st);
  }
  if (!_resumed) {
    _makeBootId();
    _makeSessionNonce();
  }

#if defined(ARDUINO_ARCH_ESP32)
#if !defined(ESP_PLATFORM) || SOC_WIFI_SUPPORTED
  if (!_externalTransport) WiFi.setSleep(false);
#endif
#endif

  _netBegin();
  if (!_resumed) sendHello();  // a wake is not a reboot; the hub asks if it wants one
  _askHub = _sleepSec != 0;    // the hub's answer tells this wake it was heard
  sendLease();
  _lastLeaseMs = millis();
}

void ETCore::setSleepInterval(uint32_t seconds) {
  if (_externalTransport && seconds) return; // IPv6 RTC restoration is not implemented.
  _sleepSec = seconds;
  if (!seconds) return;
  const uint32_t ttl = seconds > 21841 ? 65535 : seconds * 3 + 10;
  _leaseTtlSec = (uint16_t)ttl;
  if (!_stateCache) _stateCache = (char*)calloc(1, ETCORE_SLEEP_STATE_CACHE + 1);
}

uint32_t ETCore::_sleepCheck(const ETCoreSleepState& st) const {
  uint32_t h = 2166136261u;  // FNV-1a over the state, the device id and its key
  auto mix = [&h](const uint8_t* p, size_t n) {
    for (size_t i = 0; i < n; i++) { h ^= p[i]; h *= 16777619u; }
  };
  mix((const uint8_t*)&st.seq, sizeof(st.seq));
  mix((const uint8_t*)&st.lastCmdSeq, sizeof(st.lastCmdSeq));
  mix(st.hubIp, sizeof(st.hubIp));
  mix(st.session, sizeof(st.session));
  mix(&st.hubKnown, 1);
  mix((const uint8_t*)st.boot, sizeof(st.boot));
  if (_id) mix((const uint8_t*)_id, strlen(_id));
  mix(_key, sizeof(_key));
  return h;
}

bool ETCore::waitForHub(uint32_t timeout_ms) {
  const uint32_t t0 = millis();
  uint32_t doneAt = 0;
  bool done = false;
  while (millis() - t0 < timeout_ms) {
    loop();
    if (_hubConfirmed && !_helloPending && _cmdsThisWake >= _heldExpected) {
      // Linger a moment: a command or a challenge can follow the hub's answer.
      // Commands the hub said it held are waited for first (up to timeout_ms).
      if (!done) { done = true; doneAt = millis(); }
      else if (millis() - doneAt >= ETCORE_SLEEP_LINGER_MS) return true;
    } else {
      done = false;
    }
    delay(1);
  }
  return _hubConfirmed && !_helloPending;  // true even if a held command never came
}

void ETCore::sleepFor(uint32_t seconds, uint32_t timeout_ms) {
  if (_externalTransport) return; // Do not truncate adapter addresses into IPv4 RTC storage.
  if (!seconds) seconds = _sleepSec ? _sleepSec : 60;
  const bool heard = waitForHub(timeout_ms);
  _sleepingFor = seconds;
  sendLease();  // publish sleep intent before saving the final transmit sequence
  delay(20);    // allow queued WiFi traffic to leave before powering down
  ETCoreSleepState st;
  memset(&st, 0, sizeof(st));
  st.magic = ETCORE_SLEEP_MAGIC;
  st.seq = _seq;
  st.lastCmdSeq = _lastCmdSeq;
  // An unanswered wake forgets the hub address: the next one searches by multicast.
  st.hubKnown = (heard && _hubKnown) ? 1 : 0;
  if (st.hubKnown) for (uint8_t i = 0; i < 4; i++) st.hubIp[i] = _hubIp[i];
  memcpy(st.session, _session, sizeof(st.session));
  memcpy(st.boot, _boot, sizeof(st.boot));
  st.check = _sleepCheck(st);
  etcoreSleepSave(st);
  etcoreDeepSleep(seconds);
}

void ETCore::onCommand(CommandHandler cb) {
  _cmdHandler = cb;
}

void ETCore::onSync(SyncHandler cb) {
  _syncHandler = cb;
}

void ETCore::onHello(HelloHandler cb) {
  _helloHandler = cb;
}

bool ETCore::enableEncryptionHex(const char* psk_hex) {
  if (!_parseHex32(psk_hex, _psk)) {
    disableEncryption();
    return false;
  }
  _cryptoEnabled = true;
  _deriveKey();
  return true;
}

void ETCore::disableEncryption() {
  _cryptoEnabled = false;
  for (uint8_t i = 0; i < sizeof(_psk); i++) _psk[i] = 0;
  for (uint8_t i = 0; i < sizeof(_key); i++) _key[i] = 0;
  for (uint8_t i = 0; i < sizeof(_siteKey); i++) _siteKey[i] = 0;
}

bool ETCore::encryptionEnabled() const {
  return _cryptoEnabled;
}

bool ETCore::setTransport(ETCoreTransport* transport) {
  if (_id || _sleepSec || !transport || !_cryptoEnabled) return false;
  _externalTransport = transport;
  _mcast = transport->bootstrapAddress();
  return true;
}

void ETCore::setPort(uint16_t port) {
  if (port) _port = port;
}

void ETCore::setLeaseInterval(uint32_t ms) {
  if (ms >= 500) _leaseIntervalMs = ms;
}

void ETCore::setLeaseTtl(uint16_t seconds) {
  if (seconds >= 2) _leaseTtlSec = seconds;
}

void ETCore::setHubSilentTimeout(uint32_t ms) {
  if (ms >= 1000) _hubSilentMs = ms;
}

// Called only for packets that authenticated as coming from the hub.
void ETCore::_learnHub(IPAddress ip) {
  _hubIp = ip;
  _hubKnown = true;
  _lastHubRxMs = millis();
  if (!_sleepSec) { _hubConfirmed = true; _askHub = false; }
}

void ETCore::loop() {
  const uint32_t now = millis();
  if (_restartPending) {
    // Said bye already: send nothing more (a lease now would undo the bye).
    if ((int32_t)(now - _restartAtMs) >= 0) {
      _restartPending = false;
      _restartNow();
    }
    return;
  }
  if (_hubKnown && now - _lastHubRxMs >= _hubSilentMs) _hubKnown = false;  // ask again
  if (now - _lastLeaseMs >= _leaseIntervalMs) {
    sendLease();
    _lastLeaseMs = now;
  }
  if (_helloPending && (int32_t)(now - _helloDueMs) >= 0) {
    _helloPending = false;
    sendHello();
    if (_syncHandler) {
      _syncHandler();  // a new hub has no state for us yet
    } else if (_stateCache && _stateCache[0]) {
      // Battery device without a sync handler: the reading it sent before the
      // hub accepted this session was dropped, so send it again.
      ArenaScope dMem;
      JsonDocument d(&g_arena);
      if (!deserializeJson(d, (const char*)_stateCache) && d.is<JsonObject>()) {
        _sendEnvelope("state", d.as<JsonObject>(), true);
      }
    }
  }

  static char buf[ETCORE_MAX_PACKET + 1];
  const int len = _netRecv(buf, ETCORE_MAX_PACKET);
  if (len <= 0) return;
  buf[len] = 0;

  // Nearly every packet a device gets is an encrypted command in the hub's fixed
  // layout: pick its fields straight out of the text (~40 us) instead of a full
  // JSON parse (~750 us on an ESP32). Anything else takes the general path below.
  if (_cryptoEnabled) {
    const char *cls, *n64, *c64, *t64;
    uint32_t seq;
    if (_scanCmd(buf, len, &cls, &seq, &n64, &c64, &t64)) {
      _runCmd(cls, seq, n64, c64, t64, JsonObject());
      return;
    }
  }

  ArenaScope docMem;
  JsonDocument doc(&g_arena);
  DeserializationError err = deserializeJson(doc, (const char*)buf, (size_t)len);
  if (err) return;

  if ((int)(doc["v"] | 0) != 1) return;

  const char* type = doc["type"] | "";

  if (strcmp(type, "announce") == 0) {
    _handleAnnounce(doc, now);
    return;
  }

  if (strcmp(type, "cmd") != 0) return;

  JsonObject wrapper = doc["payload"].as<JsonObject>();
  if (_cryptoEnabled) {
    if (wrapper["_enc"].as<int>() != 1) return;
    _runCmd(doc["class"] | "", doc["seq"].as<uint32_t>(), wrapper["n"] | "", wrapper["ct"] | "",
            wrapper["tag"] | "", JsonObject());
  } else {
    _runCmd(doc["class"] | "", doc["seq"].as<uint32_t>(), nullptr, nullptr, nullptr, wrapper);
  }
}

// One command, from either receive path. With a key, n64/c64/t64 are the
// encrypted payload; without one, plain is the payload as sent.
void ETCore::_runCmd(const char* cls, uint32_t seq, const char* n64, const char* c64,
                     const char* t64, JsonObject plain) {
  // Encrypted boards always listen: the built-in restart command (see below)
  // works even in a sketch with no command handler.
  if (_cmdHandler || _cryptoEnabled) {
    // seq is bound into the encryption (see _aad), so it cannot be rewritten.
    if (seq == 0) return;
    // Old seq without encryption: nothing to authenticate, just drop it.
    if (!_cryptoEnabled && seq <= _lastCmdSeq) return;

    JsonObject payload = plain;
    ArenaScope plainDocMem;
    JsonDocument plainDoc(&g_arena);
    if (_cryptoEnabled) {
      if (!_decryptB64("cmd", seq, n64, c64, t64, plainDoc)) return;
      payload = plainDoc.as<JsonObject>();
      // The hub addresses each command to this boot's session (see hub _ds).
      char ds[15];
      _sessionHex(ds);
      if (strcmp(payload["_ds"] | "", ds) != 0) return;
      payload.remove("_ds");
      // A genuine command for this boot but with an old seq: the hub's counter went
      // back (e.g. HA restored from a backup). Tell it the last seq we accepted so
      // it can jump above it. Never executed. (A replay only gets this reply too.)
      if (seq <= _lastCmdSeq) {
        _sendStale(payload["cmd_id"] | "");
        return;
      }
    }

    _lastCmdSeq = seq;
    _learnHub(_rxFrom);  // only after the command checked out

    // A resend after a lost ack carries the same cmd_id with a new seq:
    // answer it again, but do not run the command twice.
    const char* cmd_id = payload["cmd_id"] | "";
    if (cmd_id[0]) {
      for (uint8_t i = 0; i < ETCORE_CMD_HISTORY; i++) {
        if (strcmp(_cmdHist[i].id, cmd_id) == 0) {
          sendAck(cmd_id, _cmdHist[i].ok);
          return;
        }
      }
    }
    if (_cmdsThisWake < 255) _cmdsThisWake++;

    // Built-in restart from Home Assistant: only over encryption (anyone on the
    // network could send a plain one), and only if the sketch allows it.
    const char* sys = payload["_sys"] | "";
    if (sys[0] && strcmp(sys, "restart") != 0) {
      if (cmd_id[0]) sendAck(cmd_id, false);  // a system command this library does not know
      return;
    }
    const bool restart = sys[0] != 0;
    if (!restart && !_cmdHandler) return;

    snprintf(_curCmd, sizeof(_curCmd), "%s", cmd_id);
    _curAcked = false;
    _curOk = true;
    if (restart) {
      _curOk = _cryptoEnabled && _remoteRestart;
      sendAck(_curCmd, _curOk);
      if (_curOk) {
        sendBye();
        _restartPending = true;
        _restartAtMs = millis() + 300;  // let the ack and bye leave first
      }
    } else {
      _cmdHandler(cls, payload);
    }
    // The sketch may call sendAck(cmd_id, false) itself; otherwise ack as handled.
    if (_curCmd[0] && !_curAcked) sendAck(_curCmd, true);
    if (_curCmd[0]) {
      snprintf(_cmdHist[_cmdHistNext].id, sizeof(_cmdHist[0].id), "%s", _curCmd);
      _cmdHist[_cmdHistNext].ok = _curOk;
      _cmdHistNext = (uint8_t)((_cmdHistNext + 1) % ETCORE_CMD_HISTORY);
    }
    _curCmd[0] = 0;
  }
}

// ---- fast command scan -------------------------------------------------------
// The hub writes commands as compact JSON in a fixed order:
//   {"v":1,"type":"cmd","id":"..","class":"..","seq":N,"payload":{"_enc":1,
//    "alg":"C20P1305","n":"..","ct":"..","tag":".."}}
// Finds each field's value; fails (-> full JSON parse) on anything unexpected,
// e.g. an escaped character. Nothing is trusted from it: seq, type and id are
// bound into the authentication tag, so a doctored packet just fails to decrypt.
static const char* _jkey(const char* s, const char* end, const char* key) {
  const size_t kl = strlen(key);
  for (const char* p = s + 1; p + kl + 3 <= end; p++) {  // a key always follows '{' or ','
    if (p[0] == '"' && (p[-1] == '{' || p[-1] == ',') && memcmp(p + 1, key, kl) == 0 &&
        p[kl + 1] == '"' && p[kl + 2] == ':') {
      return p + kl + 3;
    }
  }
  return nullptr;
}
// A string value: returns its start and sets *vend at the closing quote.
static const char* _jstr(const char* s, const char* end, const char* key, const char** vend) {
  const char* v = _jkey(s, end, key);
  if (!v || v >= end || *v != '"') return nullptr;
  v++;
  const char* q = v;
  while (q < end && *q != '"') {
    if (*q == '\\' || (uint8_t)*q < 0x20) return nullptr;
    q++;
  }
  if (q >= end) return nullptr;
  *vend = q;
  return v;
}

bool ETCore::_scanCmd(char* buf, int len, const char** cls, uint32_t* seq, const char** n64,
                      const char** c64, const char** t64) {
  static const char kHead[] = "{\"v\":1,\"type\":\"cmd\",";
  const char* end = buf + len;
  if (len < (int)sizeof(kHead) || memcmp(buf, kHead, sizeof(kHead) - 1) != 0) return false;
  // One pass: each field is looked for after the previous one (the hub's order).
  const char *ce, *ne, *cte, *te;
  const char* c = _jstr(buf, end, "class", &ce);
  if (!c) return false;
  const char* sv = _jkey(ce, end, "seq");
  if (!sv) return false;
  uint32_t s = 0;
  const char* d = sv;
  while (d < end && *d >= '0' && *d <= '9') {
    if (s > 429496729u) return false;
    s = s * 10 + (uint32_t)(*d - '0');
    d++;
  }
  if (d == sv || d >= end || *d != ',') return false;
  const char* pay = _jkey(d, end, "payload");
  if (!pay || *pay != '{') return false;
  const char* enc = _jkey(pay, end, "_enc");
  if (!enc || end - enc < 2 || enc[0] != '1' || enc[1] != ',') return false;
  const char* n = _jstr(enc, end, "n", &ne);
  if (!n) return false;
  const char* ct = _jstr(ne, end, "ct", &cte);
  if (!ct) return false;
  const char* t = _jstr(cte, end, "tag", &te);
  if (!t) return false;
  // All found: cut the values out in place.
  buf[ce - buf] = 0;
  buf[ne - buf] = 0;
  buf[cte - buf] = 0;
  buf[te - buf] = 0;
  *cls = c;
  *seq = s;
  *n64 = n;
  *c64 = ct;
  *t64 = t;
  return true;
}

// The hub announces itself: multicast at start and every 30 s (site key), and
// unicast to one device when it first hears it (that device's key, addressed to
// this boot with _ds). With a key set, an announce is only believed if it
// decrypts and the hub address inside it is the address it came from, so a
// forged or recorded announce sent from elsewhere cannot point the device away.
// Never answered, except that "hello": true gets one hello (+ onSync) back, at
// most once per 10 s, after a random delay so a big site does not answer at once.
void ETCore::_handleAnnounce(JsonDocument& doc, uint32_t now) {
  const char* to = doc["id"] | "";
  const bool unicast = _id && strcmp(to, _id) == 0;
  if (!unicast && strcmp(to, "hub") != 0) return;
  JsonObject payload = doc["payload"].as<JsonObject>();
  ArenaScope plainDocMem;
  JsonDocument plainDoc(&g_arena);
  if (_cryptoEnabled) {
    uint32_t seq = doc["seq"].as<uint32_t>();
    if (!_decryptPayload("announce", seq, payload, plainDoc, unicast ? _key : _siteKey, 3, to)) return;
    payload = plainDoc.as<JsonObject>();
    IPAddress claimed;
    if (!claimed.fromString(payload["hub"] | "") || claimed != _rxFrom) return;
    if (unicast) {
      char ds[15];
      _sessionHex(ds);
      if (strcmp(payload["_ds"] | "", ds) != 0) return;
    }
  }
  // Only a unicast echo of this wake's token confirms the wake. Neither a
  // multicast announce nor a recording from an earlier wake can do so.
  if (_sleepSec && unicast && _wakeToken[0] &&
      strcmp(payload["wake"] | "", _wakeToken) == 0) {
    _hubConfirmed = true;
    _askHub = false;
    // Commands sent while we slept follow this answer: stay awake for them.
    const uint32_t held = payload["held"] | 0u;
    _heldExpected = held > ETCORE_HELD_MAX ? ETCORE_HELD_MAX : (uint8_t)held;
  }
  _learnHub(_rxFrom);
  // A new challenge is fresh by construction, so its hello request is never held
  // back; anything else (incl. a replayed announce) at most once per 10 s.
  const char* ch = payload["ch"] | "";
  const bool newCh = unicast && _cryptoEnabled && ch[0] && strlen(ch) < sizeof(_hubCh) &&
                     strcmp(ch, _hubCh) != 0;
  if ((payload["hello"] | false) && !_helloPending &&
      (newCh || !_helloReqSeen || now - _lastHelloReqMs >= 10000)) {
    _helloReqSeen = true;
    _lastHelloReqMs = now;
    _helloPending = true;
    _helloDueMs = now + (unicast ? esp_random() % 100 : esp_random() % 2000);
  }
  // A hub that has not seen this boot yet sends a challenge; until a packet
  // carries it back the hub ignores us (it cannot tell us from a recording of an
  // earlier boot). Answer at once with a lease unless a hello is about to go.
  if (newCh) {
    _challenged = true;
    snprintf(_hubCh, sizeof(_hubCh), "%s", ch);
    if (!_helloPending) {
      sendLease();
      _lastLeaseMs = now;
    }
  }
}

void ETCore::_sendEnvelope(const char* type, JsonObject payload, bool multicast_fallback) {
  ++_seq;
  IPAddress target = _hubKnown ? _hubIp : _mcast;
  if (!_hubKnown && !multicast_fallback) return;
  if (_cryptoEnabled && _sendEncryptedFast(type, payload, target)) return;

  ArenaScope docMem;
  JsonDocument doc(&g_arena);
  doc["v"] = 1;
  doc["type"] = type;
  doc["id"] = _id ? _id : "";
  doc["class"] = _class ? _class : "";
  doc["boot"] = _boot;
  doc["seq"] = _seq;

  JsonObject out = doc["payload"].to<JsonObject>();
  if (_cryptoEnabled) {
    if (!_encryptPayload(type, _seq, payload, out)) return;
  } else {
    for (JsonPair kv : payload) {
      out[kv.key()] = kv.value();
    }
  }

  static char pkt[ETCORE_MAX_PLAIN * 4 / 3 + 320];
  const size_t n = serializeJson(doc, pkt, sizeof(pkt));
  if (n == 0 || n >= sizeof(pkt)) return;
  _netSend(target, pkt, n);
}

static bool _jsonSafe(const char* s) {
  for (; *s; s++) {
    if (*s == '"' || *s == '\\' || (uint8_t)*s < 0x20) return false;
  }
  return true;
}

// The encrypted envelope written straight into one buffer: the same JSON the
// ArduinoJson path produces, ~1 ms faster per message on an ESP32. Falls back
// (returns false) if id/class need escaping. Uses _seq already incremented.
bool ETCore::_sendEncryptedFast(const char* type, JsonObject payload, IPAddress target) {
  const char* id = _id ? _id : "";
  const char* cls = _class ? _class : "";
  if (!_jsonSafe(type) || !_jsonSafe(id) || !_jsonSafe(cls) || !_jsonSafe(_boot)) return false;
  char n64[24], t64[28];
  const char* c64;
  if (!_encryptB64(type, _seq, payload, n64, &c64, t64)) return true;  // logged; nothing to send
  static char pkt[ETCORE_MAX_PLAIN * 4 / 3 + 320];
  const int n = snprintf(pkt, sizeof(pkt),
                         "{\"v\":1,\"type\":\"%s\",\"id\":\"%s\",\"class\":\"%s\",\"boot\":\"%s\","
                         "\"seq\":%lu,\"payload\":{\"_enc\":1,\"alg\":\"C20P1305\",\"n\":\"%s\","
                         "\"ct\":\"%s\",\"tag\":\"%s\"}}",
                         type, id, cls, _boot, (unsigned long)_seq, n64, c64, t64);
  if (n <= 0 || n >= (int)sizeof(pkt)) return false;
  _netSend(target, pkt, (size_t)n);
  return true;
}

// ---- network ------------------------------------------------------------------
#if defined(ESP_PLATFORM)
void ETCore::_netBegin() {
  if (_externalTransport) { _transportReady = _externalTransport->begin(_port); return; }
  _transportReady = true;
  if (_sock >= 0) close(_sock);
  _sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
  if (_sock < 0) {
    log_e("ETCore: no UDP socket (%d)", errno);
    return;
  }
  int one = 1;
  setsockopt(_sock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a = {};
  a.sin_family = AF_INET;
  a.sin_port = htons(_port);
  a.sin_addr.s_addr = htonl(INADDR_ANY);
  if (bind(_sock, (struct sockaddr*)&a, sizeof(a)) < 0) log_e("ETCore: bind port %u failed (%d)", _port, errno);
  struct ip_mreq m = {};
  m.imr_multiaddr.s_addr = (uint32_t)_mcast;
  m.imr_interface.s_addr = htonl(INADDR_ANY);
  if (setsockopt(_sock, IPPROTO_IP, IP_ADD_MEMBERSHIP, &m, sizeof(m)) < 0) {
    log_e("ETCore: multicast join failed (%d)", errno);
  }
  fcntl(_sock, F_SETFL, fcntl(_sock, F_GETFL, 0) | O_NONBLOCK);
}

int ETCore::_netRecv(char* buf, size_t max) {
  if (_externalTransport) return _transportReady ? _externalTransport->receive(buf, max, _rxFrom) : 0;
  if (_sock < 0) return 0;
  struct sockaddr_in from;
  socklen_t fl = sizeof(from);
  // One datagram straight into buf; anything longer than max is cut and dropped below.
  const int n = recvfrom(_sock, buf, max + 1, MSG_DONTWAIT, (struct sockaddr*)&from, &fl);
  if (n <= 0 || (size_t)n > max) return 0;
  _rxFrom = IPAddress(from.sin_addr.s_addr);
  return n;
}

void ETCore::_netSend(IPAddress ip, const char* data, size_t len) {
  if (_externalTransport) {
    if (!_transportReady || !_externalTransport->send(ip, _port, data, len)) ++_transportSendFailures;
    return;
  }
  if (_sock < 0) return;
  struct sockaddr_in to = {};
  to.sin_family = AF_INET;
  to.sin_port = htons(_port);
  to.sin_addr.s_addr = (uint32_t)ip;
  sendto(_sock, data, len, 0, (struct sockaddr*)&to, sizeof(to));
}
#else
void ETCore::_netBegin() {
  if (_externalTransport) { _transportReady = _externalTransport->begin(_port); return; }
  _transportReady = _udp.beginMulticast(_mcast, _port);
}

int ETCore::_netRecv(char* buf, size_t max) {
  if (_externalTransport) return _transportReady ? _externalTransport->receive(buf, max, _rxFrom) : 0;
  const int size = _udp.parsePacket();
  if (!size) return 0;
  if ((size_t)size > max) return 0;  // the next parsePacket() drops the rest
  const int n = _udp.read((uint8_t*)buf, max);
  _rxFrom = _udp.remoteIP();
  return n;
}

void ETCore::_netSend(IPAddress ip, const char* data, size_t len) {
  if (_externalTransport) {
    if (!_transportReady || !_externalTransport->send(ip, _port, data, len)) ++_transportSendFailures;
    return;
  }
  _udp.beginPacket(ip, _port);
  _udp.write((const uint8_t*)data, len);
  _udp.endPacket();
}
#endif

void ETCore::sendHello() {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["name"] = _name ? _name : "";
  if (_externalTransport) p["transport"] = _externalTransport->name();
  p["fw"] = _fw ? _fw : "";
  p["lib"] = ETCORE_LIBRARY_VERSION;
  p["lease_interval_ms"] = _leaseIntervalMs;
  p["ttl"] = _leaseTtlSec;
  if (_sleepSec) { p["sleep"] = _sleepSec; p["wake"] = _wakeToken; }
  if (_hubCh[0]) p["ch"] = _hubCh;
  JsonArray features = p.createNestedArray("features");
  features.add("lease");
  features.add("ack");
  features.add("state_on_change");
  if (_cryptoEnabled) {
    features.add("chacha20_poly1305");
    p["enc"] = "chacha20_poly1305";
    if (_remoteRestart) features.add("restart");
  }
  if (_helloHandler) _helloHandler(p);
  _sendEnvelope("hello", p, true);
}

void ETCore::sendLease() {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["ttl"] = _leaseTtlSec;
  p["uptime"] = (uint32_t)(millis() / 1000);
  if (_externalTransport) p["transport"] = _externalTransport->name();
#if !defined(ESP_PLATFORM) || SOC_WIFI_SUPPORTED
  else p["rssi"] = WiFi.RSSI();
#endif
  if (_hubCh[0]) p["ch"] = _hubCh;
  // nohub: the hub answers with an announce. A device that lost the hub sends it
  // by multicast; a battery device sends it on every wake to learn it was heard.
  if (!_hubKnown || _askHub) p["nohub"] = true;
  if (_sleepSec) {
    p["sleep"] = _sleepSec; p["wake"] = _wakeToken;
    p["sleeping_for"] = _sleepingFor;
  }
  _sendEnvelope("lease", p, true);
}

void ETCore::sendState(JsonObject payload) {
  if (_stateCache) {
    const size_t n = measureJson(payload);
    if (n <= ETCORE_SLEEP_STATE_CACHE) serializeJson(payload, _stateCache, ETCORE_SLEEP_STATE_CACHE + 1);
    else _stateCache[0] = 0;  // too big to keep: such a sketch needs onSync()
  }
  _sendEnvelope("state", payload, true);
}

void ETCore::sendError(const char* code, const char* message) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["code"] = code && code[0] ? code : "error";
  if (message && message[0]) p["message"] = message;
  _sendEnvelope("error", p, true);
}

// Same payloads as the ET-Bus helpers, so ET-Bus sketches port with no other change.
void ETCore::sendSwitchState(bool on) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["on"] = on;
  sendState(p);
}

void ETCore::sendSwitchesState(const bool* states, uint8_t count) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject sw = d["switches"].to<JsonObject>();
  char id[4];
  for (uint8_t i = 0; i < count; i++) {
    snprintf(id, sizeof(id), "%u", (unsigned)(i + 1));
    sw[id] = states[i];
  }
  sendState(d.as<JsonObject>());
}

void ETCore::sendRgbStateFx(bool on, uint8_t r, uint8_t g, uint8_t b, uint8_t brightness,
                            const char* effect, uint8_t speed) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["on"] = on;
  p["r"] = r;
  p["g"] = g;
  p["b"] = b;
  p["brightness"] = brightness;
  p["effect"] = effect && effect[0] ? effect : "solid";
  p["speed"] = speed;
  sendState(p);
}

void ETCore::sendFanSpeed(bool on, uint8_t percent) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["on"] = on;
  p["speed"] = percent > 100 ? 100 : percent;
  sendState(p);
}

void ETCore::sendFanPreset(bool on, const char* preset) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["on"] = on;
  p["preset"] = preset && preset[0] ? preset : "off";
  sendState(p);
}

void ETCore::sendValue(float value, const char* unit) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["value"] = value;
  if (unit && unit[0]) p["unit"] = unit;
  sendState(p);
}

void ETCore::allowRemoteRestart(bool on) { _remoteRestart = on; }

// Real boards restart; the simulator (no ESP_PLATFORM) says so and exits, and the
// test harness starts it again like a power-up.
void ETCore::_restartNow() {
#if defined(ESP_PLATFORM)
  delay(50);
  ESP.restart();
#else
  printf("RESTART\n");
  fflush(stdout);
  exit(0);
#endif
}

void ETCore::sendBye() {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["reason"] = "restart";
  _sendEnvelope("bye", p, true);
}

void ETCore::_sendStale(const char* cmd_id) {
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["cmd_id"] = cmd_id ? cmd_id : "";
  p["ok"] = false;
  p["err"] = "stale";
  p["last_seq"] = _lastCmdSeq;
  _sendEnvelope("ack", p, false);
}

void ETCore::sendAck(const char* cmd_id, bool ok) {
  if (_curCmd[0] && cmd_id && strcmp(cmd_id, _curCmd) == 0) {
    _curAcked = true;
    _curOk = ok;
  }
  ArenaScope dMem;
  JsonDocument d(&g_arena);
  JsonObject p = d.to<JsonObject>();
  p["cmd_id"] = cmd_id ? cmd_id : "";
  p["ok"] = ok;
  _sendEnvelope("ack", p, false);
}

bool ETCore::_parseHex32(const char* hex, uint8_t out[32]) {
  if (!hex || strlen(hex) != 64) return false;
  for (uint8_t i = 0; i < 32; i++) {
    char a = hex[i * 2];
    char b = hex[i * 2 + 1];
    auto val = [](char c) -> int {
      if (c >= '0' && c <= '9') return c - '0';
      if (c >= 'a' && c <= 'f') return c - 'a' + 10;
      if (c >= 'A' && c <= 'F') return c - 'A' + 10;
      return -1;
    };
    int hi = val(a);
    int lo = val(b);
    if (hi < 0 || lo < 0) return false;
    out[i] = (uint8_t)((hi << 4) | lo);
  }
  return true;
}

void ETCore::_deriveKey() {
  uint8_t input[96];
  size_t id_len = _id ? strlen(_id) : 0;
  if (id_len > 64) id_len = 64;
  memcpy(input, _psk, 32);
  if (id_len) memcpy(input + 32, _id, id_len);
  mbedtls_sha256(input, 32 + id_len, _key, 0);
  // The site key for hub multicast announces. The label starts with a 0 byte,
  // which no device id can contain, so no device key can ever equal it.
  static const char label[] = "\0etcore-announce";
  memcpy(input + 32, label, sizeof(label) - 1);
  mbedtls_sha256(input, 32 + sizeof(label) - 1, _siteKey, 0);
  for (size_t i = 0; i < sizeof(input); i++) input[i] = 0;
}

void ETCore::_sessionHex(char out[15]) {
  static const char hex[] = "0123456789abcdef";  // runs on every command: no snprintf
  for (uint8_t i = 0; i < sizeof(_session); i++) {
    out[i * 2] = hex[_session[i] >> 4];
    out[i * 2 + 1] = hex[_session[i] & 15];
  }
  out[sizeof(_session) * 2] = 0;
}

void ETCore::_makeNonce(uint8_t direction, uint32_t seq, uint8_t nonce[12]) {
  nonce[0] = direction;
  memcpy(nonce + 1, _session, sizeof(_session));
  nonce[8] = (uint8_t)seq;
  nonce[9] = (uint8_t)(seq >> 8);
  nonce[10] = (uint8_t)(seq >> 16);
  nonce[11] = (uint8_t)(seq >> 24);
}

static const char kB64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

bool ETCore::_b64encode(const uint8_t* in, size_t in_len, char* out, size_t out_len) {
  const size_t need = (in_len + 2) / 3 * 4;
  if (!out || need >= out_len) return false;
  char* o = out;
  size_t i = 0;
  for (; i + 3 <= in_len; i += 3) {
    const uint32_t v = ((uint32_t)in[i] << 16) | ((uint32_t)in[i + 1] << 8) | in[i + 2];
    *o++ = kB64[v >> 18];
    *o++ = kB64[(v >> 12) & 63];
    *o++ = kB64[(v >> 6) & 63];
    *o++ = kB64[v & 63];
  }
  if (i < in_len) {
    uint32_t v = (uint32_t)in[i] << 16;
    if (i + 1 < in_len) v |= (uint32_t)in[i + 1] << 8;
    *o++ = kB64[v >> 18];
    *o++ = kB64[(v >> 12) & 63];
    *o++ = (i + 1 < in_len) ? kB64[(v >> 6) & 63] : '=';
    *o++ = '=';
  }
  *o = '\0';
  return true;
}

static inline int _b64val(char ch) {
  if (ch >= 'A' && ch <= 'Z') return ch - 'A';
  if (ch >= 'a' && ch <= 'z') return ch - 'a' + 26;
  if (ch >= '0' && ch <= '9') return ch - '0' + 52;
  if (ch == '+') return 62;
  if (ch == '/') return 63;
  return -1;
}

// Strict: whole groups of 4, padding only at the end.
bool ETCore::_b64decode(const char* in, uint8_t* out, size_t out_len, size_t* written) {
  if (!in || !out || !written) return false;
  const size_t n = strlen(in);
  if (n % 4) return false;
  size_t o = 0;
  for (size_t i = 0; i < n; i += 4) {
    const bool last = (i + 4 == n);
    const int a = _b64val(in[i]), b = _b64val(in[i + 1]);
    if (a < 0 || b < 0) return false;
    const bool p2 = last && in[i + 2] == '=', p3 = last && in[i + 3] == '=';
    if (p2 && !p3) return false;
    const int c = p2 ? 0 : _b64val(in[i + 2]), d = p3 ? 0 : _b64val(in[i + 3]);
    if (c < 0 || d < 0) return false;
    const uint32_t v = ((uint32_t)a << 18) | ((uint32_t)b << 12) | ((uint32_t)c << 6) | (uint32_t)d;
    const size_t k = p2 ? 1 : (p3 ? 2 : 3);
    if (o + k > out_len) return false;
    out[o++] = (uint8_t)(v >> 16);
    if (k > 1) out[o++] = (uint8_t)(v >> 8);
    if (k > 2) out[o++] = (uint8_t)v;
  }
  *written = o;
  return true;
}

// Associated data: the envelope fields the receiver acts on. Encrypting with them
// bound in means a packet cannot be relabelled (ack -> lease) or have its seq
// rewritten without failing authentication.
size_t ETCore::_aad(const char* type, uint32_t seq, char* out, size_t out_len, const char* id) {
  if (!id) id = _id ? _id : "";
  int n = snprintf(out, out_len, "v1|%s|%s|%lu", type ? type : "", id, (unsigned long)seq);
  return (n > 0 && (size_t)n < out_len) ? (size_t)n : 0;
}

bool ETCore::_encryptPayload(const char* type, uint32_t seq, JsonObject plain, JsonObject out) {
  char n64[24], t64[28];
  const char* c64;
  if (!_encryptB64(type, seq, plain, n64, &c64, t64)) return false;
  out["_enc"] = 1;
  out["alg"] = "C20P1305";
  out["n"] = n64;
  out["ct"] = c64;
  out["tag"] = t64;
  return true;
}

// Encrypts plain; n64/t64 get the nonce and tag, *c64 points at the ciphertext
// (a static buffer, valid until the next call).
bool ETCore::_encryptB64(const char* type, uint32_t seq, JsonObject plain, char n64[24],
                         const char** c64_out, char t64[28]) {
  // Static: too big for the loop task's stack. Sends all happen from loop().
  // A hello with a long effect list is ~800 bytes; the packet then goes out as
  // IP fragments, which the hub reassembles.
  static char pt[ETCORE_MAX_PLAIN];
  static uint8_t ct[ETCORE_MAX_PLAIN];
  static char c64[ETCORE_MAX_PLAIN * 4 / 3 + 8];
  size_t pt_len = serializeJson(plain, pt, sizeof(pt));
  if (pt_len == 0 || pt_len >= sizeof(pt)) {
    log_e("ETCore: '%s' message too big to send (%u bytes, max %u)", type,
          (unsigned)measureJson(plain), (unsigned)(sizeof(pt) - 1));
    return false;
  }

  uint8_t nonce[12];
  uint8_t tag[16];
  char aad[128];
  size_t aad_len = _aad(type, seq, aad, sizeof(aad));
  if (!aad_len) return false;
  _makeNonce(1, seq, nonce);
  if (!ETChaCha20Poly1305::encrypt(_key, nonce, (const uint8_t*)aad, aad_len, (const uint8_t*)pt, pt_len, ct, tag)) {
    return false;
  }

  if (!_b64encode(nonce, sizeof(nonce), n64, 24)) return false;
  if (!_b64encode(ct, pt_len, c64, sizeof(c64))) return false;
  if (!_b64encode(tag, sizeof(tag), t64, 28)) return false;
  *c64_out = c64;
  return true;
}

bool ETCore::_decryptPayload(const char* type, uint32_t seq, JsonObject wrapper, JsonDocument& out,
                             const uint8_t* key, uint8_t direction, const char* aad_id) {
  if (wrapper["_enc"].as<int>() != 1) return false;
  return _decryptB64(type, seq, wrapper["n"] | "", wrapper["ct"] | "", wrapper["tag"] | "", out, key,
                     direction, aad_id);
}

bool ETCore::_decryptB64(const char* type, uint32_t seq, const char* n64, const char* c64,
                         const char* t64, JsonDocument& out, const uint8_t* key, uint8_t direction,
                         const char* aad_id) {
  if (!key) key = _key;
  if (!n64 || !c64 || !t64) return false;

  uint8_t nonce[12];
  uint8_t ct[768];
  uint8_t tag[16];
  uint8_t pt[769];
  size_t n_len = 0;
  size_t ct_len = 0;
  size_t tag_len = 0;

  if (!_b64decode(n64, nonce, sizeof(nonce), &n_len) || n_len != sizeof(nonce)) return false;
  if (!_b64decode(c64, ct, sizeof(ct), &ct_len)) return false;
  if (!_b64decode(t64, tag, sizeof(tag), &tag_len) || tag_len != sizeof(tag)) return false;
  if (nonce[0] != direction) return false;

  char aad[128];
  size_t aad_len = _aad(type, seq, aad, sizeof(aad), aad_id);
  if (!aad_len) return false;
  if (!ETChaCha20Poly1305::decrypt(key, nonce, (const uint8_t*)aad, aad_len, ct, ct_len, tag, pt)) {
    return false;
  }
  pt[ct_len] = 0;
  return deserializeJson(out, pt, ct_len) == DeserializationError::Ok;
}
