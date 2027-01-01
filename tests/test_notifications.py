"""Test event notifications."""

import asyncio
import pytest
from http import HTTPStatus
from pathlib import Path
from homeassistant.core import HomeAssistant, Event
from custom_components.hikvision_next.notifications import EventImage, EventNotificationsView
from custom_components.hikvision_next.const import (
    ATTR_LAST_IMAGE_CONTENT_TYPE,
    ATTR_LAST_IMAGE_PATH,
    ATTR_LAST_IMAGE_SIZE,
    ATTR_LAST_IMAGE_URL,
    HIKVISION_EVENT,
    RTSP_PORT_FORCED,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry
from unittest.mock import MagicMock
from tests.conftest import load_fixture, TEST_HOST_IP, TEST_CONFIG, TEST_CONFIG_OUTSIDE_NETWORK
from homeassistant.const import (
    STATE_ON,
    STATE_OFF
)


def mock_event_notification(file) -> MagicMock:
    """Mock incoming event notification request."""

    mock_request = MagicMock()
    mock_request.headers = {
        'Content-Type': 'application/xml; charset="UTF-8"',
    }
    mock_request.remote = TEST_HOST_IP
    async def read():
        payload = load_fixture("ISAPI/EventNotificationAlert", file)
        return payload.encode()
    mock_request.read = read
    return mock_request


def mock_multipart_event_notification(file, image: bytes = b"binary image data") -> MagicMock:
    """Mock incoming multipart event notification request with an image."""

    boundary = "hikvision-boundary"
    xml = load_fixture("ISAPI/EventNotificationAlert", file).encode()
    payload = b"\r\n".join(
        [
            f"--{boundary}".encode(),
            b'Content-Disposition: form-data; name="event.xml"; filename="event.xml"',
            b"Content-Type: application/xml",
            b"",
            xml,
            f"--{boundary}".encode(),
            b'Content-Disposition: form-data; name="image.jpg"; filename="image.jpg"',
            b"Content-Type: image/jpeg",
            b"",
            image,
            f"--{boundary}--".encode(),
            b"",
        ]
    )

    mock_request = MagicMock()
    mock_request.headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    }
    mock_request.remote = TEST_HOST_IP

    async def read():
        return payload

    mock_request.read = read
    return mock_request


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_nvr_intrusion_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming intrusion detection event alert from nvr."""

    entity_id = "binary_sensor.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"
    bus_events = []
    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)
    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("nvr_2_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 1
    data = bus_events[0].data
    assert data["channel_id"] == 2
    assert data["event_id"] == "fielddetection"
    assert data["camera_name"] == "home"


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_event_notification_with_image_updates_sensor_attributes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test incoming event image is saved and linked to the sensor."""

    entity_id = "binary_sensor.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"
    image = b"binary image data"

    view = EventNotificationsView(hass)
    mock_request = mock_multipart_event_notification("nvr_2_fielddetection", image)
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON
    assert sensor.attributes[ATTR_LAST_IMAGE_CONTENT_TYPE] == "image/jpeg"
    assert sensor.attributes[ATTR_LAST_IMAGE_SIZE] == len(image)
    assert sensor.attributes[ATTR_LAST_IMAGE_URL].endswith("/channel_2/fielddetection.jpeg")
    assert Path(sensor.attributes[ATTR_LAST_IMAGE_PATH]).read_bytes() == image


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_event_notification_snapshot_fallback_is_background(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test fallback snapshot does not delay sensor state update."""

    entity_id = "binary_sensor.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"
    image = b"fallback image data"
    snapshot_allowed = asyncio.Event()
    bus_events = []

    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)

    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    view = EventNotificationsView(hass)

    async def fetch_event_snapshot(device, alert):
        await snapshot_allowed.wait()
        return EventImage(content=image, content_type="image/jpeg", extension="jpeg")

    view.fetch_event_snapshot = fetch_event_snapshot

    response = await view.post(mock_event_notification("nvr_2_fielddetection"))

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON
    assert ATTR_LAST_IMAGE_PATH not in sensor.attributes

    snapshot_allowed.set()
    await hass.async_block_till_done()

    assert (sensor := hass.states.get(entity_id))
    assert sensor.attributes[ATTR_LAST_IMAGE_CONTENT_TYPE] == "image/jpeg"
    assert sensor.attributes[ATTR_LAST_IMAGE_SIZE] == len(image)
    assert Path(sensor.attributes[ATTR_LAST_IMAGE_PATH]).read_bytes() == image
    assert len(bus_events) == 1


@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_ipc_intrusion_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming intrusion detection event alert from ip camera."""

    entity_id = "binary_sensor.ds_2cd2386g2_iu00000000aawrj00000000_1_fielddetection"

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("ipc_1_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2TD1228-2-QA"], indirect=True)
async def test_ipc_motion_detection_on_thermometry_channel_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming motion detection event alert on thermometry channel from ip multi channel camera."""

    entity_id = "binary_sensor.ds_2td1228_2_qa_xxxxxxxxxxxxxxxxxx_2_motiondetection"

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("ipc_thermometry_motiondetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_field_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming field detection event with detection target."""

    entity_id = "binary_sensor.ds_2cd2146g2_isu00000000aawrg00000000_1_fielddetection"
    bus_events = []
    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)
    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("fielddetection_human")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 1
    data = bus_events[0].data
    assert data["channel_id"] == 1
    assert data["event_id"] == "fielddetection"
    assert data["detection_target"] == "human"
    assert data["region_id"] == 3

    mock_request = mock_event_notification("fielddetection_vehicle")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 2
    data = bus_events[1].data
    assert data["channel_id"] == 1
    assert data["event_id"] == "fielddetection"
    assert data["detection_target"] == "vehicle"
    assert data["region_id"] == 2


@pytest.mark.parametrize(
    "init_multi_device_integration",
    [
        [
            {"model": "DS-7608NXI-I2", "config": TEST_CONFIG},
            {"model": "DS-2CD2T46G2-ISU", "config": TEST_CONFIG_OUTSIDE_NETWORK},
            {"model": "DS-2CD2346G2-ISU", "config": {**TEST_CONFIG_OUTSIDE_NETWORK, RTSP_PORT_FORCED: 5152}},
            {"model": "DS-2CD2T86G2-ISU", "config": {**TEST_CONFIG_OUTSIDE_NETWORK, RTSP_PORT_FORCED: 5153}},
        ]
    ],
    indirect=True,
)
async def test_nvr_and_cam_notification_alert(
    hass: HomeAssistant,
    init_multi_device_integration: list[MockConfigEntry],
) -> None:
    """Test incoming multiple notifications with 1 NVR in the same network et 3 cameras outside."""

    """A NVR IN THE SAME NETWORK without macAddress in notification"""
    entity_nvr_1_id = "binary_sensor.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"

    """ANOTHER CAMERAS OUTSIDE THE NETWORK with macAddress in notification"""
    entity_cam_1_id = "binary_sensor.ds_2cd2t46g2_isu_sl00000000aawrg00000000_1_io"
    entity_cam_2_id = "binary_sensor.ds_2cd2346g2_isu_sl00000000aawrj00000000_1_io"
    entity_cam_3_id = "binary_sensor.ds_2cd2t86g2_isu_sl00000000aawrae0000000_1_io"

    bus_events = []

    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)

    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_OFF
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_OFF
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION ON CAM 3 SENSOR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("cam3_DS-2CD2T86G2-ISU_io_notification")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_OFF
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION ON CAM 1 SENSOR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("cam1_DS-2CD2T46G2-ISU_io_notification")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_ON
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION WITHOUT MAC ADDRESS ON NVR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("nvr_2_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK


    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_ON
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2TD1228-2-QA"], indirect=True)
async def test_untargeted_motion_skips_image_by_default(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test untargeted motion triggers sensor but skips image saving by default."""

    entity_id = "binary_sensor.ds_2td1228_2_qa_xxxxxxxxxxxxxxxxxx_2_motiondetection"
    movement_entity_id = f"{entity_id}_movement"
    image = b"untargeted motion image"

    view = EventNotificationsView(hass)
    mock_request = mock_multipart_event_notification("ipc_thermometry_motiondetection", image)
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON
    # By default, untargeted motion images are not saved to prevent flooding
    assert ATTR_LAST_IMAGE_PATH not in sensor.attributes

    # Check dedicated movement sensor triggered
    if movement_sensor := hass.states.get(movement_entity_id):
        assert movement_sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_targeted_human_motion_captures_image_in_isolated_folder(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test targeted human detection saves image into isolated camera directory."""

    entity_id = "binary_sensor.ds_2cd2146g2_isu00000000aawrg00000000_1_fielddetection"
    image = b"human detection image"

    view = EventNotificationsView(hass)
    mock_request = mock_multipart_event_notification("fielddetection_human", image)
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON
    assert ATTR_LAST_IMAGE_PATH in sensor.attributes
    image_path = Path(sensor.attributes[ATTR_LAST_IMAGE_PATH])
    assert image_path.exists()
    assert image_path.read_bytes() == image
    # Verify folder path contains the device serial for camera isolation
    assert "ds_2cd2146g2_isu" in str(image_path)
    assert "channel_1" in str(image_path)


@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_alert_with_omitted_channel_id_triggers_sensor(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test incoming event without channel ID defaults to camera channel 1."""
    entity_id = "binary_sensor.ds_2cd2386g2_iu00000000aawrj00000000_1_fielddetection"
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<EventNotificationAlert version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <ipAddress>1.0.0.255</ipAddress>
    <portNo>8123</portNo>
    <protocol>HTTP</protocol>
    <macAddress>a6:63:9e:f8:01:09</macAddress>
    <channelID>0</channelID>
    <dateTime>2026-10-08T21:00:00-03:00</dateTime>
    <activePostCount>1</activePostCount>
    <eventType>fielddetection</eventType>
    <eventState>active</eventState>
    <eventDescription>fielddetection alarm</eventDescription>
</EventNotificationAlert>"""

    view = EventNotificationsView(hass)
    mock_request = MagicMock()
    mock_request.headers = {"Content-Type": "application/xml"}
    mock_request.remote = TEST_HOST_IP
    async def read():
        return xml.encode()
    mock_request.read = read

    response = await view.post(mock_request)
    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_alert_mac_case_insensitive_matching(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test device matching succeeds with uppercase MAC address."""
    entity_id = "binary_sensor.ds_2cd2386g2_iu00000000aawrj00000000_1_fielddetection"

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<EventNotificationAlert version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <ipAddress>1.0.0.255</ipAddress>
    <portNo>8123</portNo>
    <protocol>HTTP</protocol>
    <macAddress>A6:63:9E:F8:01:09</macAddress>
    <channelID>1</channelID>
    <dateTime>2026-10-08T21:00:00-03:00</dateTime>
    <activePostCount>1</activePostCount>
    <eventType>fielddetection</eventType>
    <eventState>active</eventState>
    <eventDescription>fielddetection alarm</eventDescription>
</EventNotificationAlert>"""

    view = EventNotificationsView(hass)
    mock_request = MagicMock()
    mock_request.headers = {"Content-Type": "application/xml"}
    mock_request.remote = "172.17.0.1"  # Simulated docker bridge IP
    async def read():
        return xml.encode()
    mock_request.read = read

    response = await view.post(mock_request)
    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_oversized_payload_returns_413(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test oversized payloads return HTTP 413 instead of 200 OK."""
    from aiohttp import web
    from custom_components.hikvision_next.notifications import MAX_EVENT_PAYLOAD_SIZE

    view = EventNotificationsView(hass)
    mock_request = MagicMock()
    mock_request.content_length = MAX_EVENT_PAYLOAD_SIZE + 10
    mock_request.headers = {"Content-Type": "application/xml"}
    mock_request.remote = TEST_HOST_IP

    with pytest.raises(web.HTTPRequestEntityTooLarge):
        await view.post(mock_request)


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_concurrent_targets_and_background_snapshot_merge(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test vehicle alert does not clobber human sensor and background snapshot preserves reset state."""
    from custom_components.hikvision_next.notifications import StoredEventImage

    base_id = "binary_sensor.ds_2cd2146g2_isu00000000aawrg00000000_1_fielddetection"
    human_id = f"{base_id}_human"
    vehicle_id = f"{base_id}_vehicle"

    view = EventNotificationsView(hass)
    assert (await view.post(mock_event_notification("fielddetection_human"))).status == HTTPStatus.OK
    assert (await view.post(mock_event_notification("fielddetection_vehicle"))).status == HTTPStatus.OK

    human_state = hass.states.get(human_id)
    vehicle_state = hass.states.get(vehicle_id)
    assert human_state.state == STATE_ON
    assert vehicle_state.state == STATE_ON
    assert human_state.attributes["detection_target"] == "human"
    assert vehicle_state.attributes["detection_target"] == "vehicle"

    # Simulate sensor already reset to OFF before background snapshot finishes
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from custom_components.hikvision_next.const import HIKVISION_SIGNAL_EVENT
    from custom_components.hikvision_next.isapi import AlertInfo
    async_dispatcher_send(
        hass,
        f"{HIKVISION_SIGNAL_EVENT}_{base_id}",
        False,
        {"last_event_received_at": "2026-10-08T10:00:00+00:00"},
    )
    await hass.async_block_till_done()
    assert hass.states.get(base_id).state == STATE_OFF
    stored = StoredEventImage(
        path="/tmp/test.jpeg",
        url="/local/test.jpeg",
        content_type="image/jpeg",
        size=42,
        all_paths=["/tmp/test.jpeg"],
        all_urls=["/local/test.jpeg"],
    )
    alert = AlertInfo(channel_id=1, io_port_id=0, event_id="fielddetection", detection_target="human", detection_targets=["human"])
    view.update_sensor_image(init_integration.runtime_data, alert, stored)
    updated = hass.states.get(base_id)
    assert updated.state == STATE_OFF
    assert updated.attributes[ATTR_LAST_IMAGE_PATH] == "/tmp/test.jpeg"
    assert updated.attributes["last_event_received_at"] == "2026-10-08T10:00:00+00:00"


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_retention_zero_preserves_legacy_target_file(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test retention_days == 0 keeps newly saved legacy target file."""
    from custom_components.hikvision_next.const import CONF_IMAGE_RETENTION
    from custom_components.hikvision_next.isapi import AlertInfo

    hass.config_entries.async_update_entry(init_integration, options={CONF_IMAGE_RETENTION: 0})
    view = EventNotificationsView(hass)
    alert = AlertInfo(
        channel_id=1,
        io_port_id=0,
        event_id="fielddetection",
        detection_target="human",
        detection_targets=["human"],
    )
    stored = await view.store_event_images(
        init_integration.runtime_data,
        alert,
        [EventImage(content=b"abc", content_type="image/jpeg", extension="jpeg")],
    )
    assert Path(stored.path).exists()
    www_legacy_target = Path(
        hass.config.path("www", "hikvision_next", init_integration.entry_id, "channel_1", "fielddetection_human.jpeg")
    )
    assert www_legacy_target.exists()


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_lowercase_content_type_and_dns_failure(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test lowercase Content-Type header parses cleanly and DNS errors return None."""
    view = EventNotificationsView(hass)
    req = MagicMock()
    req.headers = {"Content-Type": "application/xml; charset=utf-8"}
    req.remote = TEST_HOST_IP

    async def read():
        return load_fixture("ISAPI/EventNotificationAlert", "fielddetection_human").encode()

    req.read = read
    parsed = await view.parse_event_request(req)
    assert "<EventNotificationAlert" in parsed.xml

    assert await view.async_get_ip("nonexistent.invalid.local.test") is None

