// Synthetic protocol bench ONLY: no real sensors, relays, locks or actuators.
#include <WiFi.h>
#include <ETCore.h>
const char* WIFI_SSID="YOUR_WIFI_SSID";
const char* WIFI_PASSWORD="YOUR_WIFI_PASSWORD";
const char* SITE_KEY="YOUR_64_HEX_CHARACTER_SITE_KEY";
ETCore core;
bool started=false,encryptionReady=false;
const char* choice="low";
uint32_t lastReport=0,lastRetry=0;
void publish() {
  JsonDocument hello;JsonObject p=hello.to<JsonObject>();p["kind"]="child_hello";
  JsonObject child=p["child"].to<JsonObject>();child["id"]="fixture";
  child["name"]="Synthetic bench selector";child["class"]="select.option";child["stale_after"]=30;
  JsonArray caps=child["capabilities"].to<JsonArray>();caps.add("select");
  JsonArray opts=child["options"].to<JsonArray>();opts.add("low");opts.add("high");core.sendState(p);
  JsonDocument reading;JsonObject q=reading.to<JsonObject>();q["kind"]="child_state";
  q["child_id"]="fixture";q["values"]["option"]=choice;core.sendState(q);
}
void command(const char* cls,JsonObject payload) {
  const char* id=payload["cmd_id"] | "";
  if(!id[0])return;
  bool valid=!strcmp(cls,"bridge.gateway") && !strcmp(payload["op"] | "","child_command") && !strcmp(payload["child_id"] | "","fixture") && !strcmp(payload["class"] | "","select.option") && !strcmp(payload["command"]["op"] | "","select");
  const char* option=payload["command"]["option"] | "";
  valid=valid && (!strcmp(option,"low") || !strcmp(option,"high"));
  if(valid)choice=!strcmp(option,"low")?"low":"high";
  core.sendAck(id,valid);
  if(valid)publish(); // A reported synthetic outcome, not an actuator claim.
}
void setup() {
  Serial.begin(115200);
  if(!core.enableEncryptionHex(SITE_KEY)) {Serial.println("Configure a valid site key; bench remains stopped");return;}
  encryptionReady=true;
  core.onCommand(command);core.onSync(publish);
  WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(true);WiFi.begin(WIFI_SSID,WIFI_PASSWORD);
}
void loop() {
  if(!encryptionReady) {delay(10);return;}
  uint32_t now=millis();
  if(WiFi.status()==WL_CONNECTED) {
    if(!started) {core.begin("generic-bench-gateway","bridge.gateway","Synthetic gateway bench","bench-1");started=true;Serial.println(WiFi.localIP());publish();}
    core.loop();
    if(now-lastReport>=10000) {lastReport=now;publish();}
  } else if(now-lastRetry>=10000) {lastRetry=now;WiFi.reconnect();}
  delay(2);
}
