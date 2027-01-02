"""Tests for the MiGo (Netatmo) data coordinator."""

from __future__ import annotations

import copy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.migo_netatmo.api import MigoApiError, MigoAuthError, MigoConnectionError
from custom_components.migo_netatmo.coordinator import MigoDataUpdateCoordinator
from custom_components.migo_netatmo.number import MigoHeatingCurveNumber, MigoHysteresisNumber


async def test_heating_settings_per_gateway(coordinator, homes_data_response, mock_api):
    """App edits supersede cached settings only on the gateway that reports them."""
    home = homes_data_response["body"]["homes"][0]
    gateway = home["modules"][0]
    gateway.update(heating_curve_slope=13, simple_heating_algo_deadband=0)
    home["modules"].append({"id": "other", "type": "NAVaillant"})
    for key in ("gateway_001", "other"):
        coordinator.set_cached_value(f"heating_curve_{key}", 2.2)
        coordinator.set_cached_value(f"hysteresis_{key}", 0.6)
    curve = MigoHeatingCurveNumber(coordinator, home["id"], "gateway_001", mock_api)
    threshold = MigoHysteresisNumber(coordinator, home["id"], "gateway_001", mock_api)
    await coordinator._async_update_data()
    assert curve.native_value == 1.3
    assert threshold.native_value == 0.1
    assert coordinator.get_cached_value("heating_curve_other") == 2.2
    assert coordinator.get_cached_value("hysteresis_other") == 0.6

    gateway.update(heating_curve_slope=0, simple_heating_algo_deadband=4)
    await coordinator._async_update_data()
    assert curve.native_value == 0.0
    assert threshold.native_value == 0.5

    gateway.update(heating_curve_slope="bad", simple_heating_algo_deadband=False)
    coordinator.set_cached_value("heating_curve_gateway_001", 1.2)
    coordinator.set_cached_value("hysteresis_gateway_001", 0.3)
    await coordinator._async_update_data()
    assert curve.native_value == 1.2
    assert threshold.native_value == 0.3


async def test_failed_refresh_keeps_data_and_cache(coordinator, homes_data_response, mock_api):
    """A refresh failing midway changes neither the published data nor the optimistic cache."""
    gateway = homes_data_response["body"]["homes"][0]["modules"][0]
    gateway["heating_curve_slope"] = 13
    await coordinator._async_update_data()
    devices = coordinator.devices
    coordinator.set_cached_value("heating_curve_gateway_001", 2.2)

    gateway["heating_curve_slope"] = 20
    with (
        patch.object(coordinator, "_fetch_all_consumption", side_effect=MigoApiError("outage")),
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()

    assert coordinator.devices is devices
    assert coordinator.devices["gateway_001"]["heating_curve"] == 13
    assert coordinator.get_cached_value("heating_curve_gateway_001") == 2.2


@pytest.mark.parametrize("call", ["get_home_status", "get_configs"])
async def test_connection_loss_midway_keeps_previous_data(coordinator, mock_api, call):
    """A timeout after homesdata fails the refresh instead of publishing rooms without live data."""
    await coordinator._async_update_data()
    rooms = coordinator.rooms
    getattr(mock_api, call).side_effect = MigoConnectionError("timeout")

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    assert coordinator.rooms is rooms


async def test_refused_status_keeps_previous_data(coordinator, mock_api):
    """An HTTP 503 on homestatus fails the refresh once live data was known."""
    await coordinator._async_update_data()
    rooms = coordinator.rooms
    mock_api.get_home_status.side_effect = MigoApiError("API returned 503")

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    assert coordinator.rooms is rooms


async def test_refused_configs_keep_the_last_settings(coordinator, mock_api):
    """A refused getconfigs does not replace the hot water temperature with its default."""
    await coordinator._async_update_data()
    mock_api.get_configs.side_effect = MigoApiError("API returned 503")
    await coordinator._async_update_data()

    assert coordinator.devices["gateway_001"]["dhw_setpoint_temperature"] == 55


async def test_value_written_during_refresh_is_kept(coordinator, homes_data_response, mock_api):
    """A refresh that read homesdata before a write does not bring the old value back."""
    home = homes_data_response["body"]["homes"][0]
    home["modules"][0]["heating_curve_slope"] = 13
    curve = MigoHeatingCurveNumber(coordinator, home["id"], "gateway_001", mock_api)
    status = mock_api.get_home_status.return_value

    async def write_meanwhile(_home_id):
        coordinator.set_cached_value("heating_curve_gateway_001", 1.5)
        return status

    mock_api.get_home_status.side_effect = write_meanwhile
    await coordinator._async_update_data()
    assert curve.native_value == 1.5

    # The next refresh started after the write: the gateway has authority again.
    mock_api.get_home_status.side_effect = None
    home["modules"][0]["heating_curve_slope"] = 16
    await coordinator._async_update_data()
    assert curve.native_value == 1.6


async def test_gateway_settings_unavailable_once_gateway_is_gone(coordinator, mock_api):
    """A replaced gateway no longer offers its settings, even if its home remains."""
    await coordinator._async_update_data()
    home_id = next(iter(coordinator.homes))
    numbers = [
        cls(coordinator, home_id, "gateway_001", mock_api) for cls in (MigoHeatingCurveNumber, MigoHysteresisNumber)
    ]
    assert all(number.available for number in numbers)

    del coordinator.devices["gateway_001"]
    assert not any(number.available for number in numbers)


class TestMigoDataUpdateCoordinator:
    """Tests for the data update coordinator."""

    @pytest.mark.asyncio
    async def test_update_data_success(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test successful data update."""
        result = await coordinator._async_update_data()

        assert "homes" in result
        assert "rooms" in result
        assert "devices" in result

        # Check that data was stored
        assert len(coordinator.homes) == 1
        assert len(coordinator.rooms) == 1
        assert len(coordinator.devices) == 2

    @pytest.mark.asyncio
    async def test_failed_refresh_keeps_previous_data(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """A refresh failing mid-way leaves the previous homes/rooms/devices intact."""
        await coordinator._async_update_data()
        homes, rooms, devices = coordinator.homes, coordinator.rooms, coordinator.devices
        snapshot = (dict(homes), dict(rooms), dict(devices))
        assert rooms and devices

        mock_api.get_home_status = AsyncMock(side_effect=MigoAuthError("expired"))
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()

        assert (coordinator.homes, coordinator.rooms, coordinator.devices) == snapshot

    @pytest.mark.asyncio
    async def test_stores_unchanged_while_refresh_in_flight(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Entities reading between the refresh's awaits still see the previous data."""
        await coordinator._async_update_data()
        before = (coordinator.homes, coordinator.rooms, coordinator.devices)
        seen: list[tuple[int, int, int]] = []
        original = mock_api.get_configs

        async def spy(*args, **kwargs):
            seen.append((len(coordinator.homes), len(coordinator.rooms), len(coordinator.devices)))
            return await original(*args, **kwargs)

        mock_api.get_configs = spy
        await coordinator._async_update_data()

        assert seen == [(1, 1, 2)]
        assert coordinator.rooms is not before[1]  # swapped for the new dict afterwards

    @pytest.mark.asyncio
    async def test_update_data_invalid_response(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test update with invalid API response."""
        mock_api.get_homes_data = AsyncMock(return_value={})

        with pytest.raises(UpdateFailed) as exc_info:
            await coordinator._async_update_data()

        assert "missing 'body'" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_data_api_error(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test update with API error."""
        mock_api.get_homes_data = AsyncMock(side_effect=MigoApiError("API error"))

        with pytest.raises(UpdateFailed) as exc_info:
            await coordinator._async_update_data()

        assert "Error communicating with API" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_data_skips_home_without_modules(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test that homes without modules are skipped."""
        mock_api.get_homes_data = AsyncMock(
            return_value={
                "body": {
                    "homes": [
                        {
                            "id": "home_no_modules",
                            "name": "Empty Home",
                            "rooms": [],
                            "modules": [],
                        }
                    ]
                }
            }
        )

        await coordinator._async_update_data()

        assert len(coordinator.homes) == 0

    @pytest.mark.asyncio
    async def test_update_data_auth_error_raises_auth_failed(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test an auth error during refresh triggers reauth, not UpdateFailed."""
        mock_api.get_homes_data.side_effect = MigoAuthError("token expired")

        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()

    @pytest.mark.asyncio
    async def test_update_data_auth_error_in_status_raises_auth_failed(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test an auth error in the status fetch is not swallowed."""
        mock_api.get_home_status.side_effect = MigoAuthError("token expired")

        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()

    @pytest.mark.asyncio
    async def test_update_data_home_status_error_continues(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test that home status errors don't stop processing."""
        mock_api.get_home_status = AsyncMock(side_effect=MigoApiError("Status error"))

        # Should not raise, just log warning
        await coordinator._async_update_data()

        # Home should still be processed (without status data)
        assert len(coordinator.homes) == 1


class TestCoordinatorDataAccess:
    """Tests for data access methods."""

    @pytest.mark.asyncio
    async def test_get_home(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test getting home by ID."""
        await coordinator._async_update_data()

        home = coordinator.get_home("home_123")
        assert home is not None
        assert home["name"] == "My Home"

    @pytest.mark.asyncio
    async def test_get_device(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test getting device by ID."""
        await coordinator._async_update_data()

        device = coordinator.get_device("gateway_001")
        assert device is not None
        assert device["type"] == "NAVaillant"


class TestCoordinatorDataMerging:
    """Tests for data merging from config and status."""

    @pytest.mark.asyncio
    async def test_room_data_merged(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test that room config and status data are merged."""
        await coordinator._async_update_data()

        room = coordinator.rooms["room_456"]

        # From config
        assert room["name"] == "Living Room"
        assert room["type"] == "living_room"

        # From status
        assert room["therm_measured_temperature"] == 21.5
        assert room["therm_setpoint_temperature"] == 20.0
        assert room["reachable"] is True

        # Added by coordinator
        assert room["home_id"] == "home_123"
        assert room["home_name"] == "My Home"

    @pytest.mark.asyncio
    async def test_device_data_merged(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test that device config and status data are merged."""
        await coordinator._async_update_data()

        device = coordinator.get_device("module_789")

        # From config
        assert device["type"] == "NAThermVaillant"
        assert device["room_id"] == "room_456"

        # From status
        assert device["battery_percent"] == 85
        assert device["rf_strength"] == 65
        assert device["boiler_status"] is True

        # Added by coordinator
        assert device["home_id"] == "home_123"


class TestCoordinatorConsumption:
    """Tests for consumption data fetching and access."""

    @pytest.mark.asyncio
    async def test_fetch_consumption_success(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test successful consumption data fetching."""
        await coordinator._async_update_data()

        # Consumption data should be indexed by gateway device_id
        consumption = coordinator.get_consumption("gateway_001")
        assert consumption is not None
        assert "sum_boiler_on" in consumption
        assert "sum_boiler_off" in consumption
        assert "timestamp" in consumption

        # Values from mock (most recent timestamp: 1704240000)
        assert consumption["sum_boiler_on"] == 5400
        assert consumption["sum_boiler_off"] == 81000

    @pytest.mark.asyncio
    async def test_get_consumption_returns_none_for_unknown_device(
        self,
        coordinator: MigoDataUpdateCoordinator,
    ) -> None:
        """Test that get_consumption returns None for unknown device."""
        await coordinator._async_update_data()

        consumption = coordinator.get_consumption("nonexistent_device")
        assert consumption is None

    @pytest.mark.asyncio
    async def test_fetch_consumption_api_error_continues(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test that consumption API errors don't stop processing."""
        mock_api.get_measure = AsyncMock(side_effect=MigoApiError("Consumption error"))

        # Should not raise, just log debug message
        await coordinator._async_update_data()

        # Other data should still be processed
        assert len(coordinator.homes) == 1
        assert len(coordinator.devices) == 2

        # Consumption should be empty
        consumption = coordinator.get_consumption("gateway_001")
        assert consumption is None

    @pytest.mark.asyncio
    async def test_fetch_consumption_empty_response(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test handling of empty consumption response."""
        mock_api.get_measure = AsyncMock(return_value={"body": {}, "status": "ok"})

        await coordinator._async_update_data()

        # Should handle gracefully
        consumption = coordinator.get_consumption("gateway_001")
        assert consumption is None

    @pytest.mark.asyncio
    async def test_fetch_consumption_uses_gateway_thermostat_pair(
        self,
        coordinator: MigoDataUpdateCoordinator,
        mock_api: MagicMock,
    ) -> None:
        """Test that consumption fetch uses correct gateway/thermostat IDs."""
        await coordinator._async_update_data()

        # Verify get_measure was called with correct parameters
        mock_api.get_measure.assert_called_once()
        call_kwargs = mock_api.get_measure.call_args.kwargs
        assert call_kwargs["device_id"] == "gateway_001"
        assert call_kwargs["module_id"] == "module_789"
        assert call_kwargs["scale"] == "1day"
        assert "sum_boiler_on" in call_kwargs["measure_types"]
        assert "sum_boiler_off" in call_kwargs["measure_types"]


class TestConsumptionInterval:
    """Daily totals are read less often than the rest."""

    @pytest.fixture(autouse=True)
    async def _noon(self, hass, freezer):
        await hass.config.async_set_time_zone("Europe/Paris")
        freezer.move_to("2026-12-10 11:00:00+00:00")

    async def test_read_every_half_hour(self, coordinator, mock_api, freezer) -> None:
        """Six refreshes five minutes apart read the totals once, and the seventh reads them again."""
        for _ in range(6):
            await coordinator._async_update_data()
            assert coordinator.consumption["gateway_001"]
            freezer.tick(299.9)
        assert mock_api.get_measure.await_count == 1
        for method in (mock_api.get_homes_data, mock_api.get_home_status, mock_api.get_configs):
            assert method.await_count == 6
        await coordinator._async_update_data()
        assert mock_api.get_measure.await_count == 2

    async def test_end_of_day(self, coordinator, mock_api, freezer) -> None:
        """Each refresh of the last half hour reads them, in the time zone of Home Assistant."""
        freezer.move_to("2026-12-10 22:25:00+00:00")
        await coordinator._async_update_data()
        freezer.tick(240)
        await coordinator._async_update_data()
        assert mock_api.get_measure.await_count == 1
        for expected in (2, 3):
            freezer.tick(300)
            await coordinator._async_update_data()
            assert mock_api.get_measure.await_count == expected

    @pytest.mark.parametrize("failure", [MigoApiError("down"), [{"body": {}}]])
    async def test_failed_read_is_tried_again(self, coordinator, mock_api, failure) -> None:
        """An error or an empty answer does not wait for half an hour."""
        mock_api.get_measure.side_effect = failure
        await coordinator._async_update_data()
        mock_api.get_measure.side_effect = None
        await coordinator._async_update_data()
        assert mock_api.get_measure.await_count == 2
        assert coordinator.consumption["gateway_001"]


async def test_one_refused_home_leaves_the_others(
    hass, mock_api, mock_config_entry, patch_migo_api, homes_data_response
):
    """Only the entities of a home whose status is refused become unavailable."""
    first = homes_data_response["body"]["homes"][0]
    second = copy.deepcopy(first) | {"id": "home_b", "name": "Second"}
    for part in (*second["rooms"], *second["modules"]):
        part["id"] += "_b"
    for module in second["modules"]:
        if "bridge" in module:
            module["bridge"] += "_b"
    homes_data_response["body"]["homes"].append(second)
    status = copy.deepcopy(mock_api.get_home_status.return_value)
    status_b = copy.deepcopy(status)
    for part in (*status_b["body"]["home"]["rooms"], *status_b["body"]["home"]["modules"]):
        part["id"] += "_b"
    refused: set[str] = set()

    async def get_status(home_id):
        if home_id in refused:
            raise MigoApiError("API returned 403")
        return status_b if home_id == "home_b" else status

    mock_api.get_home_status.side_effect = get_status
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data.coordinator
    registry = er.async_get(hass)
    enabled = {
        e.entity_id for e in er.async_entries_for_config_entry(registry, mock_config_entry.entry_id) if not e.disabled
    }
    of_b = {
        i for i in enabled if "_b" in registry.async_get(i).unique_id.replace("_boiler", "").replace("_battery", "")
    }

    def unavailable():
        return {i for i in enabled if hass.states.get(i).state == "unavailable"}

    usual = unavailable()
    assert {i.split(".")[0] for i in of_b} >= {"climate", "sensor", "number", "switch", "select", "water_heater"}

    refused.add("home_b")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert unavailable() == usual | of_b
    assert coordinator.last_update_success

    refused.add(first["id"])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success

    refused.clear()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert unavailable() == usual
