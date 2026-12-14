"""Automatic dispatch enable/disable."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.restore_state import RestoreEntity
from .entity import DispatchEntity

async def async_setup_entry(hass, entry, async_add_entities):
    if getattr(entry.runtime_data, "is_ev", False):
        from .ev_entities import EVEnable
        async_add_entities([EVEnable(entry.runtime_data)])
    else:
        async_add_entities([EnableDispatch(entry.runtime_data)])

class EnableDispatch(DispatchEntity, SwitchEntity, RestoreEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, "enabled", "Dispatch enabled")

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        await self.coordinator.async_restore_switch(await self.async_get_last_state())

    @property
    def is_on(self):
        return self.coordinator.enabled

    async def async_turn_on(self, **kwargs):
        await self.coordinator.enable()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.disable()
