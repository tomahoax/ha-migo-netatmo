"""Calendar platform for MiGO: the active weekly heating programme, read-only."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SCHEDULE_TYPE_THERM
from .entity import MigoHomeEntity
from .entity_setup import register_dynamic_entities
from .helpers import generate_unique_id, weekly_transitions

if TYPE_CHECKING:
    from . import MigoConfigEntry
    from .coordinator import MigoDataUpdateCoordinator

# Reads coordinator data only
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MiGO calendar entities."""
    coordinator = entry.runtime_data.coordinator

    # Only for a home whose active timetable can be shown, so that homes with
    # several rooms do not get a calendar that is never available.
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: [home_id for home_id, home in coordinator.homes.items() if _weekly_slots(home)],
        create_entities=lambda home_id: [MigoProgrammeCalendar(coordinator, home_id)],
    )


def _weekly_slots(home: Mapping[str, Any]) -> list[tuple[int, str]] | None:
    """Return (minute of the week, title) for each slot of the active heating schedule.

    None when there is no active schedule or it cannot be represented, under
    the same rules as the get_weekly_schedule action.
    """
    try:
        (schedule,) = (
            s for s in home.get("schedules", []) if s.get("type") == SCHEDULE_TYPE_THERM and s.get("selected")
        )
        weekly_transitions(schedule)  # Raises when the week is incomplete or ambiguous
        zones = {zone["id"]: zone for zone in schedule["zones"]}
        rows = sorted((row["m_offset"], row["zone_id"]) for row in schedule["timetable"])
        # The app writes a row at Monday 00:00 even when Sunday's profile goes on.
        # A row that changes nothing is not a new slot. With a single profile all
        # week, the first row stays, for one slot a week.
        changes = [row for before, row in zip(rows[-1:] + rows[:-1], rows, strict=True) if before[1] != row[1]]
        return [(minute, _title(zones[zone_id])) for minute, zone_id in changes or rows[:1]]
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        return None


def _title(zone: Mapping[str, Any]) -> str:
    """Name a slot after its profile and temperature."""
    temperature = f"{zone['rooms'][0]['therm_setpoint_temperature']:g} °C"
    return f"{zone['name']} · {temperature}" if zone.get("name") else temperature


def _events(slots: list[tuple[int, str]], start: datetime, end: datetime) -> list[CalendarEvent]:
    """Repeat the week over a period and return every slot that overlaps it."""
    local_start = dt_util.as_local(start).date()
    # A week earlier, for the slot already running at the start.
    monday = local_start - timedelta(days=local_start.weekday() + 7)
    last_day = dt_util.as_local(end).date() + timedelta(days=7)
    changes: list[tuple[datetime, str]] = []
    while monday <= last_day:
        for minute, title in slots:
            wall = datetime.combine(monday, time.min, tzinfo=dt_util.DEFAULT_TIME_ZONE) + timedelta(minutes=minute)
            moment = wall.astimezone(UTC)
            # A time skipped by the change to summer time maps to an hour
            # later, possibly past the slots that follow it. Those win.
            while changes and changes[-1][0] >= moment:
                changes.pop()
            changes.append((moment, title))
        monday += timedelta(days=7)
    return [
        CalendarEvent(start=begin, end=finish, summary=title)
        for (begin, title), (finish, _) in pairwise(changes)
        if begin < end and finish > start
    ]


class MigoProgrammeCalendar(MigoHomeEntity, CalendarEntity):
    """The weekly heating programme, as last reported by the API.

    Shows what is scheduled, not manual changes, Boost or Away.
    """

    _attr_translation_key = "programme"

    def __init__(self, coordinator: MigoDataUpdateCoordinator, home_id: str) -> None:
        """Initialize the calendar."""
        super().__init__(coordinator, home_id)
        self._attr_unique_id = generate_unique_id("programme", home_id)

    @property
    @override
    def available(self) -> bool:
        """Return False when the active timetable cannot be shown."""
        return super().available and _weekly_slots(self._home_data) is not None

    @property
    @override
    def event(self) -> CalendarEvent | None:
        """Return the slot in progress. Home Assistant reads it again when it ends."""
        slots = _weekly_slots(self._home_data)
        if not slots:
            return None
        now = dt_util.utcnow()
        return next(iter(_events(slots, now, now + timedelta(seconds=1))), None)

    @override
    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the slots within a period."""
        slots = _weekly_slots(self._home_data)
        if not slots:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="unsupported_schedule")
        return _events(slots, start_date, end_date)
