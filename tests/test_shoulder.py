"""Exercise the actual coordinator against simulated states, with no HA or hardware needed."""
import ast
import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
import logging
import math
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).parents[1] / "custom_components/haeo_dispatch"

def module(name):
    spec = importlib.util.spec_from_file_location("shoulder_" + name, ROOT / (name + ".py"))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

mode, const = module("mode"), module("const")
scaling = module("power_scaling")
# Only replace HA imports/event registration; execute production coordinator methods unchanged.
source = ast.parse((ROOT / "coordinator.py").read_text(encoding="utf-8"))
source.body = [node for node in source.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))]
namespace = dict(asyncio=asyncio, datetime=datetime, timedelta=timedelta, timezone=timezone,
                 math=math, HomeAssistant=object, callback=lambda fn: fn,
                 ServiceValidationError=type("ServiceValidationError", (ValueError,), {}),
                 _LOGGER=logging.getLogger(__name__), TICK_SECONDS=20, PLAN_MAX_AGE_SECONDS=900,
                 TELEMETRY_FIELDS=const.TELEMETRY_FIELDS,
                 convert_power=scaling.convert_power, DEFAULT_MULTIPLIER=scaling.DEFAULT_MULTIPLIER,
                 DEFAULT_GRID_DEADBAND_W=mode.DEFAULT_GRID_DEADBAND_W,
                 DEFAULT_GRID_HYSTERESIS_W=mode.DEFAULT_GRID_HYSTERESIS_W,
                 nonnegative_watts=mode.nonnegative_watts, select_mode=mode.select_mode)
exec(compile(source, str(ROOT / "coordinator.py"), "exec"), namespace)
Coordinator = namespace["DispatchCoordinator"]

def state(value, **attrs):
    return SimpleNamespace(state=str(value), attributes=attrs, last_reported=datetime.now(timezone.utc))

class ShoulderDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.values, self.calls = {}, []
        config = dict(grid_positive_import=True, leaf_positive_discharge=True, tesla_positive_discharge=True)
        for field in ("grid_plan", "leaf_plan", "tesla_plan", "grid_actual", "leaf_actual", "tesla_actual"):
            config[field] = "sensor." + field
            self.values[config[field]] = state(0, unit_of_measurement="kW")
        self.values[config["grid_plan"]] = state(-1, unit_of_measurement="kW")
        for which in ("leaf", "tesla"):
            config[which+"_number"] = "number."+which
            config[which+"_switch"] = "switch."+which
            self.values["number."+which] = state(0,min=-5000,max=5000)
            self.values["switch."+which] = state("off")
        states = SimpleNamespace(get=self.values.get, is_state=lambda key,value: self.values.get(key) is not None and self.values[key].state==value)
        self.hass = SimpleNamespace(states=states,services=SimpleNamespace(async_call=self.call))
        self.controller = Coordinator(self.hass,SimpleNamespace(data=config,options={}))

    async def call(self,domain,service,data,blocking):
        self.calls.append((domain,service,dict(data)))
        if domain == "solis_modbus":
            return
        self.values[data["entity_id"]].state = str(data["value"]) if domain=="number" else "on" if service=="turn_on" else "off"

    async def test_shadow_is_visible_without_writes(self):
        await self.controller.tick()
        self.assertEqual(self.calls,[])
        self.assertIn("Shadow | Solar shoulder | Solis grid export target 1000 W",self.controller.status)
        self.assertIn("Solis tracks planned grid export",self.controller.decision_reason)
        self.assertIsNone(self.controller.leaf_command_w)
        self.assertEqual(self.controller.tesla_command_w,0)
        self.assertLess(len(self.controller.decision_reason),255)

    async def test_live_shoulder_keeps_tesla_charge_and_reconciles_switch(self):
        self.controller.enabled=True
        self.values["sensor.tesla_plan"]=state(-2,unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.mode,"Solar shoulder")
        self.assertEqual(self.values["switch.leaf"].state,"on")
        self.assertEqual(self.values["number.tesla"].state,"-2000")
        self.assertIsNone(self.controller.leaf_command_w)
        self.assertFalse(any(call[0]=="number" and call[2]["entity_id"]=="number.leaf" for call in self.calls))
        self.values["switch.leaf"].state="off"
        await self.controller.tick()
        self.assertEqual(self.values["switch.leaf"].state,"on")
        self.assertNotIn("expected",self.controller.status)

    async def test_material_discharge_exits_to_explicit_power_and_returns(self):
        self.controller.enabled=True
        await self.controller.tick()
        self.values["sensor.leaf_plan"]=state(2,unit_of_measurement="kW")
        self.values["sensor.tesla_plan"]=state(3,unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.mode,"Arbitrage")
        self.assertEqual(self.values["switch.leaf"].state,"off")
        self.assertEqual(self.controller.leaf_command_w,2000)
        self.assertEqual(self.controller.tesla_command_w,3000)
        self.values["sensor.leaf_plan"]=state(0,unit_of_measurement="kW")
        self.values["sensor.tesla_plan"]=state(0,unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.mode,"Solar shoulder")
        self.assertEqual(self.values["switch.leaf"].state,"on")

    async def test_hold_stop_and_fault_still_force_zero(self):
        self.controller.enabled=True
        await self.controller.tick()
        self.values["sensor.grid_plan"]=state(0,unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.mode,"Hold")
        self.assertEqual(self.values["switch.leaf"].state,"off")
        self.values["sensor.grid_plan"]=state(-1,unit_of_measurement="kW")
        await self.controller.tick()
        await self.controller._safe_stop("User disabled dispatch")
        self.assertEqual(self.values["switch.leaf"].state,"off")
        self.assertIsNone(self.controller._selected_mode)
        self.values["sensor.grid_plan"]=state("unavailable",unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.mode,"Error")
        self.assertEqual(self.values["switch.leaf"].state,"off")

    async def test_shoulder_sensor_diagnostics_show_request_and_actual_switch(self):
        await self.controller.tick()
        tree=ast.parse((ROOT / "sensor.py").read_text(encoding="utf-8"))
        tree.body=[node for node in tree.body if isinstance(node,ast.ClassDef)]
        scope=dict(DispatchEntity=type("DispatchEntity",(),{}),SensorEntity=type("SensorEntity",(),{}),
                   BATTERY_TOLERANCE_W=mode.BATTERY_TOLERANCE_W,SHOULDER_BATTERY_EXIT_W=mode.SHOULDER_BATTERY_EXIT_W)
        exec(compile(tree,"sensor.py","exec"),scope)
        sensor=object.__new__(scope["DispatchSensor"])
        sensor.coordinator=self.controller;sensor._key="status"
        attrs=sensor.extra_state_attributes
        self.assertEqual(attrs["selected_mode"],"Solar shoulder")
        self.assertEqual(attrs["solis_control_request"],"Native grid-export tracking")
        self.assertEqual(attrs["solis_self_use_switch"],"off")
        self.assertFalse(attrs["dispatch_enabled"])


    async def test_failed_self_use_command_reports_fault_and_stops(self):
        self.controller.enabled=True
        original=self.hass.services.async_call
        async def failing(domain,service,data,blocking):
            if data.get('entity_id')=='switch.leaf' and service=='turn_on':
                raise ValueError('simulated Solis switch failure')
            await original(domain,service,data,blocking)
        self.hass.services.async_call=failing
        await self.controller.tick()
        self.assertEqual(self.controller.mode,'Error')
        self.assertIn('simulated Solis switch failure',self.controller.status)
        self.assertEqual(self.values['switch.leaf'].state,'off')
        self.assertEqual(self.values['number.tesla'].state,'0')
        self.assertIsNone(self.controller._selected_mode)


    async def test_native_target_refreshes_with_failsafe_and_changes_with_plan(self):
        self.controller.enabled=True
        await self.controller.tick()
        await self.controller.tick()
        self.values['sensor.grid_plan']=state(-0.5,unit_of_measurement='kW')
        await self.controller.tick()
        native=[data for domain,service,data in self.calls if domain=='solis_modbus' and service=='solis_dispatch']
        self.assertEqual([data['power_watts'] for data in native],[1000,1000,500])
        self.assertEqual(native[-1],dict(mode='grid_export',power_watts=500,export_limit_watts=500,failsafe_minutes=1))
        self.assertTrue(self.controller.solis_grid_dispatch_active)
        self.assertEqual(self.controller.solis_grid_export_target_w,500)
        self.assertIn('Actual tracking unverified',self.controller.solis_grid_dispatch_status)

    async def test_native_release_precedes_explicit_dispatch_and_disable(self):
        self.controller.enabled=True
        await self.controller.tick()
        self.calls.clear()
        self.values['sensor.leaf_plan']=state(2,unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.calls[0],('solis_modbus','solis_dispatch_stop',{}))
        self.assertEqual(self.controller.mode,'Arbitrage')
        self.assertFalse(self.controller.solis_grid_dispatch_active)
        self.values['sensor.leaf_plan']=state(0,unit_of_measurement='kW')
        await self.controller.tick()
        self.calls.clear()
        await self.controller.disable()
        self.assertEqual(self.calls[0],('solis_modbus','solis_dispatch_stop',{}))
        self.assertEqual(self.controller.mode,'Disabled')
        self.assertFalse(self.controller.solis_grid_dispatch_active)
        self.assertEqual(self.values['switch.leaf'].state,'off')

    async def test_unsupported_native_dispatch_is_error_without_native_stop_writes(self):
        self.controller.enabled=True
        original=self.hass.services.async_call
        async def unsupported(domain,service,data,blocking):
            if domain=='solis_modbus' and service=='solis_dispatch':
                raise namespace['ServiceValidationError']('Remote Dispatch unsupported')
            await original(domain,service,data,blocking)
        self.hass.services.async_call=unsupported
        await self.controller.tick()
        self.assertEqual(self.controller.mode,'Error')
        self.assertIn('Remote Dispatch unsupported',self.controller.status)
        self.assertNotIn(('solis_modbus','solis_dispatch_stop',{}),self.calls)
        self.assertFalse(self.controller.solis_grid_dispatch_active)
        self.assertEqual(self.values['switch.leaf'].state,'off')

    async def test_failed_native_release_is_retried_while_disabled(self):
        self.controller.enabled=True
        await self.controller.tick()
        original=self.hass.services.async_call
        async def failed_stop(domain,service,data,blocking):
            if domain=='solis_modbus' and service=='solis_dispatch_stop':
                raise ValueError('stop connection failure')
            await original(domain,service,data,blocking)
        self.hass.services.async_call=failed_stop
        await self.controller.disable()
        self.assertTrue(self.controller.solis_grid_dispatch_active)
        self.assertIn('Solis native grid release',self.controller.status)
        self.hass.services.async_call=original
        self.calls.clear()
        await self.controller.tick()
        self.assertEqual(self.calls[0],('solis_modbus','solis_dispatch_stop',{}))
        self.assertFalse(self.controller.solis_grid_dispatch_active)
        self.assertFalse(self.controller.enabled)

    async def test_native_address_and_unload_cleanup(self):
        self.controller.config.update(solis_dispatch_host='192.0.2.1',solis_dispatch_slave=2)
        self.controller.enabled=True
        await self.controller.tick()
        native=next(data for domain,service,data in self.calls if service=='solis_dispatch')
        self.assertEqual(native['host'],'192.0.2.1')
        self.assertEqual(native['slave'],2)
        self.calls.clear()
        await self.controller.stop()
        self.assertIn(('solis_modbus','solis_dispatch_stop',{'host':'192.0.2.1','slave':2}),self.calls)
        self.assertFalse(self.controller.solis_grid_dispatch_active)

    async def test_plan_outage_stops_native_before_self_use_fallback(self):
        self.controller.enabled=True
        self.controller.config['fallback_mode']='self_use'
        await self.controller.tick()
        self.calls.clear()
        self.values['sensor.grid_plan']=state('unavailable',unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.calls[0],('solis_modbus','solis_dispatch_stop',{}))
        self.assertEqual(self.controller.mode,'Error')
        self.assertFalse(self.controller.solis_grid_dispatch_active)
        self.assertEqual(self.values['switch.tesla'].state,'on')


    async def test_fronius_factors_apply_once_before_clamp_in_shadow_and_live(self):
        self.controller.tesla_power_efficiency=0.95
        self.values['sensor.tesla_plan']=state(-4,unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.controller.tesla_command_w,-4210)
        self.assertEqual(self.controller.tesla_adjusted_target_w,-4000/0.95)
        self.assertEqual(self.controller.tesla_plan_w,-4000)
        self.assertEqual(self.calls,[])
        self.controller.enabled=True
        await self.controller.tick()
        self.assertEqual(self.values['number.tesla'].state,'-4210')
        self.assertEqual(self.controller.solis_grid_export_target_w,1000)
        self.values['sensor.tesla_plan']=state(4,unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.values['number.tesla'].state,'3800')
        self.controller.tesla_power_efficiency=0.5
        self.values['sensor.tesla_plan']=state(-4,unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.controller.tesla_adjusted_target_w,-8000)
        self.assertEqual(self.controller.tesla_command_w,-5000)
        self.assertIn('clipped',self.controller.tesla_limit_reason)
        self.assertEqual(self.controller._limits('leaf',4000),4000)
        self.values['sensor.grid_plan']=state(0,unit_of_measurement='kW')
        self.values['sensor.tesla_plan']=state(0,unit_of_measurement='kW')
        await self.controller.tick()
        self.assertEqual(self.controller.tesla_command_w,0)
