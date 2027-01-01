"""Tests for Hikvision diagnostics."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hikvision_next import (
    async_ensure_global_settings_entry,
    get_global_settings_entry,
)
from custom_components.hikvision_next.diagnostics import (
    anonymise_data,
    async_get_config_entry_diagnostics,
    get_isapi_data,
)


async def test_diagnostics_global_settings_and_errors(hass: HomeAssistant) -> None:
    """Test diagnostics handle global settings entry, exceptions, and nested dict values."""
    camera_entry = MockConfigEntry(
        domain="hikvision_next",
        unique_id="camera_serial_diag",
        data={"host": "http://192.168.1.50"},
    )
    camera_entry.add_to_hass(hass)

    await async_ensure_global_settings_entry(hass)
    await hass.async_block_till_done()
    global_entry = get_global_settings_entry(hass)
    assert global_entry is not None

    diag = await async_get_config_entry_diagnostics(hass, global_entry)
    assert "entry" in diag
    assert json.dumps(diag)

    # Non-HTTP exception stored as JSON-serializable string
    fake_isapi = AsyncMock()
    fake_isapi.request.side_effect = TimeoutError("device timed out")
    res = await get_isapi_data(fake_isapi, "System/deviceInfo")
    assert res["error"] == "device timed out"
    assert json.dumps(res)

    # Unhashable dict value under an ANON_KEYS key must not raise TypeError
    anon = anonymise_data({"ipAddress": {"#text": "192.168.1.10"}})
    assert isinstance(anon["ipAddress"], dict)
    assert json.dumps(anon)
