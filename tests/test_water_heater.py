"""Tests for the hot water entity, through a real platform setup."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.migo_netatmo.api import MigoApiError
from custom_components.migo_netatmo.const import DOMAIN

HOT_WATER = "water_heater.my_home_gateway_hot_water"
NUMBER = "number.my_home_gateway_dhw_temperature"
SWITCH = "switch.my_home_gateway_dhw_always_on"


@pytest.fixture
def module(configs_response):
    """The gateway settings MiGo reports."""
    module = configs_response["body"]["home"]["modules"][0]
    module["dhw_always_on"] = False
    return module


@pytest.fixture
def older_install(hass, mock_config_entry):
    """Register the two separate settings as an earlier version did, enabled."""
    mock_config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for domain, key, name in (
        ("number", "dhw_temperature", "dhw_temperature"),
        ("switch", "dhw_always_on", "dhw_always_on"),
    ):
        registry.async_get_or_create(
            domain,
            DOMAIN,
            f"migo_netatmo_{key}_gateway_001",
            suggested_object_id=f"my_home_gateway_{name}",
            config_entry=mock_config_entry,
        )


async def _call(hass, action: str, **data) -> None:
    await hass.services.async_call("water_heater", action, {"entity_id": HOT_WATER, **data}, blocking=True)


async def test_state(hass, module, init_integration) -> None:
    """The entity shows the target and the mode, and no temperature MiGo does not measure."""
    state = hass.states.get(HOT_WATER)
    assert state.state == "eco"
    assert state.attributes["temperature"] == 55
    assert state.attributes["current_temperature"] is None
    assert (state.attributes["min_temp"], state.attributes["max_temp"]) == (45, 60)
    assert state.attributes["operation_list"] == ["eco", "performance"]


async def test_follows_app(hass, module, init_integration) -> None:
    """A change made in the MiGo app shows after the next poll."""
    module.update(dhw_always_on=True, dhw_setpoint_temperature=48)
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HOT_WATER).state == "performance"
    assert hass.states.get(HOT_WATER).attributes["temperature"] == 48


async def test_unknown_without_data(hass, module, init_integration) -> None:
    """Nothing is invented when MiGo does not report a setting."""
    module.pop("dhw_always_on")
    module.pop("dhw_setpoint_temperature")
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HOT_WATER).state == "unknown"
    assert hass.states.get(HOT_WATER).attributes["temperature"] is None


async def test_writes(hass, module, init_integration, mock_api) -> None:
    """The target and the mode each write their own setting."""
    gateway = {"home_id": "home_123", "module_id": "gateway_001"}
    await _call(hass, "set_temperature", temperature=50)
    mock_api.set_dhw_temperature.assert_awaited_once_with(**gateway, temperature=50)
    await _call(hass, "set_operation_mode", operation_mode="performance")
    mock_api.set_dhw_always_on.assert_awaited_once_with(**gateway, enabled=True)
    await _call(hass, "set_temperature", temperature=52, operation_mode="eco")
    assert mock_api.set_dhw_always_on.await_args.kwargs["enabled"] is False
    assert mock_api.set_dhw_temperature.await_args.kwargs["temperature"] == 52


async def test_refused_values(hass, module, init_integration, mock_api) -> None:
    """A mode or temperature outside the MiGo range is not sent."""
    with pytest.raises(ServiceValidationError):
        await _call(hass, "set_operation_mode", operation_mode="gas")
    with pytest.raises(ServiceValidationError):
        await _call(hass, "set_temperature", temperature=70, operation_mode="performance")
    mock_api.set_dhw_always_on.assert_not_called()
    mock_api.set_dhw_temperature.assert_not_called()


async def test_failed_write_goes_back(hass, module, older_install, init_integration, mock_api) -> None:
    """Every entity goes back to the old value when MiGo refuses the new one."""
    mock_api.set_dhw_temperature.side_effect = MigoApiError("refused")
    with pytest.raises(HomeAssistantError):
        await _call(hass, "set_temperature", temperature=50)
    assert hass.states.get(HOT_WATER).attributes["temperature"] == 55
    assert float(hass.states.get(NUMBER).state) == 55


async def test_separate_entities_stay_in_step(hass, module, older_install, init_integration) -> None:
    """Writes show on both sides at once, even while the next refresh is held back."""
    with patch.object(init_integration.runtime_data.coordinator, "async_request_refresh", AsyncMock()):
        await _call(hass, "set_temperature", temperature=50)
        await _call(hass, "set_operation_mode", operation_mode="performance")
        assert float(hass.states.get(NUMBER).state) == 50
        assert hass.states.get(SWITCH).state == "on"

        await hass.services.async_call("number", "set_value", {"entity_id": NUMBER, "value": 47}, blocking=True)
        await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
        assert hass.states.get(HOT_WATER).attributes["temperature"] == 47
        assert hass.states.get(HOT_WATER).state == "eco"


async def test_failed_settings_read_keeps_the_new_value(hass, module, init_integration, mock_api) -> None:
    """Settings kept from an earlier poll do not replace a value set since."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.get_configs.side_effect = MigoApiError("down")
    await _call(hass, "set_temperature", temperature=50)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HOT_WATER).attributes["temperature"] == 50

    mock_api.get_configs.side_effect = None
    module["dhw_setpoint_temperature"] = 48
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HOT_WATER).attributes["temperature"] == 48
