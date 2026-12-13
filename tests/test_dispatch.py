"""Check normal dispatcher ticks and settings with simulated HA entities."""

from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
import asyncio
from unittest.mock import AsyncMock, Mock, patch
from homeassistant.components.number import RestoreNumber

from homeassistant.helpers import config_validation as cv
import voluptuous_serialize

# Import the controller without setting up an actual Home Assistant integration.
package = ModuleType("dispatch_under_test")
package.__path__ = [str(Path(__file__).parents[1] / "custom_components/haeo_dispatch")]
sys.modules.setdefault(package.__name__, package)
DispatchCoordinator = importlib.import_module("dispatch_under_test.coordinator").DispatchCoordinator
flow = importlib.import_module("dispatch_under_test.config_flow")


def state(value, **attributes):
    return SimpleNamespace(state=str(value), attributes=attributes, last_reported=datetime.now(timezone.utc))


class States:
    def __init__(self):
        self.values = {}

    def get(self, entity_id):
        return self.values.get(entity_id)

    def is_state(self, entity_id, value):
        current = self.get(entity_id)
        return current is not None and current.state == value


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.states = States()
        self.calls = []
        config = {
            "grid_positive_import": True, "leaf_positive_discharge": True,
            "tesla_positive_discharge": True, "fallback_mode": "hold",
        }
        for field in ("grid_plan", "leaf_plan", "tesla_plan", "grid_actual", "leaf_actual", "tesla_actual"):
            entity_id = "sensor." + field
            config[field] = entity_id
            self.states.values[entity_id] = state(0, unit_of_measurement="kW")
        for which in ("leaf", "tesla"):
            config[which + "_number"] = "number." + which
            config[which + "_switch"] = "switch." + which
            self.states.values["number." + which] = state(0, min=-5000, max=5000)
            self.states.values["switch." + which] = state("off")
        self.states.values["sensor.tesla_plan"] = state(-3.5, unit_of_measurement="kW")
        self.entry = SimpleNamespace(data=config, options={})
        self.hass = SimpleNamespace(
            states=self.states, services=SimpleNamespace(async_call=self.service_call)
        )
        self.controller = DispatchCoordinator(self.hass, self.entry)

    async def service_call(self, domain, service, data, blocking):
        self.calls.append((domain, service, dict(data)))
        if domain == "solis_modbus":
            return
        entity_id = data["entity_id"]
        self.states.values[entity_id].state = (
            str(data["value"]) if domain == "number" else "on" if service == "turn_on" else "off"
        )

    def grid(self, watts):
        self.states.values["sensor.grid_plan"] = state(watts / 1000, unit_of_measurement="kW")

    async def test_shadow_ticks_remember_selection_without_actuator_writes(self):
        for watts, expected in ((150, "Self-use"), (201, "Arbitrage"), (150, "Arbitrage"), (100, "Self-use")):
            self.grid(watts)
            await self.controller.tick()
            self.assertEqual(self.controller.mode, "Disabled")
            self.assertIn("Shadow | " + expected, self.controller.status)
        self.assertEqual(self.calls, [])

    async def test_live_ticks_use_same_thresholds_and_keep_battery_setpoints(self):
        self.controller.enabled = True
        self.grid(150)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Self-use")
        self.assertTrue(self.states.is_state("switch.leaf", "on"))
        self.assertEqual(self.controller.tesla_command_w, -3500)
        self.grid(201)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Arbitrage")
        self.assertTrue(self.states.is_state("switch.leaf", "off"))
        self.grid(150)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Arbitrage")
        self.grid(100)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Self-use")
        self.assertTrue(self.states.is_state("switch.leaf", "on"))

    async def test_telemetry_outages_keep_valid_commands_and_report_unknown_not_zero(self):
        self.controller.enabled = True
        self.grid(-10000)
        self.states.values["sensor.leaf_plan"] = state(4.21, unit_of_measurement="kW")
        for field in ("grid_actual", "leaf_actual", "tesla_actual"):
            self.states.values["sensor." + field].state = "unavailable"
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Arbitrage")
        self.assertEqual(self.controller.leaf_command_w, 4210)
        self.assertEqual(self.controller.tesla_command_w, -3500)
        self.assertIsNone(self.controller.grid_actual_w)
        self.assertIsNone(self.controller.grid_error_w)
        self.assertEqual(set(self.controller.telemetry_errors), {"grid_actual", "leaf_actual", "tesla_actual"})
        self.assertNotIn("fallback", self.controller.status)
        self.assertFalse(any(service == "turn_on" for _, service, _ in self.calls))
        for field in ("grid_actual", "leaf_actual", "tesla_actual"):
            self.states.values["sensor." + field] = state(0.5, unit_of_measurement="kW")
        await self.controller.tick()
        self.assertEqual(self.controller.telemetry_errors, {})
        self.assertEqual(self.controller.grid_actual_w, 500)
        self.assertEqual(self.controller.grid_error_w, 10500)

    async def test_plan_outage_and_stale_plan_still_fall_back_and_latch_reason(self):
        self.controller.enabled = True
        self.controller.config["fallback_mode"] = "self_use"
        self.grid(-10000)
        self.states.values["sensor.grid_plan"].state = "unavailable"
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Error")
        self.assertTrue(self.states.is_state("switch.leaf", "on"))
        self.assertTrue(self.states.is_state("switch.tesla", "on"))
        self.assertEqual(self.controller.last_fault["kind"], "plan_input")
        reason = dict(self.controller.last_fault)
        self.grid(-10000)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Solar shoulder")
        self.assertEqual(self.controller.last_fault, reason)
        self.states.values["sensor.grid_plan"].last_reported -= timedelta(minutes=16)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Error")
        self.assertIn("stale", self.controller.last_fault["reason"])

    async def test_invalid_plan_resets_hysteresis_in_shadow_and_live_modes(self):
        for enabled in (False, True):
            self.controller.enabled = enabled
            self.grid(201)
            await self.controller.tick()
            self.states.values["sensor.grid_plan"].state = "unavailable"
            await self.controller.tick()
            self.assertEqual(self.controller.mode, "Error")
            self.assertIsNone(self.controller._selected_mode)
            self.grid(150)
            await self.controller.tick()
            self.assertEqual(self.controller._selected_mode, "Self-use")

    async def test_explicit_stop_resets_hysteresis(self):
        self.grid(201)
        await self.controller.tick()
        await self.controller._safe_stop("User disabled dispatch")
        self.assertIsNone(self.controller._selected_mode)

    async def test_actuator_fault_resets_hysteresis_before_recovery(self):
        self.controller.enabled = True
        self.grid(201)
        await self.controller.tick()
        self.states.values["number.tesla"].attributes.pop("min")
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Error")
        self.assertIsNone(self.controller._selected_mode)
        self.states.values["number.tesla"].attributes["min"] = -5000
        self.grid(150)
        await self.controller.tick()
        self.assertEqual(self.controller.mode, "Self-use")

    async def test_options_override_saved_data_and_survive_recreation(self):
        self.entry.data["grid_deadband_w"] = 10
        self.entry.options = {"grid_deadband_w": 250, "grid_hysteresis_w": 50}
        for _ in range(2):
            controller = DispatchCoordinator(self.hass, self.entry)
            self.assertFalse(controller.enabled)
            self.grid(300)
            await controller.tick()
            self.assertEqual(controller._selected_mode, "Self-use")
            self.grid(301)
            await controller.tick()
            self.assertEqual(controller._selected_mode, "Arbitrage")
            self.grid(250)
            await controller.tick()
            self.assertEqual(controller._selected_mode, "Self-use")


class SettingsTests(unittest.TestCase):
    def valid_input(self):
        return {"name": "Test", **{key: domain + "." + key for key, _, domain in flow.FIELDS}}

    def test_existing_entries_get_default_thresholds(self):
        result = flow.schema()(self.valid_input())
        self.assertEqual(result["grid_deadband_w"], 100)
        self.assertEqual(result["grid_hysteresis_w"], 100)

    def test_telemetry_mappings_are_optional(self):
        data = self.valid_input()
        for key in ("grid_actual", "leaf_actual", "tesla_actual"):
            data.pop(key)
        result = flow.schema()(data)
        self.assertNotIn("grid_actual", result)
        fields = voluptuous_serialize.convert(flow.schema(), custom_serializer=cv.custom_serializer)
        actual = next(field for field in fields if field["name"] == "grid_actual")
        self.assertFalse(actual["required"])

    def test_settings_validate_fractional_and_invalid_thresholds(self):
        for key in ("grid_deadband_w", "grid_hysteresis_w"):
            for value in (-1, float("nan"), float("inf"), "invalid"):
                with self.subTest(key=key, value=value):
                    self.assertEqual(
                        flow.validate_grid_settings({**self.valid_input(), key: value}),
                        {key: "invalid_grid_threshold"},
                    )
            result = flow.schema()({**self.valid_input(), key: "25.5"})
            self.assertEqual(result[key], 25.5)

    def test_threshold_fields_serialize_as_numeric_settings(self):
        fields = voluptuous_serialize.convert(flow.schema(), custom_serializer=cv.custom_serializer)
        numeric = [field for field in fields if field["name"] in ("grid_deadband_w", "grid_hysteresis_w")]
        self.assertEqual(len(numeric), 2)
        self.assertTrue(all(field["selector"]["number"]["unit_of_measurement"] == "W" for field in numeric))


    def test_native_dispatch_address_defaults_and_validation(self):
        result = flow.schema()(self.valid_input())
        self.assertEqual(result['solis_dispatch_host'], '')
        self.assertEqual(result['solis_dispatch_slave'], 1)
        result = flow.schema()({**self.valid_input(), 'solis_dispatch_host': '192.0.2.1', 'solis_dispatch_slave': 2})
        self.assertEqual(result['solis_dispatch_host'], '192.0.2.1')
        self.assertEqual(result['solis_dispatch_slave'], 2)
        for invalid in (0, 248):
            with self.assertRaises(Exception):
                flow.schema()({**self.valid_input(), 'solis_dispatch_slave': invalid})


class EfficiencyEntityTests(unittest.IsolatedAsyncioTestCase):
    def coordinator(self):
        return SimpleNamespace(unique_prefix='test', add_listener=lambda entity: None,
                               tesla_power_efficiency=1.0, _running=asyncio.Lock(), tick=AsyncMock())

    async def test_restore_number_roundtrip_and_immediate_reconcile(self):
        number = importlib.import_module('dispatch_under_test.number')
        coordinator = self.coordinator()
        entity = number.FroniusMultiplier(coordinator,'tesla_power_efficiency','Fronius AC/DC efficiency')
        self.assertEqual(entity.native_value,1.0)
        entity.async_write_ha_state=Mock()
        await entity.async_set_native_value(0.95)
        self.assertEqual(entity.native_value,0.95)
        coordinator.tick.assert_awaited_once()
        stored=entity.extra_restore_state_data
        self.assertEqual(stored.native_value,0.95)
        new_coordinator=self.coordinator()
        restored=number.FroniusMultiplier(new_coordinator,'tesla_power_efficiency','Fronius AC/DC efficiency')
        with patch.object(RestoreNumber,'async_added_to_hass',new=AsyncMock()), patch.object(restored,'async_get_last_number_data',new=AsyncMock(return_value=stored)):
            await restored.async_added_to_hass()
        self.assertEqual(restored.native_value,0.95)
        new_coordinator.tick.assert_not_awaited()

    async def test_invalid_restore_uses_identity_and_invalid_control_is_rejected(self):
        number=importlib.import_module('dispatch_under_test.number')
        coordinator=self.coordinator()
        entity=number.FroniusMultiplier(coordinator,'tesla_power_efficiency','Fronius AC/DC efficiency')
        with patch.object(RestoreNumber,'async_added_to_hass',new=AsyncMock()), patch.object(entity,'async_get_last_number_data',new=AsyncMock(return_value=SimpleNamespace(native_value=float('nan')))):
            await entity.async_added_to_hass()
        self.assertEqual(entity.native_value,1.0)
        for value in (0,1.1,-0.95,float('nan')):
            with self.assertRaises(ValueError):
                await entity.async_set_native_value(value)
        coordinator.tick.assert_not_awaited()


class EnabledPersistenceTests(unittest.IsolatedAsyncioTestCase):
    setUp = DispatchTests.setUp
    service_call = DispatchTests.service_call
    grid = DispatchTests.grid

    async def test_saved_on_off_and_no_history_migration(self):
        store = SimpleNamespace(async_load=AsyncMock(return_value={"enabled": True}), async_save=AsyncMock())
        self.entry.entry_id = "test_entry"
        with patch("dispatch_under_test.coordinator.Store", return_value=store):
            await self.controller.async_load_enabled()
        self.assertTrue(self.controller.enabled)
        await self.controller.async_restore_switch(state("off"))
        self.assertTrue(self.controller.enabled)
        self.controller.tick = AsyncMock()
        await self.controller.disable()
        store.async_save.assert_awaited_with({"enabled": False})
        await self.controller.enable()
        store.async_save.assert_awaited_with({"enabled": True})
        self.controller.tick.assert_awaited_once()
        self.assertTrue(self.controller.enabled)

    async def test_upgrade_uses_previous_switch_but_new_install_and_explicit_off_stay_off(self):
        for prior, expected in (("on", True), ("off", False), ("unavailable", False), (None, False)):
            controller = DispatchCoordinator(self.hass, self.entry)
            controller._enabled_store = SimpleNamespace(async_save=AsyncMock())
            await controller.async_restore_switch(state(prior) if prior else None)
            self.assertEqual(controller.enabled, expected)
            controller._enabled_store.async_save.assert_awaited_with({"enabled": expected})

    async def test_persistence_failure_never_enables_or_writes(self):
        self.controller._enabled_store = SimpleNamespace(async_save=AsyncMock(side_effect=OSError("storage failed")))
        self.controller.tick = AsyncMock()
        with self.assertRaises(OSError):
            await self.controller.enable()
        self.assertFalse(self.controller.enabled)
        self.controller.tick.assert_not_awaited()
        self.assertEqual(self.calls, [])

    async def test_unload_safe_stop_does_not_overwrite_saved_operator_intent(self):
        self.controller.enabled = True
        self.controller._enabled_store = SimpleNamespace(async_save=AsyncMock())
        self.controller.solis_grid_dispatch_active = True
        self.controller._safe_stop = AsyncMock()
        await self.controller.stop()
        self.controller._enabled_store.async_save.assert_not_awaited()
        self.controller._safe_stop.assert_awaited_once()

    async def test_unchanged_fault_logs_once_and_recovery_rearms_warning(self):
        self.states.values["sensor.grid_plan"].state = "unavailable"
        with patch("dispatch_under_test.coordinator._LOGGER") as logger:
            await self.controller.tick()
            await self.controller.tick()
            self.assertEqual(logger.warning.call_count, 1)
            self.grid(0)
            await self.controller.tick()
            logger.info.assert_called_with("Dispatch recovered")
            self.states.values["sensor.grid_plan"].state = "unavailable"
            await self.controller.tick()
            self.assertEqual(logger.warning.call_count, 2)

    async def test_disable_storage_failure_still_stops_hardware(self):
        self.controller.enabled = True
        self.controller._enabled_store = SimpleNamespace(async_save=AsyncMock(side_effect=OSError("storage failed")))
        self.controller._safe_stop = AsyncMock()
        with self.assertRaises(OSError):
            await self.controller.disable()
        self.assertFalse(self.controller.enabled)
        self.controller._safe_stop.assert_awaited_once()

    async def test_switch_addition_restores_before_any_dispatch_tick(self):
        from homeassistant.helpers.restore_state import RestoreEntity
        module = importlib.import_module("dispatch_under_test.switch")
        self.entry.entry_id = "test_entry"
        entity = module.EnableDispatch(self.controller)
        self.controller.tick = AsyncMock()
        with patch.object(RestoreEntity, "async_added_to_hass", new=AsyncMock()), \
             patch.object(entity, "async_get_last_state", new=AsyncMock(return_value=state("on"))):
            await entity.async_added_to_hass()
        self.assertTrue(entity.is_on)
        self.controller.tick.assert_not_awaited()

    async def test_persistent_actuator_fault_does_not_report_false_recovery(self):
        self.controller.enabled = True
        self.controller._dispatch = AsyncMock(side_effect=RuntimeError("write failed"))
        self.controller._safe_stop = AsyncMock()
        with patch("dispatch_under_test.coordinator._LOGGER") as logger:
            await self.controller.tick()
            await self.controller.tick()
            self.assertEqual(logger.warning.call_count, 1)
            logger.info.assert_not_called()
            self.controller._dispatch = AsyncMock()
            await self.controller.tick()
            logger.info.assert_called_once_with("Dispatch recovered")
