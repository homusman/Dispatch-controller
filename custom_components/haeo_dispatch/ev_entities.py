"""Independent EV controller enable and status entities."""
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from .entity import DispatchEntity


class EVEnable(DispatchEntity, SwitchEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, "ev_enabled", "EV charging enabled")

    @property
    def is_on(self):
        return self.coordinator.enabled

    @property
    def extra_state_attributes(self):
        return {"ev_controller": True, "request_entity": self.coordinator.config.get("request_entity"),
                "missing_bindings": self.coordinator.missing_bindings()}

    async def async_turn_on(self, **kwargs):
        await self.coordinator.enable()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.disable()


class EVStatus(DispatchEntity, SensorEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, "ev_status", "EV charging status")

    @property
    def native_value(self):
        return self.coordinator.status

    @property
    def extra_state_attributes(self):
        return {"ev_controller": True, "request_entity": self.coordinator.config.get("request_entity"),
                "enabled": self.coordinator.enabled, "reason": self.coordinator.reason,
                "requested_power_kw": self.coordinator.requested_power_kw,
                "missing_bindings": self.coordinator.missing_bindings(),
                "plugged_entity": self.coordinator.config.get("plugged_entity"),
                "charge_switch": self.coordinator.config.get("charge_switch"),
                "limit_number": self.coordinator.config.get("limit_number"),
                "soc_entity": self.coordinator.config.get("soc_entity"),
                "ceiling_entity": self.coordinator.config.get("ceiling_entity"),
                "power_entity": self.coordinator.config.get("power_entity"),
                "deadline_protection": self.coordinator.config.get("deadline_protection", True)}
