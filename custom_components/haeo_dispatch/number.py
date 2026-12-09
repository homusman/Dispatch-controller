"""Persistent Fronius/Tesla DC-to-AC command conversion efficiency."""
import logging
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory
from .entity import DispatchEntity
from .power_scaling import DEFAULT_MULTIPLIER, MIN_MULTIPLIER, MAX_MULTIPLIER, validate_multiplier

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([
        FroniusMultiplier(entry.runtime_data, "tesla_power_efficiency", "Fronius AC/DC efficiency"),
    ])


class FroniusMultiplier(DispatchEntity, RestoreNumber):
    _attr_native_min_value = MIN_MULTIPLIER
    _attr_native_max_value = MAX_MULTIPLIER
    _attr_native_step = 0.001
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:tune"

    @property
    def native_value(self):
        return getattr(self.coordinator, self._key)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        restored = await self.async_get_last_number_data()
        if restored is not None:
            try:
                value = validate_multiplier(restored.native_value)
            except (ValueError, TypeError):
                value = DEFAULT_MULTIPLIER
                _LOGGER.warning("Invalid restored %s; using 1.0", self._key)
            setattr(self.coordinator, self._key, value)

    async def async_set_native_value(self, value):
        factor = validate_multiplier(value)
        async with self.coordinator._running:
            setattr(self.coordinator, self._key, factor)
        self.async_write_ha_state()
        await self.coordinator.tick()

    @property
    def extra_state_attributes(self):
        return {
            "discharge_formula": "AC watts = HAEO DC watts x efficiency",
            "charge_formula": "AC watts = HAEO DC watts / efficiency",
            "value_format": "fraction, e.g. 0.95 means 95 percent",
        }
