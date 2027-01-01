"""Tests for specific ISAPI responses."""

import respx
import httpx
from contextlib import suppress
from custom_components.hikvision_next.isapi import StorageInfo
from tests.conftest import mock_endpoint, load_fixture


@respx.mock
async def test_storage(mock_isapi):
    isapi = mock_isapi

    mock_endpoint("ContentMgmt/Storage", "hdd1")
    storage_list = await isapi.get_storage_devices()
    assert len(storage_list) == 1
    assert storage_list[0] == StorageInfo(
        id=1,
        name="hdd1",
        type="SATA",
        status="ok",
        capacity=1907729,
        freespace=0,
        property="RW",
        ip="",
    )

    mock_endpoint("ContentMgmt/Storage", "hdd1_nas1")
    storage_list = await isapi.get_storage_devices()
    assert len(storage_list) == 2
    assert storage_list[0].type == "SATA"
    assert storage_list[1].type == "NFS"
    assert storage_list[1].ip != ""

    mock_endpoint("ContentMgmt/Storage", status_code=500)
    with suppress(Exception):
        storage_list = await isapi.get_storage_devices()
        assert len(storage_list) == 0


@respx.mock
async def test_notification_hosts(mock_isapi):
    isapi = mock_isapi

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    host_nvr = await isapi.get_alarm_server()

    mock_endpoint("Event/notification/httpHosts", "ipc_list")
    host_ipc = await isapi.get_alarm_server()

    assert host_nvr == host_ipc


@respx.mock
async def test_update_notification_hosts(mock_isapi):
    isapi = mock_isapi

    def update_side_effect(request, route):
        payload = load_fixture("ISAPI/Event.notification.httpHosts", "set_alarm_server_payload")
        if request.content.decode("utf-8") != payload:
            raise AssertionError("Request content does not match expected payload")
        return httpx.Response(200)

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    url = f"{isapi.host}/ISAPI/Event/notification/httpHosts"
    endpoint = respx.put(url).mock(side_effect=update_side_effect)
    await isapi.set_alarm_server("http://1.0.0.11:8123", "/api/hikvision")

    assert endpoint.called


@respx.mock
async def test_update_notification_hosts_from_ipaddress_to_hostname(mock_isapi):
    isapi = mock_isapi

    def update_side_effect(request, route):
        payload = load_fixture("ISAPI/Event.notification.httpHosts", "set_alarm_server_outside_network_payload")
        if request.content.decode("utf-8") != payload:
            raise AssertionError("Request content does not match expected payload")
        return httpx.Response(200)

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    url = f"{isapi.host}/ISAPI/Event/notification/httpHosts"
    endpoint = respx.put(url).mock(side_effect=update_side_effect)
    await isapi.set_alarm_server("https://ha.hostname.domain", "/api/hikvision")

    assert endpoint.called


def test_parse_event_notification_suffixed_event():
    """Test parsing alert XML with suffixed event types like facedetection-1."""
    from custom_components.hikvision_next.isapi.isapi import ISAPIClient

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<EventNotificationAlert version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <ipAddress>1.0.0.18</ipAddress>
    <portNo>8123</portNo>
    <protocol>HTTP</protocol>
    <macAddress>DD:73:4A:29:96:F1</macAddress>
    <channelID>1</channelID>
    <dateTime>2026-10-08T21:00:00-03:00</dateTime>
    <activePostCount>1</activePostCount>
    <eventType>facedetection-1</eventType>
    <eventState>active</eventState>
    <eventDescription>Face detection alarm</eventDescription>
</EventNotificationAlert>"""

    alert = ISAPIClient.parse_event_notification(xml)
    assert alert.event_id == "facedetection"
    assert alert.channel_id == 1
    assert alert.mac == "DD:73:4A:29:96:F1"
    assert alert.ip_address == "1.0.0.18"


@respx.mock
async def test_get_supported_events_with_suffixed_trigger(mock_isapi):
    """Test get_supported_events with facedetection-1 trigger from camera."""
    isapi = mock_isapi

    xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<EventTriggerList version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <EventTrigger>
        <id>facedetection-1</id>
        <eventType>facedetection-1</eventType>
        <videoInputChannelID>1</videoInputChannelID>
        <EventTriggerNotificationList>
            <EventTriggerNotification>
                <notificationMethod>center</notificationMethod>
            </EventTriggerNotification>
        </EventTriggerNotificationList>
    </EventTrigger>
</EventTriggerList>"""

    url = f"{isapi.host}/ISAPI/Event/triggers"
    respx.get(url).mock(return_value=httpx.Response(200, text=xml_content))

    events = await isapi.get_supported_events({})
    assert len(events) == 1
    assert events[0].id == "facedetection"
    assert events[0].channel_id == 1
    assert events[0].url == "Smart/FaceDetection/1"
    assert "center" in events[0].notifications


def test_deep_get_empty_xml_tag():
    """Test deep_get with default=[] returns [] instead of [None] when value is None."""
    from custom_components.hikvision_next.isapi.utils import deep_get

    assert deep_get({"a": None}, "a", []) == []
    assert deep_get({"a": {"b": "x"}}, "a.b", []) == ["x"]


@respx.mock
async def test_set_alarm_server_skips_matching_hostname_and_implicit_port(mock_isapi):
    """Test set_alarm_server skips PUT when hostName and implicit port 443 already match."""
    isapi = mock_isapi
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<HttpHostNotificationList>
    <HttpHostNotification>
        <id>1</id>
        <url>/api/hikvision</url>
        <protocolType>HTTPS</protocolType>
        <addressingFormatType>hostname</addressingFormatType>
        <hostName>ha.example.com</hostName>
        <portNo>443</portNo>
    </HttpHostNotification>
</HttpHostNotificationList>"""
    respx.get(f"{isapi.host}/ISAPI/Event/notification/httpHosts").respond(text=xml)
    put_route = respx.put(f"{isapi.host}/ISAPI/Event/notification/httpHosts").respond(status_code=200)

    await isapi.set_alarm_server("https://ha.example.com", "/api/hikvision")
    assert not put_route.called


def test_parse_event_notification_entities_and_empty_tags():
    """Test XML entity preservation, bare '&' escaping, empty tags, and list Duration."""
    from custom_components.hikvision_next.isapi.isapi import ISAPIClient

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<EventNotificationAlert version="2.0">
    <channelID/>
    <inputIOPortID/>
    <eventType>duration</eventType>
    <eventState>active</eventState>
    <eventDescription>A & B &amp; C &lt; D</eventDescription>
    <DurationList>
        <Duration><relationEvent>linedetection</relationEvent></Duration>
        <Duration><relationEvent>fielddetection</relationEvent></Duration>
    </DurationList>
</EventNotificationAlert>"""
    alert = ISAPIClient.parse_event_notification(xml)
    assert alert.event_id == "linedetection"
    assert alert.channel_id == 0
    assert alert.io_port_id == 0


@respx.mock
async def test_set_holiday_enabled_leap_year(mock_isapi):
    """Test enabling holiday on Feb 29 clamps endDate to Feb 28 next year."""
    import datetime
    from unittest.mock import patch

    isapi = mock_isapi
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<HolidayList>
    <holiday>
        <enabled>false</enabled>
        <holidayMode>date</holidayMode>
    </holiday>
</HolidayList>"""
    respx.get(f"{isapi.host}/ISAPI/System/Holidays").respond(text=xml)
    captured = {}

    def handle_put(request):
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200)

    respx.put(f"{isapi.host}/ISAPI/System/Holidays").mock(side_effect=handle_put)

    class FakeDate(datetime.date):
        @classmethod
        def today(cls):
            return cls(2028, 2, 29)

    with patch("custom_components.hikvision_next.isapi.isapi.datetime.date", FakeDate):
        await isapi.set_holiday_enabled_state(True)

    assert "<startDate>2028-02-29</startDate>" in captured["body"]
    assert "<endDate>2029-02-28</endDate>" in captured["body"]


@respx.mock
async def test_mutex_error_normalizes_camelcase_and_unknown(mock_isapi):
    """Test mutex conflict normalizes CamelCase IDs and never raises KeyError."""
    from custom_components.hikvision_next.isapi.isapi import ISAPISetEventStateMutexError
    from custom_components.hikvision_next.isapi.models import EventInfo

    isapi = mock_isapi
    respx.post(f"{isapi.host}/ISAPI/System/mutexFunction?format=json").respond(
        text='{"MutexFunctionList": [{"mutexFunction": "VMDHumanVehicle", "channelID": [1]}]}'
    )
    ev = EventInfo(id="fielddetection", channel_id=1, io_port_id=0, url="Smart/FieldDetection/1")
    issues = await isapi.get_event_switch_mutex(ev, 1)
    assert issues[0].event_id == "motiondetection"

    err = ISAPISetEventStateMutexError(ev, issues)
    assert "Motion" in err.message


@respx.mock
async def test_get_camera_image_xml_error_returns_none_and_prefers_digest():
    """Test get_camera_image returns None on persistent XML error and Digest is preferred over Basic."""
    from custom_components.hikvision_next.isapi.isapi import ISAPIClient
    from custom_components.hikvision_next.isapi.models import CameraStreamInfo

    client = ISAPIClient("http://1.0.0.254", "u", "p")
    respx.get("http://1.0.0.254/ISAPI/System/deviceInfo").respond(
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="test", Digest realm="test", nonce="abc"'},
    )
    await client._detect_auth_method()
    assert isinstance(client._auth_method, httpx.DigestAuth)

    xml_err = b'<?xml version="1.0" encoding="UTF-8"?><ResponseStatus><statusCode>3</statusCode></ResponseStatus>'
    respx.get("http://1.0.0.254/ISAPI/Streaming/channels/101/picture").respond(content=xml_err)
    stream = CameraStreamInfo(
        id=101, name="Main", type_id=1, type="Main Stream", enabled=True, codec="H.264", width=1920, height=1080, audio=False
    )
    assert await client.get_camera_image(stream) is None
