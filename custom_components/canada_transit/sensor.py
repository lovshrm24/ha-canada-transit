from datetime import datetime
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import ids


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data["source"] == "winnipeg":
        async_add_entities([TransitSensor(entry, "next", field) for field in ("due", "bus", "delay_seconds")])
    elif ids(entry.data) != {"*"}:
        async_add_entities([TransitSensor(entry, key, "delay_seconds") for key in ids(entry.data)])


class TransitSensor(CoordinatorEntity, SensorEntity):
    def __init__(self, entry, key, field):
        super().__init__(entry.runtime_data)
        self.key = key
        self.field = field
        self._attr_unique_id = f"{entry.entry_id}_{key}_{field}"
        prefix = entry.title if entry.data["source"] == "winnipeg" else f"{entry.data.get('agency', 'Calgary')} {key}"
        self._attr_name = f"{prefix} {field.replace('_', ' ')}"
        self._attr_icon = "mdi:bus"
        if field == "due":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif field == "delay_seconds":
            self._attr_native_unit_of_measurement = "s"

    @property
    def native_value(self):
        value = self.coordinator.data.get(self.key, {}).get(self.field)
        return datetime.fromisoformat(value) if value and self.field == "due" else value

    @property
    def extra_state_attributes(self):
        if self.field == "due":
            return self.coordinator.data
        return None
