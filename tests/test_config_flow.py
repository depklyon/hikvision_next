"""Tests for the config flow."""

import respx
import pytest
from unittest.mock import patch
from custom_components.hikvision_next.const import DOMAIN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL
from tests.conftest import TEST_CONFIG, TEST_HOST, TEST_CONFIG_OUTSIDE_NETWORK, load_fixture, mock_endpoint
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry


@pytest.mark.parametrize("mock_isapi_device", ["DS-7608NXI-I2"], indirect=True)
async def test_successful_config_flow_for_nvr(hass, mock_isapi_device):
    """Test a successful config flow."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=TEST_CONFIG)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == TEST_CONFIG
    assert result["title"] == "nvr"
    assert result["result"].unique_id == "DS-7608NXI-I0/0P/S0000000000CCRRJ00000000WCVU"


@pytest.mark.parametrize("mock_isapi_device", ["DS-2CD2386G2-IU"], indirect=True)
async def test_successful_config_flow_for_ipc(hass, mock_isapi_device):
    """Test a successful config flow."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=TEST_CONFIG)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == TEST_CONFIG
    assert result["title"] == "yard"
    assert result["result"].unique_id == "DS-2CD2386G2-IU00000000AAWRJ00000000"


@respx.mock
async def test_invalid_auth_config_flow(hass, mock_isapi):
    """Test a config flow with wrong credentials."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    respx.get(f"{TEST_HOST}/ISAPI/System/deviceInfo").respond(status_code=401)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=TEST_CONFIG)
    assert result.get("type") == FlowResultType.FORM
    assert result.get("errors") == {"base": "invalid_auth"}


@respx.mock
async def test_insufficient_permission_config_flow(hass, mock_isapi):
    """Test a config flow with wrong permissions."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    respx.get(f"{TEST_HOST}/ISAPI/System/deviceInfo").respond(status_code=403)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=TEST_CONFIG)
    assert result.get("type") == FlowResultType.FORM
    assert result.get("errors") == {"base": "insufficient_permission"}


@patch("custom_components.hikvision_next.isapi.ISAPIClient.get_device_info")
async def test_unexpeced_exception_config_flow(get_device_info_mock, hass, mock_isapi):
    """Test a config flow with unexpeced exception."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    get_device_info_mock.side_effect = Exception("Something went wrong")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=TEST_CONFIG)
    assert result.get("type") == FlowResultType.FORM
    assert result.get("errors") == {"base": "Unexpected Exception: Something went wrong"}


@pytest.mark.parametrize("mock_isapi_device", ["DS-2CD2386G2-IU"], indirect=True)
async def test_user_input_validation(hass, mock_isapi_device):
    """Test a successful config flow."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    user_input = {
        **TEST_CONFIG,
        CONF_HOST: TEST_HOST + "/"
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=user_input)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == TEST_CONFIG


@pytest.mark.parametrize("mock_isapi_device", [("DS-2CD2386G2-IU", TEST_CONFIG_OUTSIDE_NETWORK['host'])], indirect=True)
async def test_user_input_validation_with_rtsp_port(hass, mock_isapi_device):
    """Test a successful config flow."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    user_input = TEST_CONFIG_OUTSIDE_NETWORK
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=user_input)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"] == TEST_CONFIG_OUTSIDE_NETWORK


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_reconfiguration(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test reconfiguration flow."""

    entry = init_integration
    assert entry.state == ConfigEntryState.LOADED

    TEST_HOST2 = "https://1.0.0.100"
    url = f"{TEST_HOST2}/ISAPI/System/deviceInfo"
    path = "ISAPI/System.deviceInfo"
    respx.get(url).respond(text=load_fixture(path, "ipc1"))

    result = await entry.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **TEST_CONFIG,
            CONF_HOST: TEST_HOST2,
            CONF_VERIFY_SSL: False
        },
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_USERNAME] == TEST_CONFIG[CONF_USERNAME]
    assert entry.data[CONF_PASSWORD] == TEST_CONFIG[CONF_PASSWORD]
    assert entry.data[CONF_HOST] == TEST_HOST2
    assert entry.data[CONF_VERIFY_SSL] is False

@respx.mock
async def test_reauth(hass, mock_isapi):
    """Test re-auth flow succeeds with matching unique_id."""

    respx.get(f"{TEST_HOST}/ISAPI/System/deviceInfo").respond(status_code=401)

    mock_config_entry = MockConfigEntry(
        domain=DOMAIN,
        data=TEST_CONFIG,
        unique_id="DS-2CD2386G2-IU00000000AAWRJ00000000",
        version=3,
    )
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    result = await mock_config_entry.start_reauth_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    mock_endpoint("System/deviceInfo", "ipc1")

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **TEST_CONFIG,
        },
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_USERNAME] == TEST_CONFIG[CONF_USERNAME]
    assert mock_config_entry.data[CONF_PASSWORD] == TEST_CONFIG[CONF_PASSWORD]


@respx.mock
async def test_reauth_unique_id_mismatch(hass, mock_isapi):
    """Test re-auth flow aborts when serial number does not match."""
    respx.get(f"{TEST_HOST}/ISAPI/System/deviceInfo").respond(status_code=401)

    entry = MockConfigEntry(
        domain=DOMAIN,
        data=TEST_CONFIG,
        unique_id="DIFFERENT-SERIAL-NUMBER",
        version=3,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await entry.start_reauth_flow(hass)
    mock_endpoint("System/deviceInfo", "ipc1")

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**TEST_CONFIG},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_options_flow(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test options flow for camera device entry."""
    entry = init_integration
    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={
            "image_retention": 14,
            "image_capture_movement": True,
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["image_retention"] == 14
    assert entry.options["image_capture_movement"] is True


async def test_global_settings_options_flow(hass: HomeAssistant) -> None:
    """Test options flow for global settings entry."""
    from custom_components.hikvision_next import get_global_settings_entry
    from custom_components.hikvision_next.const import CONF_SHOW_SIDEBAR_PANEL, DOMAIN
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    camera_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="camera_serial_123",
        data={"host": "192.168.1.10"},
    )
    camera_entry.add_to_hass(hass)

    # Trigger system step to create global settings entry
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "system"},
        data={},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    global_entry = get_global_settings_entry(hass)
    assert global_entry is not None
    assert global_entry.title == "⚙️ Global Settings"

    # Test options flow on global entry
    opt_result = await hass.config_entries.options.async_init(global_entry.entry_id)
    assert opt_result["type"] is FlowResultType.FORM
    assert opt_result["step_id"] == "init"

    configure_result = await hass.config_entries.options.async_configure(
        opt_result["flow_id"],
        user_input={
            CONF_SHOW_SIDEBAR_PANEL: False,
        },
    )
    assert configure_result["type"] is FlowResultType.CREATE_ENTRY
    assert global_entry.options[CONF_SHOW_SIDEBAR_PANEL] is False
