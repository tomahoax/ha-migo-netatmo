"""Tests for the manual hold end time and the preheating sensor, through a real platform setup."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.migo_netatmo.api import MigoApiError

HOLD = "datetime.my_home_thermostat_manual_hold_until"
PREHEATING = "binary_sensor.my_home_thermostat_preheating"


@pytest.fixture(autouse=True)
def frozen(freezer):
    """Stop the clock, so that end times compare exactly."""
    freezer.move_to("2027-01-04T10:00:00+00:00")


@pytest.fixture
def room(home_status_response):
    """The room as the gateway reports it, holding 20 °C for another hour."""
    room = home_status_response["body"]["home"]["rooms"][0]
    room.update(therm_setpoint_mode="manual", therm_setpoint_end_time=_in(hours=1))
    return room


def _in(**delta) -> int:
    return int((dt_util.utcnow() + timedelta(**delta)).timestamp())


def _time(stamp: int) -> str:
    return dt_util.utc_from_timestamp(stamp).isoformat()


async def _refresh(hass, entry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def _set(hass, stamp: int) -> None:
    await hass.services.async_call(
        "datetime", "set_value", {"entity_id": HOLD, "datetime": _time(stamp)}, blocking=True
    )


async def test_shows_running_hold(hass, room, init_integration) -> None:
    """The end is shown only while a hold is running."""
    assert hass.states.get(HOLD).state == _time(_in(hours=1))

    room["therm_setpoint_mode"] = "home"
    await _refresh(hass, init_integration)
    assert hass.states.get(HOLD).state == "unknown"

    room.update(therm_setpoint_mode="manual", therm_setpoint_end_time=_in(minutes=-1))
    await _refresh(hass, init_integration)
    assert hass.states.get(HOLD).state == "unknown"


async def test_moves_end_and_keeps_current_temperature(hass, room, init_integration, mock_api) -> None:
    """A target changed in the MiGo app since the last poll is not undone."""
    room["therm_setpoint_temperature"] = 22.5
    end = _in(hours=3)

    await _set(hass, end)

    mock_api.set_room_state.assert_awaited_once_with(
        home_id="home_123", room_id="room_456", mode="manual", temp=22.5, end_time=end
    )


async def test_refused_change_shows_old_end(hass, room, init_integration, mock_api) -> None:
    """The reported end comes back when the API refuses the new one."""
    mock_api.set_room_state.side_effect = MigoApiError("refused")
    with pytest.raises(HomeAssistantError):
        await _set(hass, _in(hours=3))
    assert hass.states.get(HOLD).state == _time(_in(hours=1))


@pytest.mark.parametrize("delta", [{"minutes": -1}, {"seconds": 0}, {"hours": 12, "minutes": 1}])
async def test_rejects_time_out_of_range(hass, room, init_integration, mock_api, delta) -> None:
    """Only the range the MiGo app allows is accepted."""
    with pytest.raises(ServiceValidationError) as err:
        await _set(hass, _in(**delta))
    assert err.value.translation_key == "hold_out_of_range"
    mock_api.set_room_state.assert_not_awaited()


async def test_never_starts_a_hold(hass, room, init_integration, mock_api) -> None:
    """A hold that ended since the last poll is not started again."""
    room["therm_setpoint_mode"] = "home"
    with pytest.raises(ServiceValidationError) as err:
        await _set(hass, _in(hours=3))
    assert err.value.translation_key == "no_manual_hold"
    mock_api.set_room_state.assert_not_awaited()


async def test_no_write_when_the_room_cannot_be_read(hass, room, init_integration, mock_api) -> None:
    """Without a fresh reading the temperature to keep is not known."""
    mock_api.get_homes_data.side_effect = MigoApiError("down")
    with pytest.raises(ServiceValidationError):
        await _set(hass, _in(hours=3))
    mock_api.set_room_state.assert_not_awaited()


@pytest.mark.parametrize(("reported", "state"), [(True, "on"), (False, "off"), (None, "unknown")])
async def test_preheating(hass, room, init_integration, reported, state) -> None:
    """The sensor follows the anticipating flag."""
    room["anticipating"] = reported
    await _refresh(hass, init_integration)
    assert hass.states.get(PREHEATING).state == state
