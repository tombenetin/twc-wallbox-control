static void beginStep(Step s,ProbeKind k){
 step=s;armInternal(k);
}
static void failClosed(const char *why){
 reason=why;enabled=false;fault=true;retainedAmps=0;
 if(step==CAP||step==BEFORE||step==WRITE_LIMIT||step==AFTER){
   auto &result=latest();
   result.state=(step==AFTER||(step==WRITE_LIMIT&&limitInFlight))?"unknown":"failed";
   result.failure=why;
   const uint32_t now=millis();
   if(checkedAt)result.checkAge=now-checkedAt;
   if(configReadAt)result.capAge=now-configReadAt;
   if(provisionalReadAt)result.provisionalAge=now-provisionalReadAt;
 }
 if(probePending())results[activeKind]=PROBE_ERROR;
 step=IDLE;retainedWrite=false;
}
static bool recoveryChecking(){
 return step==RECOVERY_CAP || step==RECOVERY_PROVISIONAL;
}
static const char *controlReason(){
 if(fault)return reason;
 if(otaPending.load())return "ota_pending";
 if(rs485.state==LinkRecovery::QUARANTINE || rs485.state==LinkRecovery::BLOCKED)return reason;
 if(rs485.state==LinkRecovery::READ_ONLY){
   if(recoveryChecking())return "recovery_checking";
   if(lease)return "recovery_lease_pending";
   if(recoveryVerified && millis()-recoveryVerifiedAt<12000)return "recovery_arm_required";
   return "recovery_checks_required";
 }
 return reason;
}
static void linkInterrupt(const char *why, bool uartError, bool hard){
 if(uartError)++errors;
 const bool possibleWrite=(step==WRITE_LIMIT && limitInFlight) || step==AFTER;
 if(possibleWrite){
   lastWrite=testSentAt;
   lease=true;
   verifiedLeaseAmps=-1;verifiedLeaseId="";
   latest().state="unknown";
 }else if(step==CAP || step==BEFORE || step==WRITE_LIMIT){
   latest().state="failed";
 }
 if(chargeInFlight)results[CHARGE_WRITE]=PROBE_TX_ERROR;
 else if(probePending())results[activeKind]=PROBE_ERROR;
 hard=hard||fault||possibleWrite||chargeInFlight;
 rs485.interrupt(millis(),why,uartError,hard);
 if(!fault){
   reason=possibleWrite?"limit_write_unknown":chargeInFlight?"charge_write_unknown":why;
   if(!hard && rs485.state==LinkRecovery::BLOCKED)reason="repeated_uart_errors";
 }
 fault=fault||rs485.state==LinkRecovery::BLOCKED;
 enabled=false;
 retainedAmps=0;
 firstPollSeen=pairSeen=recoveryFirstSeen=false;
 quietSince=millis();
 configReadAt=provisionalReadAt=checkedAt=chargePreflightAt=0;
 recoveryVerified=false;
 recoveryToken="";
 step=IDLE;retainedWrite=false;
}
static bool fastPreparing(){return step==FAST_CAP || step==FAST_BEFORE;}
static bool fastFresh(){
 return fastMode && active() && fresh() && capFresh(CAP_WRITE_AGE_MS) &&
   provisionalReadAt && millis()-provisionalReadAt<7000 &&
   !diagnosticAmps && !beforeBlockReason();
}
static bool directReady(){
 return fastMode && active() && fresh() && capFresh(CAP_WRITE_AGE_MS) &&
   !diagnosticAmps && (lease ? directLeaseAmps>=6 && millis()-lastWrite<45000
                            : fastFresh());
}
static void finishFastWithoutTx(const char *why){
 latest().state="expired_before_tx";
 latest().failure=why;
 if(probePending())results[activeKind]=PROBE_ERROR;
 step=IDLE;retainedWrite=false;
}
static void refreshFastInputs(){
 const uint32_t now=millis();
 if(!fastMode || !active() || diagnosticAmps || probePending() ||
    (lease && now-lastWrite>=45000) || now-fastRefreshAt<3500) return;
 fastRefreshAt=now;
 if(!checkedAt || now-checkedAt>=6500){
   if(!preflight()){reason="fast_preflight_unavailable";return;}
 }
 if(!capFresh(CAP_REUSE_AGE_MS))beginStep(FAST_CAP,CONFIG);
 else if(!(lease&&directLeaseAmps>=6) && (!provisionalReadAt || millis()-provisionalReadAt>=3500))
   beginStep(FAST_BEFORE,PROVISIONAL);
}
static void advance(){
 if(chargeInFlight && !probePending() && !fault){
   if(results[CHARGE_WRITE]!=PROBE_REPLY){linkInterrupt("charge_reply_unverified",false,true);return;}
   chargeInFlight=false;
 }
 if(enabled&&!active()){enabled=false;reason="arm_expired_or_link";}
 if(step==IDLE){
  if(activeKind==CHARGE_WRITE && probePending())return;
  if(lease&&!fault&&!probePending()&&millis()-lastWrite>=75000){
    if(rs485.state==LinkRecovery::HEALTHY){
      if(!expiryRetried || millis()-expiryRetryAt>=4000)beginStep(EXPIRE,PROVISIONAL);
    }
    else if(rs485.state==LinkRecovery::READ_ONLY && controlPrerequisites())
      beginStep(RECOVERY_CAP,CONFIG);
  }else{
    const uint32_t now=millis();
    if(retainedBootGuard && now-retainedBootAt>=RETAINED_BOOT_WAIT_MS)
      retainedBootGuard=false;
    if(retainedAmps>=6 && !retainedBootGuard && healthy() &&
       !diagnosticAmps && !probePending() &&
       (!lease || (directLeaseAmps>=6 && now-lastWrite>=RETAINED_RENEW_MS &&
                   now-lastWrite<45000)) &&
       now-retainedAttemptAt>=RETAINED_RETRY_MS){
      retainedAttemptAt=now;
      if(fresh() || preflight()){
        if(!active()){
          enabled=true;enabledAt=millis();fastMode=true;
          fastRefreshAt=millis()-3500;
        }
        if(directReady() && encode(retainedAmps,configMax,LIMIT_TEST_FRAME)){
          retainedCommand=Result{};
          retainedCommand.amps=retainedAmps;
          retainedCommand.at=millis();
          retainedCommand.fast=true;
          retainedCommand.direct=true;
          retainedCommand.txDeadline=millis()+3000;
          retainedWrite=true;limitInFlight=false;
          beginStep(WRITE_LIMIT,TEST_WRITE);
          return;
        }
      }
    }
    refreshFastInputs();
  }
  return;
 }
 if(!ready||!rs485.readsAllowed()){failClosed("uart");return;}
 if(step==WRITE_LIMIT && latest().fast && !limitInFlight &&
    (int32_t)(millis()-latest().txDeadline)>=0){
   finishFastWithoutTx("fast_deadline");return;
 }
 if(probePending())return;
 ProbeState r=results[activeKind];
 if(step==WRITE_LIMIT&&limitInFlight){
   if(latest().direct && !strcmp(latest().state,"sent")){
     step=IDLE;limitInFlight=false;retainedWrite=false;return;
   }
   latest().state="sent_unverified";lastWrite=testSentAt;lease=true;
   verifiedLeaseAmps=-1;verifiedLeaseId="";
   if(r!=PROBE_ECHO_ONLY){enabled=false;reason="unconfirmed_tx";}
   beginStep(AFTER,PROVISIONAL);return;
 }
 // A timed-out configuration/provisional read cannot change wallbox state.
 // Retry at most one read per command, before any possible limit TX.
 if(r==PROBE_TIMEOUT && (step==CAP || step==BEFORE) && !limitInFlight &&
    active() && fresh() && !latest().prewriteReadRetried){
   latest().prewriteReadRetried=true;
   beginStep(step,activeKind);
   return;
 }
 if(r!=PROBE_REPLY){
   // No diagnostic frame left the ESP. Keep the old lease blocked and
   // repeat the read sequence after the backoff for as long as RX stays healthy.
   if((step==EXPIRE||step==RECHECK) && r==PROBE_NO_WINDOW && healthy()){
     expiryRetried=true;expiryRetryAt=millis();
     step=IDLE;reason="expiry_waiting_for_window";
     return;
   }
   if(fastPreparing() && (r==PROBE_TIMEOUT || r==PROBE_NO_WINDOW)){
     provisionalReadAt=0;step=IDLE;reason="fast_read_unavailable";
   }else if(step==WRITE_LIMIT && latest().fast && !limitInFlight &&
            probeBlockReason && r==PROBE_TX_ERROR &&
            (!strcmp(probeBlockReason,"fast_deadline") ||
             !strcmp(probeBlockReason,"http_preflight_stale") ||
             !strcmp(probeBlockReason,"installation_read_stale") ||
             !strcmp(probeBlockReason,"provisional_read_stale") ||
             !strcmp(probeBlockReason,"control_inactive_before_tx"))){
     finishFastWithoutTx(probeBlockReason);
   }else if(recoveryChecking())linkInterrupt(probeName(r),false,true);
   else failClosed(probeBlockReason ? probeBlockReason : probeName(r));
   return;
 }
 switch(step){
 case FAST_CAP:
  if(configMax!=16){failClosed("cap");return;}
  if(lease&&millis()-lastWrite>=45000){step=IDLE;break;}
  if(lease&&directLeaseAmps>=6){step=IDLE;break;}
  beginStep(FAST_BEFORE,PROVISIONAL);break;
 case FAST_BEFORE:
  if(lease&&millis()-lastWrite>=45000){step=IDLE;break;}
  if(const char *why=beforeBlockReason()){failClosed(why);return;}
  step=IDLE;break;
 case RECOVERY_CAP:
  if(configMax!=16){linkInterrupt("recovery_cap",false,true);return;}
  beginStep(RECOVERY_PROVISIONAL,PROVISIONAL);break;
 case RECOVERY_PROVISIONAL:
  if(!capFresh(CAP_REUSE_AGE_MS)||
     !expiredProvisional(provMax,provRemaining,provInhibit,provReportedConfigured)){
    linkInterrupt("recovery_provisional",false,true);return;
  }
  lease=false;directLeaseAmps=-1;verifiedLeaseAmps=-1;verifiedLeaseId="";diagnosticAmps=0;step=IDLE;
  recoveryVerifiedAt=millis();recoveryVerified=true;break;
 case CAP:
  latest().timing.configStage=millis()-armedAt;
  if(configMax!=16){failClosed("cap");return;}
  beginStep(BEFORE,PROVISIONAL);break;
 case BEFORE:
  latest().timing.provisionalStage=millis()-armedAt;
  if(const char *why=beforeBlockReason()){failClosed(why);return;}
  if(!active()){failClosed("control_inactive_before_tx");return;}
  if(!fresh()){failClosed("http_preflight_stale");return;}
  if(!encode(latest().amps,configMax,LIMIT_TEST_FRAME)){failClosed("limit_encoding_failed");return;}
  if(!capFresh(CAP_WRITE_AGE_MS-5000)){
    beginStep(CAP,CONFIG);break;
  }
  beginStep(WRITE_LIMIT,TEST_WRITE);break;
 case AFTER:
  latest().timing.txToReadback=millis()-lastWrite;
  latest().observed=provMax;latest().ttl=provRemaining;
  if(diagnosticAmps){
    enabled=false;
    const bool applied=verified(diagnosticAmps,provMax,provRemaining,provInhibit,provReportedConfigured);
    latest().state=applied?"verified":"not_applied";
    if(applied){verifiedLeaseAmps=latest().amps;verifiedLeaseId=latest().id;}
    step=IDLE;reason="trial_readback";break;
  }
  if(!verified(latest().amps,provMax,provRemaining,provInhibit,provReportedConfigured)
     ||provRemaining<57-int((millis()-lastWrite)/1000)){
   failClosed("readback");return;
  }
  verifiedLeaseAmps=latest().amps;verifiedLeaseId=latest().id;
  enabledAt=millis();latest().state="verified";step=IDLE;reason="readback_verified";break;
 case EXPIRE:
  if(!expiredProvisional(provMax,provRemaining,provInhibit,provReportedConfigured)){failClosed("expiry");return;}
  beginStep(RECHECK,CONFIG);break;
 case RECHECK:
  if(configMax!=16){failClosed("cap_after_expiry");return;}
  expiryRetried=false;
  diagnosticAmps=0;lease=false;directLeaseAmps=-1;verifiedLeaseAmps=-1;verifiedLeaseId="";step=IDLE;reason="expiry_verified";break;
 default:failClosed("unexpected");
 }
}
static void reply(int code,JsonDocument &j){
 String body;serializeJson(j,body);web.sendHeader("Cache-Control","no-store");web.send(code,"application/json",body);
}
static void message(int code,const char* msg){
 JsonDocument j;j[code>=400?"error":"status"]=msg;reply(code,j);
}
static void resultJson(JsonObject o,Result &r){
 o["request_id"]=r.id;o["status"]=r.state;o["amps"]=r.amps;
 o["age_ms"]=millis()-r.at;
 auto timing=o["latency_ms"].to<JsonObject>();
 if(r.prewriteReadRetried)timing["prewrite_read_retries"]=1;
 if(r.timing.httpPreflight>=0)timing["http_preflight"]=r.timing.httpPreflight;
 if(r.timing.configStage>=0)timing["config_read_stage"]=r.timing.configStage;
 if(r.timing.provisionalStage>=0)timing["provisional_read_stage"]=r.timing.provisionalStage;
 if(r.timing.writeWindow>=0)timing["write_window"]=r.timing.writeWindow;
 if(r.timing.queuedToTx>=0)timing["queued_to_tx"]=r.timing.queuedToTx;
 if(r.timing.txToReadback>=0)timing["tx_to_readback"]=r.timing.txToReadback;
 if(r.failure){
   o["failure_reason"]=r.failure;
   if(r.checkAge>=0)o["failure_http_check_age_ms"]=r.checkAge;
   if(r.capAge>=0)o["failure_config_age_ms"]=r.capAge;
   if(r.provisionalAge>=0)o["failure_provisional_age_ms"]=r.provisionalAge;
 }
 if(r.observed>=0){o["observed_a"]=r.observed;o["snapshot_ttl_s"]=r.ttl;}
}
static void showStatus(){
 if(!allowRead())return;
 JsonDocument j;j["api_version"]=1;j["firmware_version"]=FIRMWARE_VERSION;j["boot_id"]=boot;
 j["device_id"]=WiFi.macAddress();j["uptime_ms"]=millis();j["uart_errors"]=errors;
 j["ota_confirm_pending"]=otaPending.load();
 j["link_state"]=rs485.name();
 j["recovery_session_requires_header"]=rs485.state==LinkRecovery::HEALTHY && recoveryToken.length()!=0;
 j["last_uart_error_reason"]=rs485.lastError;
 if(rs485.lastError)j["last_uart_error_age_ms"]=millis()-rs485.errorAt;
 else j["last_uart_error_age_ms"]=nullptr;
 j["valid_frames_since_error"]=rs485.frames;
 const uint32_t quietAge=millis()-rs485.quietAt;
 j["recovery_remaining_ms"]=rs485.state==LinkRecovery::QUARANTINE && quietAge<LinkRecovery::QUIET_MS
    ? LinkRecovery::QUIET_MS-quietAge : 0;
 j["recovery_requires_ack"]=rs485.state!=LinkRecovery::HEALTHY;
 if(rs485.state==LinkRecovery::READ_ONLY)j["recovery_token"]=recoveryToken;
 if(rs485.state!=LinkRecovery::HEALTHY && lease)j["recovery_lease_age_ms"]=millis()-lastWrite;
 auto c=j["capabilities"].to<JsonObject>();
 c["fast_limit"]=true;
 c["force_reboot"]=true;
 c["direct_limit"]=true;
 c["retained_limit"]=true;
 if(retainedAmps>=6)j["retained_limit_a"]=retainedAmps;
 c["slider_recovery"]=true;
 c["reboot"]=true;c["temporary_limit"]=true;c["start_stop"]=true;c["phase_switching"]=false;
 c["lease_seconds"]=60;c["validated_amperes"].add(8);c["validated_amperes"].add(10);
 c["min_amperes"]=6;c["max_amperes"]=16;c["step_amperes"]=1;
 auto o=j["control"].to<JsonObject>();o["enabled"]=active();o["reason"]=controlReason();
 o["busy"]=step!=IDLE||probePending();
 o["fast_mode"]=fastMode&&active();
 o["direct_ready"]=!otaBlocked()&&directReady()&&
   ((step==IDLE&&!probePending())||(step==WRITE_LIMIT&&latest().direct&&!limitInFlight));
 if(lease&&directLeaseAmps>=6){
   j["last_sent_limit_a"]=directLeaseAmps;
   j["last_sent_limit_age_ms"]=millis()-lastWrite;
 }
 o["fast_ready"]=!otaBlocked()&&step==IDLE&&!probePending()&&fastFresh();
 if(verifiedLeaseAmps>=0)j["verified_lease_request_id"]=verifiedLeaseId;o["fault"]=fault;
 const bool canQueue=active()&&!otaBlocked()&&step==IDLE&&!probePending();
 const uint32_t leaseAge=millis()-lastWrite;
 o["ready"]=canQueue&&(!lease||(leaseAge>=15000&&leaseAge<45000));
 o["change_ready"]=canQueue&&lease&&leaseAge>=2000&&leaseAge<45000;
 if(configReadAt){j["installation_max_output_current_a"]=configMax;j["config_age_ms"]=millis()-configReadAt;}
 j["trial3_used"]=usedTrial[0];j["trial4_used"]=usedTrial[1];j["trial5_used"]=usedTrial[2]; j["temporary_limit_a"]=nullptr;
 if(provisionalReadAt){
   j["provisional_age_ms"]=millis()-provisionalReadAt;
   j["raw_current_a"]=provMax;
   if(lease&&!fault&&(step==IDLE||fastPreparing())&&provMax==verifiedLeaseAmps&&provRemaining>0&&millis()-lastWrite<60000&&millis()-provisionalReadAt<uint32_t(provRemaining)*1000){
     j["temporary_limit_a"]=provMax;j["estimated_remaining_s"]=provRemaining-(millis()-provisionalReadAt)/1000;
   }
 }
 if(countIds)resultJson(j["last_command"].to<JsonObject>(),history[countIds-1]);
 reply(200,j);
}
static void commandReply(int code,Result &r){
 JsonDocument j;resultJson(j.to<JsonObject>(),r);j["boot_id"]=boot;reply(code,j);
}
static void limitCommand(int trialAmps=0){
 if(!allowRead())return;
 String raw=web.arg("plain");JsonDocument j;
 if(web.header("Content-Type")!="application/json"||raw.length()>128||deserializeJson(j,raw)||!j.is<JsonObject>()||j.size()!=2||
 !j["amps"].is<int>()||!j["request_id"].is<const char*>()){message(400,"schema");return;}
 String id=j["request_id"].as<String>();int a=j["amps"];
 if(id.length()!=36){message(400,"uuid");return;}
 for(int i=0;i<36;i++)if((i==8||i==13||i==18||i==23)?id[i]!='-':!isxdigit(id[i])){message(400,"uuid");return;}
 String compact=raw;for(auto w:{" ","\r","\n","\t"})compact.replace(w,"");
 String left="\"amps\":"+String(a),right="\"request_id\":\""+id+"\"";
 if(compact!="{"+left+","+right+"}"&&compact!="{"+right+","+left+"}"){message(400,"strict_json");return;}
 id.toLowerCase();
 for(int i=0;i<countIds;i++)if(history[i].id==id){
   if(history[i].amps==a)commandReply(200,history[i]);else message(409,"id_conflict");return;
 }
 if(trialAmps){
   if(recoveryToken.length()){message(423,"trial_blocked_after_recovery");return;}
   const char *headers[]={"single-3a","single-4a","single-5a"};
   if(trialAmps<3 || trialAmps>5 || a!=trialAmps || usedTrial[trialAmps-3] || lease ||
      web.header("X-TWC-Diagnostic")!=headers[trialAmps-3]){
     message(423,"trial_blocked");return;
   }
 }else if(a<6 || a>16 || diagnosticAmps){message(422,"range_6_to_16");return;}
 if(web.header("X-TWC-Boot")!=boot||!active()||otaBlocked()||!recoveryHeader()){message(423,"disabled_or_boot");return;}
 const bool direct=web.header("X-TWC-Direct")=="1";
 const bool replace=direct && step==WRITE_LIMIT && latest().direct && !limitInFlight;
 if((probePending()||step!=IDLE)&&!replace){message(409,"busy_or_history_full");return;}
 if(!direct&&lease&&directLeaseAmps>=6){message(409,"wait_for_expiry");return;}
 const bool changing=lease&&(direct?directLeaseAmps>=6&&a!=directLeaseAmps
                                  :verifiedLeaseAmps>=0&&a!=verifiedLeaseAmps);
 const String deadlineHeader=web.header("X-TWC-Deadline");
 const bool fast=deadlineHeader.length()!=0;
 uint32_t txDeadline=0;
 uint32_t preflightDuration=0;
 if(direct&&!fast){message(400,"fast_deadline");return;}
 if(fast){
   if(trialAmps||deadlineHeader.length()>10){message(400,"fast_deadline");return;}
   for(unsigned i=0;i<deadlineHeader.length();++i)
     if(!isdigit((unsigned char)deadlineHeader[i])){message(400,"fast_deadline");return;}
   char *end=nullptr;
   const unsigned long long parsed=strtoull(deadlineHeader.c_str(),&end,10);
   if(!end||*end||parsed>UINT32_MAX){message(400,"fast_deadline");return;}
   txDeadline=parsed;
   const int32_t remaining=txDeadline-millis();
   if(remaining<=0||remaining>3000){message(409,"fast_deadline");return;}
   if(!(direct?directReady():fastFresh())){message(409,"fast_not_ready");return;}
 }
 if(lease&&millis()-lastWrite<(changing?2000:15000)){message(429,"rate");return;}
 if(lease&&millis()-lastWrite>=45000){message(409,"wait_for_expiry");return;}
 if(!fast){
   const uint32_t preflightStarted=millis();
   if(!preflight()||!active()){message(503,"vitals");return;}
   preflightDuration=millis()-preflightStarted;
 }else if(!encode(a,configMax,LIMIT_TEST_FRAME)){message(423,"limit_encoding_failed");return;}
 if(replace){latest().state="superseded";latest().failure="newer_limit";}
 retainedWrite=false;
 if(trialAmps){diagnosticAmps=trialAmps;usedTrial[trialAmps-3]=true;}
 // Keep the 64 most recent commands including the last verified limit.
 if(countIds==64){
   for(int i=1;i<64;i++)history[i-1]=history[i];
   --countIds;
 }
 history[countIds++]={id,a,"queued",-1,-1,millis()};
 if(!fast)latest().timing.httpPreflight=preflightDuration;
 latest().fast=fast;latest().direct=direct;latest().txDeadline=txDeadline;
 limitInFlight=false;
 if(fast){
   if(!replace)beginStep(WRITE_LIMIT,TEST_WRITE);
 }else if(!trialAmps && lease && capFresh(CAP_REUSE_AGE_MS))beginStep(BEFORE,PROVISIONAL);
 else beginStep(CAP,CONFIG);
 commandReply(202,latest());
}
#include "charge_api.h"

static void armControl(){
  if(!allowRead())return;
  const bool recovering=rs485.state==LinkRecovery::READ_ONLY;
  if((!recovering&&!healthy())||(recovering&&!controlPrerequisites())||
     otaBlocked()||enabled||probePending()||step!=IDLE||chargeInFlight||
     web.header("X-TWC-Boot")!=boot||!recoveryHeader()||
     (web.header("X-TWC-Diagnostic")!="supervised-charging" &&
      web.header("X-TWC-Diagnostic")!="supervised-fast")){
    message(423,"blocked");return;
  }
  if(retainedBootGuard){message(409,"wait_for_expiry");return;}
  if(lease && (!recovering || millis()-lastWrite<75000)){
    message(423,"wait_for_expiry");return;
  }
  if(!preflight()){
    enabled=false;
    if(recovering)linkInterrupt("recovery_http_preflight",false,true);
    message(503,"vitals");return;
  }
  if(recovering){
    if(rs485.stale(millis()) || !uartIdle()){
      message(409,"await_fresh_poll");return;
    }
    if(!recoveryVerified || millis()-recoveryVerifiedAt>=12000 || !capFresh(CAP_REUSE_AGE_MS)){
      recoveryVerified=false;
      beginStep(RECOVERY_CAP,CONFIG);
      message(202,"recovery_checks_queued");return;
    }
    if(!rs485.authorize(millis())){message(423,"blocked");return;}
    recoveryVerified=false;
  }
  fastMode=web.header("X-TWC-Diagnostic")=="supervised-fast";
  fastRefreshAt=millis()-3500;
  enabled=true;enabledAt=millis();reason="supervised";message(200,"armed_120s");
}

static void forceReboot(){
  if(!allowRead())return;
  if(web.header("X-TWC-Boot")!=boot){message(423,"reboot_boot_mismatch");return;}
  if(otaPending.load()||otaWriting||otaSeen||otaReboot||otaRollbackRequest||
     esp_ota_get_running_partition()!=esp_ota_get_boot_partition()){
   message(423,"reboot_ota_busy");return;
  }
  // HTTP handlers and UART TX share the Arduino loop. Once this is queued,
  // otaBlocked() prevents starting any further RS485 work before restarting.
  enabled=false;fastMode=false;
  gpio_set_level(EN_PIN,0);
  otaReboot=true;otaActionAt=millis();
  message(200,"reboot_scheduled");
}

static void routes(){
 web.on("/reboot",HTTP_POST,[]{
  if(!allowRead())return;
  if(!storageOK||otaBlocked()||probeBusy()||step!=IDLE||gpio_get_level(EN_PIN)!=0||
     esp_ota_get_running_partition()!=esp_ota_get_boot_partition()){
   web.send(409,"text/plain","Reboot unavailable during firmware or RS485 activity.\n");return;
  }
  otaReboot=true;otaActionAt=millis();
  web.send(202,"text/plain","ESP32 reboot scheduled.\n");
 });

 web.on("/api/v1/reboot",HTTP_POST,[]{
  if(!allowRead())return;
  if(web.header("X-TWC-Boot")!=boot){message(423,"reboot_boot_mismatch");return;}
  if(otaBlocked()||esp_ota_get_running_partition()!=esp_ota_get_boot_partition()){
   message(423,"reboot_ota_busy");return;
  }
  if(!ready||!storageOK||gpio_get_level(EN_PIN)!=0){
   message(423,"reboot_hardware_not_ready");return;
  }
  if(step!=IDLE||probePending()||chargeInFlight){
   message(423,"reboot_rs485_busy");return;
  }
  if(lease){
   if(!staleKnownLeaseForReboot(verifiedLeaseAmps,millis()-lastWrite,chargeInFlight)){
    message(423,"reboot_active_or_unknown_limit");return;
   }
   JsonDocument wallbox;
   if(measurements(wallbox)||!parkedForReboot(wallbox)){
    message(423,"reboot_wallbox_not_parked");return;
   }
  }
  enabled=false;fastMode=false;
  otaReboot=true;
  otaActionAt=millis();
  message(200,"reboot_scheduled");
 });
 web.on("/api/v1/reboot/force",HTTP_POST,forceReboot);
 web.on("/api/v1/charge/status",HTTP_GET,chargeStatus);
 web.on("/api/v1/charge/start",HTTP_POST,[]{chargeCommand(true);});
 web.on("/api/v1/charge/stop",HTTP_POST,[]{chargeCommand(false);});
 web.on("/api/v1/measurements",HTTP_GET,[]{
  if(!allowRead())return;
  if(probeBusy()||otaWriting||otaReboot){message(409,"busy");return;}
  JsonDocument j;
  const char *why=measurements(j);
  if(why){message(503,why);return;}
  reply(200,j);
 });
 web.on("/api/v1/status",HTTP_GET,showStatus);
 web.on("/api/v1/limit",HTTP_POST,[]{limitCommand(false);});
 web.on("/api/v1/test3",HTTP_POST,[]{limitCommand(3);});
 web.on("/api/v1/test4",HTTP_POST,[]{limitCommand(4);});
 web.on("/api/v1/test5",HTTP_POST,[]{limitCommand(5);});
 web.on("/api/v1/control/arm",HTTP_POST,armControl);
 web.on("/api/v1/control/disarm",HTTP_POST,[]{
  if(!allowRead())return;
  retainedAmps=0;enabled=false;fastMode=false;
  if(fastPreparing()){
    if(probePending())results[activeKind]=PROBE_ERROR;
    step=IDLE;
  }
  if(step==WRITE_LIMIT && latest().fast && !limitInFlight)
    finishFastWithoutTx("cancelled");
  if(rs485.state==LinkRecovery::HEALTHY && !fault)reason="disarmed";
  if(recoveryChecking()){
    if(probePending())results[activeKind]=PROBE_ERROR;
    step=IDLE;recoveryVerified=false;
  }
  if(step==CAP||step==BEFORE||(step==WRITE_LIMIT&&!limitInFlight))failClosed("cancelled");
  message(200,"disabled_not_stopped");
 });
}
