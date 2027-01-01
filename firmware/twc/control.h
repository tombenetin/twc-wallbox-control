#include "policy.h"
#include <HTTPClient.h>
#include <StreamString.h>
#include <ArduinoJson.h>
enum Step { IDLE, CAP, BEFORE, WRITE_LIMIT, AFTER, EXPIRE, RECHECK, RECOVERY_CAP, RECOVERY_PROVISIONAL, FAST_CAP, FAST_BEFORE };
static Step step=IDLE;
struct LimitTiming {
 int32_t httpPreflight=-1, configStage=-1, provisionalStage=-1;
 int32_t writeWindow=-1, queuedToTx=-1, txToReadback=-1;
};
struct Result {
 String id;
 int amps=0;
 const char *state="none";
 int observed=-1,ttl=-1;
 uint32_t at=0;
 const char *failure=nullptr;
 int32_t checkAge=-1,capAge=-1,provisionalAge=-1;
 LimitTiming timing;
 bool prewriteReadRetried=false, fast=false, direct=false;
 uint32_t txDeadline=0;
};
static Result history[64];
static Result retainedCommand;
static bool retainedWrite=false;
static int retainedAmps=0;
static uint32_t retainedAttemptAt=0;
static uint32_t retainedBootAt=0;
static bool retainedBootGuard=false;
static constexpr uint32_t RETAINED_RENEW_MS=24000;
static constexpr uint32_t RETAINED_RETRY_MS=4000;
static constexpr uint32_t RETAINED_BOOT_WAIT_MS=75000;
static int countIds=0;
static uint8_t LIMIT_TEST_FRAME[16];
static bool enabled=false, fault=false, lease=false;
static uint32_t enabledAt=0,checkedAt=0,lastWrite=0,quietSince=0;
static String boot, verifiedLeaseId;
static int verifiedLeaseAmps=-1, directLeaseAmps=-1;
static bool fastMode=false;
static uint32_t fastRefreshAt=0;
static uint32_t expiryRetryAt=0;
static bool expiryRetried=false;
static const char *reason="disabled";
static const char *fw="26.42.0+ga30347a18b9893";
static bool controlPrerequisites(){
 return ready && storageOK && !fault && WiFi.status()==WL_CONNECTED && gpio_get_level(EN_PIN)==0;
}
static bool healthy(){
 return controlPrerequisites() && rs485.state==LinkRecovery::HEALTHY && !rs485.silent(millis());
}
static bool recoveryHeader(){
 return !recoveryToken.length() || web.header("X-TWC-Recovery")==recoveryToken;
}
static bool active(){return enabled&&millis()-enabledAt<120000&&healthy();}
static bool fresh(){return checkedAt&&millis()-checkedAt<12000;}
static Result &latest(){return retainedWrite?retainedCommand:history[countIds?countIds-1:0];}
static const char *beforeBlockReason(){
 if(provReportedConfigured!=32)return "provisional_config_mismatch";
 if(provInhibit>0)return "provisional_inhibited";
 if(diagnosticAmps && (lease||latest().amps!=diagnosticAmps))return "trial_state";
 if(!lease)return provMax==32&&provRemaining==-1 ? nullptr : "provisional_not_expired";
 if(verifiedLeaseAmps<0 || millis()-lastWrite>=55000)return "previous_lease_stale";
 if(!verified(verifiedLeaseAmps,provMax,provRemaining,provInhibit,provReportedConfigured))
   return "previous_lease_mismatch";
 const int ageSeconds=(provisionalReadAt-lastWrite)/1000;
 if(provRemaining<=4 || provRemaining>62-ageSeconds || provRemaining<57-ageSeconds)
   return "previous_lease_ttl";
 return nullptr;
}
static constexpr uint32_t CAP_REUSE_AGE_MS = 22000;
static constexpr uint32_t CAP_WRITE_AGE_MS = 35000;

static bool capFresh(uint32_t maxAge) {
 return configMax == 16 && configReadAt && millis()-configReadAt < maxAge;
}
static const char *writeBlockReason(){
 if(!active())return "control_inactive_before_tx";
 if(!fresh())return "http_preflight_stale";
 if(step!=WRITE_LIMIT)return "write_step_mismatch";
 if(configMax!=16)return "installation_limit_mismatch";
 if(!capFresh(CAP_WRITE_AGE_MS))return "installation_read_stale";
 if(!(latest().direct && lease && directLeaseAmps>=6)){
   if(!provisionalReadAt||millis()-provisionalReadAt>=7000)return "provisional_read_stale";
   if(const char *why=beforeBlockReason())return why;
 }
 return encode(latest().amps,configMax,LIMIT_TEST_FRAME) ? nullptr : "limit_encoding_failed";
}
static bool readBox(const char *url,JsonDocument &j){
 WiFiClient client; HTTPClient h;
 h.setConnectTimeout(1200);h.setTimeout(1500);h.useHTTP10(true);
 if(!h.begin(client,url)||h.GET()!=200)return false;
 // TWC sends chunked HTTP/1.1 even for HTTP/1.0 requests.
 StreamString body;
 int size=h.writeToStream(&body);
 return size>0 && size<=4096 && body.length()==size &&
        !deserializeJson(j,body.c_str(),size) && !j.overflowed() && j.is<JsonObject>();
}
static const char* measurements(JsonDocument &j){
 uint32_t start=millis();
 if(!readBox("http://192.0.2.140/api/1/version",j) )return "version_http";
 if(j["part_number"]!="1529455-02-D"||j["firmware_version"]!=fw)return "identity";
 j.clear();
 if(!readBox("http://192.0.2.140/api/1/vitals",j) )return "vitals_http";
 if(millis()-start>4500)return "stale";
 return nullptr;
}
static bool preflight(){
 checkedAt=0;
 JsonDocument j;
 if(measurements(j)||
 !j["vehicle_connected"].is<bool>()||!j["vehicle_connected"].as<bool>()||
 !j["contactor_closed"].is<bool>()||!j["contactor_closed"].as<bool>()||
 !j["current_alerts"].is<JsonArray>()||j["current_alerts"].size()!=0)return false;
 for(auto k:{"currentA_a","currentB_a","currentC_a"}){
  float a=j[k].as<float>();if(!j[k].is<float>()||!(a>0&&a<=16))return false;
 }
 for(auto k:{"voltageA_v","voltageB_v","voltageC_v"}){
  float v=j[k].as<float>();if(!j[k].is<float>()||!(v>=200&&v<=253))return false;
 }
 checkedAt=millis();return true;
}
