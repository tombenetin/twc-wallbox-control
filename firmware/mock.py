from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory
i=Path('twc/twc.ino').read_text()
c=Path('twc/control.h').read_text()
a=Path('twc/api.h').read_text()
def seg(x,s,e):return x[x.index(s):x.index(e,x.index(s))]+'\n'
src=r'''
#include "twc/policy.h"
#include "twc/link_recovery.h"
#include <ArduinoJson.h>
#include <cassert>
#include <string>
#include <cstdio>
#include <cstring>
#include <algorithm>
#include <atomic>
#include <vector>
using String=std::string;
static uint32_t clockMs=1000;
uint32_t millis(){return clockMs;}
uint32_t esp_random(){return ++clockMs;}
int tx=0,en=0,queued=0;
bool queueOnEnable=false, txFailure=false;
constexpr int WL_CONNECTED=1,EN_PIN=0,ESP_OK=0,PORT=0,events=0;
struct {bool connected=true;int status(){return connected;}String macAddress(){return "simulated";}}WiFi;
struct {operator bool(){return false;}void println(const char*){}}Serial;
int gpio_get_level(int){return en;}
int gpio_set_level(int,int n){en=n;if(n&&queueOnEnable)queued=1;return 0;}
int uxQueueMessagesWaiting(int){return queued;}
int uart_get_buffered_data_len(int,size_t*p){*p=0;return 0;}
void delayMicroseconds(int){}
int uart_write_bytes(int,const char*,int n){tx++;return txFailure?-1:n;}
using esp_err_t=int;
int uart_wait_tx_done(int,int){return 0;}
int pdMS_TO_TICKS(int n){return n;}
bool auth=true,pending=false,vitals=true,closed=true;
std::atomic<bool> otaPending{false};
bool otaWriting=false,otaSeen=false,otaReboot=false,otaRollbackRequest=false;
uint32_t otaActionAt=0;
int esp_ota_get_running_partition(){return 1;}
int esp_ota_get_boot_partition(){return 1;}
const char *measurements(JsonDocument &j){
 j["vehicle_connected"]=true;j["contactor_closed"]=closed;j["current_alerts"].to<JsonArray>();
 for(auto k:{"currentA_a","currentB_a","currentC_a"})j[k]=closed?8.0:0.0;
 return vitals?nullptr:"offline";
}
bool otaBlocked(){return pending || otaPending.load();}
bool allowRead(){return auth;}
bool preflight(){return vitals;}
struct {
 int code=0;String body,data,requestId,recovery,deadline,directHeader,diagnostic="single-3a";
 String arg(String){return data;}
 String header(String k){if(k=="X-TWC-Direct")return directHeader;if(k=="X-TWC-Deadline")return deadline;if(k=="X-TWC-Recovery")return recovery;if(k=="X-TWC-Diagnostic")return diagnostic;if(k=="X-TWC-Request-ID")return requestId;return k=="Content-Type"?"application/json":"abc";}
 void sendHeader(String,String){}
 void send(int n,String,String b){code=n;body=b;}
}web;
'''
src+=seg(i,'static uint8_t bytes','static Preferences')+seg(i,'static constexpr uint8_t CONFIG_READ','static String otaStatus')+seg(i,'static void linkInterrupt','#include "control.h"')
src+=seg(c,'enum Step','static bool readBox')+seg(i,'static const char *probeName','static bool check(')
src+=seg(a,'static void beginStep','static void commandReply')+seg(a,'static void commandReply','#include "charge_api.h"')+Path('twc/charge_api.h').read_text()+seg(a,'static void armControl','static void routes')
src=src.replace('String(a)','std::to_string(a)').replace('compact.replace(w,"");','compact.erase(std::remove(compact.begin(),compact.end(),w[0]),compact.end());').replace('id.toLowerCase();','').replace('j["request_id"].as<String>()','j["request_id"].as<std::string>()')
src+=r'''
void pair(unsigned delay=1800){
 clockMs+=delay;
 memcpy(bytes,METER_FIRST,8);used=8;dump("first");clockMs+=50;
 memcpy(bytes,METER_SECOND,8);used=8;dump("second");clockMs+=180;
}
void window(){
 pair();advance();probeTick();assert(!en);
}
void passiveFor(uint32_t duration){
 uint32_t start=clockMs;
 while(clockMs-start+2000<=duration)pair(1770);
 clockMs=start+duration;
}
void badCrc(){
 memset(bytes,0,8);used=8;dump("idle");
}
void typedReply(bool config, uint8_t amps, bool timed=false, bool inhibit=false){
 std::vector<uint8_t> inner={0x08,amps};
 if(timed)inner.insert(inner.end(),{0x10,35});
 if(inhibit)inner.insert(inner.end(),{0x18,1});
 std::vector<uint8_t> fields={0x0a,uint8_t(inner.size())};
 fields.insert(fields.end(),inner.begin(),inner.end());
 if(!config)fields.insert(fields.end(),{0x10,32});
 std::vector<uint8_t> tagged=config?std::vector<uint8_t>{0x32}:std::vector<uint8_t>{0xe2,0x01};
 tagged.push_back(uint8_t(fields.size()));
 tagged.insert(tagged.end(),fields.begin(),fields.end());
 std::vector<uint8_t> frame={0x10,0x64,uint8_t(tagged.size()+2),0x32,uint8_t(tagged.size())};
 frame.insert(frame.end(),tagged.begin(),tagged.end());
 const uint16_t crc=modbusCrc(frame.data(),frame.size());
 frame.push_back(crc&255);frame.push_back(crc>>8);
 memcpy(bytes,frame.data(),frame.size());used=frame.size();dump("typed-reply");
 assert(results[activeKind]==PROBE_REPLY);
 advance();
}

int main(int argc,char **argv){
 ready=storageOK=true;boot="abc";String scenario=argv[1];
 String id="12345678-1234-1234-1234-123456789012";
 auto post=[&](String n){web.data="{\"request_id\":\""+id+"\",\"amps\":"+n+"}";web.code=0;limitCommand();return web.code;};
 auth=false;assert(post("8")==0&&!tx);auth=true;
 assert(post("8")==423);
 enabled=true;enabledAt=checkedAt=clockMs;
 pending=true;assert(post("8")==423);pending=false;
 for(auto n:{"true","8.0","null","\"8\"","8,\"amps\":10"})assert(post(n)==400);
 assert(post("3")==422);assert(post("0")==422&&post("17")==422&&post("5")==422&&!tx);
 if(scenario=="auto_expiry" || scenario=="auto_expiry_bad"){
  clockMs+=76000;lastWrite=clockMs-76000;lease=true;verifiedLeaseAmps=12;verifiedLeaseId="known";
  rs485.interrupt(clockMs-31000,"crc",true,false);
  for(unsigned i=0;i<16;++i)rs485.observePair(clockMs-30000+2000*i);
  enabled=false;
  advance();assert(step==RECOVERY_CAP && !tx);
  window();typedReply(true,16);
  window();typedReply(false,scenario=="auto_expiry_bad"?12:32,scenario=="auto_expiry_bad");
  assert(tx==2 && !enabled && !limitInFlight);
  if(scenario=="auto_expiry_bad"){
    assert(fault&&lease&&rs485.state==LinkRecovery::BLOCKED);return 0;
  }
  assert(!fault&&!lease&&recoveryVerified&&rs485.state==LinkRecovery::READ_ONLY);
  assert(post("8")==423 && tx==2);
  return 0;
 }
 if(scenario=="expiry_no_window" || scenario=="expiry_no_window_twice"){
  clockMs+=76000;lastWrite=clockMs-76000;lease=true;directLeaseAmps=15;
  enabled=false;rs485.observeMeter(clockMs);advance();assert(step==EXPIRE);
  clockMs+=10001;rs485.observeMeter(clockMs);probeTick();advance();
  assert(!fault&&lease&&expiryRetried&&step==IDLE&&!tx);
  advance();assert(step==IDLE);
  clockMs+=4000;rs485.observeMeter(clockMs);advance();assert(step==EXPIRE);
  if(scenario=="expiry_no_window_twice"){
    clockMs+=10001;rs485.observeMeter(clockMs);probeTick();advance();
    assert(!fault&&lease&&expiryRetried&&step==IDLE&&!tx);
    assert(post("8")==423 && !tx);
    clockMs+=3999;advance();assert(step==IDLE&&!tx);
    ++clockMs;rs485.observeMeter(clockMs);advance();assert(step==EXPIRE);
    window();typedReply(false,32);assert(step==RECHECK && tx==1);
    clockMs+=10001;rs485.observeMeter(clockMs);probeTick();advance();
    assert(!fault&&lease&&expiryRetried&&step==IDLE&&tx==1);
    clockMs+=4000;rs485.observeMeter(clockMs);advance();assert(step==EXPIRE);
    window();typedReply(false,32);assert(step==RECHECK);
    window();typedReply(true,16);
    assert(!fault&&!lease&&!expiryRetried&&step==IDLE&&tx==3&&!limitInFlight);
    web.diagnostic="supervised-fast";
    armControl();assert(web.code==200 && active());
    checkedAt=clockMs; // The mock preflight omits the HTTP timestamp side effect.
    web.directHeader="1";web.deadline=std::to_string(clockMs+3000);
    assert(post("8")==202 && tx==3);
    window();assert(tx==4 && LIMIT_TEST_FRAME[11]==8 && String(latest().state)=="sent");
    return 0;
  }
  window();typedReply(false,32);assert(step==RECHECK);
  window();typedReply(true,16);
  assert(!fault&&!lease&&!expiryRetried&&step==IDLE&&tx==2&&!limitInFlight);
  return 0;
 }
 if(scenario=="retained_boot"){
  enabled=false;retainedAmps=9;retainedBootGuard=true;retainedBootAt=clockMs;
  clockMs+=RETAINED_BOOT_WAIT_MS-1;rs485.observeMeter(clockMs);
  advance();assert(retainedBootGuard && !enabled && !tx);
  web.diagnostic="supervised-fast";
  armControl();assert(web.code==409 && !enabled);
  ++clockMs;checkedAt=clockMs;
  advance();assert(!retainedBootGuard && step==FAST_CAP && !tx);
  window();typedReply(true,16);
  window();typedReply(false,32);
  clockMs+=RETAINED_RETRY_MS;rs485.observeMeter(clockMs);
  advance();assert(retainedWrite && step==WRITE_LIMIT && tx==2);
  window();assert(tx==3 && LIMIT_TEST_FRAME[11]==9 && String(latest().state)=="sent");
  return 0;
 }
 if(scenario=="retained_limit"){
  fastMode=true;fastRefreshAt=clockMs;configMax=16;configReadAt=clockMs;
  provMax=32;provRemaining=-1;provReportedConfigured=32;provisionalReadAt=clockMs;
  web.directHeader="1";web.deadline=std::to_string(clockMs+3000);
  assert(post("8")==202);
  window();assert(results[activeKind]==PROBE_WAITING);memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
  assert(retainedAmps==8 && tx==1 && step==IDLE);
  clockMs=lastWrite+RETAINED_RENEW_MS;
  rs485.observeMeter(clockMs);checkedAt=configReadAt=clockMs;
  advance();assert(retainedWrite&&step==WRITE_LIMIT&&tx==1);
  window();assert(results[activeKind]==PROBE_WAITING);memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
  assert(!retainedWrite&&step==IDLE&&tx==2&&LIMIT_TEST_FRAME[11]==8);
  assert(history[countIds-1].id==id && String(history[countIds-1].state)=="sent");
  clockMs=lastWrite+RETAINED_RENEW_MS;
  rs485.observeMeter(clockMs);checkedAt=configReadAt=clockMs;
  advance();assert(retainedWrite&&step==WRITE_LIMIT&&tx==2);
  id[0]='2';web.deadline=std::to_string(clockMs+3000);
  assert(post("10")==202 && !retainedWrite && tx==2);
  window();assert(results[activeKind]==PROBE_WAITING);memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
  assert(retainedAmps==10 && tx==3 && LIMIT_TEST_FRAME[11]==10);
  linkInterrupt("test_fault",true,true);
  assert(!retainedAmps&&fault&&!enabled);
  return 0;
 }
 if(scenario=="direct_latest"){
  fastMode=true;fastRefreshAt=clockMs;configMax=16;configReadAt=clockMs;
  provMax=32;provRemaining=-1;provReportedConfigured=32;provisionalReadAt=clockMs;
  web.directHeader="1";web.deadline=std::to_string(clockMs+3000);
  assert(post("8")==202 && !tx);
  id[0]='2';
  assert(post("10")==202 && !tx && String(history[0].state)=="superseded");
  window();assert(tx==1 && LIMIT_TEST_FRAME[11]==10 && String(latest().state)=="sent");
  memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
  assert(step==IDLE && lease && directLeaseAmps==10 && !fault);
  assert(verifiedLeaseAmps<0 && tx==1 && !probePending());
  return 0;
 }
 if(scenario=="fast_prepare"){
  fastMode=true;fastRefreshAt=clockMs-3500;
  advance();assert(step==FAST_CAP && !tx);
  window();typedReply(true,16);assert(step==FAST_BEFORE);
  window();typedReply(false,32);
  assert(step==IDLE && fastFresh() && tx==2 && !limitInFlight && countIds==0);
  return 0;
 }
 if(scenario=="fast_write" || scenario=="fast_expired" || scenario=="fast_not_ready"){
  fastMode=true;fastRefreshAt=clockMs;
  configMax=16;configReadAt=clockMs;
  provMax=32;provRemaining=-1;provReportedConfigured=32;provisionalReadAt=clockMs;
  web.deadline=std::to_string(clockMs+3000);
  if(scenario=="fast_not_ready"){
    provisionalReadAt=0;assert(post("8")==409 && !tx && step==IDLE);return 0;
  }
  assert(post("8")==202 && step==WRITE_LIMIT && latest().fast && !tx);
  if(scenario=="fast_expired"){
    clockMs+=3000;advance();probeTick();
    assert(!tx && !fault && String(latest().state)=="expired_before_tx" && step==IDLE);
    assert(post("8")==200 && !tx);return 0;
  }
  window();assert(tx==1 && step==WRITE_LIMIT && limitInFlight);
  assert(latest().timing.queuedToTx>0 && latest().timing.queuedToTx<3000);
  memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();window();
  provMax=8;provRemaining=58;provisionalReadAt=millis();results[PROVISIONAL]=PROBE_REPLY;advance();
  assert(!fault && verifiedLeaseAmps==8 && String(latest().state)=="verified");
  passiveFor(3000);checkedAt=clockMs;
  id[0]='2';web.deadline=std::to_string(clockMs+1500);
  assert(post("10")==202 && step==WRITE_LIMIT);
  clockMs+=1500;advance();
  showStatus();JsonDocument status;assert(!deserializeJson(status,web.body));
  assert(status["temporary_limit_a"]==8 && verifiedLeaseAmps==8 && tx==2);
  return 0;
 }
 if(scenario=="http_bus_priority"){
  assert(!reserveBusWindow(clockMs));
  armInternal(CONFIG);
  assert(!reserveBusWindow(clockMs));
  clockMs+=1800;
  memcpy(bytes,METER_FIRST,8);used=8;dump("first");
  assert(reserveBusWindow(clockMs));
  clockMs+=50;
  memcpy(bytes,METER_SECOND,8);used=8;dump("second");
  assert(reserveBusWindow(clockMs));
  clockMs+=159;probeTick();
  assert(tx==0 && reserveBusWindow(clockMs));
  clockMs+=1;probeTick();
  assert(tx==1 && !en && !reserveBusWindow(clockMs));
  armInternal(CONFIG);pairSeen=true;pairEndAt=lastRxAt=clockMs;
  pending=true;assert(!reserveBusWindow(clockMs));pending=false;
  clockMs+=451;probeTick();
  assert(tx==1 && !reserveBusWindow(clockMs));
  return 0;
 }
 if(scenario=="meter_without_pair"){
  pair();
  for(unsigned i=0;i<5;++i){
   clockMs+=1800;
   memcpy(bytes,METER_FIRST,8);used=8;dump("first-only");
   assert(healthy() && !pairSeen && errors==0);
  }
  assert(rs485.stale(clockMs) && !rs485.silent(clockMs));
  armInternal(CONFIG);clockMs+=180;probeTick();assert(!tx);
  clockMs+=5200;assert(rs485.silent(clockMs) && !healthy());
  return 0;
 }
 if(scenario=="force_reboot"){
  fault=true;lease=true;chargeInFlight=true;step=AFTER;en=1;
  auth=false;web.code=0;forceReboot();assert(!otaReboot && !web.code);
  auth=true;boot="wrong";forceReboot();assert(web.code==423 && !otaReboot);
  boot="abc";otaWriting=true;forceReboot();assert(web.code==423 && !otaReboot);
  otaWriting=false;otaPending.store(true);forceReboot();assert(web.code==423 && !otaReboot);
  otaPending.store(false);forceReboot();
  assert(web.code==200 && otaReboot && !enabled && !en && !tx);
  return 0;
 }
 if(scenario=="ota_status"){
  otaPending.store(true);showStatus();
  JsonDocument status;assert(!deserializeJson(status,web.body));
  assert(status["ota_confirm_pending"]==true && status["control"]["reason"]=="ota_pending"
         && status["control"]["ready"]==false && post("8")==423 && !tx);
  return 0;
 }
 if(scenario=="gates"){
  LinkRecovery shortTime, fewFrames, silent;
  shortTime.interrupt(0xfffffff0,"crc",true,false);
  for(unsigned n=1;n<=10;n++)shortTime.observePair(0xfffffff0u+2000*n);
  assert(shortTime.frames==20 && !shortTime.readsAllowed());
  for(unsigned n=11;n<=15;n++)shortTime.observePair(0xfffffff0u+2000*n);
  assert(shortTime.state==LinkRecovery::READ_ONLY && shortTime.authorize(0xfffffff0u+30001));
  fewFrames.interrupt(1000,"crc",true,false);
  for(unsigned n=1;n<=7;n++)fewFrames.observePair(1000+4500*n);
  assert(fewFrames.frames==14 && !fewFrames.readsAllowed());
  silent.interrupt(0,"crc",true,false);
  silent.observePair(2000);silent.observePair(32000);
  assert(silent.frames==2 && !silent.readsAllowed() && silent.stale(38000));
  return 0;
 }
 if(scenario=="recover" || scenario=="cap_bad" || scenario=="inhibit" ||
    scenario=="active_provisional" || scenario=="identity" || scenario=="read_timeout" ||
    scenario=="known_lease" || scenario=="repeat" || scenario=="poll_gap" ||
    scenario=="unexpected" || scenario=="storage" || scenario=="wifi" ||
    scenario=="ota_pending" || scenario=="poll_order" || scenario=="no_rx"){
  if(scenario=="known_lease"){lastWrite=clockMs;lease=true;}
  if(scenario=="unexpected"){
    // Valid CRC for a frame outside the expected poll and request/response traffic.
    uint8_t unknown[4]={2,3,0,0};
    uint16_t crc=modbusCrc(unknown,2);unknown[2]=crc;unknown[3]=crc>>8;
    memcpy(bytes,unknown,4);used=4;dump("unexpected");
    assert(fault&&rs485.state==LinkRecovery::BLOCKED&&errors==1&&!tx);return 0;
  }
  badCrc();
  assert(errors==1 && !enabled && !healthy() && !fault && !tx);
  web.diagnostic="supervised-charging";armControl();assert(web.code==423);
  if(scenario=="no_rx"){
    clockMs+=60000;probeTick();assert(!rs485.readsAllowed() && !tx);return 0;
  }
  passiveFor(20000);
  assert(rs485.frames==20 && rs485.state==LinkRecovery::QUARANTINE);
  if(scenario=="repeat"){
    linkInterrupt("frame",true);passiveFor(32000);
    assert(rs485.state==LinkRecovery::READ_ONLY);
    linkInterrupt("parity",true);passiveFor(32000);
    assert(fault && errors==3 && !tx && rs485.state==LinkRecovery::BLOCKED);return 0;
  }
  if(scenario=="poll_gap"){
    clockMs+=6000;window();
    assert(rs485.frames==2 && !rs485.readsAllowed() && errors==1 && !tx);return 0;
  }
  if(scenario=="poll_order"){
    memcpy(bytes,METER_SECOND,8);used=8;dump("out-of-order");
    passiveFor(14000);assert(!rs485.readsAllowed() && errors==1 && !tx);return 0;
  }
  passiveFor(12000);
  assert(rs485.state==LinkRecovery::READ_ONLY && errors==1 && !active());
  showStatus();assert(web.code==200);
  JsonDocument status;assert(!deserializeJson(status,web.body));
  assert(status["api_version"]==1 && status["uart_errors"]==1 &&
         status["control"]["ready"]==false && status["recovery_requires_ack"]==true &&
         status["link_state"]=="read_only_recovery");
  armControl();assert(web.code==423);web.recovery=recoveryToken;
  if(scenario=="known_lease"){
    armControl();assert(web.code==423&&lease&&!tx);passiveFor(46000);
  }
  if(scenario=="identity")vitals=false;
  if(scenario=="storage")storageOK=false;
  if(scenario=="wifi")WiFi.connected=false;
  if(scenario=="ota_pending")pending=true;
  armControl();
  if(scenario=="storage" || scenario=="wifi" || scenario=="ota_pending"){assert(web.code==423&&!tx);return 0;}
  if(scenario=="identity"){assert(web.code==503&&fault&&!tx);return 0;}
  assert(web.code==202 && step==RECOVERY_CAP && !tx);
  if(scenario=="read_timeout"){
    window();clockMs+=1010;probeTick();advance();
    assert(fault && rs485.state==LinkRecovery::BLOCKED && tx==1);return 0;
  }
  window();typedReply(true,scenario=="cap_bad"?32:16);
  if(scenario=="cap_bad"){assert(fault && tx==1);return 0;}
  assert(step==RECOVERY_PROVISIONAL && !active());
  window();typedReply(false,scenario=="active_provisional"?8:32,
                      scenario=="active_provisional",scenario=="inhibit");
  if(scenario=="inhibit" || scenario=="active_provisional"){
    assert(fault && !active() && tx==2);return 0;
  }
  assert(!lease && !active() && tx==2 && post("8")==423);
  web.recovery="old";armControl();assert(web.code==423);
  web.recovery=recoveryToken;armControl();assert(web.code==200 && active() && errors==1);
  web.recovery="";assert(post("8")==423 && tx==2);
  web.recovery=recoveryToken;assert(post("8")==202 && tx==2);
  badCrc();assert(post("8")==200 && tx==2 && countIds==1 && !active());
  return 0;
 }
 if(scenario=="charge" || scenario=="charge_error"){
  web.requestId=id;
  chargeCommand(true);assert(web.code==503&&!tx);
  chargeCommand(false);assert(web.code==202);
  chargeCommand(false);assert(web.code==409&&!tx);
  window();assert(tx==1&&chargeFrame[11]==2&&modbusCrc(chargeFrame,sizeof(chargeFrame))==0);
  if(scenario=="charge_error"){
   linkInterrupt("break",true);assert(fault&&chargeInFlight&&tx==1&&!en);
   assert(String(controlReason())=="charge_write_unknown");return 0;
  }
  uint8_t ack[]={0x10,0x64,0x05,0x32,0x03,0xC2,0x02,0,0,0};
  uint16_t crc=modbusCrc(ack,sizeof(ack)-2);
  ack[8]=crc&255;ack[9]=crc>>8;
  memcpy(bytes,ack,sizeof(ack));used=sizeof(ack);dump("ack");
  assert(results[CHARGE_WRITE]==PROBE_REPLY&&!probePending());advance();
  closed=false;web.requestId[0]='2';
  chargeCommand(true);assert(web.code==202);
  window();assert(tx==2&&chargeFrame[11]==1&&modbusCrc(chargeFrame,sizeof(chargeFrame))==0);
  clockMs+=1001;probeTick();assert(results[CHARGE_WRITE]==PROBE_TIMEOUT&&tx==2);
  return 0;
 }
 if(scenario=="longrun"){
  int fastCount=0, fullCount=0;
  for(int n=0;n<150;n++){
    int current=6+(n/2)%11;
    id.replace(0,8,std::to_string(10000000+n));checkedAt=clockMs;
    const int before=tx;
    const bool expectFast=lease && capFresh(CAP_REUSE_AGE_MS);
    assert(post(std::to_string(current))==202);
    assert(step==(expectFast?BEFORE:CAP));
    if(step==CAP){
      ++fullCount;
      window();configMax=16;configReadAt=millis();results[CONFIG]=PROBE_REPLY;advance();
    }else{
      ++fastCount;
    }
    window();if(!n){provMax=32;provRemaining=-1;}else provRemaining=60-(clockMs-lastWrite)/1000;
    provReportedConfigured=32;provisionalReadAt=millis();results[PROVISIONAL]=PROBE_REPLY;advance();
    window();assert(tx==before+(expectFast?2:3) && LIMIT_TEST_FRAME[11]==current);
    memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
    assert(step==AFTER && String(latest().state)=="sent_unverified");
    window();
    provMax=current;provRemaining=58;results[PROVISIONAL]=PROBE_REPLY;advance();
    assert(enabled && String(latest().state)=="verified");
    passiveFor(current==6&&n==0?16880:((n%2)==0?16880:2000));
  }
  assert(countIds==64 && fullCount>0 && fastCount>0);
  fprintf(stderr,"cache hits=%d full reads=%d\n",fastCount,fullCount);
  return 0;
 }
 if(scenario=="trial3" || scenario=="trial4" || scenario=="trial5"){
  int amps=scenario.back()-'0';
  String value=std::to_string(amps);
  post(value);web.diagnostic="invalid";limitCommand(amps);assert(web.code==423);
  web.diagnostic="single-"+value+"a";limitCommand(amps);
  assert(web.code==202 && usedTrial[amps-3] && diagnosticAmps==amps);
  id[0]='2';post(value);limitCommand(amps);assert(web.code==423);
  window();configMax=16;configReadAt=millis();results[CONFIG]=PROBE_REPLY;advance();
  window();provMax=32;provRemaining=-1;provReportedConfigured=32;provisionalReadAt=millis();results[PROVISIONAL]=PROBE_REPLY;advance();
  window();assert(tx==3 && LIMIT_TEST_FRAME[11]==amps && modbusCrc(LIMIT_TEST_FRAME,16)==0);
  memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();window();
  provMax=amps==3?6:amps;provRemaining=56;results[PROVISIONAL]=PROBE_REPLY;advance();
  assert(!enabled && String(latest().state)==(amps==3?"not_applied":"verified"));
  enabled=true;enabledAt=clockMs;
  int other=amps==5?4:5;
  post(std::to_string(other));web.diagnostic="single-"+std::to_string(other)+"a";
  limitCommand(other);assert(web.code==423 && !usedTrial[other-3]);
  passiveFor(76000);advance();assert(step==EXPIRE);
  provMax=32;provRemaining=-1;results[PROVISIONAL]=PROBE_REPLY;advance();assert(step==RECHECK);
  results[CONFIG]=PROBE_REPLY;advance();assert(!lease&&!fault&&!diagnosticAmps&&step==IDLE);
  enabledAt=checkedAt=clockMs;
  limitCommand(other);assert(web.code==202 && usedTrial[other-3]);
  return 0;
 }
 if(scenario=="vitals"){vitals=false;assert(post("8")==503&&!tx);return 0;}
 if(scenario=="wrap"){clockMs=enabledAt=checkedAt=0xfffff000;}
 assert(post("8")==202&&post("8")==200&&post("10")==409&&countIds==1&&!tx);
 id[0]='2';assert(post("8")==409);
 if(scenario=="window"){clockMs+=10001;probeTick();advance();assert(fault&&!tx);return 0;}
 if(scenario=="cap_retry" || scenario=="cap_retry_exhausted" ||
    scenario=="before_retry" || scenario=="retry_stale"){
   window();assert(tx==1 && step==CAP);
   if(scenario=="before_retry"){
     typedReply(true,16);window();assert(tx==2 && step==BEFORE);
   }
   const int reads=tx;
   if(scenario=="retry_stale")checkedAt=clockMs-12000;
   clockMs+=1001;probeTick();advance();
   if(scenario=="retry_stale"){
     assert(fault && tx==reads && !latest().prewriteReadRetried && !limitInFlight);
     return 0;
   }
   assert(!fault && probePending() && latest().prewriteReadRetried && !limitInFlight);
   window();assert(tx==reads+1);
   if(scenario=="cap_retry_exhausted"){
     clockMs+=1001;probeTick();advance();
     assert(fault && tx==reads+1 && !limitInFlight);
     return 0;
   }
   if(scenario=="cap_retry"){
     typedReply(true,16);window();assert(step==BEFORE && !limitInFlight);
   }
   typedReply(false,32);window();
   assert(limitInFlight && step==WRITE_LIMIT && !fault);
   memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();window();
   assert(step==AFTER);
   provMax=8;provRemaining=58;results[PROVISIONAL]=PROBE_REPLY;advance();
   assert(!fault && String(latest().state)=="verified");
   return 0;
 }
 if(scenario=="uart"){badCrc();window();assert(!fault&&errors==1&&!tx&&step==IDLE&&!enabled);return 0;}
 window();assert(tx==1);
 configMax=16;configReadAt=millis();results[CONFIG]=PROBE_REPLY;advance();
 window();assert(tx==2);
 provMax=32;provRemaining=-1;provReportedConfigured=32;provisionalReadAt=millis();results[PROVISIONAL]=PROBE_REPLY;advance();
 if(scenario=="stale")checkedAt=clockMs-11000;
 if(scenario=="stale_config")configReadAt=clockMs-34000;
 if(scenario=="stale_provisional"){passiveFor(6000);checkedAt=clockMs;}
 if(scenario=="gate_race"){
   queueOnEnable=true;window();assert(queued&&!en&&tx==2&&!limitInFlight);
   queued=0;queueOnEnable=false;linkInterrupt("short_read",true);
   assert(step==IDLE&&tx==2&&!lease&&!fault);return 0;
 }
 if(scenario=="tx_error")txFailure=true;
 window();
 if(scenario=="tx_error" || scenario=="write_error"){
   if(scenario=="write_error")badCrc();
   assert(fault&&lease&&!en&&String(latest().state)=="unknown"&&tx==3);
   passiveFor(76000);advance();assert(step==IDLE&&tx==3&&lease);return 0;
 }
 if(scenario=="stale" || scenario=="stale_provisional" || scenario=="stale_config"){
   advance();assert(fault&&tx==2&&!limitInFlight);
   const char *expected=scenario=="stale"?"http_preflight_stale":
       scenario=="stale_config"?"installation_read_stale":"provisional_read_stale";
   assert(String(reason)==expected && String(latest().failure)==expected);
   showStatus();
   JsonDocument status;assert(!deserializeJson(status,web.body));
   assert(status["last_command"]["failure_reason"]==expected);
   assert(status["last_command"]["failure_http_check_age_ms"].is<int>());
   return 0;
 }
 assert(tx==3);memcpy(bytes,LIMIT_TEST_FRAME,16);used=16;dump("echo");advance();
 assert(step==AFTER&&String(latest().state)=="sent_unverified");
 window();assert(tx==4);
 if(scenario=="lost"){clockMs+=1010;probeTick();advance();assert(fault&&String(latest().state)=="unknown"&&tx==4);return 0;}
 provMax=8;provRemaining=56;results[PROVISIONAL]=PROBE_REPLY;advance();assert(String(latest().state)=="verified");
 showStatus();
 JsonDocument status;assert(!deserializeJson(status,web.body));
 auto timing=status["last_command"]["latency_ms"];
 assert(timing["http_preflight"]==0 && timing["config_read_stage"].as<int>()>0 &&
        timing["provisional_read_stage"].as<int>()>0 && timing["write_window"].as<int>()>0 &&
        timing["queued_to_tx"].as<int>()>timing["write_window"].as<int>() &&
        timing["tx_to_readback"].as<int>()>0);
 assert(post("8")==429);passiveFor(76000);advance();assert(step==EXPIRE);
 provMax=32;provRemaining=-1;results[PROVISIONAL]=PROBE_REPLY;advance();assert(step==RECHECK);
 results[CONFIG]=PROBE_REPLY;advance();assert(!lease&&!fault&&step==IDLE);
 uint8_t bad[]={10,2,8,1};int v;assert(!getInt({bad,4},1,v));
 assert(!decodeExpected(CONFIG_READ,5));assert(!modbusCrc(CONFIG_READ,sizeof(CONFIG_READ)));
}
'''
with TemporaryDirectory(prefix="twc017-test-") as directory:
    p=Path(directory)/"mock.cpp"
    binary=Path(directory)/"mock"
    p.write_text(src)
    sp.run(["g++","-std=c++17","-I.","-I"+str(Path.home()/"Arduino/libraries/ArduinoJson/src"),
            str(p),"-o",str(binary)],check=True)
    for scenario in (
        "charge charge_error longrun trial3 trial4 trial5 normal wrap lost window stale stale_config stale_provisional cap_retry cap_retry_exhausted before_retry retry_stale uart vitals "
        "gates recover cap_bad inhibit active_provisional identity read_timeout known_lease repeat "
        "poll_gap poll_order no_rx unexpected storage wifi ota_pending ota_status meter_without_pair force_reboot http_bus_priority auto_expiry auto_expiry_bad expiry_no_window expiry_no_window_twice retained_boot retained_limit direct_latest fast_prepare fast_write fast_expired fast_not_ready gate_race "
        "tx_error write_error readback_error"
    ).split():
        sp.run([str(binary),scenario],check=True)
        print(scenario,"OK",flush=True)
