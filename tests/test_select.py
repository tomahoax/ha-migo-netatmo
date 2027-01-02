"""Tests for the select platform (schedule selection)."""

from __future__ import annotations

from unittest.mock import create_autospec

import pytest
from homeassistant.exceptions import ServiceNotSupported, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.migo_netatmo.api import MigoApi
from custom_components.migo_netatmo.select import MigoScheduleSelect


class TestMigoScheduleSelect:
    """Tests for the schedule select entity."""

    @pytest.fixture
    def select(self, mock_coordinator):
        """Create a schedule select entity for testing."""
        api = create_autospec(MigoApi, instance=True)
        api.switch_home_schedule.return_value = {"status": "ok"}
        return MigoScheduleSelect(mock_coordinator, "home_123", api)

    def test_options_lists_only_therm_schedules(self, select) -> None:
        """Only therm-type schedules are exposed, event-only ones are excluded."""
        assert select.options == ["Comfort", "Eco"]

    def test_current_option_returns_selected_schedule(self, select) -> None:
        """The selected therm schedule is reported as the current option."""
        assert select.current_option == "Comfort"

    def test_current_option_none_when_no_schedule_selected(self, select, mock_coordinator) -> None:
        """No selected therm schedule reports current_option as None."""
        for schedule in mock_coordinator.homes["home_123"]["schedules"]:
            schedule["selected"] = False

        assert select.current_option is None

    async def test_async_select_option_switches_schedule(self, select, mock_coordinator) -> None:
        """Selecting an option calls switch_home_schedule with the matching ID."""
        await select.async_select_option("Eco")

        select._api.switch_home_schedule.assert_awaited_once_with(
            home_id="home_123",
            schedule_id="schedule_002",
        )
        mock_coordinator.async_request_refresh.assert_awaited_once()

    async def test_async_select_option_unknown_name_raises(self, select) -> None:
        """Selecting a name that doesn't match any schedule raises a UI error."""
        with pytest.raises(ServiceValidationError):
            await select.async_select_option("Does not exist")

        select._api.switch_home_schedule.assert_not_awaited()


@pytest.fixture
def weekly_home(homes_data_response):
    """Two independent timelines, including a linked but unselected DHW plan."""
    home = homes_data_response["body"]["homes"][0]
    heating = home["schedules"][0]
    heating["zones"] = [
        {"id": 0, "name": "Private", "rooms": [{"id": "room_456", "therm_setpoint_temperature": 18}]},
        {"id": 1, "rooms": [{"id": "room_456", "therm_setpoint_temperature": 20.5}]},
    ]
    heating["timetable"] = [{"m_offset": 420, "zone_id": 1}, {"m_offset": 0, "zone_id": 0}]
    home["linked_schedules"] = {"schedule_001": "water"}
    home["schedules"].extend(
        [
            {"type": "event", "selected": True, "id": "other"},
            {
                "type": "event",
                "id": "water",
                "zones": [{"id": 3, "modules": [{"id": "gateway_001", "dhw_enabled": False}]}],
                "timetable": [{"m_offset": 360, "zone_id": 3}],
            },
        ]
    )
    return home


async def test_get_weekly_schedule(hass, weekly_home, init_integration, mock_api):
    """Read the selected entity through HA, without polling, writing or leaking IDs."""
    entity_id = "select.my_home_gateway_active_schedule"
    mock_api.reset_mock()
    result = await hass.services.async_call(
        "migo_netatmo", "get_weekly_schedule", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    assert result == {
        entity_id: {
            "heating": [{"minute_of_week": 0, "temperature": 18}, {"minute_of_week": 420, "temperature": 20.5}],
            "hot_water": [{"minute_of_week": 360, "enabled": False}],
        }
    }
    assert not mock_api.mock_calls
    assert weekly_home["schedules"][0]["timetable"][0]["m_offset"] == 420


async def test_weekly_schedule_ignores_the_algorithm_select(hass, weekly_home, init_integration):
    """Targeting the gateway device returns the schedule, and the algorithm select is refused clearly."""
    weekly_home["modules"][0]["therm_heating_algorithm"] = "simple_algo"
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    schedule, algorithm = "select.my_home_gateway_active_schedule", "select.my_home_gateway_heating_algorithm"
    assert hass.states.get(algorithm) is not None
    device_id = er.async_get(hass).async_get(schedule).device_id

    result = await hass.services.async_call(
        "migo_netatmo", "get_weekly_schedule", {"device_id": device_id}, blocking=True, return_response=True
    )
    assert list(result) == [schedule]

    with pytest.raises(ServiceNotSupported):
        await hass.services.async_call(
            "migo_netatmo", "get_weekly_schedule", {"entity_id": algorithm}, blocking=True, return_response=True
        )


async def test_hot_water_module_without_id(hass, weekly_home, init_integration):
    """The API may omit the id of the only hot water module."""
    del weekly_home["schedules"][-1]["zones"][0]["modules"][0]["id"]
    entity_id = "select.my_home_gateway_active_schedule"
    result = await hass.services.async_call(
        "migo_netatmo", "get_weekly_schedule", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    assert result[entity_id]["hot_water"] == [{"minute_of_week": 360, "enabled": False}]


async def test_heating_only(hass, weekly_home, init_integration):
    """Missing DHW is distinct from a schedule that switches it off."""
    weekly_home["schedules"] = weekly_home["schedules"][:1]
    entity_id = "select.my_home_gateway_active_schedule"
    result = await hass.services.async_call(
        "migo_netatmo", "get_weekly_schedule", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    assert result[entity_id]["hot_water"] is None


MONDAY = [{"m_offset": 0, "zone_id": 0}]


def _heating_zone(zone_id: int, room: str = "room_456", temperature: float = 18) -> dict:
    return {"id": zone_id, "rooms": [{"id": room, "therm_setpoint_temperature": temperature}]}


@pytest.mark.parametrize(
    "change",
    [
        {"selected": False},
        {"timetable_sunrise": [{"zone_id": 0}]},
        {"timetable": [{"m_offset": 0, "zone_id": 99}]},
        {"timetable": [{"m_offset": 0, "zone_id": False}]},
        {"timetable": [{"m_offset": 10080, "zone_id": 0}]},
        {"timetable": [{"m_offset": 0, "zone_id": 0}] * 2},
        {"zones": None},
        {"zones": [_heating_zone(0), _heating_zone(0)]},
        {"zones": [{"id": 0, "rooms": [{}, {}]}], "timetable": MONDAY},
        {"zones": [_heating_zone(0, room="")], "timetable": MONDAY},
        {"zones": [_heating_zone(0, temperature=float("nan"))], "timetable": MONDAY},
        {"zones": [_heating_zone(0), _heating_zone(1, room="other")]},
    ],
)
async def test_invalid_weekly_schedule(hass, weekly_home, init_integration, change):
    """Fail explicitly rather than returning an incomplete or ambiguous week."""
    weekly_home["schedules"][0].update(change)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "migo_netatmo",
            "get_weekly_schedule",
            {"entity_id": "select.my_home_gateway_active_schedule"},
            blocking=True,
            return_response=True,
        )
    assert err.value.translation_key == "unsupported_schedule"


async def test_invalid_water_schedule(hass, weekly_home, init_integration):
    """Do not treat an unknown DHW value as off."""
    weekly_home["schedules"][-1]["zones"][0]["modules"][0]["dhw_enabled"] = None
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "migo_netatmo",
            "get_weekly_schedule",
            {"entity_id": "select.my_home_gateway_active_schedule"},
            blocking=True,
            return_response=True,
        )
    assert err.value.translation_key == "unsupported_schedule"
