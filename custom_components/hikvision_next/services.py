from __future__ import annotations

from httpx import HTTPStatusError
import voluptuous as vol

from homeassistant.const import CONF_FILENAME, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import (
    ACTION_ISAPI_REQUEST,
    ACTION_REBOOT,
    ACTION_UPDATE_SNAPSHOT,
    ATTR_CONFIG_ENTRY_ID,
    DOMAIN,
)
from .helpers import is_global_settings_entry
from .isapi import ISAPIForbiddenError, ISAPIUnauthorizedError

ACTION_ISAPI_REQUEST_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): str,
        vol.Required("method"): str,
        vol.Required("path"): str,
        vol.Optional("payload"): str,
    }
)


def setup_services(hass: HomeAssistant) -> None:
    """Set up the services for the Hikvision component."""

    async def handle_reboot(call: ServiceCall):
        """Handle the reboot action call."""
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entry = hass.config_entries.async_get_entry(entry_id)
        if not entry or is_global_settings_entry(entry) or not entry.runtime_data:
            raise HomeAssistantError(f"Hikvision device config entry '{entry_id}' not found or not loaded")
        device = entry.runtime_data
        try:
            await device.reboot()
        except (HTTPStatusError, ISAPIForbiddenError, ISAPIUnauthorizedError) as ex:
            content = ex.response.content
            if isinstance(content, bytes):
                content = content.decode("utf-8", errors="replace")
            raise HomeAssistantError(str(content)) from ex

    async def handle_isapi_request(call: ServiceCall) -> ServiceResponse:
        """Handle the custom ISAPI request action call."""
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entry = hass.config_entries.async_get_entry(entry_id)
        if not entry or is_global_settings_entry(entry) or not entry.runtime_data:
            raise HomeAssistantError(f"Hikvision device config entry '{entry_id}' not found or not loaded")
        device = entry.runtime_data
        method = call.data.get("method", "POST")
        path = call.data["path"].strip("/")
        payload = call.data.get("payload")
        try:
            response = await device.request(method, path, present="xml", data=payload)
        except (HTTPStatusError, ISAPIForbiddenError, ISAPIUnauthorizedError) as ex:
            if isinstance(ex.response.content, bytes):
                response = ex.response.content.decode("utf-8", errors="replace")
            else:
                response = ex.response.content
        return {"data": str(response).replace("\r", "")}

    hass.services.async_register(
        DOMAIN,
        ACTION_REBOOT,
        handle_reboot,
    )
    hass.services.async_register(
        DOMAIN,
        ACTION_ISAPI_REQUEST,
        handle_isapi_request,
        schema=ACTION_ISAPI_REQUEST_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    try:
        from homeassistant.helpers.service import async_register_platform_entity_service
    except ImportError:
        async_register_platform_entity_service = None

    if async_register_platform_entity_service:
        async_register_platform_entity_service(
            hass,
            DOMAIN,
            ACTION_UPDATE_SNAPSHOT,
            entity_domain=Platform.IMAGE,
            schema={vol.Required(CONF_FILENAME): cv.template},
            func="update_snapshot_filename",
        )
