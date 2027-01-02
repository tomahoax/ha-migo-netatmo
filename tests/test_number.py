"""Tests for the number platform (config-style numeric entities)."""

from __future__ import annotations

from unittest.mock import MagicMock, create_autospec

import pytest
from homeassistant.components.number import NumberExtraStoredData
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache_with_extra_data

from custom_components.migo_netatmo.api import MigoApi
from custom_components.migo_netatmo.const import (
    DEFAULT_DHW_TEMPERATURE,
    DEFAULT_MANUAL_SETPOINT_DURATION,
    DEFAULT_TEMP_OFFSET,
)
from custom_components.migo_netatmo.number import (
    MigoDHWTemperatureNumber,
    MigoHeatingCurveNumber,
    MigoHysteresisNumber,
    MigoManualSetpointDurationNumber,
    MigoTemperatureOffsetNumber,
)


@pytest.fixture
def api():
    """Create an autospecced API mock shared by all number entity fixtures."""
    mock = create_autospec(MigoApi, instance=True)
    mock.set_manual_setpoint_duration.return_value = {"status": "ok"}
    mock.set_temperature_offset.return_value = {"status": "ok"}
    mock.set_dhw_temperature.return_value = {"status": "ok"}
    mock.set_hysteresis.return_value = {"status": "ok"}
    mock.set_heating_curve.return_value = {"status": "ok"}
    return mock


class TestMigoManualSetpointDurationNumber:
    """Tests for the manual setpoint default duration entity."""

    @pytest.fixture
    def entity(self, mock_coordinator, api):
        """Create the entity under test."""
        entity = MigoManualSetpointDurationNumber(mock_coordinator, "home_123", api)
        entity.async_write_ha_state = MagicMock()
        return entity

    def test_native_value_uses_cache_when_present(self, entity, mock_coordinator) -> None:
        """A cached value takes priority over API data."""
        mock_coordinator.get_cached_value.return_value = 45
        assert entity.native_value == 45

    def test_native_value_falls_back_to_home_data(self, entity, mock_coordinator) -> None:
        """Without a cached value, the home's stored duration is used."""
        mock_coordinator.homes["home_123"]["therm_setpoint_default_duration"] = 120
        assert entity.native_value == 120

    def test_native_value_defaults_when_absent(self, entity) -> None:
        """With no cache and no API value, the documented default applies."""
        assert entity.native_value == DEFAULT_MANUAL_SETPOINT_DURATION

    async def test_async_set_native_value(self, entity, mock_coordinator) -> None:
        """Setting a value calls the API, caches it, and refreshes (no coordinator API call awaited)."""
        await entity.async_set_native_value(90.0)

        entity._api.set_manual_setpoint_duration.assert_awaited_once_with(home_id="home_123", duration=90)
        mock_coordinator.set_cached_value.assert_called_once_with("manual_setpoint_duration_home_123", 90)
        mock_coordinator.async_request_refresh.assert_awaited_once()


class TestMigoTemperatureOffsetNumber:
    """Tests for the room temperature offset entity."""

    @pytest.fixture
    def entity(self, mock_coordinator, api):
        """Create the entity under test."""
        entity = MigoTemperatureOffsetNumber(mock_coordinator, "room_456", "home_123", api)
        entity.async_write_ha_state = MagicMock()
        return entity

    def test_native_value_uses_cache_when_present(self, entity, mock_coordinator) -> None:
        """A cached value takes priority over API data."""
        mock_coordinator.get_cached_value.return_value = 1.5
        assert entity.native_value == 1.5

    def test_native_value_falls_back_to_room_data(self, entity, mock_coordinator) -> None:
        """Without a cached value, therm_setpoint_offset from the room is used."""
        mock_coordinator.rooms["room_456"]["therm_setpoint_offset"] = -2.0
        assert entity.native_value == -2.0

    @pytest.mark.parametrize("offset", [0, 0.3, -1.5])
    def test_native_value_follows_app_calibration(self, entity, mock_coordinator, offset) -> None:
        """The calibration set in the MiGo app wins, including a reported zero (issue #34)."""
        mock_coordinator.rooms["room_456"].update(
            measure_offset_NAVaillant_temperature=offset, therm_setpoint_offset=-2.0
        )
        assert entity.native_value == offset

    def test_native_value_defaults_when_absent(self, entity) -> None:
        """With no cache and no API value, the documented default applies."""
        assert entity.native_value == DEFAULT_TEMP_OFFSET

    async def test_async_set_native_value(self, entity, mock_coordinator) -> None:
        """Setting a value calls the API, caches it, and refreshes."""
        await entity.async_set_native_value(-1.0)

        entity._api.set_temperature_offset.assert_awaited_once_with(home_id="home_123", room_id="room_456", offset=-1.0)
        mock_coordinator.set_cached_value.assert_called_once_with("temp_offset_room_456", -1.0)
        mock_coordinator.async_request_refresh.assert_awaited_once()


class TestMigoDHWTemperatureNumber:
    """Tests for the DHW target temperature entity."""

    @pytest.fixture
    def entity(self, mock_coordinator, api):
        """Create the entity under test."""
        entity = MigoDHWTemperatureNumber(mock_coordinator, "gateway_001", api)
        entity.async_write_ha_state = MagicMock()
        return entity

    def test_native_value_uses_cache_when_present(self, entity, mock_coordinator) -> None:
        """A cached value takes priority over API data."""
        mock_coordinator.get_cached_value.return_value = 58
        assert entity.native_value == 58

    def test_native_value_falls_back_to_device_data(self, entity, mock_coordinator) -> None:
        """Without a cached value, the gateway's setpoint is used."""
        mock_coordinator.devices["gateway_001"]["dhw_setpoint_temperature"] = 50
        assert entity.native_value == 50

    def test_native_value_defaults_when_absent(self, entity) -> None:
        """With no cache and no API value, the documented default applies."""
        assert entity.native_value == DEFAULT_DHW_TEMPERATURE

    async def test_async_set_native_value(self, entity, mock_coordinator) -> None:
        """Setting a value calls the API with the gateway's home_id, then caches and refreshes."""
        await entity.async_set_native_value(55.0)

        entity._api.set_dhw_temperature.assert_awaited_once_with(
            home_id="home_123", module_id="gateway_001", temperature=55
        )
        mock_coordinator.set_cached_value.assert_called_with("dhw_temperature_gateway_001", 55)
        mock_coordinator.async_request_refresh.assert_awaited_once()


class TestMigoHysteresisNumber:
    """Tests for the hysteresis threshold entity."""

    @pytest.fixture
    def entity(self, mock_coordinator, api):
        """Create the entity under test."""
        entity = MigoHysteresisNumber(mock_coordinator, "home_123", "gateway_001", api)
        entity.async_write_ha_state = MagicMock()
        return entity

    def test_native_value_uses_cache_when_present(self, entity, mock_coordinator) -> None:
        """A cached value takes priority over API data."""
        mock_coordinator.get_cached_value.return_value = 0.8
        assert entity.native_value == 0.8

    def test_native_value_falls_back_to_device_data(self, entity, mock_coordinator) -> None:
        """Without a cached value, hysteresis is derived from the deadband."""
        mock_coordinator.devices["gateway_001"]["simple_heating_algo_deadband"] = 15
        assert entity.native_value == 1.6

    def test_native_value_unknown_when_absent(self, entity) -> None:
        """With no cache and no API value, nothing is invented."""
        assert entity.native_value is None

    async def test_async_set_native_value(self, entity, mock_coordinator) -> None:
        """Setting a value calls the API, caches it, and refreshes."""
        await entity.async_set_native_value(0.42)

        entity._api.set_hysteresis.assert_awaited_once_with(device_id="gateway_001", hysteresis=0.4)
        mock_coordinator.set_cached_value.assert_called_with("hysteresis_gateway_001", 0.4)
        mock_coordinator.async_request_refresh.assert_awaited_once()


class TestMigoHeatingCurveNumber:
    """Tests for the heating curve (slope) entity."""

    @pytest.fixture
    def entity(self, mock_coordinator, api):
        """Create the entity under test."""
        entity = MigoHeatingCurveNumber(mock_coordinator, "home_123", "gateway_001", api)
        entity.async_write_ha_state = MagicMock()
        return entity

    def test_native_value_uses_cache_when_present(self, entity, mock_coordinator) -> None:
        """A cached value takes priority over API data."""
        mock_coordinator.get_cached_value.return_value = 2.0
        assert entity.native_value == 2.0

    def test_native_value_falls_back_to_device_data(self, entity, mock_coordinator) -> None:
        """Without a cached value, the UI slope is derived from the API's stored value."""
        mock_coordinator.devices["gateway_001"]["heating_curve"] = 17
        assert entity.native_value == 1.7

    def test_native_value_unknown_when_absent(self, entity) -> None:
        """With no cache and no API value, nothing is invented."""
        assert entity.native_value is None

    async def test_async_set_native_value(self, entity, mock_coordinator) -> None:
        """Setting a value calls the API, caches it, and refreshes."""
        await entity.async_set_native_value(1.73)

        entity._api.set_heating_curve.assert_awaited_once_with(device_id="gateway_001", slope=1.7)
        mock_coordinator.set_cached_value.assert_called_with("heating_curve_gateway_001", 1.7)
        mock_coordinator.async_request_refresh.assert_awaited_once()


HYSTERESIS_ENTITY = "number.my_home_thermostat_hysteresis_threshold"
HEATING_CURVE_ENTITY = "number.my_home_thermostat_heating_curve"


def _stored(entity_id: str, value: float | None, max_value: float) -> tuple[State, dict]:
    """Build a restore-cache entry for a write-only number."""
    extra = NumberExtraStoredData(max_value, 0.0, 0.1, None, value)
    return State(entity_id, "unknown" if value is None else str(value)), extra.as_dict()


class TestRestoreAfterRestart:
    """Gateway settings survive a restart when the gateway does not report them."""

    async def test_restored_value_is_shown(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        patch_migo_api: MagicMock,
    ) -> None:
        """The last known value is restored rather than a made-up default."""
        mock_restore_cache_with_extra_data(
            hass,
            [_stored(HYSTERESIS_ENTITY, 0.8, 2.0), _stored(HEATING_CURVE_ENTITY, 1.9, 5.0)],
        )
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert float(hass.states.get(HYSTERESIS_ENTITY).state) == 0.8
        assert float(hass.states.get(HEATING_CURVE_ENTITY).state) == 1.9

    async def test_unknown_when_nothing_to_restore(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        patch_migo_api: MagicMock,
    ) -> None:
        """With nothing known, the state is unknown rather than a fake default."""
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert hass.states.get(HYSTERESIS_ENTITY).state == "unknown"
        assert hass.states.get(HEATING_CURVE_ENTITY).state == "unknown"

    async def test_reported_value_wins_over_restored(
        self,
        hass: HomeAssistant,
        mock_config_entry: MockConfigEntry,
        patch_migo_api: MagicMock,
        homes_data_response: dict,
    ) -> None:
        """On the very first refresh, the gateway's own values beat the restored ones."""
        homes_data_response["body"]["homes"][0]["modules"][0].update(
            heating_curve_slope=13, simple_heating_algo_deadband=3
        )
        mock_restore_cache_with_extra_data(
            hass,
            [_stored(HYSTERESIS_ENTITY, 0.8, 2.0), _stored(HEATING_CURVE_ENTITY, 1.9, 5.0)],
        )
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert float(hass.states.get(HYSTERESIS_ENTITY).state) == 0.4
        assert float(hass.states.get(HEATING_CURVE_ENTITY).state) == 1.3


async def test_device_classes(hass, init_integration) -> None:
    """Home Assistant converts a value to the units of the user only with a device class."""
    classes = {
        state.entity_id.split(".my_home_")[1]: state.attributes.get("device_class")
        for state in hass.states.async_all("number")
    }
    assert classes == {
        "thermostat_heating_curve": None,
        "thermostat_hysteresis_threshold": "temperature_delta",
        "thermostat_manual_setpoint_duration": "duration",
        "thermostat_temperature_offset": "temperature_delta",
    }


@pytest.mark.parametrize(
    ("key", "value", "method", "sent"),
    [
        ("dhw_temperature_gateway_001", 56.67, "set_dhw_temperature", {"temperature": 57}),
        ("manual_setpoint_duration_home_123", 19.8, "set_manual_setpoint_duration", {"duration": 20}),
        ("temp_offset_room_456", 0.2778, "set_temperature_offset", {"offset": 0.3}),
        ("hysteresis_gateway_001", 0.5556, "set_hysteresis", {"hysteresis": 0.6}),
    ],
)
async def test_converted_values_are_rounded(hass, mock_config_entry, patch_migo_api, key, value, method, sent) -> None:
    """A value converted from another unit goes to the nearest step, not the one below."""
    mock_config_entry.add_to_hass(hass)
    entity_id = (
        er.async_get(hass)
        .async_get_or_create("number", "migo_netatmo", f"migo_netatmo_{key}", config_entry=mock_config_entry)
        .entity_id
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await hass.data["entity_components"]["number"].get_entity(entity_id).async_set_native_value(value)
    assert sent.items() <= getattr(patch_migo_api, method).await_args.kwargs.items()
