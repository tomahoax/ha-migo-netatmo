"""Requested flow temperature from getmeasure."""

import time

import pytest

from custom_components.migo_netatmo.api import MigoApiError, MigoAuthError
from custom_components.migo_netatmo.coordinator import _latest_flow_setpoint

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


async def test_sensor_drops_value_after_failure(hass, init_integration, mock_api, freezer):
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
