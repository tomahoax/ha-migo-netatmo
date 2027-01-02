"""Tests for the heating algorithm select, through a real platform setup."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.migo_netatmo.api import MigoApiError

ALGORITHM = "select.my_home_gateway_heating_algorithm"
THRESHOLD = "number.my_home_thermostat_hysteresis_threshold"


async def _report_algorithm(hass, init_integration, homes_data_response, algorithm) -> None:
    """Poll a gateway that reports this algorithm."""
    homes_data_response["body"]["homes"][0]["modules"][0]["therm_heating_algorithm"] = algorithm
    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_heating_algorithm_follows_app(hass, init_integration, homes_data_response) -> None:
    """The select appears once reported, and tracks a change made in the MiGo app."""
    assert hass.states.get(ALGORITHM) is None
    assert hass.states.get(THRESHOLD).state != "unavailable"

    await _report_algorithm(hass, init_integration, homes_data_response, "pid_algo")
    assert hass.states.get(ALGORITHM).state == "pid_algo"
    assert hass.states.get(THRESHOLD).state == "unavailable"

    await _report_algorithm(hass, init_integration, homes_data_response, "simple_algo")
    assert hass.states.get(ALGORITHM).state == "simple_algo"
    assert hass.states.get(THRESHOLD).state != "unavailable"

    await _report_algorithm(hass, init_integration, homes_data_response, "future_algo")
    assert hass.states.get(ALGORITHM).state == "unknown"


async def test_select_heating_algorithm(hass, init_integration, homes_data_response, mock_api) -> None:
    """Selecting an option writes it and never touches the threshold."""
    await _report_algorithm(hass, init_integration, homes_data_response, "pid_algo")

    await hass.services.async_call(
        "select", "select_option", {"entity_id": ALGORITHM, "option": "simple_algo"}, blocking=True
    )

    mock_api.set_heating_algorithm.assert_awaited_once_with(device_id="gateway_001", algorithm="simple_algo")
    mock_api.set_hysteresis.assert_not_awaited()


async def test_heating_algorithm_write_failure(hass, init_integration, homes_data_response, mock_api) -> None:
    """A refused change goes back to the reported algorithm."""
    await _report_algorithm(hass, init_integration, homes_data_response, "pid_algo")
    mock_api.set_heating_algorithm.side_effect = MigoApiError("refused")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": ALGORITHM, "option": "simple_algo"}, blocking=True
        )

    assert hass.states.get(ALGORITHM).state == "pid_algo"


@pytest.mark.parametrize(
    ("before", "after", "threshold_available"), [("simple_algo", "pid_algo", False), ("pid_algo", "simple_algo", True)]
)
async def test_threshold_follows_selection_before_refresh(
    hass, init_integration, homes_data_response, before, after, threshold_available
) -> None:
    """The threshold does not wait for a debounced refresh to follow the selected algorithm."""
    await _report_algorithm(hass, init_integration, homes_data_response, before)

    with patch.object(init_integration.runtime_data.coordinator, "async_request_refresh", AsyncMock()):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": ALGORITHM, "option": after}, blocking=True
        )

    assert hass.states.get(ALGORITHM).state == after
    assert (hass.states.get(THRESHOLD).state != "unavailable") is threshold_available

    # A later change in the app still wins.
    await _report_algorithm(hass, init_integration, homes_data_response, before)
    assert hass.states.get(ALGORITHM).state == before
