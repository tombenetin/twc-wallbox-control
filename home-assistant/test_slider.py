import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class HaError(Exception):
    pass


sys.modules["voluptuous"] = types.SimpleNamespace(
    **{name: lambda *args, **kwargs: None for name in ("Schema", "Optional", "All", "Range")}
)
sys.modules["homeassistant.core"] = types.SimpleNamespace(callback=lambda callback: callback)
sys.modules["homeassistant.helpers.event"] = types.SimpleNamespace(
    async_track_state_change_event=lambda hass, entities, callback: setattr(hass, "slider_changed", callback)
)
sys.modules["homeassistant.exceptions"] = types.SimpleNamespace(HomeAssistantError=HaError)
sys.modules["twc_manual.baseline"] = types.SimpleNamespace(async_setup_baseline=lambda *args: None)

import twc_manual as slider


class FakeStates:
    def __init__(self):
        self.items = {}
        self.async_set(slider.HOLD, "on")
        self.async_set(slider.CONTACTOR, "on")
        self.async_set(slider.SET, "12")

    def get(self, entity):
        return self.items.get(entity)

    def is_state(self, entity, state):
        return entity in self.items and self.items[entity].state == state

    def async_set(self, entity, state, details=None):
        self.items[entity] = types.SimpleNamespace(
            state=state, last_changed=datetime.now(timezone.utc), attributes=details or {}
        )


class FakeHass:
    def __init__(self, path):
        self.states = FakeStates()
        self.config = types.SimpleNamespace(path=lambda _: path)
        self.handlers = {}
        self.tasks = []
        self.services = types.SimpleNamespace(async_register=self.register, async_call=self.call)

    def register(self, domain, name, callback, schema=None):
        self.handlers[name] = callback

    async def call(self, domain, service, data, **kwargs):
        if domain == slider.DOMAIN:
            await self.handlers[service](types.SimpleNamespace(service=service,data=data))
        if service in ("turn_off","turn_on"):
            self.states.async_set(data["entity_id"], "on" if service=="turn_on" else "off")

    async def async_add_executor_job(self, callback, *args):
        return callback(*args)

    def async_create_task(self, coroutine, name):
        self.tasks.append(asyncio.create_task(coroutine, name=name))


class SliderTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, fail):
        hass = FakeHass(Path(__file__))
        now = 100.0
        commands = []
        applied = None
        active = False
        moved = False
        tick = types.SimpleNamespace(service="tick", data={})

        async def sleep(duration):
            nonlocal now, moved
            now += duration
            if len(commands) == 2 and now-commands[-1][2]>=6 and not moved:
                moved = True
                for value in ("11","10"):
                    old=hass.states.get(slider.SET)
                    hass.states.async_set(slider.SET,value)
                    hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
                    self.assertTrue(hass.states.is_state("sensor.twc_manual_status",f"Požadované {value} A"))
                    await hass.handlers["tick"](tick)
                self.assertEqual([cmd[0] for cmd in commands], [12, 12])

        def request(password, op="status", boot=None, payload=None, allow_fault=False):
            nonlocal applied, active
            if op=="control/arm":
                active = True
                return dict(status="armed_120s")
            if op=="limit":
                commands.append((payload["amps"],payload["request_id"],now))
                return dict(boot_id="boot", status="queued", request_id=payload["request_id"])
            self.assertEqual(op,"status")
            last = {}
            pending = False
            if commands:
                amps, rid, sent = commands[-1]
                waiting = now-sent < (20 if len(commands)==2 else 2)
                if len(commands)==2 and fail and not waiting:
                    status = "failed"
                elif waiting:
                    status = "sent_unverified"
                    pending = True
                else:
                    status = "verified"
                    applied = amps
                last = dict(amps=amps, request_id=rid, status=status, observed_a=amps)
            return dict(
                boot_id="boot", firmware_version="0.1.8-baseline-ota",
                last_command=last, temporary_limit_a=applied, installation_max_output_current_a=16,
                capabilities=dict(min_amperes=6,max_amperes=16,step_amperes=1),
                control=dict(busy=pending,enabled=active,ready=not pending,change_ready=not pending),
            )

        with patch.object(slider,"control_block_reason",return_value=None), patch.object(slider,"monotonic",lambda:now), patch.object(slider.asyncio,"sleep",sleep), \
             patch.object(slider,"request",request), patch.object(slider,"check_box",side_effect=AssertionError("duplicate HA wallbox GET")):
            await slider.async_setup(hass,{})
            await hass.handlers["tick"](tick)
            now += 25
            await hass.handlers["tick"](tick)
            now += 2
            await hass.handlers["tick"](tick)
            self.assertTrue(moved)
            if fail:
                self.assertFalse(hass.tasks)
                self.assertTrue(hass.states.is_state(slider.HOLD,"off"))
                self.assertEqual([cmd[0] for cmd in commands],[12,12])
            else:
                self.assertEqual(len(hass.tasks),1)
                await asyncio.gather(*hass.tasks)
                self.assertEqual([cmd[0] for cmd in commands],[12,12,10])
                self.assertTrue(hass.states.is_state(slider.HOLD,"on"))
                self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Limit 10 A · overené"))

    def test_candidate_firmware_supported(self):
        self.assertIn("0.1.17-baseline-ota",slider.SLIDER_FIRMWARE)

    async def test_slider_activates_hold_when_previously_off(self):
        hass=FakeHass(Path(__file__))
        hass.states.async_set(slider.HOLD,"off")
        hass.states.async_set(slider.CONTACTOR,"off")
        await slider.async_setup(hass,{})
        old=hass.states.get(slider.SET)
        hass.states.async_set(slider.SET,"10")
        hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
        await asyncio.gather(*hass.tasks)
        self.assertTrue(hass.states.is_state(slider.HOLD,"on"))
        self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Čakám na nabíjanie"))

    async def test_idle_slider_schedules_tick_before_network_io(self):
        hass=FakeHass(Path(__file__))
        await slider.async_setup(hass,{})
        calls=[]
        async def tick(call):
            calls.append(hass.states.get(slider.SET).state)
        hass.handlers["tick"]=tick
        old=hass.states.get(slider.SET)
        hass.states.async_set(slider.SET,"10")
        hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
        self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Požadované 10 A"))
        self.assertEqual(calls,[])
        await asyncio.gather(*hass.tasks)
        self.assertEqual(calls,["10"])

    async def test_fast_gesture_is_never_replayed_after_deadline(self):
        hass=FakeHass(Path(__file__))
        calls=[]
        async def no_wait(_): pass
        def request(password,op="status",boot=None,payload=None,allow_fault=False):
            if op!="status":
                self.assertEqual(op,"limit-fast")
                self.assertEqual(payload["amps"],10)
                self.assertGreater(payload["tx_deadline"],10000)
                self.assertLessEqual(payload["tx_deadline"],13000)
                calls.append(payload)
                return dict(boot_id="boot",status="queued",request_id=payload["request_id"])
            last={}
            if calls:
                last=dict(request_id=calls[0]["request_id"],amps=10,
                          status="expired_before_tx",failure_reason="fast_deadline")
            return dict(
                boot_id="boot", uptime_ms=10000, firmware_version="0.1.12-baseline-ota",
                last_command=last, temporary_limit_a=None, installation_max_output_current_a=16,
                capabilities=dict(fast_limit=True,min_amperes=6,max_amperes=16,step_amperes=1),
                control=dict(busy=False,enabled=True,ready=True,fast_ready=True),
            )
        with patch.object(slider,"control_block_reason",return_value=None), patch.object(slider,"request",request), patch.object(slider.asyncio,"sleep",no_wait):
            await slider.async_setup(hass,{})
            old=hass.states.get(slider.SET)
            hass.states.async_set(slider.SET,"10")
            hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
            await asyncio.gather(*hass.tasks)
            await hass.handlers["tick"](types.SimpleNamespace(service="tick",data={}))
        self.assertEqual(len(calls),1)
        self.assertTrue(hass.states.is_state(slider.HOLD,"on"))
        self.assertTrue(hass.states.is_state("sensor.twc_manual_status","10 A · bez zápisu"))

    async def test_recovery_requires_new_slider_event(self):
        hass=FakeHass(Path(__file__))
        calls=[]
        tick=types.SimpleNamespace(service="tick",data={})
        def request(password,op="status",boot=None,payload=None,allow_fault=False):
            if op!="status":
                self.assertEqual(op,"control/recover-fast")
                self.assertEqual(boot,"boot")
                self.assertEqual(payload,{"recovery_token":"single-episode"})
                calls.append(op)
                return {"status":"recovery_checks_queued"}
            self.assertTrue(allow_fault)
            return dict(
                boot_id="boot", firmware_version="0.1.13-baseline-ota",
                link_state="read_only_recovery", recovery_requires_ack=True,
                recovery_token="single-episode", temporary_limit_a=None,
                capabilities=dict(slider_recovery=True,fast_limit=True),
                control=dict(busy=False,enabled=False,fault=False),
            )
        with patch.object(slider,"request",request):
            await slider.async_setup(hass,{})
            await hass.handlers["tick"](tick)
            self.assertEqual(calls,[])
            old=hass.states.get(slider.SET)
            hass.states.async_set(slider.SET,"10")
            hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
            await asyncio.gather(*hass.tasks)
            await hass.handlers["tick"](tick)
        self.assertEqual(calls,["control/recover-fast"])

    async def test_direct_slider_replaces_pending_value_and_reports_only_tx(self):
        hass=FakeHass(Path(__file__))
        calls=[]
        tx_done=False
        tick=types.SimpleNamespace(service="tick",data={})
        def request(password,op="status",boot=None,payload=None,allow_fault=False):
            if op!="status":
                self.assertEqual(op,"limit-direct")
                calls.append(payload.copy())
                return dict(boot_id="boot",status="queued",request_id=payload["request_id"])
            command=dict(request_id=calls[-1]["request_id"],status="sent" if tx_done else "queued") if calls else {}
            return dict(
                boot_id="boot",uptime_ms=10000,firmware_version="0.1.15-baseline-ota",
                link_state="healthy",recovery_requires_ack=False,temporary_limit_a=None,
                last_command=command, last_sent_limit_a=10 if tx_done else None,
                last_sent_limit_age_ms=100 if tx_done else None,
                capabilities=dict(direct_limit=True,fast_limit=True),
                control=dict(busy=bool(calls) and not tx_done,enabled=True,fault=False,direct_ready=True),
            )
        with patch.object(slider,"request",request):
            await slider.async_setup(hass,{})
            await hass.handlers["tick"](tick)
            self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Čaká na zápis · 12 A"))
            old=hass.states.get(slider.SET)
            hass.states.async_set(slider.SET,"10")
            hass.slider_changed(types.SimpleNamespace(data={"old_state":old,"new_state":hass.states.get(slider.SET)}))
            await asyncio.gather(*hass.tasks)
            self.assertEqual([x["amps"] for x in calls],[12,10])
            self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Čaká na zápis · 10 A"))
            tx_done=True
            await hass.handlers["tick"](tick)
            self.assertEqual(len(calls),2)
            self.assertTrue(hass.states.is_state("sensor.twc_manual_status","Odoslané · 10 A"))

    async def test_force_reboot_uses_capability_even_on_fault(self):
        hass=FakeHass(Path(__file__))
        admin=False
        calls=[]
        async def auth(_):return types.SimpleNamespace(is_admin=admin)
        hass.auth=types.SimpleNamespace(async_get_user=auth)
        def request(password,op="status",boot=None,payload=None,allow_fault=False):
            calls.append(op)
            if op=="status":
                self.assertTrue(allow_fault)
                return dict(boot_id="new" if "reboot/force" in calls else "old",
                            firmware_version="0.1.16-baseline-ota",
                            control=dict(fault=True),capabilities=dict(force_reboot=True))
            self.assertEqual(op,"reboot/force")
            self.assertEqual(boot,"old")
            return dict(status="reboot_scheduled")
        async def no_wait(_):pass
        with patch.object(slider,"request",request),patch.object(slider.asyncio,"sleep",no_wait):
            await slider.async_setup(hass,{})
            call=types.SimpleNamespace(service="force_reboot_esp",context=types.SimpleNamespace(user_id="user"))
            with self.assertRaises(HaError):
                await hass.handlers["force_reboot_esp"](call)
            self.assertFalse(calls)
            admin=True
            await hass.handlers["force_reboot_esp"](call)
            await asyncio.gather(*hass.tasks)
        self.assertEqual(calls,["status","reboot/force","status"])

    async def test_latest_value_follows_delayed_renewal(self):
        await self.exercise(False)

    async def test_rejected_renewal_stops_without_new_write(self):
        await self.exercise(True)


if __name__=="__main__":
    unittest.main()
