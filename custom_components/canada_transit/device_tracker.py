from homeassistant.components.device_tracker.config_entry import TrackerEntity
from homeassistant.components.device_tracker import SourceType
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import ids


async def async_setup_entry(hass, entry, async_add_entities):
    wanted = ids(entry.data)
    if wanted != {"*"}:
        async_add_entities([Bus(entry, key) for key in wanted])
        return

    known = set()

    @callback
    def discover():
        new = set(entry.runtime_data.data) - known
        if new:
            async_add_entities([Bus(entry, key) for key in sorted(new)])
            known.update(new)

    entry.async_on_unload(entry.runtime_data.async_add_listener(discover))
    discover()


class Bus(CoordinatorEntity, TrackerEntity):
    _attr_icon = "mdi:bus"

    def __init__(self, entry, key):
        super().__init__(entry.runtime_data)
        self.key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = f"{entry.data.get('agency', 'Calgary')} bus {key}"

    @property
    def source_type(self):
        return SourceType.GPS

    @property
    def available(self):
        return super().available and self.key in self.coordinator.data

    @property
    def latitude(self):
        return self.coordinator.data.get(self.key, {}).get("latitude")

    @property
    def longitude(self):
        return self.coordinator.data.get(self.key, {}).get("longitude")

    @property
    def extra_state_attributes(self):
        return {"canada_transit_vehicle": True, **self.coordinator.data.get(self.key, {})}
