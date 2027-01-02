"""Requested flow temperature from getmeasure."""

import time
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.migo_netatmo.api import MigoApiError, MigoAuthError
from custom_components.migo_netatmo.coordinator import _latest_flow_setpoint
from custom_components.migo_netatmo.sensor import MigoFlowSetpointSensor

NOW = 1_800_000_000
SENSOR = "sensor.my_home_gateway_requested_flow_temperature"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({str(NOW - 900): [41], str(NOW - 300): [0]}, 0),
        ({str(NOW - 900): [41], str(NOW - 300): [None]}, 41),
        (
            [
                {"beg_time": NOW - 900, "step_time": 300, "value": [[38], [39.5]]},
                {"beg_time": NOW - 200, "value": [[40]]},
            ],
            40,
        ),
        ([{"beg_time": NOW - 900, "step_time": 300, "value": [[38], [39.5]]}], 39.5),
        ({str(NOW - 7200): [41]}, None),
        ({str(NOW - 300): [180]}, None),
        ({str(NOW - 300): [True]}, None),
        ({str(NOW - 300): ["41"]}, None),
        ({"latest": [41]}, None),
        ([None, {"value": [[41]]}, {"beg_time": NOW, "value": None}], None),
        ([], None),
        (None, None),
    ],
)
def test_latest_flow_setpoint(body, expected):
    """Zero is a request for no heating. Old and malformed rows are unknown."""
    assert _latest_flow_setpoint(body, NOW) == expected


def _flow_requests(mock_api) -> int:
    return sum(call.kwargs["measure_types"] == ["flow_setpoint"] for call in mock_api.get_measure.await_args_list)


async def test_no_request_while_disabled(hass, init_integration, mock_api):
    """The sensor is disabled by default, and then costs no request."""
    await init_integration.runtime_data.coordinator.async_refresh()
    assert er.async_get(hass).async_get(SENSOR).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert _flow_requests(mock_api) == 0


async def test_first_refresh_after_enabling_reads_it(hass, init_integration, mock_api):
    """Enabling the sensor reloads the entry, whose first refresh reads the value."""
    er.async_get(hass).async_update_entity(SENSOR, disabled_by=None)
    await hass.config_entries.async_reload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR) is not None
    assert _flow_requests(mock_api) == 1


@pytest.fixture
def enabled():
    """Create the sensor enabled."""
    with patch.object(MigoFlowSetpointSensor, "_attr_entity_registry_enabled_default", True):
        yield


async def test_sensor_drops_value_after_failure(hass, enabled, init_integration, mock_api, freezer):
    """A failed read must not leave an old request, nor stop the other data."""
    coordinator = init_integration.runtime_data.coordinator
    freezer.move_to("2027-01-15T12:00:00+00:00")
    stamp = str(int(time.time()) - 300)
    daily = mock_api.get_measure.return_value

    async def measure(**kwargs):
        return {"body": {stamp: [43]}} if kwargs["measure_types"] == ["flow_setpoint"] else daily

    mock_api.get_measure.side_effect = measure
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert float(hass.states.get(SENSOR).state) == 43

    async def broken(**kwargs):
        if kwargs["measure_types"] == ["flow_setpoint"]:
            raise MigoApiError("no data")
        return daily

    mock_api.get_measure.side_effect = broken
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert hass.states.get(SENSOR).state == "unknown"

    mock_api.get_measure.side_effect = MigoAuthError("expired")
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
