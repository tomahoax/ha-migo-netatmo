"""Tests for the heating and hot water system selects, through a real platform setup."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.migo_netatmo.api import MigoApiError
from custom_components.migo_netatmo.select import MigoDHWSystemSelect, MigoHeatingTypeSelect

HEATING = "select.my_home_gateway_heating_system"
HOT_WATER = "select.my_home_gateway_hot_water_system"


@pytest.fixture
def home(homes_data_response):
    """A home that reports both settings."""
    home = homes_data_response["body"]["homes"][0]
    home["therm_heating_type"] = "radiator"
    home["modules"][0]["dhw_control"] = "instantaneous"
    return home


@pytest.fixture
def enabled():
    """Create the two entities enabled."""
    with (
        patch.object(MigoHeatingTypeSelect, "_attr_entity_registry_enabled_default", True),
        patch.object(MigoDHWSystemSelect, "_attr_entity_registry_enabled_default", True),
    ):
        yield


async def _select(hass, entity_id: str, option: str) -> None:
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True)


async def test_disabled_by_default(hass, home, init_integration) -> None:
    """Both are registered, but have to be enabled by hand."""
    registry = er.async_get(hass)
    for entity_id in (HEATING, HOT_WATER):
        assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_follows_app(hass, home, enabled, init_integration) -> None:
    """A change made in the MiGo app shows after the next poll."""
    assert hass.states.get(HEATING).state == "radiator"
    assert hass.states.get(HOT_WATER).state == "instantaneous"

    home["therm_heating_type"] = "unknown"
    home["modules"][0]["dhw_control"] = "water_tank"
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).state == "unknown"
    assert hass.states.get(HOT_WATER).state == "water_tank"


async def test_writes(hass, home, enabled, init_integration, mock_api) -> None:
    """Each select writes its own setting."""
    await _select(hass, HEATING, "subfloor")
    mock_api.set_heating_type.assert_awaited_once_with(device_id="gateway_001", heating_type="subfloor")

    await _select(hass, HOT_WATER, "water_tank")
    mock_api.set_dhw_storage.assert_awaited_once_with(home_id="home_123", module_id="gateway_001", use_water_tank=True)
    await _select(hass, HOT_WATER, "instantaneous")
    assert mock_api.set_dhw_storage.await_args.kwargs["use_water_tank"] is False


async def test_refused_write(hass, home, enabled, init_integration, mock_api) -> None:
    """A refused change is reported and the old value stays."""
    mock_api.set_heating_type.side_effect = MigoApiError("refused")
    with pytest.raises(HomeAssistantError):
        await _select(hass, HEATING, "subfloor")
    assert hass.states.get(HEATING).state == "radiator"


async def test_not_created_without_data(hass, init_integration) -> None:
    """A gateway that reports neither setting gets neither select."""
    registry = er.async_get(hass)
    assert registry.async_get(HEATING) is None
    assert registry.async_get(HOT_WATER) is None
