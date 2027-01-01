"""Diagnostics support for Hikvision Next."""

from __future__ import annotations

import inspect
import json
import random
from typing import Any

from httpx import HTTPStatusError

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from . import HikvisionConfigEntry
from .helpers import is_global_settings_entry
from .isapi import ISAPIForbiddenError, ISAPIUnauthorizedError
from .isapi.const import GET, STREAM_TYPE


def anonymise_mac(orignal: Any) -> str:
    """Anonymise MAC address."""

    mac = [random.randint(0x00, 0xFF) for _ in range(6)]
    return ":".join("%02x" % x for x in mac)


def anonymise_ip(orignal: Any) -> str:
    """Anonymise IP address."""
    value = str(orignal) if orignal is not None else ""
    if not value or value[0] == "0":
        return value
    return f"1.0.0.{random.randint(0x00, 0xff)}"


def anonymise_serial(orignal: Any) -> str:
    """Anonymise serial number."""
    value = str(orignal) if orignal is not None else ""
    if len(value) > 32:
        return value[:12] + "".join("0" if c.isdigit() else c for c in value[12:])
    return "".join("0" if c.isdigit() else c for c in value)


ANON_KEYS = {
    "ip_address": anonymise_ip,
    "ip_addr": anonymise_ip,
    "ipAddress": anonymise_ip,
    "mac_address": anonymise_mac,
    "macAddress": anonymise_mac,
    "serial_no": anonymise_serial,
    "serialNumber": anonymise_serial,
    "subSerialNumber": anonymise_serial,
    "unique_id": anonymise_serial,
    "deviceID": anonymise_serial,
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: HikvisionConfigEntry) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return await _async_get_diagnostics(hass, entry)


async def _async_get_diagnostics(
    hass: HomeAssistant,
    entry: HikvisionConfigEntry,
    device: DeviceEntry | None = None,
) -> dict[str, Any]:
    if is_global_settings_entry(entry) or entry.runtime_data is None:
        return {
            "entry": {
                "title": entry.title,
                "options": dict(entry.options),
            }
        }

    device = entry.runtime_data
    anon_map: dict[Any, Any] = {}

    # Get info set
    info = {}

    # Add camera info
    # info.update({"Cameras": [to_json(camera) for camera in isapi.cameras]})

    # ISAPI responses
    responses = {}
    endpoints = [
        "System/deviceInfo",
        "System/capabilities",
        "System/IO/inputs/1/status",
        "System/IO/outputs/1/status",
        "System/Holidays",
        "System/Video/inputs/channels",
        "ContentMgmt/InputProxy/channels",
        "ContentMgmt/Storage",
        "Security/adminAccesses",
        "Event/triggers",
        "Event/channels/capabilities",
        "Event/triggers/scenechangedetection-1",
        "Event/notification/httpHosts",
        "Streaming/channels",
    ]

    for endpoint in endpoints:
        responses[endpoint] = await get_isapi_data(device, endpoint, anon_map)

    # channels
    for camera in device.cameras:
        for stream_type_id in STREAM_TYPE:
            endpoint = f"Streaming/channels/{camera.id}0{stream_type_id}"
            responses[endpoint] = await get_isapi_data(device, endpoint, anon_map)

    # event states
    for camera in device.cameras:
        for event in camera.events_info:
            responses[event.url] = await get_isapi_data(device, event.url, anon_map)

    info["ISAPI"] = responses
    return info


async def get_isapi_data(isapi, endpoint: str, anon_map: dict[Any, Any] | None = None) -> dict:
    """Get data from ISAPI."""
    entry = {}
    try:
        response = await isapi.request(GET, endpoint)
        entry["response"] = anonymise_data(response, anon_map)
    except (HTTPStatusError, ISAPIUnauthorizedError, ISAPIForbiddenError) as ex:
        entry["status_code"] = ex.response.status_code
    except Exception as ex:  # noqa: BLE001
        entry["error"] = str(ex)
    return entry


def to_json(obj):
    """Convert object to json."""
    result = json.dumps(obj, cls=ObjectEncoder, sort_keys=True, indent=2)
    result = json.loads(result)
    return anonymise_data(result)


def anonymise_data(data, anon_map: dict[Any, Any] | None = None):
    """Anonymise sensitive data."""
    if anon_map is None:
        anon_map = {}
    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            if key in ANON_KEYS and value is not None:
                if isinstance(value, (dict, list)):
                    result[key] = anonymise_data(value, anon_map)
                elif value in anon_map:
                    result[key] = anon_map[value]
                else:
                    anon_fn = ANON_KEYS[key]
                    anon_map[value] = result[key] = anon_fn(value)
            else:
                result[key] = anonymise_data(value, anon_map)
        return result
    if isinstance(data, list):
        return [anonymise_data(item, anon_map) for item in data]
    return data


class ObjectEncoder(json.JSONEncoder):
    """Class to encode object to json."""

    def default(self, o):
        """Implement encoding logic."""
        if hasattr(o, "to_json"):
            return self.default(o.to_json())

        if hasattr(o, "__dict__"):
            data = {
                key: value
                for key, value in inspect.getmembers(o)
                if not key.startswith("__")
                and not inspect.isabstract(value)
                and not inspect.isbuiltin(value)
                and not inspect.isfunction(value)
                and not inspect.isgenerator(value)
                and not inspect.isgeneratorfunction(value)
                and not inspect.ismethod(value)
                and not inspect.ismethoddescriptor(value)
                and not inspect.isroutine(value)
            }
            return self.default(data)
        return o
