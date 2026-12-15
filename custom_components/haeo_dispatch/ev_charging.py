"""Opt-in EV actuation: follow HAEO, with a bounded departure safeguard."""
from __future__ import annotations
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import math
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_time_interval, async_track_state_change_event
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
UTC = timezone.utc


def finite(value, name, minimum=0, maximum=100000):
    value = float(value)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"Invalid {name}")
    return value


def limit_setting(power_kw, unit, attributes, config):
    """Round down to a supported limit; never round a small plan up to charging."""
    phases = int(config.get("phases", 1))
    voltage = float(config.get("voltage", 230))
    per_unit = {"A": phases * voltage / 1000, "kW": 1.0, "W": 0.001}.get(unit)
    if per_unit is None:
        raise ValueError("Charging limit number must use A, W or kW")
    maximum_kw = float(config.get("max_power_kw", 7))
    maximum_kw = min(maximum_kw, float(config.get("max_current_a", 32)) * phases * voltage / 1000)
    desired = min(power_kw, maximum_kw) / per_unit
    origin = float(attributes.get("min", 0))
    minimum = max(origin, float(config.get("min_current_a", 6)) * phases * voltage / 1000 / per_unit)
    maximum = finite(attributes.get("max", desired), "limit maximum")
    step = finite(attributes.get("step", 1 if unit != "kW" else 0.1), "limit step", 0.000001)
    desired = min(desired, maximum)
    if desired + 1e-9 < minimum:
        return None
    rounded = origin + math.floor((desired - origin + 1e-9) / step) * step
    return round(rounded, 6) if rounded + 1e-9 >= minimum else None


class EVChargingCoordinator:
    is_ev = True

    def __init__(self, hass, entry):
        self.hass, self.entry = hass, entry
        self.config = {**entry.data, **entry.options}
        self.enabled = False
        self.status = "Charger control is off"
        self.requested_power_kw = 0.0
        self.reason = "Configure bindings, then explicitly enable control"
        self._listeners, self._unsubs = [], []
        self._lock = asyncio.Lock()
        self._store = None
        self._owned = False
        self._last_limit_request = None
        self._last_error = None
        self._request = {}

    @property
    def unique_prefix(self):
        return self.entry.entry_id

    @property
    def device_info(self):
        return {"identifiers": {("haeo_dispatch", self.entry.entry_id)}, "name": self.entry.title,
                "manufacturer": "Homusman", "model": "HAEO EV charging controller"}

    def add_listener(self, entity):
        self._listeners.append(entity)

    def update(self):
        for entity in self._listeners:
            if entity.hass is not None:
                entity.async_write_ha_state()

    def _state(self, key):
        entity = self.config.get(key)
        state = self.hass.states.get(entity) if entity else None
        if state is None or state.state in ("unknown", "unavailable", "none", ""):
            raise ValueError(f"Waiting for {key.replace('_', ' ')}")
        return state

    def missing_bindings(self):
        missing = [key for key in ("request_entity", "plan_entity", "plugged_entity", "soc_entity", "limit_number") if not self.config.get(key)]
        if not self.config.get("charge_switch") and not all(self.config.get(key) for key in ("start_button", "stop_button", "charging_state")):
            missing.append("charge_switch or start/stop buttons and charging_state")
        return missing

    def _charging(self):
        state = self._state("charge_switch" if self.config.get("charge_switch") else "charging_state")
        if state.state not in ("on", "off"):
            raise ValueError("Charging state must be on or off")
        return state.state == "on"

    async def _stop_charge(self):
        if not self._owned:
            return
        try:
            if not self._charging():
                return
        except ValueError:
            pass  # A stop is still attempted when actuator feedback is unavailable.
        if self.config.get("charge_switch"):
            await self.hass.services.async_call("switch", "turn_off", {"entity_id": self.config["charge_switch"]}, blocking=True)
        else:
            await self.hass.services.async_call("button", "press", {"entity_id": self.config["stop_button"]}, blocking=True)

    async def async_load_enabled(self):
        self._store = Store(self.hass, 1, f"haeo_dispatch.ev_enabled.{self.entry.entry_id}")
        stored = await self._store.async_load()
        self.enabled = isinstance(stored, dict) and stored.get("enabled") is True
        if self.enabled and self.missing_bindings():
            self.enabled = False
            await self._store.async_save({"enabled": False})
        self._owned = self.enabled

    async def async_restore_switch(self, previous):
        # Explicit stored intent is the only authority; first installations stay off.
        return

    async def enable(self):
        missing = self.missing_bindings()
        if missing:
            raise ServiceValidationError("Configure " + ", ".join(missing))
        if self._store is not None:
            await self._store.async_save({"enabled": True})
        self.enabled = self._owned = True
        await self.tick()

    async def disable(self):
        self.enabled = False
        try:
            if self._store is not None:
                await self._store.async_save({"enabled": False})
        finally:
            async with self._lock:
                await self._stop_charge()
                self.status, self.reason = "Charger control is off", "Disabled by operator"
                self.update()

    async def start(self):
        ids = [value for key, value in self.config.items() if key.endswith(("_entity", "_number", "_switch", "_button", "_state")) and isinstance(value, str) and "." in value]
        self._unsubs.append(async_track_time_interval(self.hass, self.tick, timedelta(seconds=20)))
        if ids:
            self._unsubs.append(async_track_state_change_event(self.hass, ids, self._changed))
        await self.tick()

    @callback
    def _changed(self, event):
        self.hass.async_create_task(self.tick())

    async def stop(self):
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        async with self._lock:
            try:
                await self._stop_charge()
            except Exception as exc:
                _LOGGER.warning("Could not stop EV charging during unload: %s", exc)

    def _request_data(self):
        state = self._state("request_entity")
        if state.attributes.get("request_api_version") != 1 or state.attributes.get("charging_request") is not True:
            raise ValueError("Choose an unPlugged Charge schedule entity with the family charging update")
        data = dict(state.attributes)
        finite(data.get("minimum_soc"), "required charge", 0, 100)
        if data.get("control_mode", "Automatic") not in ("Automatic", "Charge now", "Paused"):
            raise ValueError("Unknown charging preference")
        return data

    def _decision(self, data, soc, ceiling, now):
        mode = data.get("control_mode", "Automatic")
        minimum = finite(data["minimum_soc"], "required charge", 0, 100)
        if soc >= ceiling - 0.1:
            return 0.0, "Car charge limit reached" if minimum <= ceiling else "Car limit is below the requested minimum"
        if mode == "Paused":
            return 0.0, "Paused by family"
        maximum = finite(self.config.get("max_power_kw", 7), "maximum charging power", 0.1, 50)
        limit = self._state("limit_number")
        unit = limit.attributes.get("unit_of_measurement")
        setting = limit_setting(maximum, unit, limit.attributes, self.config)
        if setting is None or setting <= 0:
            raise ValueError("Configured charger limits cannot supply the minimum charging current")
        per_unit = {"A": int(self.config.get("phases", 1)) * float(self.config.get("voltage", 230)) / 1000, "W": 0.001, "kW": 1.0}[unit]
        maximum = setting * per_unit
        if mode == "Charge now" and soc < min(minimum, ceiling) - 0.1:
            return maximum, "Charging promptly to the required minimum"
        if data.get("mode", "Off") in ("Off", "Skip"):
            return 0.0, "No charging scheduled"
        deadline = data.get("finish_by") or data.get("ready_by")
        if deadline and self.config.get("deadline_protection", True) and soc < min(minimum, ceiling) - 0.1:
            at = datetime.fromisoformat(deadline)
            if at.tzinfo is None:
                raise ValueError("Charging deadline must include a timezone")
            capacity = finite(data.get("capacity_kwh"), "EV capacity", 1, 250)
            needed = capacity * (min(minimum, ceiling) - soc) / 100 / 0.9
            if (at - now).total_seconds() / 3600 <= needed / maximum * 1.15 + 1 / 6:
                return maximum, "Charging to protect departure minimum (best effort)"
        plan = self._state("plan_entity")
        last = getattr(plan, "last_reported", None) or plan.last_updated
        age = (now - last).total_seconds()
        if not 0 <= age <= 900:
            raise ValueError("HAEO EV plan is stale")
        revision = data.get("request_updated_at")
        if revision and last < datetime.fromisoformat(revision):
            raise ValueError("Waiting for HAEO to evaluate the updated charging request")
        power = finite(plan.state, "HAEO EV power", -50000, 50000)
        unit = plan.attributes.get("unit_of_measurement")
        if unit == "W":
            power /= 1000
        elif unit != "kW":
            raise ValueError("HAEO EV plan must use W or kW")
        finite(power, "HAEO EV power", -50, 50)
        if not self.config.get("plan_positive_charge", True):
            power = -power
        return max(0.0, min(power, maximum)), "Following HAEO" if mode != "Charge now" else "Minimum reached; following HAEO"

    async def tick(self, now=None):
        if self._lock.locked():
            return
        async with self._lock:
            try:
                if not self.enabled:
                    self.status = "Charger control is off"
                    self.reason = "Configure " + ", ".join(self.missing_bindings()) if self.missing_bindings() else "Ready for explicit enable"
                    return
                data = self._request_data()
                self._request = data
                plugged = self._state("plugged_entity")
                if plugged.state not in ("on", "off"):
                    raise ValueError("Plugged-in state must be on or off")
                if plugged.state == "off":
                    await self._stop_charge()
                    self.status, self.reason, self.requested_power_kw = "Not plugged in", "Plug in when you get home", 0
                    return
                soc_state = self._state("soc_entity")
                now = now if isinstance(now, datetime) else datetime.now(UTC)
                stamp = getattr(soc_state, "last_reported", None) or soc_state.last_updated
                if not 0 <= (now - stamp).total_seconds() <= 60 * float(self.config.get("soc_max_age_minutes", 60)):
                    raise ValueError("Car SoC is stale; refresh the vehicle integration")
                soc = finite(soc_state.state, "car SoC", 0, 100)
                ceiling = finite(self.config.get("fallback_ceiling_soc", 80), "charge ceiling", 0, 100)
                if self.config.get("ceiling_entity"):
                    ceiling = finite(self._state("ceiling_entity").state, "car charge limit", 0, 100)
                target, reason = self._decision(data, soc, ceiling, now)
                self.requested_power_kw, self.reason = target, reason
                limit = self._state("limit_number")
                setting = limit_setting(target, limit.attributes.get("unit_of_measurement"), limit.attributes, self.config)
                if setting is None:
                    await self._stop_charge()
                    self.status = "Waiting" if target > 0 else "Stopped"
                    self.reason = reason if target == 0 else "HAEO power is below the charger's minimum; waiting"
                    return
                current = finite(limit.state, "charger limit")
                if abs(current - setting) > 1e-6:
                    previous = self._last_limit_request
                    if previous is None or previous[0] != setting or (now - previous[1]).total_seconds() >= 60:
                        if self.enabled:
                            await self.hass.services.async_call("number", "set_value", {"entity_id": self.config["limit_number"], "value": setting}, blocking=True)
                            self._last_limit_request = setting, now
                    limit = self._state("limit_number")
                    if abs(finite(limit.state, "charger limit") - setting) > 1e-6:
                        await self._stop_charge()
                        self.status = "Waiting for charge-limit confirmation"
                        return
                # Recheck an intervening Pause/disable after an awaited API call.
                latest = self._request_data()
                if (not self.enabled or latest.get("control_mode") == "Paused"
                        or latest.get("request_updated_at") != data.get("request_updated_at")
                        or self._state("plugged_entity").state != "on"
                        or (latest.get("mode", "Off") in ("Off", "Skip") and latest.get("control_mode") != "Charge now")):

                    await self._stop_charge()
                    self.status = "Stopped"
                    return
                current_ceiling = finite(self._state("ceiling_entity").state, "car charge limit", 0, 100) if self.config.get("ceiling_entity") else ceiling
                if finite(self._state("soc_entity").state, "car SoC", 0, 100) >= current_ceiling - 0.1:
                    await self._stop_charge()
                    self.status, self.reason = "Stopped", "Car charge limit reached"
                    return
                if not self._charging():
                    if self.config.get("charge_switch"):
                        await self.hass.services.async_call("switch", "turn_on", {"entity_id": self.config["charge_switch"]}, blocking=True)
                    else:
                        await self.hass.services.async_call("button", "press", {"entity_id": self.config["start_button"]}, blocking=True)
                self.status = "Charging requested" if self._charging() else "Waiting for car to confirm start"
                if self._last_error:
                    _LOGGER.info("EV charging inputs recovered")
                    self._last_error = None
            except Exception as exc:
                self.status, self.reason = "Needs attention", str(exc)
                self.requested_power_kw = 0
                if self._last_error != str(exc):
                    _LOGGER.warning("EV charging: %s", exc)
                    self._last_error = str(exc)
                try:
                    await self._stop_charge()
                except Exception as stop_error:
                    self.reason += "; stop could not be confirmed: " + str(stop_error)
            finally:
                self.update()
