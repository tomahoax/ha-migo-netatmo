"""Tests for the heating and hot water system sensors, through a real platform setup."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.migo_netatmo.sensor import MigoDHWSystemSensor, MigoHeatingTypeSensor

HEATING = "sensor.my_home_gateway_heating_system"
HOT_WATER = "sensor.my_home_gateway_hot_water_system"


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
        patch.object(MigoHeatingTypeSensor, "_attr_entity_registry_enabled_default", True),
        patch.object(MigoDHWSystemSensor, "_attr_entity_registry_enabled_default", True),
    ):
        yield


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


async def test_not_created_without_data(hass, init_integration) -> None:
    """A gateway that reports neither setting gets neither select."""
    registry = er.async_get(hass)
    assert registry.async_get(HEATING) is None
    assert registry.async_get(HOT_WATER) is None
