"""Tests for the manual hold end time and the preheating sensor, through a real platform setup."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.migo_netatmo.api import MigoApiError

HOLD = "datetime.my_home_thermostat_manual_hold_until"
CLIMATE = "climate.my_home_thermostat"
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


async def _tick(hass, freezer, seconds: float) -> None:
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("mode", ["manual", "max"])
async def test_end_is_followed_without_waiting_for_the_next_poll(
    hass, freezer, room, home_status_response, mock_api, mock_config_entry, patch_migo_api, mode
) -> None:
    """The value is emptied at the end of the hold, then the thermostat goes back to Auto."""
    room.update(therm_setpoint_mode=mode, therm_setpoint_end_time=_in(seconds=100))
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "heat"
    polls = mock_api.get_home_status.await_count

    await _tick(hass, freezer, 102)
    assert hass.states.get(HOLD).state == "unknown"
    assert mock_api.get_home_status.await_count == polls

    room["therm_setpoint_mode"] = "home"
    await _tick(hass, freezer, 31)
    assert mock_api.get_home_status.await_count == polls + 1
    assert hass.states.get(CLIMATE).state == "auto"

    await _tick(hass, freezer, 60)
    assert mock_api.get_home_status.await_count == polls + 1


async def test_moved_end_replaces_the_old_one(hass, freezer, room, init_integration, mock_api) -> None:
    """Nothing happens at the first end once the hold is longer."""
    room["therm_setpoint_end_time"] = _in(seconds=100)
    await _refresh(hass, init_integration)
    room["therm_setpoint_end_time"] = later = _in(seconds=200)
    await _refresh(hass, init_integration)
    polls = mock_api.get_home_status.await_count

    await _tick(hass, freezer, 140)
    assert hass.states.get(HOLD).state == _time(later)
    assert mock_api.get_home_status.await_count == polls


async def test_away_end_is_emptied(hass, freezer, homes_data_response, init_integration) -> None:
    """The return time of Away does not stay on display once it has passed."""
    homes_data_response["body"]["homes"][0].update(therm_mode="away", therm_mode_endtime=_in(seconds=100))
    await _refresh(hass, init_integration)
    away = next(s.entity_id for s in hass.states.async_all("datetime") if "away" in s.entity_id)
    assert hass.states.get(away).state != "unknown"

    await _tick(hass, freezer, 102)
    assert hass.states.get(away).state == "unknown"


async def test_no_extra_poll_when_polling_is_disabled(hass, freezer, room, init_integration, mock_api) -> None:
    """Home Assistant lets the user turn polling off for the integration."""
    room["therm_setpoint_end_time"] = _in(seconds=100)
    await _refresh(hass, init_integration)
    hass.config_entries.async_update_entry(init_integration, pref_disable_polling=True)
    polls = mock_api.get_home_status.await_count

    await _tick(hass, freezer, 102)
    await _tick(hass, freezer, 31)
    assert hass.states.get(HOLD).state == "unknown"
    assert mock_api.get_home_status.await_count == polls
