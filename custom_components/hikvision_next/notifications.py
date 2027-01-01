"""Events listener."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from http import HTTPStatus
import ipaddress
import logging
from pathlib import Path
import re
import socket
from urllib.parse import urlparse

from aiohttp import web
from requests_toolbelt.multipart import MultipartDecoder

from homeassistant.components.http import HomeAssistantView
from homeassistant.const import CONTENT_TYPE_TEXT_PLAIN, STATE_ON, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get
from homeassistant.util import dt as dt_util, slugify

from .const import (
    ALARM_SERVER_PATH,
    ATTR_DETECTION_TARGETS,
    ATTR_IMAGE_HISTORY,
    ATTR_LAST_EVENT_RECEIVED_AT,
    ATTR_LAST_IMAGE_CONTENT_TYPE,
    ATTR_LAST_IMAGE_PATH,
    ATTR_LAST_IMAGE_SIZE,
    ATTR_LAST_IMAGE_URL,
    ATTR_TARGET,
    CONF_IMAGE_CAPTURE_MOVEMENT,
    CONF_IMAGE_RETENTION,
    DEFAULT_IMAGE_CAPTURE_MOVEMENT,
    DEFAULT_IMAGE_RETENTION_DAYS,
    DOMAIN,
    HIKVISION_EVENT,
    HIKVISION_EVENT_IMAGE_UPDATED,
    HIKVISION_SIGNAL_EVENT,
    TARGET_MOVEMENT,
)
from .helpers import get_camera_media_dir, is_global_settings_entry
from .hikvision_device import HikvisionDevice
from .isapi import AlertInfo, IPCamera, ISAPIClient
from .isapi.const import EVENT_IO

_LOGGER = logging.getLogger(__name__)

CONTENT_TYPE = "Content-Type"
CONTENT_TYPE_XML = (
    "application/xml",
    'application/xml; charset="UTF-8"',
    "text/xml",
)
CONTENT_TYPE_TEXT_HTML = "text/html"
CONTENT_TYPE_IMAGE = "image/jpeg"
CONTENT_TYPE_IMAGE_PREFIX = "image/"


@dataclass
class EventImage:
    """Image attached to or fetched for an event."""

    content: bytes
    content_type: str
    extension: str


@dataclass
class EventRequestContent:
    """Parsed event notification request content."""

    xml: str
    images: list[EventImage] = field(default_factory=list)

    @property
    def image(self) -> EventImage | None:
        """Return the primary/latest image for backward compatibility."""
        return self.images[0] if self.images else None


@dataclass
class StoredEventImage:
    """Latest event image storage info."""

    path: str
    url: str
    content_type: str
    size: int
    all_paths: list[str] = field(default_factory=list)
    all_urls: list[str] = field(default_factory=list)


MAX_EVENT_PAYLOAD_SIZE = 20 * 1024 * 1024  # 20 MB


class EventNotificationsView(HomeAssistantView):
    """Event notifications listener."""

    def __init__(self, hass: HomeAssistant):
        """Initialize."""
        self.requires_auth = False
        self.url = ALARM_SERVER_PATH
        self.name = DOMAIN
        self.hass = hass

    async def post(self, request: web.Request):
        """Accept the POST request from NVR or IP Camera."""

        try:
            _LOGGER.debug("--- Incoming event notification ---")
            _LOGGER.debug("Source: %s", request.remote)
            event_request = await self.parse_event_request(request)
            _LOGGER.debug("alert info: %s", event_request.xml)
            alert = ISAPIClient.parse_event_notification(event_request.xml)
            device = await self.async_get_isapi_device(request.remote, alert)
            self.update_alert_channel(alert, device)
            should_capture = self.should_capture_images(device, alert)
            stored_image = (
                await self.store_event_images(device, alert, event_request.images)
                if event_request.images and should_capture
                else None
            )
            self.trigger_sensor(device, alert, stored_image)
            if not event_request.images and alert.event_state == "active" and should_capture:
                self.schedule_event_snapshot(device, alert)
        except web.HTTPException:
            raise
        except Exception as ex:  # pylint: disable=broad-except
            _LOGGER.warning("Cannot process incoming event %s", ex)

        response = web.Response(status=HTTPStatus.OK, content_type=CONTENT_TYPE_TEXT_PLAIN)
        return response

    def should_capture_images(self, device: HikvisionDevice, alert: AlertInfo) -> bool:
        """Check if images should be captured/stored for this event."""
        if alert.event_id == "motiondetection":
            is_targeted = bool(alert.detection_targets or alert.detection_target)
            if not is_targeted:
                capture_movement = (
                    device.entry.options.get(
                        CONF_IMAGE_CAPTURE_MOVEMENT, DEFAULT_IMAGE_CAPTURE_MOVEMENT
                    )
                    if device.entry
                    else DEFAULT_IMAGE_CAPTURE_MOVEMENT
                )
                return bool(capture_movement)
        return True

    async def async_get_isapi_device(self, device_ip, alert: AlertInfo) -> HikvisionDevice:
        """Get integration instance for device sending alert."""
        integration_entries = [
            item
            for item in self.hass.config_entries.async_entries(DOMAIN)
            if not is_global_settings_entry(item)
            and not item.disabled_by
            and getattr(item, "runtime_data", None) is not None
        ]
        if not integration_entries:
            raise ValueError(f"Cannot find ISAPI instance for device {device_ip}: no active integration entries")

        if len(integration_entries) == 1:
            return integration_entries[0].runtime_data

        def _clean_mac(m: str | None) -> str:
            return re.sub(r"[^a-f0-9]", "", str(m).lower()) if m else ""

        def _clean_serial(s: str | None) -> str:
            return re.sub(r"[^a-z0-9]", "", str(s).lower()) if s else ""

        alert_mac = _clean_mac(alert.mac)
        alert_serial = _clean_serial(alert.device_serial_no)

        # 1. Search device by MAC address (normalized, case-insensitive, ignoring separators)
        if alert_mac:
            for item in integration_entries:
                item_mac = _clean_mac(item.runtime_data.device_info.mac_address)
                if item_mac and item_mac == alert_mac:
                    return item.runtime_data

        # 2. Search device by serial number
        if alert_serial:
            for item in integration_entries:
                dev_serial = _clean_serial(item.runtime_data.device_info.serial_no)
                if dev_serial and (dev_serial == alert_serial or dev_serial.endswith(alert_serial) or alert_serial.endswith(dev_serial)):
                    return item.runtime_data

        # 3. Search device by IP address (matching request.remote or alert payload IP against device host)
        for item in integration_entries:
            url = item.runtime_data.host
            configured_ip = await self.async_get_ip(urlparse(url).hostname)
            if configured_ip and (configured_ip == device_ip or (alert.ip_address and configured_ip == alert.ip_address)):
                return item.runtime_data

        instance_identifiers = [
            f"{item.runtime_data.device_info.serial_no} (MAC: {item.runtime_data.device_info.mac_address}, Host: {item.runtime_data.host})"
            for item in integration_entries
        ]
        raise ValueError(
            f"Cannot find ISAPI instance for device {device_ip} (alert MAC: {alert.mac}, Serial: {alert.device_serial_no}) in {instance_identifiers}"
        )

    async def async_get_ip(self, ip_string: str | None) -> str | None:
        """Return an IP if either hostname or IP is provided without blocking the event loop."""
        if not ip_string:
            return None
        try:
            ipaddress.ip_address(ip_string)
            return ip_string
        except ValueError:
            try:
                resolved_hostname = await self.hass.async_add_executor_job(
                    socket.gethostbyname, ip_string
                )
                _LOGGER.debug("Resolve host %s resolves to IP %s", ip_string, resolved_hostname)
                return resolved_hostname
            except (OSError, TypeError) as ex:
                _LOGGER.debug("Could not resolve host %s: %s", ip_string, ex)
                return None

    def get_ip(self, ip_string: str) -> str | None:
        """Return an IP if either hostname or IP is provided."""
        if not ip_string:
            return None
        try:
            ipaddress.ip_address(ip_string)
            return ip_string
        except ValueError:
            try:
                resolved_hostname = socket.gethostbyname(ip_string)
                _LOGGER.debug("Resolve host %s resolves to IP %s", ip_string, resolved_hostname)
                return resolved_hostname
            except (OSError, TypeError) as ex:
                _LOGGER.debug("Could not resolve host %s: %s", ip_string, ex)
                return None

    async def parse_event_request(self, request: web.Request) -> EventRequestContent:
        """Extract XML content from multipart request or from simple request."""

        content_length = getattr(request, "content_length", None)
        if isinstance(content_length, int) and content_length > MAX_EVENT_PAYLOAD_SIZE:
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_EVENT_PAYLOAD_SIZE,
                actual_size=content_length,
                text="Event payload exceeds allowed limit",
            )

        data = await request.read()
        if len(data) > MAX_EVENT_PAYLOAD_SIZE:
            raise web.HTTPRequestEntityTooLarge(
                max_size=MAX_EVENT_PAYLOAD_SIZE,
                actual_size=len(data),
                text="Event payload exceeds allowed limit",
            )

        content_type_header = request.headers.get(CONTENT_TYPE, "").strip()
        media_type = content_type_header.split(";", 1)[0].strip().lower()

        _LOGGER.debug("request headers: %s", request.headers)
        xml = None
        images: list[EventImage] = []
        if media_type in ("application/xml", "text/xml"):
            xml = data.decode("utf-8", errors="replace")
        else:
            # "multipart/form-data; boundary=boundary"
            decoder = MultipartDecoder(data, content_type_header)
            for part in decoder.parts:
                headers = {}
                for key, value in part.headers.items():
                    assert isinstance(key, bytes)
                    headers[key.decode("ascii", errors="ignore").lower()] = value.decode("ascii", errors="ignore")
                _LOGGER.debug("part headers: %s", headers)
                part_content_type = headers.get("content-type", "")
                part_media_type = part_content_type.split(";", 1)[0].strip().lower()
                if part_media_type in ("application/xml", "text/xml"):
                    xml = part.text
                if part_media_type.startswith(CONTENT_TYPE_IMAGE_PREFIX):
                    _LOGGER.debug("image found")
                    images.append(
                        EventImage(
                            content=part.content,
                            content_type=part_content_type,
                            extension=self.image_extension(part_content_type),
                        )
                    )

        if not xml:
            raise ValueError(f"Unexpected event Content-Type {content_type_header}")
        return EventRequestContent(xml=xml, images=images)

    def schedule_event_snapshot(self, device: HikvisionDevice, alert: AlertInfo) -> None:
        """Schedule fallback snapshot capture without delaying the event response."""

        self.hass.async_create_task(self.process_event_snapshot(device, replace(alert)))

    async def process_event_snapshot(self, device: HikvisionDevice, alert: AlertInfo) -> None:
        """Fetch and store a fallback event snapshot in the background."""

        event_image = await self.fetch_event_snapshot(device, alert)
        if not event_image:
            return

        stored_image = await self.store_event_images(device, alert, [event_image])
        self.update_sensor_image(device, alert, stored_image)

    async def fetch_event_snapshot(self, device: HikvisionDevice, alert: AlertInfo) -> EventImage | None:
        """Fetch a camera snapshot when the event payload has no attached image."""

        if alert.channel_id == 0 or alert.event_id == EVENT_IO:
            return None

        camera = device.get_camera_by_id(alert.channel_id)
        if not camera:
            return None

        stream = next((item for item in camera.streams if item.type_id == 1), None)
        if not stream:
            return None

        try:
            image = await device.get_camera_image(stream)
        except Exception as ex:  # pylint: disable=broad-except
            device.handle_exception(ex, f"Cannot fetch event snapshot for {alert.event_id}")
            return None

        if not image:
            return None

        return EventImage(content=image, content_type=CONTENT_TYPE_IMAGE, extension="jpeg")

    async def store_event_image(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        image: EventImage,
    ) -> StoredEventImage:
        """Backward-compatible single image storage."""
        return await self.store_event_images(device, alert, [image])

    async def store_event_images(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        images: list[EventImage],
    ) -> StoredEventImage:
        """Store images for event with retention in days and update latest files."""

        def write_images() -> StoredEventImage:
            channel_id = alert.channel_id or 0
            retention_days = (
                int(device.entry.options.get(CONF_IMAGE_RETENTION, DEFAULT_IMAGE_RETENTION_DAYS))
                if device.entry
                else DEFAULT_IMAGE_RETENTION_DAYS
            )
            entry_id = device.entry.entry_id if device.entry else "default"

            # Store in isolated camera media folder
            media_dir = get_camera_media_dir(self.hass, device, channel_id)
            media_dir.mkdir(parents=True, exist_ok=True)

            # Backward-compatible www folder
            www_relative_dir = Path(DOMAIN, entry_id, f"channel_{channel_id}")
            www_dir = Path(self.hass.config.path("www")) / www_relative_dir
            www_dir.mkdir(parents=True, exist_ok=True)

            now = dt_util.utcnow()
            timestamp_str = now.strftime("%Y%m%d_%H%M%S_%f")
            raw_targets = alert.detection_targets or (
                [alert.detection_target] if alert.detection_target else []
            )
            all_targets: list[str] = []
            for t in raw_targets:
                slug_t = slugify(str(t))
                if slug_t and slug_t not in all_targets:
                    all_targets.append(slug_t)
            target_label = all_targets[0] if all_targets else None
            target_suffix = f"_{target_label}" if target_label else ""
            safe_event_id = slugify(str(alert.event_id))

            saved_paths: list[str] = []
            saved_urls: list[str] = []
            protected_paths: set[str] = set()
            primary_path: str = ""
            primary_url: str = ""
            primary_content_type = images[0].content_type
            primary_size = len(images[0].content)

            for idx, img in enumerate(images):
                safe_ext = slugify(str(img.extension)) or "jpeg"
                suffix = f"_{idx + 1}" if len(images) > 1 else ""
                filename = f"{safe_event_id}{target_suffix}_{timestamp_str}{suffix}.{safe_ext}"

                media_path = media_dir / filename
                www_path = www_dir / filename

                # Write to media
                tmp_media = media_path.with_suffix(f".tmp.{safe_ext}")
                tmp_media.write_bytes(img.content)
                tmp_media.replace(media_path)

                # Write to www for backward compatibility
                tmp_www = www_path.with_suffix(f".tmp.{safe_ext}")
                tmp_www.write_bytes(img.content)
                tmp_www.replace(www_path)

                protected_paths.add(str(media_path))
                protected_paths.add(str(www_path))

                # Update fixed latest files
                if idx == 0:
                    latest_media = media_dir / f"{safe_event_id}_latest.{safe_ext}"
                    tmp_latest = latest_media.with_suffix(f".tmp.{safe_ext}")
                    tmp_latest.write_bytes(img.content)
                    tmp_latest.replace(latest_media)
                    protected_paths.add(str(latest_media))

                    # Update legacy {event}.{ext} in www
                    legacy_www = www_dir / f"{safe_event_id}.{safe_ext}"
                    tmp_legacy = legacy_www.with_suffix(f".tmp.{safe_ext}")
                    tmp_legacy.write_bytes(img.content)
                    tmp_legacy.replace(legacy_www)
                    protected_paths.add(str(legacy_www))

                    for t_label in all_targets:
                        target_latest_media = media_dir / f"{safe_event_id}_{t_label}_latest.{safe_ext}"
                        tmp_target = target_latest_media.with_suffix(f".tmp.{safe_ext}")
                        tmp_target.write_bytes(img.content)
                        tmp_target.replace(target_latest_media)
                        protected_paths.add(str(target_latest_media))

                        legacy_target_www = www_dir / f"{safe_event_id}_{t_label}.{safe_ext}"
                        tmp_legacy_target = legacy_target_www.with_suffix(f".tmp.{safe_ext}")
                        tmp_legacy_target.write_bytes(img.content)
                        tmp_legacy_target.replace(legacy_target_www)
                        protected_paths.add(str(legacy_target_www))

                    primary_path = str(media_path)
                    primary_url = f"/local/{www_relative_dir.as_posix()}/{safe_event_id}.{safe_ext}"

                saved_paths.append(str(media_path))
                saved_urls.append(f"/local/{www_relative_dir.as_posix()}/{filename}")

            # Cleanup older images based on retention_days
            cutoff_timestamp = (
                (now - timedelta(days=retention_days)).timestamp() if retention_days > 0 else now.timestamp()
            )

            for target_dir in (media_dir, www_dir):
                pattern = f"{safe_event_id}_*.*"
                for p in target_dir.glob(pattern):
                    if p.name.endswith(".tmp") or ".tmp." in p.name or "_latest." in p.name:
                        continue
                    try:
                        if retention_days == 0 or p.stat().st_mtime < cutoff_timestamp:
                            if str(p) not in protected_paths:
                                p.unlink(missing_ok=True)
                    except OSError:
                        pass

            return StoredEventImage(
                path=primary_path,
                url=primary_url,
                content_type=primary_content_type,
                size=primary_size,
                all_paths=saved_paths,
                all_urls=saved_urls,
            )

        return await self.hass.async_add_executor_job(write_images)

    @staticmethod
    def image_extension(content_type: str) -> str:
        """Return a file extension for image content type."""

        content_type = content_type.lower().split(";", 1)[0].strip()
        extension = content_type.removeprefix(CONTENT_TYPE_IMAGE_PREFIX).split("+", 1)[0]
        if extension == "jpg":
            return "jpeg"
        return slugify(extension or "jpeg")

    def update_alert_channel(self, alert: AlertInfo, device: HikvisionDevice | None = None) -> AlertInfo:
        """Fix channel id for NVR/DVR alert."""

        if device and alert.channel_id > 32:
            try:
                alert.channel_id = [
                    camera.id
                    for camera in device.cameras
                    if isinstance(camera, IPCamera) and camera.input_port == alert.channel_id - 32
                ][0]
            except IndexError:
                alert.channel_id = alert.channel_id - 32
        elif (not alert.channel_id or alert.channel_id == 0) and alert.event_id != EVENT_IO:
            if device and not device.device_info.is_nvr and device.cameras:
                alert.channel_id = device.cameras[0].id
            else:
                alert.channel_id = 1
        return alert

    def trigger_sensor(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        stored_image: StoredEventImage | None = None,
    ) -> None:
        """Determine entity and set binary sensor state."""

        _LOGGER.debug("Alert: %s", alert)

        serial_no = device.device_info.serial_no.lower()
        device_id_param = f"_{alert.channel_id}" if alert.channel_id != 0 and alert.event_id != EVENT_IO else ""
        io_port_id_param = f"_{alert.io_port_id}" if alert.io_port_id != 0 else ""
        unique_id = f"binary_sensor.{slugify(serial_no)}{device_id_param}{io_port_id_param}_{alert.event_id}"

        _LOGGER.debug("UNIQUE_ID: %s", unique_id)

        is_active = alert.event_state != "inactive"

        attributes = {
            ATTR_LAST_EVENT_RECEIVED_AT: dt_util.utcnow().isoformat(),
        }
        if stored_image:
            attributes[ATTR_LAST_IMAGE_PATH] = stored_image.path
            attributes[ATTR_LAST_IMAGE_URL] = stored_image.url
            attributes[ATTR_LAST_IMAGE_CONTENT_TYPE] = stored_image.content_type
            attributes[ATTR_LAST_IMAGE_SIZE] = stored_image.size
            attributes[ATTR_IMAGE_HISTORY] = list(stored_image.all_urls)

        if alert.detection_targets:
            attributes[ATTR_DETECTION_TARGETS] = list(alert.detection_targets)
        if alert.detection_target:
            attributes["detection_target"] = alert.detection_target
            attributes["region_id"] = alert.region_id

        # Dispatch state signal to primary sensor entity (isolated copy)
        async_dispatcher_send(
            self.hass,
            f"{HIKVISION_SIGNAL_EVENT}_{unique_id}",
            is_active,
            dict(attributes),
        )

        # Trigger target-specific sensors (human / vehicle / movement)
        is_targeted = bool(alert.detection_targets or alert.detection_target)
        target_name = (
            alert.detection_target
            or (alert.detection_targets[0] if alert.detection_targets else None)
            or (TARGET_MOVEMENT if not is_targeted else None)
        )
        target_attributes = dict(attributes)
        if target_name:
            target_attributes[ATTR_TARGET] = target_name

        for target in ("human", "vehicle", "movement"):
            target_unique_id = f"{unique_id}_{target}"
            if target == "movement":
                matches = not is_targeted
            else:
                matches = (
                    target in alert.detection_targets
                    or bool(alert.detection_target and target == alert.detection_target)
                )

            if is_active:
                # Only update matching target sensors so concurrent targets aren't clobbered
                if matches:
                    async_dispatcher_send(
                        self.hass,
                        f"{HIKVISION_SIGNAL_EVENT}_{target_unique_id}",
                        True,
                        dict(target_attributes),
                    )
            else:
                async_dispatcher_send(
                    self.hass,
                    f"{HIKVISION_SIGNAL_EVENT}_{target_unique_id}",
                    False,
                    dict(target_attributes),
                )

        # Fire Home Assistant bus event
        self.fire_hass_event(device, alert, stored_image)
        if stored_image:
            self.fire_image_updated_event(device, alert, stored_image)

    def update_sensor_image(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        stored_image: StoredEventImage,
    ) -> None:
        """Update sensor image attributes after a fallback snapshot is saved without altering state/timer."""

        serial_no = device.device_info.serial_no.lower()
        device_id_param = f"_{alert.channel_id}" if alert.channel_id != 0 and alert.event_id != EVENT_IO else ""
        io_port_id_param = f"_{alert.io_port_id}" if alert.io_port_id != 0 else ""
        unique_id = f"binary_sensor.{slugify(serial_no)}{device_id_param}{io_port_id_param}_{alert.event_id}"

        attributes = {
            ATTR_LAST_IMAGE_PATH: stored_image.path,
            ATTR_LAST_IMAGE_URL: stored_image.url,
            ATTR_LAST_IMAGE_CONTENT_TYPE: stored_image.content_type,
            ATTR_LAST_IMAGE_SIZE: stored_image.size,
            ATTR_IMAGE_HISTORY: list(stored_image.all_urls),
        }

        async_dispatcher_send(
            self.hass,
            f"{HIKVISION_SIGNAL_EVENT}_{unique_id}",
            None,
            dict(attributes),
        )

        is_targeted = bool(alert.detection_targets or alert.detection_target)
        for target in ("human", "vehicle", "movement"):
            matches = (
                not is_targeted
                if target == "movement"
                else (
                    target in alert.detection_targets
                    or bool(alert.detection_target and target == alert.detection_target)
                )
            )
            if matches:
                async_dispatcher_send(
                    self.hass,
                    f"{HIKVISION_SIGNAL_EVENT}_{unique_id}_{target}",
                    None,
                    dict(attributes),
                )

        self.fire_image_updated_event(device, alert, stored_image)

    def fire_hass_event(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        stored_image: StoredEventImage | None = None,
    ):
        """Fire HASS event."""
        camera = device.get_camera_by_id(alert.channel_id)
        camera_name = camera.name if camera else ""

        device_registry = dr.async_get(self.hass)
        target_serial = camera.serial_no if camera else device.device_info.serial_no
        target_device = device_registry.async_get_device(identifiers={(DOMAIN, target_serial)})
        target_device_id = target_device.id if target_device else device.device_id

        message = {
            "device_id": target_device_id,
            "device_serial": device.device_info.serial_no,
            "channel_id": alert.channel_id,
            "io_port_id": alert.io_port_id,
            "camera_name": camera_name,
            "event_id": alert.event_id,
            "event_state": alert.event_state,
        }
        if alert.detection_targets:
            message[ATTR_DETECTION_TARGETS] = alert.detection_targets
        if alert.detection_target:
            message["detection_target"] = alert.detection_target
            message["region_id"] = alert.region_id
        if stored_image:
            message["last_image_path"] = stored_image.path
            message["last_image_url"] = stored_image.url
            message["image_history"] = stored_image.all_urls

        self.hass.bus.async_fire(
            HIKVISION_EVENT,
            message,
        )

    def fire_image_updated_event(
        self,
        device: HikvisionDevice,
        alert: AlertInfo,
        stored_image: StoredEventImage,
    ) -> None:
        """Fire image entity update event."""

        self.hass.bus.async_fire(
            HIKVISION_EVENT_IMAGE_UPDATED,
            {
                "unique_id": self.event_image_unique_id(device, alert),
                "path": stored_image.path,
                "url": stored_image.url,
                "content_type": stored_image.content_type,
                "size": stored_image.size,
            },
        )
        for target in alert.detection_targets or ([alert.detection_target] if alert.detection_target else []):
            self.hass.bus.async_fire(
                HIKVISION_EVENT_IMAGE_UPDATED,
                {
                    "unique_id": self.event_image_unique_id(device, alert, target),
                    "path": stored_image.path,
                    "url": stored_image.url,
                    "content_type": stored_image.content_type,
                    "size": stored_image.size,
                },
            )

    def event_image_unique_id(
        self, device: HikvisionDevice, alert: AlertInfo, target: str | None = None
    ) -> str:
        """Return unique ID for the event image entity."""

        serial_no = device.device_info.serial_no.lower()
        target_param = f"_{target}" if target else ""
        return slugify(f"{serial_no}_{alert.channel_id}_{alert.event_id}{target_param}_last_image")
