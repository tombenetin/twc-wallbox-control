// TWC RS485 Monitor v0.1.20-baseline-ota for Waveshare ESP32-S3-RS485-CAN (SKU 32154).
// Baseline 0.1.2 boot and OTA with supervised current control.
// Local Wi-Fi provisioning through USB; digest-authenticated telemetry and one-shot diagnostic reads.
#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <StreamString.h>
#include <ArduinoJson.h>
#include <WebServer.h>
#include <Preferences.h>
#include <driver/gpio.h>
#include <driver/uart.h>
#include <esp_random.h>
#include <esp_ota_ops.h>
#include <esp_timer.h>
#include <mbedtls/pk.h>
#include <mbedtls/sha256.h>
#include <atomic>
#include "link_recovery.h"
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

static constexpr gpio_num_t RX_PIN = GPIO_NUM_18;
static constexpr gpio_num_t TX_PIN = GPIO_NUM_17;
static constexpr gpio_num_t EN_PIN = GPIO_NUM_21;
static constexpr uart_port_t PORT = UART_NUM_1;
static constexpr int BAUD = 115200;
static QueueHandle_t events = nullptr;
static uint8_t bytes[512];
static size_t used = 0;
static uint32_t chunks = 0, received = 0, errors = 0, goodCrc = 0;
static uint32_t lastHeartbeat = 0, lastReconnect = 0;
static bool ready = false, wifiConfigured = false, serverRunning = false, storageOK = false;
static constexpr size_t LOG_COUNT = 24, LOG_LEN = 1700;
static char logs[LOG_COUNT][LOG_LEN];
static size_t logNext = 0, logSize = 0;
static Preferences prefs;
static WebServer web(80);
static String token, ssid, password, newSSID;
static char lineBuffer[100];
static size_t lineUsed = 0;
static bool lineOverflow = false, skipLF = false;
enum Prompt { COMMAND, WIFI_SSID, WIFI_PASSWORD };
static Prompt prompt = COMMAND;
// FC100 station 16; family 6 tags 5 and 27 (both empty reads).
static constexpr uint8_t CONFIG_READ[] = {0x10,0x64,0x04,0x32,0x02,0x2A,0x00,0x43,0x3D};
static constexpr uint8_t PROVISIONAL_READ[] = {0x10,0x64,0x05,0x32,0x03,0xDA,0x01,0x00,0x7D,0x7F};
static constexpr uint8_t METER_FIRST[] = {0x01,0x03,0x9C,0x42,0x00,0x06,0x4B,0x8C};
static constexpr uint8_t METER_SECOND[] = {0x01,0x03,0x00,0x00,0x00,0x01,0x84,0x0A};
enum ProbeState { PROBE_IDLE, PROBE_ARMED, PROBE_WAITING, PROBE_REPLY, PROBE_ERROR, PROBE_UNEXPECTED, PROBE_TIMEOUT, PROBE_NO_WINDOW, PROBE_TX_ERROR, PROBE_ECHO_ONLY };
enum ProbeKind { CONFIG=0, PROVISIONAL=1, TEST_WRITE=2, TEST_ACTIVE_READ=3, TEST_EXPIRED_READ=4, TEST_CONFIG_READ=5, CHARGE_WRITE=6 };
static ProbeKind activeKind=CONFIG;
static ProbeState results[7]={};
static uint8_t chargeFrame[]={0x10,0x64,0x09,0x32,0x07,0xBA,0x02,0x04,0x0A,0x02,0x08,0,0,0};
static uint32_t chargePreflightAt=0;
static uint8_t txMask=0;
static const char *probeBlockReason=nullptr;
static uint32_t armedAt=0,sentAt=0,lastRxAt=0,firstPollAt=0,pairEndAt=0;
static bool firstPollSeen=false,pairSeen=false;
static int configMax=-1, provMax=-1, provRemaining=-1, provInhibit=-1, provReportedConfigured=-1;
struct ProvisionalSnapshot { int amps=-1, remaining=-1, inhibit=-1, reported=-1; };
static ProvisionalSnapshot testActive, testExpired;
static int testConfigMax=-1;
static uint32_t configReadAt=0, provisionalReadAt=0, testSentAt=0;
struct Span { const uint8_t *p; size_t n; };
struct Field { uint32_t tag,wire; uint64_t value; Span body; };
static String otaStatus();
static void otaInit();
static void otaTick();
static bool otaBlocked();
static void linkInterrupt(const char *why, bool uartError, bool hard = false);
static const char *controlReason();
static LinkRecovery rs485;
static String recoveryToken;
static uint32_t recoveryVerifiedAt=0, chargeSentAt=0;
static bool limitInFlight=false;
static bool recoveryVerified=false, recoveryFirstSeen=false, chargeInFlight=false;
static uint32_t recoveryFirstAt=0;

static constexpr char FIRMWARE_VERSION[]="0.1.20-baseline-ota";
#include "control.h"
extern "C" bool verifyRollbackLater();
static const char *probeName(ProbeState p) {
  switch(p) {
    case PROBE_IDLE: return "idle";
    case PROBE_ARMED: return "armed-waiting-bus-window";
    case PROBE_WAITING: return "sent-awaiting-reply";
    case PROBE_REPLY: return "typed-reply";
    case PROBE_ERROR: return "station-error-reply";
    case PROBE_UNEXPECTED: return "unexpected-or-invalid-reply";
    case PROBE_TIMEOUT: return "reply-timeout";
    case PROBE_NO_WINDOW: return "no-safe-window-no-transmission";
    case PROBE_ECHO_ONLY: return "echo-only-not-proof";
    default: return "tx-error";
  }
}
static bool exact(const uint8_t *a,size_t n,const uint8_t *b,size_t m){return n==m && memcmp(a,b,n)==0;}
static const uint8_t *requestFrame(size_t &n) {
  if(activeKind==CONFIG||activeKind==TEST_CONFIG_READ){ n=sizeof(CONFIG_READ); return CONFIG_READ; }
  if(activeKind==TEST_WRITE){n=sizeof(LIMIT_TEST_FRAME);return LIMIT_TEST_FRAME;}
  if(activeKind==CHARGE_WRITE){n=sizeof(chargeFrame);return chargeFrame;}
  n=sizeof(PROVISIONAL_READ); return PROVISIONAL_READ;
}
// Bounded protobuf parser. Missing fields are distinct from present zero values.
static bool varint(Span b,size_t &i,uint64_t &v) {
  v=0;
  for(unsigned j=0;j<10;++j){
    if(i>=b.n)return false; uint8_t x=b.p[i++];
    if(j==9 && x>1)return false;
    v|=(uint64_t)(x&127)<<(7*j);
    if(!(x&128))return true;
  } return false;
}
static bool nextField(Span b,size_t &i,Field &f) {
  uint64_t k=0,v=0; f={};
  if(!varint(b,i,k) || !(k>>3) || (k>>3)>0x1fffffff)return false;
  f.tag=k>>3;f.wire=k&7;
  switch(f.wire){
    case 0: return varint(b,i,f.value);
    case 1: if(b.n-i<8)return false;i+=8;return true;
    case 2: if(!varint(b,i,v)||v>b.n-i)return false;f.body={b.p+i,(size_t)v};i+=(size_t)v;return true;
    case 5: if(b.n-i<4)return false;i+=4;return true;
    default:return false;
  }
}
// Return 1=present, 0=absent, -1=invalid or duplicate matching field.
static int findField(Span b,uint32_t tag,uint32_t wire,Field &out) {
  size_t i=0;int found=0;Field f;
  while(i<b.n){if(!nextField(b,i,f))return -1;if(f.tag==tag){if(found||f.wire!=wire)return -1;out=f;found=1;}}
  return found;
}
static bool getInt(Span b,uint32_t tag,int &v) {
  Field f;int r=findField(b,tag,0,f);if(r<0)return false;
  if(!r){v=-1;return true;}if(f.value>0x7fffffff)return false;v=(int)f.value;return true;
}
static bool responseBody(const uint8_t *b,size_t n,uint32_t family,uint32_t tag,Span &out) {
  if(n<7 || b[0]!=0x10 || b[1]!=0x64 || (size_t)b[2]+5!=n)return false;
  Field f,g;
  if(findField({b+3,n-5},family,2,f)!=1||findField(f.body,tag,2,g)!=1)return false;
  out=g.body;return true;
}
static bool decodeExpected(const uint8_t *b,size_t n) {
  Span body;Field f;
  if(activeKind==TEST_WRITE)return false;
  if(activeKind==CHARGE_WRITE)return responseBody(b,n,6,40,body)&&body.n==0;
  const bool config=(activeKind==CONFIG||activeKind==TEST_CONFIG_READ);
  if(!responseBody(b,n,6,config?6:28,body))return false;
  if(findField(body,1,2,f)!=1)return false;
  if(config){
    int v=-1;if(!getInt(f.body,1,v)||v<0)return false;
    if(activeKind==CONFIG){configMax=v;configReadAt=millis();}else testConfigMax=v;
    return true;
  }
  int a=-1,t=-1,inh=-1,c=-1;
  if(!getInt(f.body,1,a)||!getInt(f.body,2,t)||!getInt(f.body,3,inh)||!getInt(body,2,c)||a<0||inh>1)return false;
  if(activeKind==PROVISIONAL){provMax=a;provRemaining=t;provInhibit=inh;provReportedConfigured=c;provisionalReadAt=millis();}
  else if(activeKind==TEST_ACTIVE_READ)testActive={a,t,inh,c};
  else if(activeKind==TEST_EXPIRED_READ)testExpired={a,t,inh,c};
  else return false;
  return true;
}
static uint16_t modbusCrc(const uint8_t *data, size_t n) {
  uint16_t crc = 0xffff;
  for (size_t i = 0; i < n; ++i) {
    crc ^= data[i];
    for (unsigned j = 0; j < 8; ++j)
      crc = (crc & 1) ? (crc >> 1) ^ 0xa001 : crc >> 1;
  }
  return crc;
}
static void dump(const char *reason) {
  if (!used) return;
  ++chunks;
  const bool valid = used >= 4 && modbusCrc(bytes, used) == 0;
  const uint32_t now = millis();
  if(rs485.silent(now) && !otaBlocked())linkInterrupt("poll_silence",false);
  const bool first = valid && exact(bytes, used, METER_FIRST, sizeof(METER_FIRST));
  const bool second = valid && exact(bytes, used, METER_SECOND, sizeof(METER_SECOND));
  if (valid) ++goodCrc;
  if (!valid) linkInterrupt("crc", true);
  else if (!first && !second &&
           !(results[activeKind]==PROBE_WAITING && bytes[0]==0x10 && now-sentAt<=1000))
    linkInterrupt("unexpected_frame", true, true);

  // Observe full poll pairs independently of the transmit window. HTTP service
  // can invalidate that window even while passive reception continues.
  if (first || second) {
    const bool paired = second && recoveryFirstSeen &&
        now-recoveryFirstAt>=20 && now-recoveryFirstAt<=120;
    if (rs485.collecting() && !paired &&
        ((first && recoveryFirstSeen) || second))
      linkInterrupt("poll_sequence", false);
    rs485.observeMeter(now);
    recoveryFirstSeen=first;
    if (first) recoveryFirstAt=now;
    if (paired) {
      const auto previous=rs485.state;
      rs485.observePair(now);
      if (previous==LinkRecovery::QUARANTINE && rs485.state==LinkRecovery::READ_ONLY) {
        char nonce[33];
        snprintf(nonce,sizeof(nonce),"%08lx%08lx%08lx%08lx",
                 (unsigned long)esp_random(),(unsigned long)esp_random(),
                 (unsigned long)esp_random(),(unsigned long)esp_random());
        recoveryToken=nonce;
        results[CONFIG]=results[PROVISIONAL]=PROBE_IDLE;
      }
    }
  }
  lastRxAt = now;
  if (now-quietSince>150 && first) {
    firstPollAt=now; firstPollSeen=true; pairSeen=false;
  } else if (second && firstPollSeen && now-firstPollAt>=20 && now-firstPollAt<=120) {
    pairEndAt=now; pairSeen=true; firstPollSeen=false;
  } else {
    firstPollSeen=false; pairSeen=false;
  }
  if(results[activeKind]==PROBE_WAITING && valid && bytes[0]==0x10 && now-sentAt<=1000){
    size_t n=0;const uint8_t *req=requestFrame(n);
    if(activeKind==TEST_WRITE && exact(bytes,used,req,n)){
      // The station may echo the write, or the transceiver may hear its own TX.
      // Neither proves the limit was applied. Only a separate 6/28 readback does.
      results[activeKind]=PROBE_ECHO_ONLY;
    } else if(!exact(bytes,used,req,n)){
      Span ignored;
      if(decodeExpected(bytes,used))results[activeKind]=PROBE_REPLY;
      else if((used==5&&bytes[1]==0xE4)||responseBody(bytes,used,4,1,ignored))results[activeKind]=PROBE_ERROR;
      else results[activeKind]=PROBE_UNEXPECTED;
      if (results[activeKind]==PROBE_ERROR || results[activeKind]==PROBE_UNEXPECTED)
        linkInterrupt("unexpected_reply", true, true);
    }
  }
  char *out = logs[logNext];
  int offset = snprintf(out, LOG_LEN, "[%lu ms] RX chunk #%lu len=%u CRC=%s (%s):",
                (unsigned long)millis(), (unsigned long)chunks, (unsigned)used, valid ? "OK" : "not-valid", reason);
  // Raw configuration replies can contain SSIDs and other private identifiers.
  // Only print the two known meter requests; other frames are summarized without payload.
  if(exact(bytes,used,METER_FIRST,sizeof(METER_FIRST))||exact(bytes,used,METER_SECOND,sizeof(METER_SECOND))) {
    for(size_t i=0;i<used && offset>0 && (size_t)offset+4<LOG_LEN;++i)
      offset+=snprintf(out+offset,LOG_LEN-offset," %02X",bytes[i]);
  } else if(offset>0 && (size_t)offset<LOG_LEN) snprintf(out+offset,LOG_LEN-offset," (payload withheld)");
  if (Serial) Serial.println(out);
  logNext = (logNext + 1) % LOG_COUNT;
  if (logSize < LOG_COUNT) ++logSize;
  used = 0;
}
static bool probePending(){return results[activeKind]==PROBE_ARMED||results[activeKind]==PROBE_WAITING;}

static bool probeBusy(){return enabled||lease||step!=IDLE||probePending()||chargeInFlight;}
static bool uartIdle() {
  size_t buffered=0;
  return !used && uxQueueMessagesWaiting(events)==0 &&
      uart_get_buffered_data_len(PORT,&buffered)==ESP_OK && buffered==0;
}

static bool reserveBusWindow(uint32_t now) {
  if(results[activeKind]!=PROBE_ARMED || otaBlocked() || fault ||
     !rs485.readsAllowed() || WiFi.status()!=WL_CONNECTED || now-armedAt>=10000)
    return false;
  return (firstPollSeen && now-firstPollAt<=120) ||
      (pairSeen && now-pairEndAt<=450 && lastRxAt==pairEndAt);
}

static void probeTick() {
  ProbeState &state=results[activeKind];const uint32_t now=millis();
  if(state==PROBE_WAITING){if(now-sentAt>=1000)state=PROBE_TIMEOUT;return;}
  if(state!=PROBE_ARMED)return;
  if(now-armedAt>=10000){state=PROBE_NO_WINDOW;return;}
  const uint8_t bit=1u<<(unsigned)activeKind;
  if(!ready||!storageOK||!rs485.readsAllowed()||fault||gpio_get_level(EN_PIN)!=0||
     WiFi.status()!=WL_CONNECTED||!pairSeen||(int32_t)(pairEndAt-armedAt)<0||
     now-pairEndAt<160||now-pairEndAt>450||lastRxAt!=pairEndAt||!uartIdle())return;
  if(rs485.state==LinkRecovery::READ_ONLY && activeKind!=CONFIG && activeKind!=PROVISIONAL)return;
  size_t n=0; const uint8_t *req=requestFrame(n);
  if(modbusCrc(req,n)!=0){
    probeBlockReason="request_crc_invalid";state=PROBE_TX_ERROR;return;
  }
  // Re-check the original write guards at transmission time.
  if(activeKind==TEST_WRITE){
    probeBlockReason=writeBlockReason();
    if(probeBlockReason){state=PROBE_TX_ERROR;return;}
  }
  if(activeKind==CHARGE_WRITE && (!healthy() || otaBlocked() ||
       !chargePreflightAt || now-chargePreflightAt>=10000)){
    state=PROBE_TX_ERROR;return;
  }
  // The Arduino loop owns RX state, HTTP handlers, OTA and TX. The UART
  // ISR can still enqueue input, so recheck immediately around direction setup.
  if (!uartIdle()) return;
  if (gpio_set_level(EN_PIN,1)!=ESP_OK || gpio_get_level(EN_PIN)!=1) {
    gpio_set_level(EN_PIN,0);
    linkInterrupt("tx_direction", true, true);
    return;
  }
  delayMicroseconds(10);
  if (!uartIdle()) {
    if(gpio_set_level(EN_PIN,0)!=ESP_OK || gpio_get_level(EN_PIN)!=0)
      linkInterrupt("rx_direction", true, true);
    pairSeen=false;
    return;
  }
  if(activeKind==TEST_WRITE && latest().fast && (int32_t)(millis()-latest().txDeadline)>=0){
    if(gpio_set_level(EN_PIN,0)!=ESP_OK || gpio_get_level(EN_PIN)!=0){
      linkInterrupt("rx_direction",true,true);return;
    }
    probeBlockReason="fast_deadline";state=PROBE_TX_ERROR;return;
  }
  txMask|=bit;pairSeen=false;state=PROBE_WAITING;sentAt=millis();
  if(activeKind==TEST_WRITE){
    limitInFlight=true;testSentAt=sentAt;
    auto &result=latest();
    result.state="sent_unverified";
    result.timing.writeWindow=sentAt-armedAt;
    result.timing.queuedToTx=sentAt-result.at;
  }
  if(activeKind==CHARGE_WRITE){chargeInFlight=true;chargeSentAt=sentAt;}
  int written=uart_write_bytes(PORT,reinterpret_cast<const char*>(req),n);
  esp_err_t tx=uart_wait_tx_done(PORT,pdMS_TO_TICKS(30));
  if(gpio_set_level(EN_PIN,0)!=ESP_OK || gpio_get_level(EN_PIN)!=0)
    linkInterrupt("rx_direction", true, true);
  else if(written!=(int)n||tx!=ESP_OK)
    linkInterrupt("uart_tx", true, true);
  else if(activeKind==TEST_WRITE && latest().direct){
    latest().state="sent";
    retainedAmps=latest().amps;
    lastWrite=testSentAt;lease=true;directLeaseAmps=latest().amps;expiryRetried=false;
    verifiedLeaseAmps=-1;verifiedLeaseId="";
    enabledAt=millis();reason="limit_sent";
  }
  if(Serial && activeKind==CHARGE_WRITE)Serial.println("Charge command attempted; check contactor and current.");
  else if(Serial && activeKind==TEST_WRITE && latest().direct)Serial.println("Direct limit TX finished; application not verified.");
  else if(Serial)Serial.println(activeKind==TEST_WRITE?"One bounded temporary-limit test attempted; readback required.":"One fixed diagnostic read transmitted; driver returned to receive mode.");
}
static void armInternal(ProbeKind k){
  probeBlockReason=nullptr;
  activeKind=k;armedAt=millis();results[k]=PROBE_ARMED;firstPollSeen=false;pairSeen=false;
}
static bool check(esp_err_t result, const char *what) {
  if (result == ESP_OK) return true;
  Serial.printf("ERROR %s: %s\n", what, esp_err_to_name(result));
  return false;
}
static String statusText() {
  String s;
  s.reserve(480);
  s += "TWC-RS485-MONITOR v"; s += FIRMWARE_VERSION; s += " | SUPERVISED SLIDER\n";
  s += "build=helianthus-slider-fast\nbaud=115200 format=8N1\nready="; s += ready ? "1" : "0";
  s += " EN="; s += gpio_get_level(EN_PIN);
  s += "\nuptime_ms="; s += millis();
  s += "\nbytes="; s += received;
  s += "\nchunks="; s += chunks;
  s += "\ncrc_ok="; s += goodCrc;
  s += "\nerrors="; s += errors;
  s += "\nlink_state="; s += rs485.name();
  s += "\nlast_uart_error_reason="; s += rs485.lastError ? rs485.lastError : "none";
  s += "\nlast_uart_error_age_ms=";
  s += rs485.lastError ? String(millis()-rs485.errorAt) : "null";
  s += "\nvalid_frames_since_error="; s += rs485.frames;
  s += "\nrecovery_requires_ack="; s += rs485.state!=LinkRecovery::HEALTHY ? "1" : "0";
  const uint32_t quietAge=millis()-rs485.quietAt;
  s += "\nrecovery_remaining_ms=";
  s += rs485.state==LinkRecovery::QUARANTINE && quietAge<LinkRecovery::QUIET_MS
      ? LinkRecovery::QUIET_MS-quietAge : 0;
  s += "\ncontrol_reason="; s += controlReason();
  s += "\nwifi="; s += WiFi.status() == WL_CONNECTED ? "connected" : (wifiConfigured ? "disconnected" : "not-configured");
  if (WiFi.status() == WL_CONNECTED) {
    s += "\nip="; s += WiFi.localIP().toString();
    s += "\nrssi_dbm="; s += WiFi.RSSI();
  }
  s += "\nwifi_sleep="; s += WiFi.getSleep() ? "on" : "off";
  s += "\nconfig_probe=";s+=probeName(results[CONFIG]);
  s += "\nprovisional_probe=";s+=probeName(results[PROVISIONAL]);
  s += "\nconfig_sent=";s+=(txMask&1)?"1":"0";
  s += "\nprovisional_sent=";s+=(txMask&2)?"1":"0";
  if(results[CONFIG]==PROBE_REPLY){s+="\ninstallation_max_output_current_a=";s+=configMax;}
  if(results[PROVISIONAL]==PROBE_REPLY){
    s+="\nprovisional_current_a=";s+=provMax;
    s+="\nprovisional_timeout_s=";if(provRemaining<0)s+="absent";else s+=provRemaining;
    s+="\nprovisional_inhibit=";if(provInhibit<0)s+="absent";else s+=provInhibit;
    s+="\nprovisional_reported_configured_a=";if(provReportedConfigured<0)s+="absent";else s+=provReportedConfigured;
  }
  s += otaStatus();
  s += "\n";
  return s;
}
static bool allowRead() {
  if (!token.length()) { web.send(503, "text/plain", "Monitor not configured"); return false; }
  if (web.header("Authorization").startsWith("Digest ") && web.authenticate("monitor", token.c_str())) return true;
  web.requestAuthentication(DIGEST_AUTH, "TWC Monitor", "Authentication required");
  return false;
}

// Each installation supplies its own OTA verification key.
#include "ota_public_key.local.h"
static std::atomic<bool> otaPending{false};
static bool otaRollbackError=false;
static bool pendingReconnectDone=false;
static uint32_t pendingStart=0;
static bool otaAuthenticated=false, otaWriting=false, otaComplete=false, otaSeen=false;
static bool otaHashInit=false, otaReboot=false, otaRollbackRequest=false;
static uint32_t otaActionAt=0;
static esp_ota_handle_t otaHandle=0;
static const esp_partition_t *otaTarget=nullptr;
static size_t otaExpectedSize=0,otaWritten=0;
static uint8_t otaExpectedHash[32];
static mbedtls_sha256_context otaHash;
static String otaResult="idle";
// Override Arduino's weak default that would otherwise confirm an image before setup().
extern "C" bool verifyRollbackLater() { return true; }
static void otaInit() {
  const esp_partition_t *run=esp_ota_get_running_partition();esp_ota_img_states_t state;
  if(esp_ota_get_state_partition(run,&state)==ESP_OK && state==ESP_OTA_IMG_PENDING_VERIFY){
    otaPending.store(true);
    pendingStart=millis();
  }
}
static const char *otaImageState(const esp_partition_t *p) {
  esp_ota_img_states_t x;if(!p||esp_ota_get_state_partition(p,&x)!=ESP_OK)return "unreported";
  switch(x){case ESP_OTA_IMG_NEW:return "new";case ESP_OTA_IMG_PENDING_VERIFY:return "pending_verify";case ESP_OTA_IMG_VALID:return "valid";case ESP_OTA_IMG_INVALID:return "invalid";case ESP_OTA_IMG_ABORTED:return "aborted";default:return "undefined";}
}
static int nibble(char ch){if(ch>='0'&&ch<='9')return ch-'0';if(ch>='a'&&ch<='f')return ch-'a'+10;if(ch>='A'&&ch<='F')return ch-'A'+10;return -1;}
static bool unhex(const String &s,uint8_t *o,size_t cap,size_t &n){
  if(s.length()%2||s.length()/2>cap||!s.length())return false;n=s.length()/2;
  for(size_t i=0;i<n;++i){int a=nibble(s[2*i]),b=nibble(s[2*i+1]);if(a<0||b<0)return false;o[i]=(a<<4)|b;}return true;
}
static bool signedHash(const String &sha,const String &sig){
  size_t hn=0,sn=0;uint8_t der[80];
  if(!unhex(sha,otaExpectedHash,32,hn)||hn!=32||!unhex(sig,der,sizeof(der),sn))return false;
  mbedtls_pk_context pk;mbedtls_pk_init(&pk);
  int result=mbedtls_pk_parse_public_key(&pk,(const unsigned char*)OTA_PUBLIC_KEY,sizeof(OTA_PUBLIC_KEY));
  if(!result)result=mbedtls_pk_verify(&pk,MBEDTLS_MD_SHA256,otaExpectedHash,32,der,sn);
  mbedtls_pk_free(&pk);return result==0;
}
static void otaAbort(const char *reason) {
  if(otaWriting){esp_ota_abort(otaHandle);otaWriting=false;}
  if(otaHashInit){mbedtls_sha256_free(&otaHash);otaHashInit=false;}
  otaResult=reason;otaComplete=false;
}
static bool validSize(const String &s,size_t &out){
  if(!s.length()||s.length()>8)return false;out=0;
  for(size_t i=0;i<s.length();++i){char c=s[i];if(c<'0'||c>'9')return false;out=out*10+(c-'0');}
  return out>=1024;
}
#include "reboot_guard.h"
static bool otaVehicleOK(){
  const String mode=web.header("X-TWC-Diagnostic");
  if(mode!="vehicle-unplugged" && mode!="vehicle-connected-idle")return false;
  JsonDocument j;
  return !measurements(j) && parkedForUpdate(j,mode=="vehicle-connected-idle");
}
static void otaUpload(){
  HTTPUpload &u=web.upload();
  if(u.status==UPLOAD_FILE_START){
    // Reject more than one file in a request; never overwrite running slot.
    if(otaSeen){otaAbort("multiple-file-upload-rejected");return;}
    otaSeen=true;otaAuthenticated=token.length() && web.header("Authorization").startsWith("Digest ") && web.authenticate("monitor",token.c_str());
    if(!otaAuthenticated){otaAbort("authentication-required");return;}
    if(otaPending.load()||otaReboot||otaRollbackRequest||probeBusy()||!ready||gpio_get_level(EN_PIN)!=0||!otaVehicleOK()){
      otaAbort("OTA precondition-failed");return;
    }
    if(u.name!="firmware"||!validSize(web.header("X-Firmware-Size"),otaExpectedSize)||!signedHash(web.header("X-Firmware-SHA256"),web.header("X-Firmware-Signature"))){otaAbort("size-or-signature-invalid");return;}
    otaTarget=esp_ota_get_next_update_partition(nullptr);const esp_partition_t *run=esp_ota_get_running_partition();
    if(!otaTarget||!run||otaTarget->address==run->address||otaExpectedSize>otaTarget->size){otaAbort("no-valid-inactive-slot");return;}
    if(esp_ota_begin(otaTarget,otaExpectedSize,&otaHandle)!=ESP_OK){otaAbort("esp_ota_begin failed");return;}
    otaWriting=true;otaWritten=0;mbedtls_sha256_init(&otaHash);otaHashInit=true;
    if(mbedtls_sha256_starts(&otaHash,0)!=0){otaAbort("hash-init-failed");return;}
    otaResult="writing-inactive-slot";
  } else if(u.status==UPLOAD_FILE_WRITE && otaWriting){
    if(u.currentSize>otaExpectedSize-otaWritten||mbedtls_sha256_update(&otaHash,u.buf,u.currentSize)!=0||esp_ota_write(otaHandle,u.buf,u.currentSize)!=ESP_OK){otaAbort("write-or-size-error");return;}
    otaWritten+=u.currentSize;
  } else if(u.status==UPLOAD_FILE_END && otaWriting){
    uint8_t actual[32];
    if(otaWritten!=otaExpectedSize||mbedtls_sha256_finish(&otaHash,actual)!=0||memcmp(actual,otaExpectedHash,32)!=0){otaAbort("size-or-sha256-mismatch");return;}
    mbedtls_sha256_free(&otaHash);otaHashInit=false;
    esp_err_t end=esp_ota_end(otaHandle);otaWriting=false;
    if(end!=ESP_OK){otaAbort("image-validation-failed");return;}
    // Only the final authenticated handler selects the new slot, after all multipart data was parsed.
    otaComplete=true;otaResult="verified-inactive-image";
  } else if(u.status==UPLOAD_FILE_ABORTED){otaAbort("upload-aborted");otaSeen=false;otaAuthenticated=false;}
}
static void otaFinalize(){
  const bool auth=otaAuthenticated;otaSeen=false;otaAuthenticated=false;
  if(!auth){otaAbort("authentication-required");web.requestAuthentication(DIGEST_AUTH,"TWC Monitor","Authentication required");return;}
  if(!otaComplete||otaWriting||!otaTarget){String reason=otaResult;otaAbort(reason.c_str());web.send(400,"text/plain","OTA rejected: "+otaResult);return;}
  if(!otaVehicleOK()){otaAbort("vehicle-state-changed");web.send(409,"text/plain","Vehicle state changed");return;}
  if(esp_ota_set_boot_partition(otaTarget)!=ESP_OK){otaAbort("set-boot-partition-failed");web.send(500,"text/plain",otaResult);return;}
  otaComplete=false;otaResult="verified; reboot to new pending image";otaReboot=true;otaActionAt=millis();
  web.send(200,"text/plain","Signed image verified; rebooting. Verify before confirmation. Reset before confirmation restores the previous slot.\n");
}
static void otaConfirm(){
  if(!allowRead())return;
  if(!otaVehicleOK()||!ready||!storageOK||WiFi.status()!=WL_CONNECTED||gpio_get_level(EN_PIN)!=0||!otaPending.load()){web.send(409,"text/plain","Confirmation precondition failed or no pending firmware");return;}
  if(esp_ota_mark_app_valid_cancel_rollback()!=ESP_OK){
    web.send(500,"text/plain","Confirmation failed; still pending");return;
  }
  otaPending.store(false);
  otaResult="confirmed";web.send(200,"text/plain","New image confirmed; previous image remains in other slot.\n");
}
static void otaRollback(){
  if(!allowRead())return;
  if(!otaVehicleOK()||otaWriting||probeBusy()||otaReboot||!esp_ota_check_rollback_is_possible()){web.send(409,"text/plain","Rollback unavailable or precondition failed");return;}
  otaPending.store(false);otaRollbackRequest=true;otaActionAt=millis();
  web.send(200,"text/plain","Rollback scheduled.\n");
}
static void otaTick(){
  if((otaReboot||otaRollbackRequest)&&millis()-otaActionAt>750){
    if(otaReboot)esp_restart();
    otaRollbackRequest=false;
    esp_err_t r=esp_ota_mark_app_invalid_rollback_and_reboot();
    otaRollbackError=true;otaResult="rollback-failed: "+String(esp_err_to_name(r));
  }
}
static String otaStatus(){
  const esp_partition_t *run=esp_ota_get_running_partition();const esp_partition_t *next=esp_ota_get_next_update_partition(nullptr);
  String s="\nota_slot=";s+=run?run->label:"unknown";s+="\nota_state=";s+=otaImageState(run);
  s+="\nota_inactive_slot=";s+=next?next->label:"unknown";s+="\nota_rollback_possible=";s+=esp_ota_check_rollback_is_possible()?"1":"0";
  s+="\nota_confirm_pending=";s+=otaPending.load()?"1":"0";
  s+="\nota_confirm_policy=manual_no_timeout";
  s+="\nota_result=";s+=otaResult;return s;
}

static bool otaBlocked(){return otaPending.load()||otaWriting||otaReboot||otaRollbackRequest||otaRollbackError;}

static void armProbe(ProbeKind k){
  if(!allowRead())return;
  if(web.header("X-TWC-Diagnostic")!="vehicle-unplugged"){
    web.send(400,"text/plain","Manual confirmation required: disconnect EV; X-TWC-Diagnostic: vehicle-unplugged");return;
  }
  if(!ready||!storageOK||!rs485.readsAllowed()||fault||otaBlocked()||
     (rs485.state==LinkRecovery::READ_ONLY ? (step!=IDLE||probePending()) : probeBusy())||
     results[k]!=PROBE_IDLE){web.send(409,"text/plain","Other request active or this probe already used this boot; no repeat.");return;}
  if(rs485.state==LinkRecovery::READ_ONLY) {
    JsonDocument j;
    if(measurements(j)||!parkedForUpdate(j,false)||j["current_alerts"].size()!=0) {
      web.send(409,"text/plain","Recovery diagnostic requires verified unplugged and idle wallbox.");
      return;
    }
  }
  armInternal(k);
  web.send(202,"text/plain","One diagnostic read armed; use / after 12 seconds. No automatic retries.");
}

#include "api.h"
static void setupWeb(){
  static const char *keys[]={"X-TWC-Diagnostic","X-Firmware-Size","X-Firmware-SHA256","X-Firmware-Signature","X-TWC-Boot","X-TWC-Request-ID","X-TWC-Recovery","X-TWC-Deadline","X-TWC-Direct","Content-Type"};web.collectHeaders(keys,sizeof(keys)/sizeof(keys[0]));
  web.on("/ota/upload",HTTP_POST,otaFinalize,otaUpload);
  web.on("/ota/confirm",HTTP_POST,otaConfirm);
  web.on("/ota/rollback",HTTP_POST,otaRollback);
  web.on("/probe/config",HTTP_POST,[]{armProbe(CONFIG);});
  web.on("/probe/provisional",HTTP_POST,[]{armProbe(PROVISIONAL);});
 routes();
  web.on("/", HTTP_GET, []() {
    if (!allowRead()) return;
    web.sendHeader("Cache-Control", "no-store");
    web.send(200, "text/plain; charset=utf-8", statusText() + "\nRecent RS485 chunks: /log\n");
  });
  web.on("/log", HTTP_GET, []() {
    if (!allowRead()) return;
    String response = statusText();
    response.reserve(512 + logSize * LOG_LEN);
    response += "\nMost recent RX chunks (oldest first):\n";
    if (!logSize) response += "No data received yet.\n";
    for (size_t i = 0; i < logSize; ++i) {
      response += logs[(logNext + LOG_COUNT - logSize + i) % LOG_COUNT];
      response += '\n';
    }
    web.sendHeader("Cache-Control", "no-store");
    web.send(200, "text/plain; charset=utf-8", response);
  });
  web.onNotFound([]() { web.send(404,"text/plain","Not found"); });
}
static void connectWifi() {
  if (!ssid.length() || !token.length()) return;
  if (serverRunning) { web.stop(); serverRunning = false; }
  wifiConfigured = true;
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(false);
  WiFi.begin(ssid.c_str(), password.c_str());
  lastReconnect = millis();
  Serial.println("Connecting to 2.4 GHz Wi-Fi...");
}
static void wifiTick() {
  if (!wifiConfigured) return;
  if(otaPending.load() && !pendingReconnectDone && millis()-pendingStart>45000 &&
     !otaWriting && !otaSeen && !otaReboot && !otaRollbackRequest){
    pendingReconnectDone=true;
    if(serverRunning){web.stop();serverRunning=false;}
    WiFi.reconnect();
    lastReconnect=millis();
    return;
  }
  if (WiFi.status() == WL_CONNECTED) {
    if (!serverRunning) {
      web.begin(); serverRunning = true;
      if (Serial) { Serial.print("Monitor HTTP ready at http://"); Serial.println(WiFi.localIP()); Serial.println("User: monitor | USB command 'token' displays password (keep private)."); }
    }
    const uint32_t httpStartedAt = millis();
    web.handleClient();
    if (millis() - httpStartedAt > 10) {
      firstPollSeen = false;
      pairSeen = false;
      quietSince = millis();
    }
    // Parsing/handlers run synchronously. An unfinished request must never leave OTA locked.
    if(otaSeen){otaAbort("multipart-request-incomplete");otaSeen=false;otaAuthenticated=false;}
  } else {
    if (serverRunning) { web.stop(); serverRunning = false; }
    if (millis() - lastReconnect >= 30000) { lastReconnect = millis(); WiFi.reconnect(); }
  }
}
static bool makeToken() {
  if (token.length() == 32) return true;
  if (!storageOK) return false;
  // Wi-Fi radio supplies the hardware RNG with entropy; create the token only after enabling the radio.
  WiFi.persistent(false); WiFi.mode(WIFI_STA);
  uint8_t r[16]; esp_fill_random(r, sizeof(r));
  char encoded[33];
  for (unsigned i = 0; i < sizeof(r); ++i) snprintf(encoded + i * 2, 3, "%02x", r[i]);
  if (prefs.putString("http_token", encoded) != 32) { WiFi.mode(WIFI_OFF); return false; }
  token = encoded;
  return true;
}
static void help() {
  Serial.println("USB commands: wifi (configure), status, token (show monitor password), help");
  Serial.println("Wi-Fi credentials stay on this ESP32; do not paste them into chat.");
}
static void handleLine(const char *line) {
  if (prompt == WIFI_SSID) {
    if (!strlen(line) || strlen(line) > 32) { Serial.println("SSID must have 1-32 bytes. Type again:"); return; }
    newSSID = line; prompt = WIFI_PASSWORD;
    Serial.println("Enter Wi-Fi password (8-63 bytes, not echoed by device):");
    return;
  }
  if (prompt == WIFI_PASSWORD) {
    const size_t n = strlen(line);
    if (n < 8 || n > 63) { Serial.println("Use an 8-63 byte WPA/WPA2 password; type again:"); return; }
    prompt = COMMAND;
    if (!storageOK || !makeToken()) { Serial.println("ERROR: could not initialize credential storage. No web service started."); return; }
    if (prefs.putString("ssid", newSSID) != newSSID.length() || prefs.putString("pass", line) != n) {
      Serial.println("ERROR: could not save Wi-Fi credentials."); return;
    }
    ssid = newSSID; password = line; newSSID = "";
    connectWifi(); return;
  }
  if (!strcmp(line,"wifi")) { prompt = WIFI_SSID; Serial.println("Enter Wi-Fi SSID (2.4 GHz):"); }
  else if (!strcmp(line,"status")) Serial.print(statusText());
  else if (!strcmp(line,"token")) {
    if (token.length()) { Serial.print("Private HTTP password: "); Serial.println(token); }
    else Serial.println("No HTTP password yet; configure Wi-Fi first.");
  } else if (!strcmp(line,"help") || *line) help();
}
static void usbTick() {
  while (Serial.available()) {
    const int c = Serial.read();
    if (c == '\n' && skipLF) { skipLF = false; continue; }
    skipLF = false;
    if (c == '\r' || c == '\n') {
      skipLF = c == '\r'; lineBuffer[lineUsed] = '\0';
      if (lineOverflow) Serial.println("Input too long; try again.");
      else handleLine(lineBuffer);
      memset(lineBuffer, 0, sizeof(lineBuffer)); lineUsed = 0; lineOverflow = false;
    } else if (c == 8 || c == 127) {
      if (lineUsed) lineBuffer[--lineUsed] = 0;
    } else if (c >= 32 && c <= 255) {
      if (lineUsed + 1 < sizeof(lineBuffer)) lineBuffer[lineUsed++] = (char)c;
      else lineOverflow = true;
    }
  }
}
void setup() {
  // Receive-only at boot. Only explicit diagnostics plus the bounded test readback sequence may transmit.
  const esp_err_t directionLatch=gpio_set_level(EN_PIN,0);
  const esp_err_t directionMode=gpio_set_direction(EN_PIN,GPIO_MODE_INPUT_OUTPUT);
  if(directionLatch!=ESP_OK || directionMode!=ESP_OK || gpio_get_level(EN_PIN)!=0)
    linkInterrupt("rx_direction",true,true);
  gpio_set_level(TX_PIN, 1);
  gpio_set_direction(TX_PIN, GPIO_MODE_OUTPUT);
  otaInit();
  WiFi.setHostname("twc-rs485-monitor");
  Serial.begin(115200);
  Serial.setTxTimeoutMs(20);
  uart_config_t cfg = {};
  cfg.baud_rate = BAUD;
  cfg.data_bits = UART_DATA_8_BITS;
  cfg.parity = UART_PARITY_DISABLE;
  cfg.stop_bits = UART_STOP_BITS_1;
  cfg.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
  cfg.source_clk = UART_SCLK_DEFAULT;
  ready = check(uart_param_config(PORT, &cfg), "uart_param_config") &&
          check(uart_set_pin(PORT, TX_PIN, RX_PIN, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE), "uart_set_pin") &&
          check(uart_driver_install(PORT, 4096, 0, 64, &events, 0), "uart_driver_install") &&
          check(uart_set_rx_timeout(PORT, 4), "uart_set_rx_timeout");
  storageOK = prefs.begin("twcmon", false);
  if (storageOK) {
    const auto savedLimit=prefs.getUChar("retained_a",0);
    if(savedLimit>=6 && savedLimit<=16){
      retainedAmps=savedLimit;
      retainedBootAt=millis();
      retainedBootGuard=true;
    }
    token = prefs.getString("http_token", "");
    ssid = prefs.getString("ssid", "");
    password = prefs.getString("pass", "");
  }
  boot=String(esp_random(),HEX)+String(esp_random(),HEX);
  setupWeb();
  if (storageOK && ssid.length() && password.length() >= 8 && token.length() == 32) connectWifi();
  Serial.print("TWC-RS485-MONITOR v"); Serial.println(FIRMWARE_VERSION); help();
}
void loop() {
  if (ready) {
    uart_event_t event;
    // Process already queued RX errors before promoting a completed read/write.
    bool receivedEvent=xQueueReceive(events,&event,pdMS_TO_TICKS(5))==pdTRUE;
    if(!receivedEvent)dump("queue-idle");
    for(unsigned i=0;i<64 && receivedEvent;++i) {
      if (event.type == UART_DATA) {
        size_t remaining = event.size;
        while (remaining) {
          if (used == sizeof(bytes)) dump("buffer-full");
          size_t want = min(remaining, sizeof(bytes) - used);
          int n = uart_read_bytes(PORT, bytes + used, want, pdMS_TO_TICKS(20));
          if (n <= 0) { linkInterrupt("short_read",true); used=0; break; }
          used += n; received += n; remaining -= n;
        }
        if (event.timeout_flag) dump("idle");
      } else if (event.type == UART_FIFO_OVF || event.type == UART_BUFFER_FULL) {
        linkInterrupt("overflow",true); used=0;
        uart_flush_input(PORT); xQueueReset(events);
      } else if (event.type == UART_FRAME_ERR || event.type == UART_PARITY_ERR || event.type == UART_BREAK) {
        linkInterrupt(event.type==UART_FRAME_ERR?"frame":event.type==UART_PARITY_ERR?"parity":"break",true);
        used=0;
      }
      if(i+1<64)receivedEvent=xQueueReceive(events,&event,0)==pdTRUE;
    }
  } else delay(5);
  usbTick();
  if(ready && !otaBlocked()){
    if(gpio_get_level(EN_PIN)!=0 && rs485.state!=LinkRecovery::BLOCKED)
      linkInterrupt("rx_direction",true,true);
    if(rs485.silent(millis()))linkInterrupt("poll_silence",false);
    if(uartIdle()){
      advance();
      if(step==IDLE && probePending() && (!rs485.readsAllowed()||fault))results[activeKind]=PROBE_ERROR;
      probeTick();
    }
  }
  // HTTP handlers can invalidate a quiet window when they run for >10 ms.
  // Let an already armed probe use its existing window before serving HTTP.
  // Finish a committed restart before accepting another HTTP request.
  otaTick();
  static int storedLimit=-1;
  if(storageOK && !otaBlocked() && !reserveBusWindow(millis()) && uartIdle()){
    if(storedLimit<0)storedLimit=prefs.getUChar("retained_a",0);
    if(storedLimit!=retainedAmps && prefs.putUChar("retained_a",retainedAmps)==1)
      storedLimit=retainedAmps;
  }
  if(!otaReboot && !otaRollbackRequest && !reserveBusWindow(millis()))wifiTick();
  if (millis() - lastHeartbeat >= 5000) {
    lastHeartbeat = millis();
    if (Serial && prompt == COMMAND) {
      Serial.printf("[%lu ms] DIAGNOSTIC | ready=%d EN=%d | bytes=%lu chunks=%lu errors=%lu | wifi=%s\n",
        (unsigned long)millis(), ready, gpio_get_level(EN_PIN), (unsigned long)received,
        (unsigned long)chunks, (unsigned long)errors, WiFi.status() == WL_CONNECTED ? "connected" : (wifiConfigured ? "disconnected" : "not-configured"));
      if (WiFi.status() == WL_CONNECTED) Serial.printf("IP=%s RSSI=%d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    }
  }
}
