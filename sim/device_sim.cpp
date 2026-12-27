// One simulated ET-Core device running the real ETCore library on Linux.
// Usage: device_sim <id> <class> <127.0.0.x> [psk_hex|-] [lease_ms] [ttl_s]
// Prints one line per event on stdout so tests can follow it:
//   READY <id>            after begin()
//   CMD <payload json>    for every command the library hands to the sketch
#include <csignal>
#include <ETCore.h>

WiFiStub WiFi;
char g_sim_local_ip[16] = "127.0.0.2";

class SimTransport : public ETCoreTransport {
 WiFiUDP udp;
public:
 bool begin(uint16_t port) override {return !getenv("ETCORE_SIM_ADAPTER_FAIL") && udp.beginMulticast(IPAddress(239,10,0,2),port);}
 int receive(char* data,size_t max,IPAddress& from) override {int n=udp.parsePacket();if(n<=0||(size_t)n>max)return 0;from=udp.remoteIP();return udp.read((uint8_t*)data,max);}
 bool send(IPAddress to,uint16_t port,const char* data,size_t len) override {if(!udp.beginPacket(to,port))return false;udp.write((const uint8_t*)data,len);return udp.endPacket()==1;}
 IPAddress bootstrapAddress() const override {return IPAddress(127,0,0,1);}
 const char* name() const override {return "test-adapter";}
};
static SimTransport simTransport;
static ETCore core;
static const char* g_class = "";
static bool g_on = false;
static volatile bool g_run = true;
static bool g_noack = false;  // ETCORE_SIM_NOACK=1: sketch never calls sendAck

// ETCORE_SIM_RICH=1: behave like the example sketches for the class (light.rgb,
// fan.speed, fan.preset, sensor.*, switch.multi), so a Home Assistant panel or
// entity test can run against every device type. Without it: plain {"on"}.
static bool g_rich = false;
static uint8_t g_r = 255, g_g = 120, g_b = 0, g_bri = 180, g_speed = 128, g_pct = 50;
static char g_effect[32] = "Solid";
static char g_preset[16] = "low";
static bool g_sw[3] = {false, false, false};
static float g_value = 21.5f;
static char g_child_option[8]="low";
static char g_media_state[16] = "idle";
static char g_media_url[641] = "";
static float g_media_volume = 0.3f;
static bool is(const char* prefix) { return strncmp(g_class, prefix, strlen(prefix)) == 0; }

static void publish() {
  if (g_rich && strcmp(g_class,"bridge.gateway")==0) {
    JsonDocument hello; JsonObject p=hello.to<JsonObject>();p["kind"]="child_hello";
    JsonObject child=p["child"].to<JsonObject>();child["id"]="choice";child["name"]="Synthetic selector";child["class"]="select.option";child["stale_after"]=3;
    JsonArray caps=child["capabilities"].to<JsonArray>();caps.add("select");
    JsonArray options=child["options"].to<JsonArray>();options.add("low");options.add("high");core.sendState(p);
    JsonDocument state;JsonObject q=state.to<JsonObject>();q["kind"]="child_state";q["child_id"]="choice";q["values"]["option"]=g_child_option;core.sendState(q);
  } else if (g_rich && strcmp(g_class, "media_player.audio") == 0) {
    JsonDocument d; JsonObject p=d.to<JsonObject>();
    p["state"]=g_media_state; p["volume"]=g_media_volume;
    p["url"]=g_media_url; core.sendState(p);
  } else if (g_rich && strcmp(g_class, "light.rgb") == 0) {
    core.sendRgbStateFx(g_on, g_r, g_g, g_b, g_bri, g_effect, g_speed);
  } else if (g_rich && strcmp(g_class, "fan.speed") == 0) {
    core.sendFanSpeed(g_on, g_pct);
  } else if (g_rich && strcmp(g_class, "fan.preset") == 0) {
    core.sendFanPreset(g_on, g_preset);
  } else if (g_rich && strcmp(g_class, "switch.multi") == 0) {
    core.sendSwitchesState(g_sw, 3);
  } else if (g_rich && strcmp(g_class, "light.dimmer") == 0) {
    JsonDocument d;
    JsonObject p = d.to<JsonObject>();
    p["on"] = g_on;
    p["brightness"] = g_bri;
    core.sendState(p);
  } else if (g_rich && strcmp(g_class, "sensor.tank") == 0) {
    JsonDocument d;
    JsonObject p = d.to<JsonObject>();
    p["distance"] = 42.5;
    p["level"] = 73;
    core.sendState(p);
  } else if (g_rich && is("sensor.")) {
    core.sendValue(g_value, strstr(g_class, "humid") ? "%" : "°C");
  } else {
    JsonDocument d;
    JsonObject p = d.to<JsonObject>();
    p["on"] = g_on;
    core.sendState(p);
  }
}

static void onHello(JsonObject p) {
  // ETCORE_SIM_EFFECTS=N: a long effect list like the WS2812 example (52 effects).
  if (const char* n = getenv("ETCORE_SIM_EFFECTS")) {
    JsonArray fx = p["effects"].to<JsonArray>();
    for (int i = 0; i < atoi(n); i++) {
      char name[24]; snprintf(name, sizeof name, "effect_name_%02d", i);
      fx.add(name);
    }
  }
  if (!g_rich) return;
  if (strcmp(g_class,"media_player.audio")==0) {
    JsonArray a=p["media_capabilities"].to<JsonArray>();
    for (const char* cap : {"play_media","play","pause","stop","volume_set","power","tts"}) a.add(cap);
  }
  if (strcmp(g_class, "fan.preset") == 0) {
    JsonArray a = p["presets"].to<JsonArray>();
    a.add("low"); a.add("medium"); a.add("high");
  }
  if (strcmp(g_class, "switch.multi") == 0) {
    JsonArray a = p["switches"].to<JsonArray>();
    const char* names[3] = {"Pump", "Lamp", "Heater"};
    for (int i = 0; i < 3; i++) {
      JsonObject o = a.add<JsonObject>();
      char sid[4]; snprintf(sid, sizeof sid, "%d", i + 1);
      o["id"] = sid;
      o["name"] = names[i];
    }
  }
}

static void applyRich(JsonObject p) {
  if (p["brightness"].is<int>()) g_bri = p["brightness"];
  if (p["r"].is<int>() && p["g"].is<int>() && p["b"].is<int>()) { g_r = p["r"]; g_g = p["g"]; g_b = p["b"]; }
  if (p["effect"].is<const char*>()) snprintf(g_effect, sizeof g_effect, "%s", p["effect"].as<const char*>());
  if (p["speed"].is<int>()) {
    if (is("fan.")) g_pct = p["speed"]; else g_speed = p["speed"];
  }
  if (p["preset"].is<const char*>()) snprintf(g_preset, sizeof g_preset, "%s", p["preset"].as<const char*>());
  if (p["switch_id"].is<const char*>()) {
    int i = atoi(p["switch_id"]) - 1;
    if (i >= 0 && i < 3 && p["on"].is<bool>()) g_sw[i] = p["on"];
  }
}

static void onCommand(const char* cls, JsonObject payload) {
  char buf[512];
  serializeJson(payload, buf, sizeof buf);
  printf("CMD %s\n", buf);
  fflush(stdout);
  if (strcmp(cls, g_class) != 0) return;
  if (payload["on"].is<bool>() && !payload["switch_id"].is<const char*>()) g_on = payload["on"].as<bool>();
  if (g_rich) applyRich(payload);
  if (g_rich && strcmp(g_class,"bridge.gateway")==0 && strcmp(payload["op"] | "","child_command")==0) {
    const char* option=payload["command"]["option"] | "";
    if (!strcmp(option,"low") || !strcmp(option,"high")) snprintf(g_child_option,sizeof g_child_option,"%s",option);
  }
  if (g_rich && strcmp(g_class,"media_player.audio")==0) {
    const char* op=payload["op"] | "";
    if (!strcmp(op,"volume")) g_media_volume=payload["volume"] | 0.0f;
    else if (!strcmp(op,"play_media")) { snprintf(g_media_url,sizeof g_media_url,"%s",payload["url"] | ""); snprintf(g_media_state,sizeof g_media_state,"playing"); }
    else if (!strcmp(op,"tts") || !strcmp(op,"play")) snprintf(g_media_state,sizeof g_media_state,"playing");
    else if (!strcmp(op,"pause")) snprintf(g_media_state,sizeof g_media_state,"paused");
    else if (!strcmp(op,"stop")) snprintf(g_media_state,sizeof g_media_state,"idle");
    else if (!strcmp(op,"power")) snprintf(g_media_state,sizeof g_media_state,"%s",(payload["on"] | false) ? "idle" : "off");
  }
  if (!g_noack) core.sendAck(payload["cmd_id"] | "", true);
  publish();
}

int main(int argc, char** argv) {
  if (argc < 4) { fprintf(stderr, "usage: device_sim id class 127.0.0.x [psk|-] [lease_ms] [ttl]\n"); return 2; }
  signal(SIGTERM, [](int) { g_run = false; });
  signal(SIGINT, [](int) { g_run = false; });
  g_noack = getenv("ETCORE_SIM_NOACK") != nullptr;
  const char* id = argv[1];
  g_class = argv[2];
  snprintf(g_sim_local_ip, sizeof g_sim_local_ip, "%s", argv[3]);
  if (argc > 4 && strcmp(argv[4], "-") != 0) core.enableEncryptionHex(argv[4]);
  if (argc > 5) core.setLeaseInterval((uint32_t)atoi(argv[5]));
  if (argc > 6) core.setLeaseTtl((uint16_t)atoi(argv[6]));
  if (getenv("ETCORE_SIM_HUB_SILENT_MS")) core.setHubSilentTimeout((uint32_t)atoi(getenv("ETCORE_SIM_HUB_SILENT_MS")));
  if (getenv("ETCORE_SIM_SETPORT")) core.setPort((uint16_t)atoi(getenv("ETCORE_SIM_SETPORT")));
  if (getenv("ETCORE_SIM_NORESTART")) core.allowRemoteRestart(false);
  // ETCORE_SIM_SLEEP=N: a battery device. It reports once and deep-sleeps for N
  // seconds (the process ends; see sim/host/sleep_hooks.cpp). ETCORE_SIM_RTC is
  // the file standing in for the memory that survives deep sleep.
  const char* sleepy = getenv("ETCORE_SIM_SLEEP");
  if (sleepy) core.setSleepInterval((uint32_t)atoi(sleepy));
  if (getenv("ETCORE_SIM_VALUE")) g_value = (float)atof(getenv("ETCORE_SIM_VALUE"));
  if (getenv("ETCORE_SIM_ADAPTER")) {
    if (!core.setTransport(&simTransport)) {printf("ADAPTER_REJECTED\n");return 3;}
  }
  core.begin(id, g_class, id, "sim-1");
  if (getenv("ETCORE_SIM_ADAPTER")) printf("ADAPTER_READY %d FAILURES %lu\n",core.transportReady(),(unsigned long)core.transportSendFailures());
  core.onCommand(onCommand);
  if (!getenv("ETCORE_SIM_NOSYNC")) core.onSync(publish);
  g_rich = getenv("ETCORE_SIM_RICH") != nullptr;
  core.onHello(onHello);
  publish();
  printf("READY %s\n", id);
  if (sleepy) {
    fflush(stdout);
    const char* limit = getenv("ETCORE_SIM_SLEEP_TIMEOUT_MS");
    const bool heard = core.waitForHub(limit ? (uint32_t)atoi(limit) : 1500);
    printf("SLEEP %d %lu %s\n", heard ? 1 : 0, (unsigned long)millis(), sleepy);
    fflush(stdout);
    core.sleepFor((uint32_t)atoi(sleepy), 0);
    return 0;  // never reached: the sleep hook ends the process
  }
  bool sentError = false;
  fflush(stdout);
  uint32_t t0 = millis();
  while (g_run) {
    core.loop();
    // ETCORE_SIM_ERROR=1: report a device problem 1.5 s after start, every 0.3 s after
    if (getenv("ETCORE_SIM_ERROR") && millis() - t0 > 1500) {
      static uint32_t last = 0;
      if (!sentError || millis() - last > 300) {
        core.sendError("sensor", "CO2 sensor not found");
        sentError = true;
        last = millis();
      }
    }
    delay(2);
  }
  core.sendBye();  // SIGTERM = planned restart; kill -9 = pulled plug
  return 0;
}
