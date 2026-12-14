"""Visible plan, status and controller targets."""
from homeassistant.components.sensor import SensorEntity
from .entity import DispatchEntity
from .mode import BATTERY_TOLERANCE_W, SHOULDER_BATTERY_EXIT_W

SENSORS = (
    ("mode", "Dispatch mode", None),
    ("status", "Dispatch status", None),
    ("solis_grid_export_target_w", "Solis grid export target", "W"),
    ("solis_grid_dispatch_status", "Solis grid dispatch status", None),
    ("decision_reason", "Dispatch decision reason", None),
    ("grid_target_w", "HAEO grid target", "W"),
    ("grid_actual_w", "Measured grid power", "W"),
    ("grid_error_w", "Grid tracking error", "W"),
    ("leaf_plan_w", "HAEO Leaf power", "W"),
    ("tesla_plan_w", "HAEO Tesla power", "W"),
    ("leaf_command_w", "Solis command", "W"),
    ("tesla_adjusted_target_w", "Fronius adjusted target", "W"),
    ("tesla_command_w", "Fronius command", "W"),

)
async def async_setup_entry(hass, entry, async_add_entities):
    if getattr(entry.runtime_data, "is_ev", False):
        from .ev_entities import EVStatus
        async_add_entities([EVStatus(entry.runtime_data)])
    else:
        async_add_entities([DispatchSensor(entry.runtime_data, *args) for args in SENSORS])

class DispatchSensor(DispatchEntity, SensorEntity):
    def __init__(self, coordinator, key, name, unit):
        super().__init__(coordinator, key, name)
        if unit is not None:
            self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self):
        return getattr(self.coordinator, self._key)

    @property
    def extra_state_attributes(self):
        if self._key != "status":
            return None
        selected = self.coordinator._selected_mode
        switch = self.coordinator.hass.states.get(self.coordinator.config["leaf_switch"])
        if selected is None:
            control = "No current plan decision; see status"
        elif selected == "Solar shoulder":
            control = "Native grid-export tracking"
        elif selected == "Self-use":
            control = "Hardware Self-use"
        else:
            control = "Forced battery power"
        return {
            "selected_mode": self.coordinator._selected_mode,
            "decision_reason": self.coordinator.decision_reason,
            "solis_control_request": control,
            "native_grid_dispatch_pending_or_active": self.coordinator.solis_grid_dispatch_active,
            "native_grid_dispatch_status": self.coordinator.solis_grid_dispatch_status,
            "fronius_power_efficiency": self.coordinator.tesla_power_efficiency,
            "fronius_adjusted_target_w": self.coordinator.tesla_adjusted_target_w,
            "dispatch_enabled": self.coordinator.enabled,
            "solis_self_use_switch": switch.state if switch else "missing",
            "shoulder_battery_entry_w": BATTERY_TOLERANCE_W,
            "shoulder_battery_exit_w": SHOULDER_BATTERY_EXIT_W,
            "telemetry_errors": dict(self.coordinator.telemetry_errors),
            "last_fault": self.coordinator.last_fault,
        }
