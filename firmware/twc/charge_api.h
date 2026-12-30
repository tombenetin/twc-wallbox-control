static String chargeIds[16];
static unsigned chargeCount=0;
static bool chargeStart=false;

static bool chargePreflight(bool start) {
 JsonDocument j;
 if(measurements(j)||j["vehicle_connected"]!=true||
    !j["contactor_closed"].is<bool>()||j["contactor_closed"].as<bool>()==start||
    !j["current_alerts"].is<JsonArray>()||j["current_alerts"].size()!=0)return false;
 for(auto key:{"currentA_a","currentB_a","currentC_a"}){
  if(!j[key].is<float>())return false;
  float amps=j[key].as<float>();
  if(!(amps>=0&&amps<=16)||(start&&amps>=1))return false;
 }
 return true;
}

static void chargeStatus(){
 if(!allowRead())return;
 JsonDocument j;
 j["boot_id"]=boot;
 if(chargeCount){
  j["request_id"]=chargeIds[(chargeCount-1)%16];
  j["action"]=chargeStart?"start":"stop";
  j["status"]=fault&&chargeInFlight?"sent_unverified":probeName(results[CHARGE_WRITE]);
  if(chargeInFlight)j["possible_tx_age_ms"]=millis()-chargeSentAt;
 }
 reply(200,j);
}

static void chargeCommand(bool start){
 if(!allowRead())return;
 String id=web.header("X-TWC-Request-ID");
 if(id.length()!=36){message(400,"uuid");return;}
 for(unsigned i=0;i<36;i++){
  const bool separator=i==8||i==13||i==18||i==23;
  if(separator?id[i]!='-':!isxdigit(id[i])){message(400,"uuid");return;}
 }
 id.toLowerCase();
 for(unsigned i=0;i<chargeCount&&i<16;i++){
  if(chargeIds[i]==id){message(409,"duplicate");return;}
 }
 if(web.header("X-TWC-Boot")!=boot||!healthy()||otaBlocked()||
    step!=IDLE||probePending()||diagnosticAmps||chargeInFlight||!recoveryHeader()){
  message(423,"blocked");return;
 }
 if(!chargePreflight(start)){message(503,"charge_preflight");return;}
 if(!healthy()||otaBlocked()){message(423,"blocked");return;}
 chargeFrame[11]=start?1:2;
 const uint16_t crc=modbusCrc(chargeFrame,sizeof(chargeFrame)-2);
 chargeFrame[12]=crc&255;chargeFrame[13]=crc>>8;
 chargeIds[chargeCount++%16]=id;
 chargeStart=start;
 chargePreflightAt=millis();
 enabled=false;
 armInternal(CHARGE_WRITE);
 JsonDocument j;
 j["boot_id"]=boot;j["request_id"]=id;j["status"]="queued";
 reply(202,j);
}
