"""Tests for actions."""

import pytest
import respx
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from custom_components.hikvision_next.const import (
  ACTION_REBOOT,
  ATTR_CONFIG_ENTRY_ID,
  DOMAIN,
)
from tests.conftest import TEST_HOST


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_reboot_action(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test sending reboot request on reboot action."""

    mock_config_entry = init_integration

    url = f"{TEST_HOST}/ISAPI/System/reboot"
    endpoint = respx.put(url).respond()

    await hass.services.async_call(
        DOMAIN,
        ACTION_REBOOT,
        {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id},
        blocking=True,
    )

    assert endpoint.called


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_services_reject_global_settings_entry(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Test reboot and isapi_request raise HomeAssistantError on Global Settings entry."""
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.hikvision_next import (
        async_ensure_global_settings_entry,
        get_global_settings_entry,
    )
    from custom_components.hikvision_next.const import ACTION_ISAPI_REQUEST

    await async_ensure_global_settings_entry(hass)
    await hass.async_block_till_done()
    global_entry = get_global_settings_entry(hass)
    assert global_entry is not None

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            ACTION_REBOOT,
            {ATTR_CONFIG_ENTRY_ID: global_entry.entry_id},
            blocking=True,
        )

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            ACTION_ISAPI_REQUEST,
            {
                ATTR_CONFIG_ENTRY_ID: global_entry.entry_id,
                "method": "GET",
                "path": "System/deviceInfo",
            },
            blocking=True,
            return_response=True,
        )


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_image_entities_device_info_and_png_content_type(
    hass: HomeAssistant, init_integration: MockConfigEntry, tmp_path
) -> None:
    """Test SnapshotFile has device_info and EventImage detects image/png content type."""
    from custom_components.hikvision_next.helpers import get_camera_media_dir
    from custom_components.hikvision_next.image import EventImage, SnapshotFile

    hass.config.media_dirs = {"local": str(tmp_path)}
    device = init_integration.runtime_data
    cam = device.cameras[0]
    snap = SnapshotFile(hass, device, cam, cam.streams[0])
    assert snap.device_info is not None

    media_dir = get_camera_media_dir(hass, device, cam.id)
    media_dir.mkdir(parents=True, exist_ok=True)
    event = next(e for e in cam.events_info if e.id == "fielddetection")
    png_path = media_dir / f"{event.id}_latest.png"
    png_path.write_bytes(b"\x89PNG\r\n\x1a\n")

    ev_img = EventImage(hass, device, cam, event)
    ev_img.hass = hass
    assert ev_img.image() == b"\x89PNG\r\n\x1a\n"
    assert ev_img.content_type == "image/png"
