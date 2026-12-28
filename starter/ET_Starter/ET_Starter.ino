// ET-Core Starter 1.0.0-beta.1 | Arduino-ESP32 3.3.11, classic ESP32, 4 MB.
// Configure with the USB installer. Disconnect peripherals before changing a profile.
#include <WiFi.h>
#include <Preferences.h>
#include <ETCore.h>
#include <Wire.h>
#include <BH1750.h>
#include <DHT.h>
#include <OneWire.h>
#include <DallasTemperature.h>

#if !defined(CONFIG_IDF_TARGET_ESP32)
#error Use the classic ESP32 Dev Module target
#endif

struct Profile { const char *slug, *cls, *title; };
enum Mode { RADIO, LED, BUTTON, DOOR, DIMMER, RGB, DIAL, CLIMATE, PROBE, LUX, NONE };
const Profile profiles[] = {
  {"signal","sensor.rssi","Wi-Fi signal"}, {"led","switch.led","Desk LED"},
  {"button","binary_sensor.button","Push button"}, {"door","binary_sensor.door","Door contact"},
  {"dimmer","light.dimmer","Dimmable LED"}, {"rgb","light.rgb","RGB lamp"},
  {"dial","sensor.voltage","Rotary dial"}, {"climate","sensor.climate","Room climate"},
  {"probe","sensor.temperature","Temperature probe"}, {"lux","sensor.lux","Light meter"}
};
static_assert(sizeof(profiles)/sizeof(*profiles)==NONE);
Preferences store;
ETCore hub;
BH1750 meter;
DHT dht(27, DHT22);
OneWire bus;
DallasTemperature probe(&bus);
int mode=NONE;
char identifier[32], input[1024];
String network, password, psk;
bool running=false, enabled=false, raw=false, active=false, meterOK=false, pwmOK=true;
int red=255, green=80, blue=12, brightness=150, speed=100;
bool breathe=false;
uint32_t changed=0, lastReport=0, lastDraw=0, lastJoin=0;
bool sampleReady=false, sampling=false;
uint32_t sampleTime=0;
float temperature=0;

int profileFor(const String& name) {
  for(int i=0;i<NONE;i++) if(name==profiles[i].slug) return i;
  return NONE;
}
bool validConfig(JsonDocument& d) {
  if (!d["kit"].is<const char*>() || !d["ssid"].is<const char*>() ||
      !d["pass"].is<const char*>() || !d["key"].is<const char*>()) return false;
  String name=d["ssid"].as<String>(), pass=d["pass"].as<String>(), key=d["key"].as<String>();
  if (!name.length() || name.length()>32 || pass.length()<8 || pass.length()>63 ||
      key.length()!=64 || profileFor(d["kit"].as<String>())==NONE) return false;
  for(char c:key) if(!isxdigit((unsigned char)c)) return false;
  return true;
}
void usbMessage(char *line) {
  if (!strcmp(line,"ETKIT/1?")) { Serial.println("ETKIT/1 READY"); return; }
  if (!strcmp(line,"ETKIT/1 STATUS")) {
    Serial.print("ETKIT/1 ");
    Serial.println(mode==NONE?"EMPTY":WiFi.status()!=WL_CONNECTED?"JOINING":
      (running && hub.hubConfirmed())?"HUB":"WIFI");
    return;
  }
  if (!strcmp(line,"ETKIT/1 FORGET")) {
    if (!store.clear()) {Serial.println("ETKIT/1 ERROR");return;}
    Serial.println("ETKIT/1 CLEARED"); Serial.flush(); ESP.restart(); return;
  }
  if (strncmp(line,"ETKIT/1 SET ",12)) return;
  String config(line+12);
  JsonDocument d;
  if (deserializeJson(d,config) || !validConfig(d) || store.putString("config",config)!=config.length()) {
    Serial.println("ETKIT/1 ERROR"); return;
  }
  Serial.println("ETKIT/1 SAVED"); Serial.flush(); delay(100); ESP.restart();
}
void usbLoop() {
  static size_t used=0;
  static bool discard=false;
  while (Serial.available()) {
    int c=Serial.read();
    if (c=='\n') {
      input[used]=0;
      if (!discard) usbMessage(input);
      memset(input,0,sizeof(input)); used=0; discard=false;
    } else if (c!='\r') {
      if (c<=0 || used>=sizeof(input)-1) discard=true;
      else if(!discard) input[used++]=char(c);
    }
  }
}
void draw() {
  if(mode==LED) { digitalWrite(23,enabled); return; }
  if(!pwmOK) return;
  int level=enabled?brightness:0;
  if(mode==DIMMER) ledcWrite(23,level);
  if(mode==RGB) {
    if (breathe) {
      uint32_t period=5400-18*speed;
      level=lroundf(level*(0.55f+0.45f*cosf(6.2831853f*(millis()%period)/period)));
    }
    ledcWrite(25,red*level/255); ledcWrite(26,green*level/255); ledcWrite(27,blue*level/255);
  }
}
void report() {
  JsonDocument d;
  if(!pwmOK) {hub.sendError("output","PWM unavailable");return;}
  switch(mode) {
    case RADIO: hub.sendValue(WiFi.RSSI(),"dBm"); return;
    case LED: hub.sendSwitchState(enabled);return;
    case BUTTON: case DOOR: d["on"]=active;break;
    case DIMMER: d["on"]=enabled;d["brightness"]=brightness;break;
    case RGB: hub.sendRgbStateFx(enabled,red,green,blue,brightness,breathe?"breathe":"solid",speed);return;
    case DIAL: hub.sendValue(analogReadMilliVolts(34)/1000.0f,"V");return;
    case CLIMATE: {
      if(millis()<2500) return;
      float t=dht.readTemperature(),h=dht.readHumidity();
      if(!isfinite(t)||!isfinite(h)) {hub.sendError("sensor","Check DHT22 wiring and pull-up");return;}
      d["temp"]=roundf(t*10)/10; d["humidity"]=roundf(h*10)/10;break;
    }
    case PROBE:
      if(!sampleReady) return;
      if(temperature==DEVICE_DISCONNECTED_C) {hub.sendError("sensor","Check DS18B20 wiring and pull-up");return;}
      hub.sendValue(roundf(temperature*10)/10,"°C");return;
    case LUX: {
      if(!meterOK){meterOK=meter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE);if(meterOK)return;}
      float lux=meterOK?meter.readLightLevel():-1;
      if(lux<0) {meterOK=false;hub.sendError("sensor","Check BH1750 wiring and address");return;}
      hub.sendValue(roundf(lux),"lx");return;
    }
    default:return;
  }
  hub.sendState(d.as<JsonObject>());
}
int bounded(JsonVariant v, int prior, int floorValue=0) {
  if(!v.is<int>()) return prior;
  int n=v.as<int>();
  return constrain(n,floorValue,255);
}
void command(const char *cls, JsonObject p) {
  if(mode!=RGB && mode!=DIMMER && mode!=LED) return;
  if(p["on"].is<bool>()) enabled=p["on"];
  brightness=bounded(p["brightness"],brightness,1);
  red=bounded(p["r"],red); green=bounded(p["g"],green); blue=bounded(p["b"],blue);
  speed=bounded(p["speed"],speed,1);
  if(p["effect"].is<const char*>()) breathe=!strcmp(p["effect"],"breathe");
  draw();report();
}
void setup() {
  Serial.setRxBufferSize(1536); Serial.begin(115200);
  if(!store.begin("etkit",false)) return;
  JsonDocument d;
  if(deserializeJson(d,store.getString("config","")) || !validConfig(d)) return;
  psk=d["key"].as<String>();
  if(!hub.enableEncryptionHex(psk.c_str())) return;
  network=d["ssid"].as<String>();password=d["pass"].as<String>();
  mode=profileFor(d["kit"].as<String>());
  snprintf(identifier,sizeof(identifier),"kit_%s_%08lx",profiles[mode].slug,(unsigned long)(ESP.getEfuseMac() >> 16));
  switch(mode) {
    case LED: pinMode(23,OUTPUT);break;
    case DIMMER: pwmOK=ledcAttach(23,5000,8);break;
    case RGB: for(int pin:{25,26,27}) pwmOK=ledcAttach(pin,5000,8) && pwmOK;break;
    case DOOR: case BUTTON:
      pinMode(27,INPUT_PULLUP); raw=active=(digitalRead(27)==(mode==DOOR?HIGH:LOW));break;
    case CLIMATE:dht.begin();break;
    case PROBE:bus.begin(27);probe.begin();probe.setWaitForConversion(false);break;
    case LUX:Wire.begin(21,22);meterOK=meter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE);break;
    default:break;
  }
  draw();
  WiFi.persistent(false);WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(true);
  WiFi.begin(network.c_str(),password.c_str());lastJoin=millis();
}
void loop() {
  usbLoop();
  if(mode==NONE){delay(3);return;}
  uint32_t now=millis();
  if(mode==RGB && now-lastDraw>=16){lastDraw=now;draw();}
  if(WiFi.status()!=WL_CONNECTED) {
    if(now-lastJoin>=20000){lastJoin=now; WiFi.reconnect();}
    delay(5);return;
  }
  if(!running) {
    hub.onCommand(command);hub.onSync(report);
    if(mode==RGB) hub.onHello([](JsonObject hello){
      JsonArray fx=hello["effects"].to<JsonArray>(); fx.add("solid");fx.add("breathe");
    });
    hub.begin(identifier,profiles[mode].cls,profiles[mode].title,"kit-1.0b1");
    running=true;report();lastReport=now;
  }
  hub.loop();
  if(mode==BUTTON||mode==DOOR) {
    bool value=digitalRead(27)==(mode==DOOR?HIGH:LOW);
    if(value!=raw){changed=now;raw=value;}
    if(raw!=active && now-changed>=35){active=raw;report();}
  }
  if(mode==PROBE) {
    if(!sampling && (!sampleReady || now-sampleTime>=10000)) {
      probe.requestTemperatures();sampling=true;sampleTime=now;
    } else if(sampling && now-sampleTime>=800){
      temperature=probe.getTempCByIndex(0);sampleReady=true;sampling=false;report();
    }
  } else if(now-lastReport>=(mode==DIAL?1000UL:10000UL)) {
    lastReport=now;report();
  }
  delay(2);
}
