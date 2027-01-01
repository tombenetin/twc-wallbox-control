import asyncio
import uuid
from pathlib import Path
from time import monotonic
from datetime import datetime,timezone
import voluptuous as vol
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from .client import request,check_box,require,fetch,BOX,EspRejected,SLIDER_FIRMWARE,control_block_reason
import json
from .power import target
from .baseline import async_setup_baseline

DOMAIN="twc_manual"
AUTO="automation.dynamicke_riadenie_nabijania"
HOLD="input_boolean.wallbox_drzat_prud"
SET="input_number.wallbox_prud"
LOW="input_boolean.wallbox_minimum_zo_siete"
CONTACTOR="binary_sensor.tesla_wall_connector_stykac_je_zatvoreny"
RENEWAL_PERIOD=24
SLIDER_PRIORITY_WINDOW=1.5
LIMIT_CONFIRM_TIMEOUT=32
LIMIT_CONFIRM_POLL_INTERVAL=0.6

async def async_setup(hass, config):
    pw=await hass.async_add_executor_job(Path(hass.config.path(".twc-monitor")).read_text)
    lock=asyncio.Lock()
    samples=[]
    last=None
    last_sent=-100
    retry_after=-100
    renewal_due_since=None
    charge_pending=False
    reboot_pending=False
    slider_event_at=None
    fast_attempted_at=None
    recovery_session=None
    direct_pending=None
    def show(msg, **details):
        hass.states.async_set("sensor.twc_manual_status",msg,{
            "friendly_name":"Wallbox · regulácia","icon":"mdi:ev-station",**details,
        })
    async def api(*args):
        return await hass.async_add_executor_job(request,pw,*args)
    def on(entity):
        return hass.states.is_state(entity,"on")
    def mode():
        auto=on(AUTO)
        return (auto,not auto and on(HOLD))
    def grid():
        g=hass.states.get("sensor.energy_total")
        require(g and g.attributes.get("unit_of_measurement")=="W" and
                0 <= (datetime.now(timezone.utc)-g.last_reported).total_seconds()<35,"Neaktuálne meranie siete")
        try:return float(g.state)
        except ValueError:raise ValueError("Chýba meranie siete") from None
    async def stop(msg):
        nonlocal last,direct_pending
        last=None
        direct_pending=None
        samples.clear()
        show(msg)
        for e in (AUTO,HOLD):
            if on(e):
                await hass.services.async_call(e.split('.')[0],"turn_off",{"entity_id":e,"stop_actions":False} if e==AUTO else {"entity_id":e},blocking=False)
        await hass.services.async_call("persistent_notification","create",{"notification_id":"twc_stopped","title":"Wallbox · regulácia zastavená","message":msg+". Po vypršaní limitu môže nabíjanie pokračovať až do 16 A."},blocking=False)
    async def charge_vitals():
        code,_,body=await hass.async_add_executor_job(fetch,BOX,"/api/1/vitals")
        require(code==200,"Chýba meranie wallboxu")
        vitals=json.loads(body)
        require(vitals["vehicle_connected"] is True,"Vozidlo odpojené")
        require(type(vitals["contactor_closed"]) is bool,"Chýba stav stykača")
        require(isinstance(vitals["current_alerts"],list),"Neúplné meranie wallboxu")
        return vitals

    async def charge(call):
        user=await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError("Vyžaduje sa správca")
        nonlocal charge_pending
        if reboot_pending:
            raise HomeAssistantError("ESP32 sa reštartuje")
        if charge_pending:
            return
        charge_pending=True
        try:
            async with lock:
                await perform_charge(call)
        finally:
            charge_pending=False

    async def perform_charge(call):
        try:
            start=call.service=="start_charging"
            if call.service=="toggle_charging":
                vitals=await charge_vitals()
                require(vitals["current_alerts"]==[],"Wallbox hlási alarm")
                start=not vitals["contactor_closed"]
            action="start" if start else "stop"
            status=await api()
            require(status["capabilities"]["start_stop"] is True,"ESP nepodporuje štart a stop")
            boot=status["boot_id"]
            rid=str(uuid.uuid4())
            show("Spúšťam nabíjanie" if start else "Zastavujem nabíjanie")
            try:
                ack=await api(f"charge/{action}",boot,{"request_id":rid})
                require(ack["request_id"]==rid and ack["boot_id"]==boot and ack["status"]=="queued","Nejasná odpoveď ESP")
            except (OSError,TimeoutError):
                pass
            matched=0
            deadline=monotonic()+40
            while monotonic()<deadline:
                await asyncio.sleep(0.65)
                state=await api("charge/status")
                require(state["boot_id"]==boot,"ESP sa reštartovalo")
                if state.get("request_id")!=rid or state.get("status")!="typed-reply":
                    continue
                v=await charge_vitals()
                if v["current_alerts"]:
                    matched=0
                    show("Wallbox hlási alarm · overujem stav")
                    continue
                currents=[v[f"current{k}_a"] for k in "ABC"]
                target=(v["contactor_closed"] is start and
                        (max(currents)>=1 if start else all(0<=a<1 for a in currents)))
                matched=matched+1 if target else 0
                if matched>=2:
                    show("Nabíjanie spustené · overené" if start else "Nabíjanie zastavené · overené")
                    await hass.services.async_call("homeassistant","update_entity",{"entity_id":CONTACTOR},blocking=False)
                    return
            raise ValueError("Zmenu nabíjania sa nepodarilo potvrdiť")
        except Exception as e:
            msg=str(e) if type(e) is ValueError else "Skontroluj stav nabíjania a spojenie s ESP"
            show(msg)
            raise HomeAssistantError(msg) from None

    async def verify_reboot(previous_boot):
        nonlocal reboot_pending,last,last_sent,direct_pending,recovery_session
        try:
            deadline=monotonic()+360
            while monotonic()<deadline:
                await asyncio.sleep(9)
                try:
                    state=await api("status",None,None,True)
                except (OSError,ValueError):
                    continue
                if state["boot_id"]!=previous_boot:
                    last=None
                    last_sent=-100
                    direct_pending=None
                    recovery_session=None
                    show(control_block_reason(state) or "ESP32 reštartovaný")
                    return
            show("Návrat ESP32 po reštarte nepotvrdený")
        finally:
            reboot_pending=False

    async def reboot(call):
        nonlocal reboot_pending
        user=await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError("Vyžaduje sa správca")
        if reboot_pending:
            return
        force=call.service=="force_reboot_esp"
        reboot_pending=True

        async def submit():
            state=await api("status",None,None,True)
            capability="force_reboot" if force else "reboot"
            require(state["capabilities"].get(capability) is True,
                    "Firmvér nepodporuje nútený reštart" if force else "Firmvér nepodporuje vzdialený reštart")
            boot=state["boot_id"]
            try:
                result=await api("reboot/force" if force else "reboot",boot)
                require(result["status"]=="reboot_scheduled","Odpoveď ESP32 nepotvrdila reštart")
            except OSError:
                pass
            show("ESP32 sa reštartuje")
            hass.async_create_task(verify_reboot(boot),"TWC ESP32 reboot verification")

        try:
            if force:
                await submit()
            else:
                async with lock:
                    await submit()
        except Exception as exc:
            reboot_pending=False
            raise HomeAssistantError(str(exc)) from None

    async def handle_direct(j, slider_state, amps, modes, token, slider_event):
        nonlocal direct_pending,last,last_sent
        boot=j["boot_id"]
        cmd=j.get("last_command") or {}
        if direct_pending:
            pending_boot,pending_id,pending_amps,submitted=direct_pending
            require(boot==pending_boot,"ESP sa reštartovalo")
            if cmd.get("request_id")==pending_id:
                state=cmd["status"]
                require(state in ("queued","sent_unverified","sent","expired_before_tx"),
                        cmd.get("failure_reason") or "Nejasný stav zápisu")
                if state=="sent":
                    last=(boot,pending_id,pending_amps)
                    last_sent=submitted
                    if amps==pending_amps:
                        show(f"Odoslané · {amps} A",pozadovany_limit_a=amps)
                    direct_pending=None
                elif state=="expired_before_tx":
                    direct_pending=None
                elif state=="sent_unverified" or pending_amps==amps:
                    return
            else:
                # The request may have been delivered despite an HTTP timeout.
                # Stop instead of repeating an ambiguous write.
                require(monotonic()-submitted<8,"ESP nepotvrdilo odoslanie")
                return

        if j["capabilities"].get("retained_limit") and j.get("retained_limit_a") is not None:
            if j["retained_limit_a"] == amps or not slider_event:
                return
        if not j["control"]["enabled"]:
            if not j["control"]["busy"] and j["temporary_limit_a"] is None and j.get("last_sent_limit_a") is None:
                await api("control/arm-fast",boot,{"recovery_token":token} if token else None)
            return
        if j.get("last_sent_limit_a")==amps and j.get("last_sent_limit_age_ms",60000)<RENEWAL_PERIOD*1000:
            return
        if not j["control"].get("direct_ready"):
            show(f"Čaká na zápis · {amps} A",pozadovany_limit_a=amps)
            return
        if reboot_pending or mode()!=modes or hass.states.get(SET).last_changed!=slider_state.last_changed or not on(CONTACTOR):
            return
        rid=str(uuid.uuid4())
        payload={"amps":amps,"request_id":rid,"tx_deadline":(j["uptime_ms"]+3000)&0xffffffff}
        if token:payload["recovery_token"]=token
        previous_pending=direct_pending
        direct_pending=(boot,rid,amps,monotonic())
        try:
            ack=await api("limit-direct",boot,payload)
            require(ack["request_id"]==rid and ack["boot_id"]==boot and ack["status"]=="queued",
                    "Nejasná odpoveď ESP")
        except EspRejected:
            direct_pending=previous_pending
            raise
        except (OSError,TimeoutError):
            return
        show(f"Čaká na zápis · {amps} A",pozadovany_limit_a=amps)

    async def handle(call):
        nonlocal last,last_sent,retry_after,renewal_due_since,fast_attempted_at,recovery_session,direct_pending
        trial=call.service=="trial3"
        manual=trial or call.service=="set_limit"
        if manual:
            user=await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
            if not user or not user.is_admin:raise HomeAssistantError("Vyžaduje sa správca")
        if lock.locked() or charge_pending or reboot_pending:
            if manual:raise HomeAssistantError("Prebieha overenie limitu")
            return
        async with lock:
            modes=mode()
            auto,hold=modes
            if manual and (auto or hold):raise HomeAssistantError("Najprv vypni priebežnú reguláciu")
            if not manual and not (auto or hold):
                samples.clear()
                if last and monotonic()-last_sent>=85:
                    try:
                        j=await api()
                        require(j["boot_id"]==last[0] and j["control"]["reason"]=="expiry_verified" and j["temporary_limit_a"] is None,"Vypršanie nepotvrdené")
                        show("Limit vypršal · overené")
                    except Exception:
                        show("Vypršanie nepotvrdené")
                    last=None
                elif last and monotonic()-last_sent>=60:
                    show("Overujem vypršanie")
                return
            try:
                require(not(auto and hold),"Konflikt režimov")
                now=monotonic()
                if auto:
                    samples.append((now,grid()))
                    samples[:]=[(t,w) for t,w in samples if now-t<=20]
                else:samples.clear()
                slider_state=hass.states.get(SET)
                slider_selected=int(float(slider_state.state))
                require(6<=slider_selected<=16,"Limit mimo rozsahu")
                expired_gesture=(hold and slider_event_at==slider_state.last_changed
                                 and fast_attempted_at==slider_event_at)
                if expired_gesture and last is None:return
                selected=last[2] if expired_gesture else slider_selected
                changed=hold and (last is None or selected!=last[2])
                slider_event=changed and slider_event_at==slider_state.last_changed
                if changed or not hold or manual:
                    renewal_due_since=None
                if not manual and (now<retry_after or (not direct_pending and not changed and now-last_sent<RENEWAL_PERIOD)):
                    return
                if hold and not changed and not manual and not direct_pending:
                    if renewal_due_since is None:
                        renewal_due_since=now
                    if now-renewal_due_since<SLIDER_PRIORITY_WINDOW:
                        return
                if auto and len(samples)<2 and not last:
                    show("Zbieram merania siete")
                    return
                if not manual and not on(CONTACTOR):
                    if last and auto:raise ValueError("Nabíjanie skončilo")
                    show("Čakám na nabíjanie")
                    return
                j=await api("status",None,None,True) if hold else await api()
                boot=j["boot_id"]
                if hold and j.get("capabilities",{}).get("slider_recovery") is True:
                    if j.get("link_state")=="read_only_recovery" and not j["control"]["fault"]:
                        if not slider_event or mode()!=modes or hass.states.get(SET).last_changed!=slider_state.last_changed:
                            show("RS485 pripravená na zotavenie · pohni posuvníkom")
                            return
                        if (datetime.now(timezone.utc)-slider_state.last_changed).total_seconds()>=3:
                            fast_attempted_at=slider_state.last_changed
                            show("Čas na zápis vypršal · pohni posuvníkom")
                            return
                        if j.get("recovery_lease_age_ms") is not None or j["control"]["busy"]:
                            fast_attempted_at=slider_state.last_changed
                            show("ESP overuje predchádzajúci limit · potom pohni posuvníkom")
                            return
                        token=j.get("recovery_token")
                        require(isinstance(token,str) and bool(token),"Chýba povolenie obnovy RS485")
                        result=await api("control/recover-fast",boot,{"recovery_token":token})
                        if result["status"]=="recovery_checks_queued":
                            fast_attempted_at=slider_state.last_changed
                            show("ESP obnovuje podmienky zápisu · potom pohni posuvníkom")
                            return
                        require(result["status"]=="armed_120s","ESP nepovolilo obnovu RS485")
                        recovery_session=(boot,token)
                        j=await api("status",None,None,True)
                        require(j["boot_id"]==boot,"ESP sa reštartovalo")
                    if j.get("recovery_session_requires_header") is not True:
                        recovery_session=None
                token=(recovery_session[1] if hold and recovery_session and recovery_session[0]==boot
                       else None)
                if hold:
                    failure=control_block_reason(j,token is not None)
                    require(failure is None,failure)
                if hold and j["capabilities"].get("direct_limit") is True:
                    await handle_direct(j,slider_state,slider_selected,modes,token,slider_event)
                    return
                fast_supported=j["capabilities"].get("fast_limit") is True
                fast_request=hold and fast_supported
                if fast_request:
                    if hass.states.get(SET).last_changed!=slider_state.last_changed:return
                    if not j["control"].get("fast_ready",False):
                        if slider_event:fast_attempted_at=slider_state.last_changed
                        show(f"{selected} A · ESP ešte pripravuje kontrolu",pozadovany_limit_a=selected)
                        if (not j["control"]["enabled"] and not j["control"]["busy"] and
                            j["temporary_limit_a"] is None and mode()==modes):
                            await api("control/arm-fast",boot,{"recovery_token":token} if token else None)
                        return
                if hold and (last is None or now-last_sent>=45):
                    control=j["control"]
                    waiting_for_readback=(not control["ready"] and
                                          control.get("reason") in ("readback_verified","trial_readback"))
                    if control["busy"] or j["temporary_limit_a"] is not None or waiting_for_readback:
                        show("Čakám na vypršanie limitu")
                        return
                    last=None
                if last and now-last_sent<60:
                    require(last[0]==boot and (j.get("verified_lease_request_id") or j.get("last_command",{}).get("request_id"))==last[1] and j.get("temporary_limit_a")==last[2],"Zmenený stav ESP")
                if hold and j["control"]["busy"]:
                    return
                require(j["control"]["busy"] is False,"ESP je zaneprázdnené")
                if not manual:require(j["firmware_version"] in SLIDER_FIRMWARE,"Potrebná aktualizácia ESP")
                if trial:
                    require(j["firmware_version"] in SLIDER_FIRMWARE and j.get("trial3_used") is False and j["temporary_limit_a"] is None,"Test nedostupný alebo už použitý")
                armed_now=False
                if j["control"]["enabled"] is False:
                    if hold and j["temporary_limit_a"] is not None:
                        show("Čakám na vypršanie limitu")
                        return
                    require(j["temporary_limit_a"] is None,"Počkaj na vypršanie limitu")
                    if not hold and await hass.async_add_executor_job(check_box) is None:
                        show("Čakám na nabíjanie")
                        return
                    if mode()!=modes:return
                    arm=await api("control/arm-fast" if hold and fast_supported else "control/arm",boot)
                    require(arm["status"]=="armed_120s","ESP nepovolilo reguláciu")
                    armed_now=True
                change_ready=changed and last is not None and j["control"].get("change_ready",False)
                if not armed_now and not (j["control"]["ready"] or change_ready):
                    if hold:return
                    raise ValueError("Počkaj na ďalšie okno")
                v=await hass.async_add_executor_job(check_box, hold) if auto or trial else True
                if v is None:
                    show("Čakám na nabíjanie")
                    return
                previous=j.get("temporary_limit_a")
                if auto and previous and now-last_sent>15:
                    require(max(v["current"+k+"_a"] for k in "ABC")<=previous+0.6,"Odber nad limitom")
                amps=call.data.get("amps",selected)
                importing=False
                if auto:
                    amps,importing=target(v,[w for t,w in samples]+[grid()],previous,selected,on(LOW))
                    require(amps is not None,"Prebytok nestačí na 6 A")
                c=j["capabilities"]
                if trial:amps=3
                require(trial or c["min_amperes"]<=amps<=c["max_amperes"] and (amps-c["min_amperes"])%c["step_amperes"]==0,"Nepodporovaný prúd")
                if reboot_pending or mode()!=modes or hass.states.get(SET).last_changed!=slider_state.last_changed:return
                rid=str(uuid.uuid4())
                payload={"amps":amps,"request_id":rid}
                if token:payload["recovery_token"]=token
                op="test3" if trial else "limit"
                if fast_request:
                    if hass.states.get(SET).last_changed!=slider_state.last_changed:return
                    elapsed_ms=0
                    if slider_event:
                        fast_attempted_at=slider_state.last_changed
                        elapsed_ms=int((datetime.now(timezone.utc)-slider_state.last_changed).total_seconds()*1000)
                    budget=3000-max(0,elapsed_ms)
                    if budget<=0:
                        show(f"{amps} A · čas na zápis vypršal",pozadovany_limit_a=amps)
                        return
                    payload["tx_deadline"]=(j["uptime_ms"]+budget)&0xffffffff
                    op="limit-fast"
                show(f"Overujem {amps} A")
                renewal_due_since=None
                submitted_at=monotonic()
                try:
                    ack=await api(op,boot,payload)
                    require(ack["request_id"]==rid and ack["boot_id"]==boot and ack["status"]=="queued","Nejasná odpoveď")
                    if hold and hass.states.get(SET).state==slider_state.state:
                        show(f"Odoslané do ESP32 · {amps} A",pozadovany_limit_a=amps)
                except (OSError,TimeoutError):
                    pass
                previous_sent_at=last_sent
                last_sent=submitted_at
                deadline=submitted_at+LIMIT_CONFIRM_TIMEOUT
                cmd={}
                while (remaining:=deadline-monotonic())>0:
                    await asyncio.sleep(min(LIMIT_CONFIRM_POLL_INTERVAL,remaining))
                    try:
                        j=await api("status",None,None,True) if token else await api()
                        if token:
                            failure=control_block_reason(j,j["boot_id"]==boot)
                            require(failure is None,failure)
                    except (OSError,TimeoutError):
                        continue
                    except EspRejected as exc:
                        if exc.status == 401:
                            continue
                        raise
                    cmd=j.get("last_command",{})
                    require(j["boot_id"]==boot,"ESP sa reštartovalo")
                    if cmd.get("request_id")!=rid:
                        continue
                    require(cmd["amps"]==amps,"Príkaz nepotvrdený")
                    if trial and cmd["status"] in ("verified","not_applied"):
                        last=(boot,rid,3)
                        await asyncio.sleep(4)
                        code,_,body=await hass.async_add_executor_job(fetch,BOX,"/api/1/vitals")
                        require(code==200,"Chýba meranie skúšky")
                        v=json.loads(body)
                        require(v["current_alerts"]==[],"Alarm wallboxu")
                        measured=[v["current"+k+"_a"] for k in "ABC"]
                        accepted=cmd["status"]=="verified" and cmd.get("observed_a")==3
                        works=accepted and v["contactor_closed"] is True and all(2<=a<=3.5 for a in measured)
                        verdict="3 A · potvrdené" if works else "3 A · účinok nepotvrdený"
                        if not v["contactor_closed"]:verdict="3 A · nabíjanie prerušené"
                        hass.states.async_set("sensor.twc_trial_result",verdict,{"friendly_name":"Výsledok skúšky 3 A","register_a":cmd.get("observed_a"),"register_status":cmd["status"],"currents_a":measured})
                        show(verdict)
                        return
                    if cmd["status"]=="verified":break
                    if fast_request and cmd["status"]=="expired_before_tx":
                        last_sent=previous_sent_at
                        show(f"{amps} A · bez zápisu",pozadovany_limit_a=amps,
                             dovod=cmd.get("failure_reason"))
                        return
                    require(cmd["status"] in ("sent_unverified","queued"),"Chyba zápisu")
                require(cmd.get("request_id")==rid and cmd.get("status")=="verified" and cmd["observed_a"]==amps and j["temporary_limit_a"]==amps and j["installation_max_output_current_a"]==16,"Limit nepotvrdený")
                last=(boot,rid,amps)
                details={"potvrdenie_ms":round((monotonic()-submitted_at)*1000),
                         "potvrdeny_limit_a":amps}
                if changed and hold:
                    details["odozva_posuvnika_ms"]=max(0,round(
                        (datetime.now(timezone.utc)-slider_state.last_changed).total_seconds()*1000
                    ))
                if "timing_ms" in cmd:
                    details["rs485_ms"]=cmd["timing_ms"]
                if "latency_ms" in cmd:
                    details["esp_latency_ms"]=cmd["latency_ms"]
                # Preserve the newer slider status while completing its predecessor.
                if hold and mode()==modes and hass.states.get(SET).state!=slider_state.state:
                    hass.async_create_task(handle(call),"TWC pending slider value")
                else:
                    show(f"Limit {amps} A · "+("minimum zo siete" if importing else "overené"),**details)
            except Exception as e:
                if hold and isinstance(e,EspRejected) and e.status in (401,409,429,503):
                    retry_after=monotonic()+3
                    show("Limit zatiaľ nepotvrdený · čakám na ESP")
                    return
                msg=str(e) if isinstance(e,ValueError) else "Skontroluj spojenie s ESP"
                if manual:
                    show(msg)
                    raise HomeAssistantError(msg) from None
                await stop(msg)
    async def activate_slider_hold(selected_state):
        if on(AUTO) or hass.states.get(SET).last_changed!=selected_state.last_changed:
            return
        if not on(HOLD):
            await hass.services.async_call("input_boolean","turn_on",{"entity_id":HOLD},blocking=True)
        if mode()==(False,True) and hass.states.get(SET).last_changed==selected_state.last_changed:
            await hass.services.async_call(DOMAIN,"tick",{},blocking=True)

    @callback
    def slider_changed(event):
        nonlocal slider_event_at
        old=event.data.get("old_state")
        new=event.data.get("new_state")
        if old is None or new is None or old.state==new.state or on(AUTO):
            return
        try:
            amps=int(float(new.state))
        except (ValueError,OverflowError):
            return
        if not 6<=amps<=16:
            return
        charging=on(CONTACTOR)
        slider_event_at=new.last_changed if charging else None
        show(f"Požadované {amps} A" if charging else f"Nastavené {amps} A · čakám na nabíjanie",
             pozadovany_limit_a=amps)
        if not on(HOLD) or (charging and not lock.locked() and not charge_pending and not reboot_pending):
            hass.async_create_task(activate_slider_hold(new),"TWC slider changed")

    async_track_state_change_event(hass,[SET],slider_changed)
    hass.services.async_register(DOMAIN,"set_limit",handle,schema=vol.Schema({vol.Optional("amps"):vol.All(int,vol.Range(min=6,max=16))}))
    hass.services.async_register(DOMAIN,"trial3",handle,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"tick",handle,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"start_charging",charge,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"stop_charging",charge,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"toggle_charging",charge,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"reboot_esp",reboot,schema=vol.Schema({}))
    hass.services.async_register(DOMAIN,"force_reboot_esp",reboot,schema=vol.Schema({}))
    show("Bez regulácie")
    async_setup_baseline(hass, pw)
    return True
