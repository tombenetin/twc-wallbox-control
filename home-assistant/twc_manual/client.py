from threading import Lock
import hashlib, secrets, re, http.client, json
from urllib.request import parse_http_list, parse_keqv_list
USER="monitor"
REALM="TWC Monitor"
ESP_DIGEST_LOCK=Lock()
def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def challenge(value):
    if not value or not value.lower().startswith("digest "):
        raise ValueError("ESP did not return a Digest authentication challenge")
    fields = parse_keqv_list(parse_http_list(value[7:]))
    if (fields.get("realm") != REALM or
            fields.get("algorithm", "MD5").upper() != "MD5" or
            "auth" not in fields.get("qop", "").split(",")):
        raise ValueError("Unexpected Digest realm, algorithm or qop")
    for field in ("nonce", "opaque"):
        if not re.fullmatch(r"[a-zA-Z0-9._~+/-]+", fields.get(field, "")):
            raise ValueError(f"Invalid Digest {field}")
    return fields


def authorization(fields, password, method, uri, nc):
    nonce = fields["nonce"]
    cnonce = secrets.token_hex(16)
    count = f"{nc:08x}"
    a1 = md5(f"{USER}:{REALM}:{password}")
    a2 = md5(f"{method}:{uri}")
    response = md5(f"{a1}:{nonce}:{count}:{cnonce}:auth:{a2}")
    return (f'Digest username="{USER}", realm="{REALM}", nonce="{nonce}", '
            f'uri="{uri}", response="{response}", opaque="{fields["opaque"]}", '
            f'qop=auth, nc={count}, cnonce="{cnonce}", algorithm=MD5')

ESP="192.0.2.207"
BOX="192.0.2.140"
def fetch(host,path,method="GET",headers=None,data=None):
    con=http.client.HTTPConnection(host,timeout=7)
    try:
        con.request(method,path,body=data,headers={"Connection":"close", **(headers or {})})
        r=con.getresponse()
        return r.status,r.getheader("WWW-Authenticate"),b"" if r.status==401 else r.read(8192)
    finally:
        con.close()

def require(ok,msg):
    if not ok: raise ValueError(msg)

def check_box(allow_idle=False):
    code,_,body=fetch(BOX,"/api/1/vitals")
    require(code==200,"Wallbox nedostupný")
    j=json.loads(body)
    require(j["current_alerts"] == [], "Alarm wallboxu")
    if allow_idle and j["contactor_closed"] is False:
        return None
    require(j["vehicle_connected"] is True and j["contactor_closed"] is True,
            "Skontroluj nabíjanie a alarmy")
    for k in ("currentA_a","currentB_a","currentC_a"):
        require(type(j[k]) in (int,float) and 1<=j[k]<=16,"Chýba trojfázový odber")
    return j

class EspRejected(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


RECOVERY_FIRMWARE = {"0.1.7-baseline-ota", "0.1.8-baseline-ota", "0.1.9-baseline-ota", "0.1.10-baseline-ota", "0.1.11-baseline-ota", "0.1.12-baseline-ota", "0.1.13-baseline-ota", "0.1.14-baseline-ota", "0.1.15-baseline-ota", "0.1.16-baseline-ota", "0.1.17-baseline-ota", "0.1.18-baseline-ota", "0.1.19-baseline-ota", "0.1.20-baseline-ota"}
SUPPORTED_FIRMWARE = RECOVERY_FIRMWARE | {
    "0.6.1", "0.6.2", "0.6.3", "0.6.4", "0.6.5", "0.6.6", "0.6.7", "0.6.8", "0.6.10",
    "0.1.3-baseline-ota", "0.1.5-baseline-ota", "0.1.6-baseline-ota",
}
SLIDER_FIRMWARE = SUPPORTED_FIRMWARE - {"0.6.1", "0.6.2", "0.6.3"}


def control_block_reason(state, recovery_authorized=False):
    if state["control"]["fault"] is not False:
        return "Chyba ESP alebo RS485"
    if state["firmware_version"] not in RECOVERY_FIRMWARE:
        return "Chyba ESP alebo RS485" if state["uart_errors"] != 0 else None
    if state.get("ota_confirm_pending") is True:
        return "Aktualizácia ESP čaká na manuálne potvrdenie"
    if state.get("link_state") != "healthy" or state.get("recovery_requires_ack") is not False:
        return "RS485 vyžaduje manuálne zotavenie"
    if state.get("recovery_session_requires_header") is True and not recovery_authorized:
        return "Po zotavení RS485 použi manuálne ovládanie ESP"
    return None


def _request_once(password,op,boot,payload,allow_fault):
    wire_op={"control/arm-fast":"control/arm","control/recover-fast":"control/arm","limit-fast":"limit","limit-direct":"limit"}.get(op,op)
    path="/api/v1/"+wire_op
    method="GET" if op in ("status", "charge/status") else "POST"
    code,h,_=fetch(ESP,"/")
    require(code==401,"Chyba autentifikácie")
    headers={"Authorization":authorization(challenge(h),password,method,path,1)}
    if boot:headers["X-TWC-Boot"]=boot
    if payload and "recovery_token" in payload:
        payload=payload.copy()
        headers["X-TWC-Recovery"]=payload.pop("recovery_token")
    if op in ("control/arm","control/arm-fast","control/recover-fast"):
        headers["X-TWC-Diagnostic"]="supervised-fast" if op!="control/arm" else "supervised-charging"
    if op in ("limit-fast","limit-direct"):
        payload=payload.copy()
        headers["X-TWC-Deadline"]=str(payload.pop("tx_deadline"))
        if op=="limit-direct":headers["X-TWC-Direct"]="1"
    if op in ("test3","test4","test5"):headers["X-TWC-Diagnostic"]=f"single-{op[-1]}a"
    if op in ("charge/start", "charge/stop"):
        headers["X-TWC-Request-ID"]=payload["request_id"]
        payload=None
    if payload:headers["Content-Type"]="application/json"
    code,_,body=fetch(ESP,path,method,headers,json.dumps(payload) if payload else None)
    if not (op=="control/recover-fast" and code in (200,202)) and code != (202 if op in ("limit","limit-fast","limit-direct","test3","test4","test5","charge/start","charge/stop") else 200):
        if op in ("reboot","reboot/force") and code==423:
            try:
                error=json.loads(body).get("error")
            except (ValueError,AttributeError):
                error=None
            raise EspRejected(code,{
                "reboot_boot_mismatch":"ESP sa medzitým reštartovalo",
                "reboot_ota_busy":"ESP čaká na dokončenie aktualizácie",
                "reboot_hardware_not_ready":"ESP nie je pripravené na reštart",
                "reboot_rs485_busy":"ESP ešte spracúva požiadavku RS485",
                "reboot_active_or_unknown_limit":"Predchádzajúci limit je aktívny alebo neoverený",
                "reboot_wallbox_not_parked":"Pred reštartom pozastav nabíjanie",
            }.get(error,"ESP blokuje reštart"))
        raise EspRejected(code,{429:"Počkaj aspoň 15 s",409:"Počkaj na kontrolu limitu",423:"ESP blokuje príkaz",503:"ESP neoverilo údaje wallboxu"}.get(code,"HTTP "+str(code)))
    j=json.loads(body)
    if op=="status":
        require(j["device_id"].lower()=="02:00:00:00:00:01" and
                j["firmware_version"] in SUPPORTED_FIRMWARE and j["api_version"]==1 and
                j["boot_id"] and j["capabilities"]["lease_seconds"]==60,"Neznáme ESP alebo verzia")
        if not allow_fault:
            reason=control_block_reason(j)
            require(reason is None, reason)
    return j


def request(password,op="status",boot=None,payload=None,allow_fault=False):
    with ESP_DIGEST_LOCK:
        return _request(password,op,boot,payload,allow_fault)


def _request(password,op,boot,payload,allow_fault):
    try:
        return _request_once(password,op,boot,payload,allow_fault)
    except EspRejected as exc:
        if exc.status != 401 or op not in ("status", "charge/status"):
            raise
        return _request_once(password,op,boot,payload,allow_fault)
