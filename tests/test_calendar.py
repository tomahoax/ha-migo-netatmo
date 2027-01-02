"""Tests for the heating programme calendar, through a real platform setup."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

CALENDAR = "calendar.my_home_gateway_heating_programme"


@pytest.fixture
async def heating(hass, homes_data_response):
    """A home with a night and a day slot, in a time zone with summer time."""
    await hass.config.async_set_time_zone("Europe/Prague")
    schedule = homes_data_response["body"]["homes"][0]["schedules"][0]
    schedule["zones"] = [
        {"id": 1, "name": "Night", "rooms": [{"id": "room_456", "therm_setpoint_temperature": 18}]},
        {"id": 2, "rooms": [{"id": "room_456", "therm_setpoint_temperature": 20.5}]},
    ]
    # Monday 07:00 and Sunday 22:00: Sunday's slot runs into the next week.
    schedule["timetable"] = [{"m_offset": 420, "zone_id": 2}, {"m_offset": 6 * 1440 + 1320, "zone_id": 1}]
    return schedule


async def _events(hass, start: datetime, end: datetime) -> list[tuple[datetime, datetime, str]]:
    """Ask for events the way a dashboard or script does."""
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {"entity_id": CALENDAR, "start_date_time": start, "end_date_time": end},
        blocking=True,
        return_response=True,
    )
    return [
        (datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"]), e["summary"])
        for e in result[CALENDAR]["events"]
    ]


async def test_events(hass, heating, init_integration) -> None:
    """Slots repeat weekly, and one that started before the period is included."""
    monday = datetime(2027, 1, 4, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    at = lambda days, hour: monday + timedelta(days=days, hours=hour)  # noqa: E731

    assert await _events(hass, monday, monday + timedelta(days=7)) == [
        (at(-1, 22), at(0, 7), "Night · 18 °C"),
        (at(0, 7), at(6, 22), "20.5 °C"),
        (at(6, 22), at(7, 7), "Night · 18 °C"),
    ]
    # The ends of a period are exclusive.
    assert len(await _events(hass, at(0, 6), at(0, 7))) == 1


@pytest.mark.parametrize(("start", "hours"), [((2027, 3, 22), 167), ((2027, 10, 25), 169)])
async def test_week_with_clock_change(hass, heating, init_integration, start, hours) -> None:
    """Slots stay at the same local time when the clocks change."""
    monday = datetime(*start, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    starts = [e[0].astimezone(UTC) for e in await _events(hass, monday, monday + timedelta(days=8)) if "20.5" in e[2]]
    assert starts[1] - starts[0] == timedelta(hours=hours)


async def test_skipped_hour(hass, heating, init_integration) -> None:
    """A slot in the hour skipped in spring does not outlast the one after it."""
    sunday = 6 * 1440
    heating["timetable"] = [{"m_offset": sunday + 150, "zone_id": 1}, {"m_offset": sunday + 180, "zone_id": 2}]
    await init_integration.runtime_data.coordinator.async_refresh()
    start = datetime(2027, 3, 28, 0, 30, tzinfo=UTC)
    events = await _events(hass, start, start + timedelta(hours=3))
    assert events[-1][0] == datetime(2027, 3, 28, 1, tzinfo=UTC)
    assert {e[2] for e in events} == {"20.5 °C"}


async def test_state_follows_slots(hass, heating, init_integration, freezer) -> None:
    """The state changes at the start of a slot, without waiting for a poll."""
    freezer.move_to(datetime(2027, 1, 4, 6, 59, 30, tzinfo=dt_util.DEFAULT_TIME_ZONE))
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CALENDAR).state == "on"
    assert hass.states.get(CALENDAR).attributes["message"] == "Night · 18 °C"

    freezer.tick(40)
    init_integration.runtime_data.coordinator.update_interval = None
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(CALENDAR).attributes["message"] == "20.5 °C"


@pytest.mark.parametrize(
    "change",
    [
        {"selected": False},
        {"timetable": []},
        {"timetable": [{"m_offset": 0, "zone_id": 9}]},
        {"timetable_sunrise": [{"zone_id": 1}]},
        {"zones": None},
    ],
)
async def test_unsupported_schedule(hass, heating, init_integration, change) -> None:
    """A timetable that cannot be shown makes the calendar unavailable."""
    heating.update(change)
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CALENDAR).state == "unavailable"

    entity = hass.data["entity_components"]["calendar"].get_entity(CALENDAR)
    now = dt_util.utcnow()
    assert entity.event is None
    with pytest.raises(HomeAssistantError) as err:
        await entity.async_get_events(hass, now, now + timedelta(days=1))
    assert err.value.translation_key == "unsupported_schedule"


async def test_repeated_profile_is_one_slot(hass, heating, init_integration) -> None:
    """The row at Monday 00:00 does not split the night that began on Sunday."""
    heating["timetable"].insert(0, {"m_offset": 0, "zone_id": 1})
    await init_integration.runtime_data.coordinator.async_refresh()
    monday = datetime(2027, 1, 4, tzinfo=dt_util.DEFAULT_TIME_ZONE)

    night, *_ = await _events(hass, monday, monday + timedelta(days=1))
    assert night == (monday - timedelta(hours=2), monday + timedelta(hours=7), "Night · 18 °C")


async def test_single_profile_all_week(hass, heating, init_integration) -> None:
    """A week without any change is still shown, as one slot a week."""
    heating["timetable"] = [{"m_offset": 0, "zone_id": 1}, {"m_offset": 420, "zone_id": 1}]
    await init_integration.runtime_data.coordinator.async_refresh()
    monday = datetime(2027, 1, 4, tzinfo=dt_util.DEFAULT_TIME_ZONE)

    events = await _events(hass, monday, monday + timedelta(days=7))
    assert events == [(monday, monday + timedelta(days=7), "Night · 18 °C")]


@pytest.mark.parametrize("unused", [{"id": 9, "rooms": []}, {"id": 9, "rooms": [{"id": "room_456"}]}])
async def test_unused_profile_is_ignored(hass, heating, init_integration, unused) -> None:
    """An incomplete profile that the timetable never uses does not hide the calendar."""
    heating["zones"].append(unused)
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CALENDAR).state == "on"


async def test_inactive_schedule_without_selected(hass, heating, homes_data_response, init_integration) -> None:
    """The API may leave `selected` out of a schedule that is not active."""
    homes_data_response["body"]["homes"][0]["schedules"].append({"id": "schedule_002", "name": "Eco", "type": "therm"})
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CALENDAR).state == "on"


async def test_no_calendar_without_supported_schedule(hass, init_integration) -> None:
    """The default fixture has no complete timetable, so there is no calendar."""
    assert hass.states.get(CALENDAR) is None
