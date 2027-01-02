"""Tests for MiGO (Netatmo) diagnostics.

The load-bearing test here is test_no_sensitive_key_survives: it walks the whole
diagnostics payload and fails on ANY sensitive key that still carries its value.
The previous version of this file only asserted on username and password, which
is why invitation_code, oem_serial, boiler_id and every home and room name went
unredacted for as long as they did: the redaction worked, the list of what to
redact was incomplete, and no test looked.

Users treat a REDACTED marker as a promise that the file is safe to attach to a
public issue. This test is that promise.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.migo_netatmo.diagnostics import async_get_config_entry_diagnostics
from custom_components.migo_netatmo.redact import REDACTED, SENSITIVE_KEYS


def _leaks(value: Any, path: str = "") -> list[str]:
    """Return the path of every sensitive key still carrying its own value."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            if key in SENSITIVE_KEYS and item != REDACTED:
                found.append(f"{here} = {item!r}")
            else:
                found.extend(_leaks(item, here))
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            found.extend(_leaks(item, f"{path}[{i}]"))
    return found


async def test_no_sensitive_key_survives(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """No sensitive key anywhere in the payload may keep its value."""
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    assert _leaks(diagnostics) == []


async def test_specific_fields_that_leaked_are_redacted(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Named regression guard on the fields the security audit found exposed.

    The generic walk above would catch these too, but naming them means a future
    change to SENSITIVE_KEYS cannot quietly stop covering them.
    """
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    home = diagnostics["homes"]["home_1"]
    assert home["coordinates"] == REDACTED
    assert home["city"] == REDACTED
    assert home["invitation_code"] == REDACTED
    assert home["name"] == REDACTED

    assert diagnostics["entry"]["data"]["username"] == REDACTED
    assert diagnostics["entry"]["data"]["password"] == REDACTED

    # Nested inside a list, two levels down.
    assert diagnostics["homes"]["home_1"]["rooms"][0]["name"] == REDACTED
    assert diagnostics["devices"]["gateway_1"]["oem_serial"] == REDACTED


async def test_ids_become_consistent_aliases(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """No real id is left, and the links needed for support still work."""
    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    text = json.dumps(diagnostics)
    for identifier in ("home_123", "room_456", "gateway_001", "module_789", "schedule_001"):
        assert identifier not in text

    assert set(diagnostics["rooms"]) == {"room_1"}
    assert set(diagnostics["devices"]) == {"gateway_1", "thermostat_1"}
    assert set(diagnostics["consumption"]) == {"gateway_1"}
    assert diagnostics["homes"]["home_1"]["id"] == "home_1"
    assert diagnostics["homes"]["home_1"]["schedules"][0]["id"] == "schedule_1"
    assert diagnostics["devices"]["gateway_1"]["type"] == "NAVaillant"
    assert diagnostics["devices"]["thermostat_1"]["bridge"] == "gateway_1"


async def test_unknown_fields_are_covered(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """An email or unique id in a field MiGo may add later does not get through."""
    home = init_integration.runtime_data.coordinator.homes["home_123"]
    home["new_field"] = {
        "contact": "Call someone@example.com",
        "peer": "AA:BB:CC:00:11:22",
        "same_peer": ["AA:BB:CC:00:11:22"],
        "0123456789abcdef01234567": 1,
    }

    diagnostics = await async_get_config_entry_diagnostics(hass, init_integration)

    assert diagnostics["homes"]["home_1"]["new_field"] == {
        "contact": f"Call {REDACTED}",
        "peer": "other_1",
        "same_peer": ["other_1"],
        "other_2": 1,
    }


async def test_redaction_does_not_damage_coordinator_data(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Downloading diagnostics must not corrupt the running integration."""
    coordinator = init_integration.runtime_data.coordinator

    await async_get_config_entry_diagnostics(hass, init_integration)

    assert coordinator.homes["home_123"]["name"] == "My Home"
    assert coordinator.rooms["room_456"]["name"] == "Living Room"
