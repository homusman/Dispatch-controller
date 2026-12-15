"""EV control uses simulated states and fixed services, never a real charger."""
from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock

package=ModuleType('ev_dispatch_test')
package.__path__=[str(Path(__file__).parents[1]/'custom_components/haeo_dispatch')]
sys.modules[package.__name__]=package
module=importlib.import_module(package.__name__+'.ev_charging')
UTC=timezone.utc

class EVTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now=datetime.now(UTC)
        self.config={'request_entity':'select.car','plan_entity':'sensor.plan','plugged_entity':'binary_sensor.plugged','soc_entity':'sensor.soc','ceiling_entity':'number.ceiling','limit_number':'number.amps','charge_switch':'switch.charge','max_power_kw':7,'deadline_protection':False}
        self.states={}
        self.set('select.car','Tonight',charging_request=True,request_api_version=1,minimum_soc=60,mode='Tonight',control_mode='Automatic',capacity_kwh=60,finish_by=(self.now+timedelta(hours=16)).isoformat())
        self.set('sensor.plan',4.6,unit_of_measurement='kW')
        self.set('binary_sensor.plugged','on')
        self.set('sensor.soc',40)
        self.set('number.ceiling',80)
        self.set('number.amps',6,unit_of_measurement='A',min=5,max=32,step=1)
        self.set('switch.charge','off')
        self.calls=[]
        self.confirm=True
        self.hass=SimpleNamespace(states=SimpleNamespace(get=self.states.get),services=SimpleNamespace(async_call=self.service))
        self.controller=module.EVChargingCoordinator(self.hass,SimpleNamespace(data=self.config,options={},entry_id='ev',title='Car'))

    def set(self,id,value,**attributes):
        self.states[id]=SimpleNamespace(state=str(value),attributes=attributes,last_reported=self.now,last_updated=self.now)

    async def service(self,domain,service,data,blocking):
        self.calls.append((domain,service,dict(data)))
        if self.confirm:
            self.states[data['entity_id']].state=str(data['value']) if domain=='number' else 'on' if service=='turn_on' else 'off'

    async def enabled(self):
        self.controller.enabled=self.controller._owned=True
        await self.controller.tick(self.now)

    async def test_disabled_and_incomplete_do_not_write(self):
        await self.controller.tick(self.now)
        self.assertEqual(self.calls,[])
        self.controller.config.pop('limit_number')
        with self.assertRaises(module.ServiceValidationError):
            await self.controller.enable()
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.calls,[])

    async def test_limit_confirmed_before_start(self):
        await self.enabled()
        self.assertEqual([(d,s) for d,s,_ in self.calls],[('number','set_value'),('switch','turn_on')])
        self.assertEqual(self.calls[0][2]['value'],20)
        self.assertEqual(self.controller.status,'Charging requested')
        await self.controller.tick(self.now)
        self.assertEqual(len(self.calls),2)

    async def test_unconfirmed_limit_cannot_start(self):
        self.confirm=False
        await self.enabled()
        self.assertEqual(self.controller.status,'Waiting for charge-limit confirmation')
        self.assertEqual(len(self.calls),1)
        await self.controller.tick(self.now+timedelta(seconds=20))
        self.assertEqual(len(self.calls),1)

    async def test_pause_and_car_ceiling_stop(self):
        for paused,soc,ceiling in ((True,40,80),(False,80,80)):
            with self.subTest(paused=paused):
                self.calls.clear()
                self.states['select.car'].attributes['control_mode']='Paused' if paused else 'Automatic'
                self.set('sensor.soc',soc)
                self.set('number.ceiling',ceiling)
                self.set('switch.charge','on')
                await self.enabled()
                self.assertEqual([(d,s) for d,s,_ in self.calls],[('switch','turn_off')])
                self.assertEqual(self.controller.requested_power_kw,0)

    async def test_stale_and_invalid_inputs_stop_owned_charge(self):
        self.set('switch.charge','on')
        self.states['sensor.soc'].last_reported=self.now-timedelta(hours=2)
        await self.enabled()
        self.assertEqual(self.controller.status,'Needs attention')
        self.assertIn('stale',self.controller.reason)
        self.assertEqual(self.calls[0][1],'turn_off')

    async def test_request_newer_than_plan_waits_and_watts_are_converted(self):
        self.states['select.car'].attributes['request_updated_at']=(self.now+timedelta(seconds=1)).isoformat()
        await self.enabled()
        self.assertEqual(self.calls,[])
        self.assertIn('updated charging request',self.controller.reason)
        self.states['select.car'].attributes.pop('request_updated_at')
        self.set('sensor.plan',4600,unit_of_measurement='W')
        await self.controller.tick(self.now)
        self.assertEqual(self.calls[0][2]['value'],20)

    async def test_departure_safeguard_does_not_need_plan_but_respects_ceiling(self):
        self.controller.config['deadline_protection']=True
        self.states['select.car'].attributes['finish_by']=(self.now+timedelta(minutes=30)).isoformat()
        self.states.pop('sensor.plan')
        await self.enabled()
        self.assertIn('departure',self.controller.reason)
        self.assertTrue(any(s=='turn_on' for _,s,_ in self.calls))

    async def test_disable_stops_even_if_persist_fails(self):
        self.controller._store=SimpleNamespace(async_save=AsyncMock(side_effect=OSError('disk')))
        self.controller.enabled=self.controller._owned=True
        self.set('switch.charge','on')
        with self.assertRaises(OSError):
            await self.controller.disable()
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.calls[0][1],'turn_off')

    async def test_pause_during_limit_write_cannot_start(self):
        original=self.service
        async def pause(domain,service,data,blocking):
            await original(domain,service,data,blocking)
            self.states['select.car'].attributes['control_mode']='Paused'
        self.hass.services.async_call=pause
        await self.enabled()
        self.assertFalse(any(s=='turn_on' for _,s,_ in self.calls))

    def test_limit_rounds_down_from_entity_origin_and_obeys_physical_current(self):
        self.assertIsNone(module.limit_setting(.2,'A',{'min':5,'max':32,'step':1},{}))
        self.assertEqual(module.limit_setting(2.5,'A',{'min':5,'max':32,'step':2},{}),9)
        self.assertEqual(module.limit_setting(50,'W',{'min':0,'max':50000,'step':1},{'max_current_a':16}),3680)
        with self.assertRaises(ValueError):
            module.limit_setting(5,'V',{}, {})

    async def test_departure_safeguard_uses_actual_supported_power_ceiling(self):
        self.controller.config.update(deadline_protection=True,max_current_a=16,max_power_kw=7)
        self.states["select.car"].attributes["finish_by"]=(self.now+timedelta(hours=3)).isoformat()
        self.set("sensor.plan",0,unit_of_measurement="kW")
        await self.enabled()
        self.assertIn("departure",self.controller.reason)
        self.assertEqual(self.calls[0][2]["value"],16)
        self.assertAlmostEqual(self.controller.requested_power_kw,3.68)
