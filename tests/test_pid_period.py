"""Tests for the PID period number, through a real platform setup."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.migo_netatmo.api import MigoApi, MigoApiError
from custom_components.migo_netatmo.const import PID_PERIODS

PERIOD = "number.my_home_gateway_pid_period"


async def _report(hass, init_integration, homes_data_response, **fields) -> None:
    """Poll a gateway that reports these settings."""
    homes_data_response["body"]["homes"][0]["modules"][0].update(fields)
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def _set(hass, minutes) -> None:
    await hass.services.async_call("number", "set_value", {"entity_id": PERIOD, "value": minutes}, blocking=True)


async def test_period_follows_app(hass, init_integration, homes_data_response) -> None:
    """It appears once reported, tracks the app and is only available with the PID algorithm."""
    await _report(hass, init_integration, homes_data_response, therm_heating_algorithm="pid_algo")
    assert hass.states.get(PERIOD) is None

    await _report(hass, init_integration, homes_data_response, pid_algo_period=32)
    assert hass.states.get(PERIOD).state == "5"

    await _report(hass, init_integration, homes_data_response, pid_algo_period=10)
    assert hass.states.get(PERIOD).state == "2"

    await _report(hass, init_integration, homes_data_response, pid_algo_period=99)
    assert hass.states.get(PERIOD).state == "unknown"

    await _report(
        hass, init_integration, homes_data_response, pid_algo_period=10, therm_heating_algorithm="simple_algo"
    )
    assert hass.states.get(PERIOD).state == "unavailable"


async def test_set_period(hass, init_integration, homes_data_response, mock_api) -> None:
    """The new value shows before a debounced refresh, and a later change in the app wins."""
    await _report(hass, init_integration, homes_data_response, therm_heating_algorithm="pid_algo", pid_algo_period=32)

    with patch.object(init_integration.runtime_data.coordinator, "async_request_refresh", AsyncMock()):
        await _set(hass, 6)
    mock_api.set_pid_period.assert_awaited_once_with(device_id="gateway_001", minutes=6)
    assert hass.states.get(PERIOD).state == "6"

    await _report(hass, init_integration, homes_data_response, pid_algo_period=18)
    assert hass.states.get(PERIOD).state == "3"


async def test_set_period_refused(hass, init_integration, homes_data_response, mock_api) -> None:
    """A refused change goes back to the reported period."""
    await _report(hass, init_integration, homes_data_response, therm_heating_algorithm="pid_algo", pid_algo_period=32)
    mock_api.set_pid_period.side_effect = MigoApiError("refused")

    with pytest.raises(HomeAssistantError):
        await _set(hass, 6)

    assert hass.states.get(PERIOD).state == "5"


@pytest.mark.parametrize(("code", "minutes"), PID_PERIODS.items())
async def test_api_sends_the_code(code, minutes) -> None:
    """The API takes a code, not minutes."""
    api = MigoApi("user@example.com", "password", AsyncMock())
    with patch.object(api, "_api_request", AsyncMock(return_value={"status": "ok"})) as request:
        await api.set_pid_period("gateway_001", minutes)
    assert request.call_args.args[0].endswith("/api/changepidperiod")
    assert request.call_args.args[1] == {"device_id": "gateway_001", "period": code}
