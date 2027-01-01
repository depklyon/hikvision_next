"""Tests for Hikvision device triggers."""

from __future__ import annotations

import pytest

from homeassistant.const import CONF_DEVICE_ID, CONF_DOMAIN, CONF_PLATFORM, CONF_TYPE
from homeassistant.core import Context, Event, HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hikvision_next import (
    async_ensure_global_settings_entry,
    get_global_settings_entry,
)
from custom_components.hikvision_next.const import DOMAIN, HIKVISION_EVENT
from custom_components.hikvision_next.device_trigger import (
    async_attach_trigger,
    async_get_triggers,
)


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_device_triggers_listing_and_filtering(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test device triggers list correctly, fire with context, and filter by device_id & target."""
    device = init_integration.runtime_data
    dev_reg = dr.async_get(hass)

    cam1 = device.cameras[0]
    cam2 = device.cameras[1]
    dev1 = dev_reg.async_get_device(identifiers={(DOMAIN, cam1.serial_no)})
    dev2 = dev_reg.async_get_device(identifiers={(DOMAIN, cam2.serial_no)})
    assert dev1 is not None and dev2 is not None

    # Triggers listed for camera device
    triggers = await async_get_triggers(hass, dev1.id)
    assert any(t[CONF_TYPE] == "human" for t in triggers)

    # Global settings entry has no triggers
    await async_ensure_global_settings_entry(hass)
    await hass.async_block_till_done()
    global_entry = get_global_settings_entry(hass)
    assert global_entry is not None
    global_dev = dev_reg.async_get_or_create(
        config_entry_id=global_entry.entry_id,
        identifiers={(DOMAIN, "global_settings_dummy")},
        name="Global",
    )
    assert await async_get_triggers(hass, global_dev.id) == []

    # Attach human trigger on camera 1
    fired: list[tuple[dict, Context]] = []

    def action(variables, context=None):
        fired.append((variables, context))

    trigger_info = {"trigger_data": {"id": "cam1_human"}, "variables": {}}
    remove = await async_attach_trigger(
        hass,
        {
            CONF_PLATFORM: "device",
            CONF_DOMAIN: DOMAIN,
            CONF_DEVICE_ID: dev1.id,
            CONF_TYPE: "human",
        },
        action,
        trigger_info,
    )

    try:
        ctx = Context(user_id="test-user")

        # Event on camera 2 must NOT trigger camera 1
        hass.bus.async_fire(
            HIKVISION_EVENT,
            {
                "device_id": dev2.id,
                "event_id": "motiondetection",
                "event_state": "active",
                "detection_target": "human",
                "detection_targets": ["human"],
            },
            context=ctx,
        )
        await hass.async_block_till_done()
        assert len(fired) == 0

        # Inactive event on camera 1 must NOT trigger
        hass.bus.async_fire(
            HIKVISION_EVENT,
            {
                "device_id": dev1.id,
                "event_id": "motiondetection",
                "event_state": "inactive",
                "detection_target": "human",
                "detection_targets": ["human"],
            },
            context=ctx,
        )
        await hass.async_block_till_done()
        assert len(fired) == 0

        # Vehicle event on camera 1 must NOT trigger human trigger
        hass.bus.async_fire(
            HIKVISION_EVENT,
            {
                "device_id": dev1.id,
                "event_id": "motiondetection",
                "event_state": "active",
                "detection_target": "vehicle",
                "detection_targets": ["vehicle"],
            },
            context=ctx,
        )
        await hass.async_block_till_done()
        assert len(fired) == 0

        # Human event on camera 1 MUST trigger and propagate trigger_data & context
        hass.bus.async_fire(
            HIKVISION_EVENT,
            {
                "device_id": dev1.id,
                "event_id": "motiondetection",
                "event_state": "active",
                "detection_target": "human",
                "detection_targets": ["human"],
            },
            context=ctx,
        )
        await hass.async_block_till_done()
        assert len(fired) == 1
        variables, fired_ctx = fired[0]
        assert variables["trigger"]["id"] == "cam1_human"
        assert variables["trigger"]["platform"] == "device"
        assert isinstance(variables["trigger"]["event"], Event)
        assert fired_ctx == ctx
    finally:
        remove()
