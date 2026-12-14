"""Config flow for HAEO Dispatch Controller."""
from __future__ import annotations
import voluptuous as vol
import uuid
import math
from homeassistant import config_entries
from homeassistant.helpers import selector
from .const import DOMAIN, TELEMETRY_FIELDS
from .mode import DEFAULT_GRID_DEADBAND_W, DEFAULT_GRID_HYSTERESIS_W, nonnegative_watts

FIELDS = [
    ("grid_plan", "HAEO grid active power (+import, kW)", "sensor"),
    ("leaf_plan", "HAEO Leaf active power (+discharge, kW)", "sensor"),
    ("tesla_plan", "HAEO Tesla active power (+discharge, kW)", "sensor"),
    ("grid_actual", "Actual grid power (W or kW)", "sensor"),
    ("leaf_actual", "Solis measured battery power (W or kW)", "sensor"),
    ("tesla_actual", "Fronius measured battery power (W or kW)", "sensor"),
    ("leaf_soc", "Leaf SoC (%)", "sensor"),
    ("tesla_soc", "Tesla SoC (%)", "sensor"),
    ("leaf_number", "Solis forced battery power", "number"),
    ("tesla_number", "Fronius forced battery power", "number"),
    ("leaf_switch", "Solis Self-Use Mode", "switch"),
    ("tesla_switch", "Fronius Self-Use Mode", "switch"),
]
def schema(values=None):
    values = values or {}
    fields = {
        vol.Required("name", default=values.get("name", "HAEO Dispatch")): str,
        vol.Required("grid_positive_import", default=values.get("grid_positive_import", True)): bool,
        vol.Required("leaf_positive_discharge", default=values.get("leaf_positive_discharge", True)): bool,
        vol.Required("tesla_positive_discharge", default=values.get("tesla_positive_discharge", True)): bool,
        vol.Optional("solis_dispatch_host", default=values.get("solis_dispatch_host", "")): str,
        vol.Optional("solis_dispatch_slave", default=values.get("solis_dispatch_slave", 1)): vol.All(vol.Coerce(int), vol.Range(min=1, max=247)),
        vol.Required("fallback_mode", default=values.get("fallback_mode", "hold")): vol.In(["hold", "self_use"]),
        vol.Required("grid_deadband_w", default=values.get("grid_deadband_w", DEFAULT_GRID_DEADBAND_W)): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="W")
        ),
        vol.Required("grid_hysteresis_w", default=values.get("grid_hysteresis_w", DEFAULT_GRID_HYSTERESIS_W)): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="W")
        ),
    }
    for key, _label, domain in FIELDS:
        marker = vol.Optional if key in TELEMETRY_FIELDS else vol.Required
        fields[marker(key, default=values.get(key) or vol.UNDEFINED)] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=domain)
        )
    return vol.Schema(fields)


EV_FIELDS = {
    "request_entity": ["select"], "plan_entity": ["sensor"], "plugged_entity": ["binary_sensor"],
    "soc_entity": ["sensor"], "ceiling_entity": ["number", "sensor"], "limit_number": ["number"],
    "charge_switch": ["switch"], "start_button": ["button"], "stop_button": ["button"],
    "charging_state": ["binary_sensor"], "power_entity": ["sensor"],
}


def ev_schema(values=None):
    values = values or {}
    fields = {vol.Required("name", default=values.get("name", "EV charging")): str}
    for key, domains in EV_FIELDS.items():
        fields[vol.Optional(key, description={"suggested_value": values.get(key)})] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=domains))
    for key, default, minimum, maximum in (
        ("max_power_kw", 7.0, 0.1, 50), ("voltage", 230, 100, 300),
        ("min_current_a", 6, 1, 32), ("max_current_a", 32, 1, 100),
        ("fallback_ceiling_soc", 80, 0, 100), ("soc_max_age_minutes", 60, 1, 1440),
    ):
        fields[vol.Required(key, default=values.get(key, default))] = vol.All(vol.Coerce(float), vol.Range(min=minimum, max=maximum))
    fields[vol.Required("phases", default=values.get("phases", 1))] = vol.In([1, 3])
    fields[vol.Required("plan_positive_charge", default=values.get("plan_positive_charge", True))] = bool
    fields[vol.Required("deadline_protection", default=values.get("deadline_protection", True))] = bool
    return vol.Schema(fields)


def validate_ev(values):
    if any(not math.isfinite(float(values[key])) for key in ("max_power_kw", "voltage", "min_current_a", "max_current_a", "fallback_ceiling_soc", "soc_max_age_minutes")):
        return {"base": "invalid_ev_limits"}
    if values["min_current_a"] > values["max_current_a"]:
        return {"base": "invalid_ev_limits"}
    return {}


def ev_binding_conflict(hass, values, exclude=None):
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == exclude or entry.data.get("controller_type") != "ev":
            continue
        other = {**entry.data, **entry.options}
        if any(values.get(key) and values.get(key) == other.get(key) for key in
               ("request_entity", "charge_switch", "limit_number", "start_button", "stop_button")):
            return {"base": "ev_already_bound"}
    return {}


def validate_grid_settings(values):
    """Validate grid thresholds before saving setup or options."""
    errors = {}
    for key, default in (
        ("grid_deadband_w", DEFAULT_GRID_DEADBAND_W),
        ("grid_hysteresis_w", DEFAULT_GRID_HYSTERESIS_W),
    ):
        try:
            values[key] = nonnegative_watts(values.get(key, default))
        except (ValueError, TypeError):
            errors[key] = "invalid_grid_threshold"
    return errors


class HAEOConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is None:
            return self.async_show_menu(step_id="user", menu_options=["battery", "ev"])
        return await self.async_step_battery(user_input)

    async def async_step_ev(self, user_input=None):
        errors = {}
        if user_input is not None:
            errors = validate_ev(user_input) or ev_binding_conflict(self.hass, user_input)
            if not errors:
                await self.async_set_unique_id("ev_" + uuid.uuid4().hex)
                return self.async_create_entry(title=user_input["name"], data={**user_input, "controller_type": "ev"})
        return self.async_show_form(step_id="ev", data_schema=ev_schema(user_input), errors=errors)

    async def async_step_battery(self, user_input=None):
        errors = {}
        if user_input is not None:
            errors = validate_grid_settings(user_input)
            if not errors:
                await self.async_set_unique_id("single_controller")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input["name"], data=user_input
                )
        return self.async_show_form(step_id="battery", data_schema=schema(user_input), errors=errors)

    @staticmethod
    def async_get_options_flow(config_entry):
        return HAEOOptionsFlow()


class HAEOOptionsFlow(config_entries.OptionsFlow):
    """Allow editing sensors, signs and actuators without removing hub."""

    async def async_step_init(self, user_input=None):
        if self.config_entry.data.get("controller_type") == "ev":
            return await self.async_step_ev(user_input)
        errors = {}
        if user_input is not None:
            errors = validate_grid_settings(user_input)
            if not errors:
                return self.async_create_entry(title="", data={
                    **user_input, **{key: user_input.get(key) for key in TELEMETRY_FIELDS}
                })
        current = user_input if user_input is not None else {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init", data_schema=schema(current), errors=errors,
        )


    async def async_step_ev(self, user_input=None):
        errors = {}
        if user_input is not None:
            errors = validate_ev(user_input) or ev_binding_conflict(self.hass, user_input, self.config_entry.entry_id)
            if not errors:
                return self.async_create_entry(title="", data={**user_input, **{key: user_input.get(key) for key in EV_FIELDS}})
        current = user_input if user_input is not None else {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="ev", data_schema=ev_schema(current), errors=errors)
