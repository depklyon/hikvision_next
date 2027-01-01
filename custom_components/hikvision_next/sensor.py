"""Platform for sensor integration."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from . import HikvisionConfigEntry
from .const import CONF_ALARM_SERVER_HOST, EVENTS_COORDINATOR, SECONDARY_COORDINATOR
from .isapi import StorageInfo

NOTIFICATION_HOST_KEYS = [
    "protocol_type",
    "address", # ip_address or host_name
    "port_no",
    "path",
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HikvisionConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add diagnostic sensors for hikvision alarm server settings and storage items."""

    device = entry.runtime_data
    events_coordinator = device.coordinators.get(EVENTS_COORDINATOR)
    secondary_coordinator = device.coordinators.get(SECONDARY_COORDINATOR)

    entities = []
    if secondary_coordinator and device.capabilities.support_alarm_server:
        for key in NOTIFICATION_HOST_KEYS:
            entities.append(AlarmServerSensor(secondary_coordinator, key))

    if events_coordinator:
        for item in list(device.storage):
            entities.append(StorageSensor(events_coordinator, item))

    if entities:
        async_add_entities(entities)


class AlarmServerSensor(CoordinatorEntity, SensorEntity):
    """Alarm Server settings sensor."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:ip-network"

    def __init__(self, coordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        device = coordinator.device
        self._attr_unique_id = f"{device.device_info.serial_no}_{CONF_ALARM_SERVER_HOST}_{key}"
        self.entity_id = f"sensor.{slugify(self.unique_id)}"
        self._attr_device_info = device.hass_device_info()
        self._attr_translation_key = f"notifications_host_{key}"
        self.key = key

    @property
    def native_value(self) -> str | None:
        """Return the state of the sensor."""
        host = self.coordinator.data.get(CONF_ALARM_SERVER_HOST) if self.coordinator.data else None
        return host.get(self.key) if isinstance(host, dict) else None


class StorageSensor(CoordinatorEntity, SensorEntity):
    """HDD, NAS status sensor."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:harddisk"

    def __init__(self, coordinator, hdd: StorageInfo) -> None:
        """Initialize."""
        super().__init__(coordinator)
        device = coordinator.device
        self._attr_unique_id = f"{device.device_info.serial_no}_{hdd.id}_{hdd.name}"
        self.entity_id = f"sensor.{slugify(self.unique_id)}"
        self._attr_device_info = device.hass_device_info()
        self._attr_name = f"{hdd.type} {hdd.name}"
        self.hdd = hdd

    @property
    def native_value(self) -> str | None:
        """Return the state of the sensor."""
        hdd = self.coordinator.device.get_storage_device_by_id(self.hdd.id)
        return str(hdd.status).upper() if hdd else None

    @property
    def extra_state_attributes(self):
        """Return extra attributes."""
        hdd = self.coordinator.device.get_storage_device_by_id(self.hdd.id) or self.hdd
        attrs = {
            "type": hdd.type,
            "capacity": hdd.capacity,
            "freespace": hdd.freespace,
        }
        if hdd.ip:
            attrs["ip"] = hdd.ip
        return attrs
