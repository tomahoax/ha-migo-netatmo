"""Diagnostics support for MiGO (Netatmo)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

from .const import DEVICE_TYPE_GATEWAY, DEVICE_TYPE_THERMOSTAT
from .redact import redact

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import MigoConfigEntry
    from .coordinator import MigoDataUpdateCoordinator

# MAC addresses and the backend's 24-digit object ids, for a field that is not
# known here.
_UNIQUE_ID: Final = re.compile(r"\b(?:(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}|[0-9a-f]{24})\b", re.IGNORECASE)
_DEVICE_ALIASES: Final = {DEVICE_TYPE_GATEWAY: "gateway", DEVICE_TYPE_THERMOSTAT: "thermostat"}


class _Aliases:
    """Replaces the ids of an installation with aliases such as gateway_1.

    The ids are unique and permanent, so they would link every file and message
    from the same home. Numbers rather than hashes: a hashed MAC address is easy
    to find again by trying them all.
    """

    def __init__(self, coordinator: MigoDataUpdateCoordinator) -> None:
        """Name every id the coordinator knows."""
        self._aliases: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        for home_id, home in coordinator.homes.items():
            self._add(home_id, "home")
            for key in ("schedules", "therm_schedules"):
                schedules: Any = home.get(key) or []
                for schedule in schedules:
                    self._add(schedule.get("id"), "schedule")
        for room_id in coordinator.rooms:
            self._add(room_id, "room")
        for device_id, device in coordinator.devices.items():
            self._add(device_id, _DEVICE_ALIASES.get(device.get("type", ""), "device"))

    def _add(self, identifier: Any, kind: str) -> str:
        """Return the alias of an id, creating it on first use."""
        if not isinstance(identifier, str):
            return ""
        if identifier not in self._aliases:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._aliases[identifier] = f"{kind}_{self._counts[kind]}"
        return self._aliases[identifier]

    def apply(self, value: Any) -> Any:
        """Return a copy of value with the ids replaced, in keys and values."""
        if isinstance(value, dict):
            return {self.apply(key): self.apply(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.apply(item) for item in value]
        if isinstance(value, str):
            if value in self._aliases:
                return self._aliases[value]
            return _UNIQUE_ID.sub(lambda match: self._add(match[0], "other"), value)
        return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry.

    Everything goes through redact(), which shares its key list with the logging
    path (see redact.py). The previous version used Home Assistant's
    async_redact_data with a local TO_REDACT set; the recursion was never the
    problem, that helper handles nested lists and mappings correctly. The problem
    was the key list itself, which had drifted: it was missing invitation_code,
    oem_serial, boiler_id and every home, room and schedule name, and carried two
    keys ("place", "location") that match nothing in the payload and so gave
    false reassurance. Sharing one list with the logs is what stops that
    recurring.

    Ids become aliases, the same ones throughout the file, so the links between
    homes, rooms, devices and schedules can still be followed.
    """
    coordinator = entry.runtime_data.coordinator

    data = {
        "entry": {
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "homes": coordinator.homes,
        "rooms": coordinator.rooms,
        "devices": coordinator.devices,
        "consumption": coordinator.consumption,
    }
    result: dict[str, Any] = _Aliases(coordinator).apply(redact(data))
    return result
