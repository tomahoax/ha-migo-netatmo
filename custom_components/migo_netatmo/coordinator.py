"""Data coordinator for MiGo (Netatmo) integration."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, override

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import MigoApi, MigoApiError, MigoAuthError, MigoConnectionError
from .const import (
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    KEY_BODY,
    KEY_HOME,
    KEY_HOMES,
    KEY_MODULES,
    KEY_ROOMS,
    MEASURE_TYPES,
    MODE_AWAY,
    MODE_MANUAL,
    MODE_MAX,
)
from .helpers import (
    control_mode_cache_key,
    dhw_always_on_cache_key,
    dhw_temperature_cache_key,
    generate_unique_id,
)
from .models import (
    ConsumptionData,
    CoordinatorData,
    HomeConfig,
    ModuleConfig,
    ModuleConfigData,
    ModuleData,
    ModuleStatus,
    RoomConfig,
    RoomData,
    RoomStatus,
)
from .redact import redact

if TYPE_CHECKING:
    from . import MigoConfigEntry

_LOGGER = logging.getLogger(__name__)

# The gateway records the requested flow temperature about every 10 minutes
FLOW_MAX_AGE = 45 * 60

# Energy and boiler time are daily totals, so they are read less often than the
# rest. The margin keeps a refresh that comes just before the end of the interval.
CONSUMPTION_INTERVAL = timedelta(minutes=30)
CONSUMPTION_MARGIN = timedelta(seconds=30)

# Time left to MiGo to go back to the schedule once a hold or Away ends
END_REFRESH_DELAY = timedelta(seconds=30)


def _consumption_record(values: Sequence[Any], timestamp: int) -> ConsumptionData:
    """Map one getmeasure value row onto a ConsumptionData record.

    getmeasure returns one value per requested measure type, positionally, so
    const.MEASURE_TYPES is the schema and the indices below must stay in step with
    it. tests/test_consumption_measures.py pins that.

    Written with literal keys rather than zip(MEASURE_TYPES, values) so the
    TypedDict stays statically checkable, and length-guarded in pairs rather than
    unpacked so a boiler that reports only the two boiler-time measures yields a
    shorter record instead of an IndexError.

    Args:
        values: One row from the response, in MEASURE_TYPES order.
        timestamp: Unix timestamp this row covers.

    Returns:
        The record, carrying only the fields the row actually provided.
    """
    record: ConsumptionData = {"timestamp": timestamp}
    if len(values) > 1:
        record["sum_boiler_on"] = values[0]
        record["sum_boiler_off"] = values[1]
    if len(values) > 3:
        record["sum_energy_gaz_heating"] = values[2]
        record["sum_energy_gaz_hot_water"] = values[3]
    if len(values) > 5:
        record["sum_energy_elec_heating"] = values[4]
        record["sum_energy_elec_hot_water"] = values[5]
    return record


def _latest_flow_setpoint(body: Any, now: float) -> float | None:
    """Newest requested flow temperature in a getmeasure body, or None if old or invalid.

    Zero is a real value: no heating water is requested.
    """
    rows: dict[int, Any] = {}
    if isinstance(body, dict):
        rows = {int(key): row for key, row in body.items() if str(key).isdecimal()}
    elif isinstance(body, list):
        for part in body:
            if not isinstance(part, dict) or type(begin := part.get("beg_time")) is not int:
                continue
            step, values = part.get("step_time"), part.get("value")
            if isinstance(values, list):
                rows |= {begin + i * (step if type(step) is int else 0): row for i, row in enumerate(values)}
    for stamp in sorted(rows, reverse=True):
        row = rows[stamp]
        value = row[0] if isinstance(row, list) and row else None
        if value is None:
            continue
        fresh = now - FLOW_MAX_AGE <= stamp <= now + FLOW_MAX_AGE
        return float(value) if fresh and type(value) in (int, float) and 0 <= value <= 100 else None
    return None


class MigoDataUpdateCoordinator(DataUpdateCoordinator[CoordinatorData]):
    """Class to manage fetching MiGO data.

    This coordinator handles fetching data from the MiGO API and provides
    structured access to homes, rooms, and devices data.
    """

    config_entry: MigoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        api: MigoApi,
        config_entry: MigoConfigEntry,
    ) -> None:
        """Initialize the coordinator.

        Args:
            hass: The Home Assistant instance.
            api: The MiGO API client.
            config_entry: The config entry for this integration.
        """
        # Get update interval from options, fallback to default
        update_interval_seconds = config_entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
        _LOGGER.debug("Using update interval: %d seconds", update_interval_seconds)

        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval_seconds),
        )
        self.api = api
        self.homes: dict[str, HomeConfig] = {}
        self.rooms: dict[str, RoomData] = {}
        self.devices: dict[str, ModuleData] = {}
        self.consumption: dict[str, ConsumptionData] = {}
        self._consumption_read: dict[str, float] = {}
        self.flow_setpoint: dict[str, float | None] = {}
        # Optimistic cache for config values the API does not echo back after a
        # write. Keys are interpolated (f"heating_curve_{device_id}"), so they
        # cannot be a Literal union; the value union below is exhaustive. str
        # covers climate.py's hvac_mode/preset_mode (HVACMode/preset string
        # values), which have no single numeric/bool representation.
        self._config_cache: dict[str, bool | int | float | str] = {}
        # Order of the cache writes, so that a refresh can tell the values
        # written after it asked for homesdata from the older ones.
        self._cache_sequence = 0
        self._cache_written: dict[str, int] = {}
        # Homes whose status MiGo refused in the last refresh. Their entities are
        # unavailable, and the other homes go on.
        self.unavailable_homes: set[str] = set()
        # Last live status and module configurations of each home: see
        # _fetch_home_status/_fetch_home_configs.
        self._last_status: dict[str, tuple[dict[str, RoomStatus], dict[str, ModuleStatus]]] = {}
        self._status_errors: dict[str, MigoApiError] = {}
        self._cancel_end: CALLBACK_TYPE | None = None
        self._last_configs: dict[str, dict[str, ModuleConfigData]] = {}
        self._homes_with_old_configs: set[str] = set()

    @override
    async def _async_update_data(self) -> CoordinatorData:
        """Fetch data from API.

        This method is called by the coordinator to fetch fresh data.

        Returns:
            Dictionary containing homes, rooms, and devices data.

        Raises:
            UpdateFailed: If there's an error fetching data.
        """
        _LOGGER.debug("Starting MiGO data refresh")
        cache_sequence = self._cache_sequence

        try:
            data = await self.api.get_homes_data()

            body = data.get(KEY_BODY)
            if body is None:
                # No explicit log: DataUpdateCoordinator logs the UpdateFailed
                # message once, then stays quiet until recovery.
                raise UpdateFailed("Invalid response from API: missing 'body'")

            # `or []`, not `.get(..., [])`: the API sends an explicit null here,
            # which a default only covers when the key is absent entirely.
            homes = body.get(KEY_HOMES) or []
            _LOGGER.debug("Found %d homes in API response", len(homes))

            # Build into local stores and publish them only once the whole
            # refresh succeeded: this method awaits between homes, and
            # entities read self.homes/rooms/devices at any time. Filling the
            # live dicts would expose partial data, or leave them empty/partial
            # if a later call fails.
            new_homes: dict[str, HomeConfig] = {}
            new_rooms: dict[str, RoomData] = {}
            new_devices: dict[str, ModuleData] = {}

            self._status_errors = {}
            for home in homes:
                await self._process_home(home, new_homes, new_rooms, new_devices)
            if self._status_errors and self._status_errors.keys() >= new_homes.keys():
                raise next(iter(self._status_errors.values()))

            # Fetch consumption data for all rooms
            await self._fetch_all_consumption(new_devices)

            self.homes = new_homes
            self.rooms = new_rooms
            self.devices = new_devices
            self.unavailable_homes = set(self._status_errors)

            # An optimistic write must not mask later app edits. Keep the
            # fallback for each setting until that gateway reports it. A value
            # written during this refresh is kept too: homesdata may have been
            # read before the write.
            reported: dict[str, object] = {
                control_mode_cache_key(home_id): home.get("temperature_control_mode")
                for home_id, home in self.homes.items()
            }
            for module_id, device in self.devices.items():
                reported[f"heating_curve_{module_id}"] = device.get("heating_curve")
                reported[f"hysteresis_{module_id}"] = device.get("simple_heating_algo_deadband")
                reported[f"heating_algorithm_{module_id}"] = device.get("therm_heating_algorithm")
                reported[f"pid_period_{module_id}"] = device.get("pid_algo_period")
                # Settings kept from an earlier poll say nothing about a later write.
                if device.get("home_id") not in self._homes_with_old_configs:
                    reported[dhw_temperature_cache_key(module_id)] = device.get("dhw_setpoint_temperature")
                    reported[dhw_always_on_cache_key(module_id)] = device.get("dhw_always_on")
            for key, value in reported.items():
                if value is not None and self._cache_written.get(key, 0) <= cache_sequence:
                    self.clear_cached_value(key)

            _LOGGER.debug(
                "MiGO data refresh complete: %d homes, %d rooms, %d devices",
                len(new_homes),
                len(new_rooms),
                len(new_devices),
            )

            return {
                KEY_HOMES: new_homes,
                KEY_ROOMS: new_rooms,
                "devices": new_devices,
            }

        except MigoAuthError as err:
            # Triggers the reauthentication flow
            raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
        except MigoApiError as err:
            # No explicit log: DataUpdateCoordinator logs this once when the
            # integration goes unavailable, and logs recovery on the next
            # successful refresh. Logging here would duplicate it every cycle.
            raise UpdateFailed(f"Error communicating with API: {err}") from err

    @override
    def _async_refresh_finished(self) -> None:
        """Plan the next end of a manual hold, a Boost or Away.

        Without this, the end time and the mode stay on display until the next
        poll, several minutes after the hold is over.
        """
        if not self.last_update_success:
            return
        self._cancel_end_timer()
        ends = [
            room.get("therm_setpoint_end_time")
            for room in self.rooms.values()
            if room.get("therm_setpoint_mode") in (MODE_MANUAL, MODE_MAX)
        ] + [home.get("therm_mode_endtime") for home in self.homes.values() if home.get("therm_mode") == MODE_AWAY]
        now = dt_util.utcnow().timestamp()
        if future := [end for end in ends if end and end > now]:
            self._cancel_end = async_track_point_in_utc_time(
                self.hass, self._async_handle_end, dt_util.utc_from_timestamp(min(future))
            )

    @callback
    def _async_handle_end(self, _now: datetime) -> None:
        """Empty the end time now, and read the new mode a little later."""
        self._cancel_end = None
        self.async_update_listeners()
        if not self.config_entry.pref_disable_polling:
            self._cancel_end = async_call_later(self.hass, END_REFRESH_DELAY, self._async_refresh_after_end)

    async def _async_refresh_after_end(self, _now: datetime) -> None:
        """Read the mode MiGo went back to."""
        self._cancel_end = None
        await self.async_request_refresh()

    @callback
    def _cancel_end_timer(self) -> None:
        """Drop the planned end, if any."""
        if self._cancel_end is not None:
            self._cancel_end()
            self._cancel_end = None

    @override
    async def async_shutdown(self) -> None:
        """Stop the timer together with the polling."""
        self._cancel_end_timer()
        await super().async_shutdown()

    async def _process_home(
        self,
        home: HomeConfig,
        homes: dict[str, HomeConfig],
        rooms_out: dict[str, RoomData],
        devices_out: dict[str, ModuleData],
    ) -> None:
        """Process a single home and its rooms/modules.

        Args:
            home: The home data from the API.
            homes: Target store for the home.
            rooms_out: Target store for the home's rooms.
            devices_out: Target store for the home's modules.
        """
        home_id = home.get("id")
        if not home_id:
            _LOGGER.debug("Skipping home without ID")
            return

        home_name = home.get("name", "Home")

        # Skip homes without modules (not properly configured)
        modules = home.get(KEY_MODULES) or []
        if not modules:
            _LOGGER.debug("Skipping home %s: no modules found", home_id)
            return

        rooms = home.get(KEY_ROOMS) or []
        _LOGGER.debug(
            "Processing home %s: %d rooms, %d modules",
            home_id,
            len(rooms),
            len(modules),
        )

        homes[home_id] = home

        # Get real-time status for this home
        room_status, module_status = await self._fetch_home_status(home_id)

        # Get module configurations (DHW temperature, etc.)
        module_configs = await self._fetch_home_configs(home_id)

        # Process rooms
        for room in rooms:
            self._process_room(room, home_id, home_name, room_status, rooms_out)

        # Process modules/devices
        for module in modules:
            self._process_module(module, home_id, module_status, devices_out, module_configs)

    async def _fetch_home_status(
        self,
        home_id: str,
    ) -> tuple[dict[str, RoomStatus], dict[str, ModuleStatus]]:
        """Fetch real-time status for a home.

        Args:
            home_id: The home ID to fetch status for.

        Returns:
            Tuple of (room_status_dict, module_status_dict).
        """
        room_status: dict[str, RoomStatus] = {}
        module_status: dict[str, ModuleStatus] = {}

        try:
            status = await self.api.get_home_status(home_id)
            status_body = status.get(KEY_BODY) or {}
            home_data = status_body.get(KEY_HOME) or {}

            for room in home_data.get(KEY_ROOMS) or []:
                room_id = room.get("id")
                if room_id:
                    room_status[room_id] = room

            for module in home_data.get(KEY_MODULES) or []:
                module_id = module.get("id")
                if module_id:
                    module_status[module_id] = module

            self._last_status[home_id] = (room_status, module_status)

        except MigoAuthError, MigoConnectionError:
            # Must reach _async_update_data: to trigger reauth, or to fail the
            # refresh and keep the previous data instead of publishing none.
            raise
        except MigoApiError as err:
            # Publishing this home without the live data it had would show it as
            # unknown or as a default: it keeps that data and becomes unavailable.
            # A home that never had any goes on without, so that an endpoint
            # always refused does not block the integration.
            if home_id in self._last_status:
                if home_id not in self.unavailable_homes:
                    _LOGGER.warning("Failed to get status for home %s: %s", home_id, err)
                self._status_errors[home_id] = err
                return self._last_status[home_id]
            _LOGGER.warning("Failed to get status for home %s: %s", home_id, err)

        _LOGGER.debug(
            "Fetched status for home %s: %d rooms, %d modules",
            home_id,
            len(room_status),
            len(module_status),
        )
        return room_status, module_status

    async def _fetch_home_configs(self, home_id: str) -> dict[str, ModuleConfigData]:
        """Fetch module configurations for a home.

        This retrieves configuration data not available in homesdata/homestatus,
        such as DHW setpoint temperature.

        Args:
            home_id: The home ID to fetch configs for.

        Returns:
            Dictionary of module_id -> config data.
        """
        module_configs: dict[str, ModuleConfigData] = {}

        try:
            configs = await self.api.get_configs(home_id)
            configs_body = configs.get(KEY_BODY) or {}
            home_data = configs_body.get(KEY_HOME) or {}

            for module in home_data.get(KEY_MODULES) or []:
                module_id = module.get("id")
                if module_id:
                    module_configs[module_id] = module
                    _LOGGER.debug(
                        "Got config for module %s: %s",
                        module_id,
                        redact(module),
                    )

        except MigoAuthError, MigoConnectionError:
            # Same as in _fetch_home_status
            raise
        except MigoApiError as err:
            # These are settings, so the last ones read are better than defaults.
            _LOGGER.debug("Failed to get configs for home %s: %s", home_id, err)
            self._homes_with_old_configs.add(home_id)
            return self._last_configs.get(home_id, module_configs)

        self._homes_with_old_configs.discard(home_id)
        self._last_configs[home_id] = module_configs

        return module_configs

    def _process_room(
        self,
        room: RoomConfig,
        home_id: str,
        home_name: str,
        room_status: dict[str, RoomStatus],
        rooms_out: dict[str, RoomData],
    ) -> None:
        """Process a room and merge with status data.

        Args:
            room: The static room configuration.
            home_id: The home ID this room belongs to.
            home_name: The home name for display purposes.
            room_status: Dictionary of room status by room ID.
            rooms_out: Target store the merged room is written to.
        """
        room_id = room.get("id")
        if not room_id:
            return

        # Merge static room data with real-time status
        status_data = room_status.get(room_id, {})
        rooms_out[room_id] = {
            **room,
            **status_data,
            "home_id": home_id,
            "home_name": home_name,
        }

    def _process_module(
        self,
        module: ModuleConfig,
        home_id: str,
        module_status: dict[str, ModuleStatus],
        devices_out: dict[str, ModuleData],
        module_configs: dict[str, ModuleConfigData] | None = None,
    ) -> None:
        """Process a module and merge with status and config data.

        Args:
            module: The static module configuration.
            home_id: The home ID this module belongs to.
            module_status: Dictionary of module status by module ID.
            devices_out: Target store the merged module is written to.
            module_configs: Dictionary of module configs by module ID (optional).
        """
        module_id = module.get("id")
        if not module_id:
            return

        # Merge order matters: static configuration first, real-time status last.
        # getconfigs returns more keys than ModuleConfigData declares, and those
        # undeclared keys still land here via **. If any of them overlaps with
        # homestatus (reachable, dhw_enabled), a stale config value would
        # silently win over the live one and entities would report the wrong
        # state with nothing in the logs.
        status_data = module_status.get(module_id, {})
        config_data = (module_configs or {}).get(module_id, {})
        devices_out[module_id] = {
            **module,
            **config_data,
            **status_data,
            "home_id": home_id,
        }

        # Detailed homesdata names the slope differently from the existing
        # number entity. Both use tenths. Zero is a valid value for either field.
        device = devices_out[module_id]
        slope = module.get("heating_curve_slope")
        if type(slope) is int and 0 <= slope <= 50:
            device["heating_curve"] = slope
        deadband = device.get("simple_heating_algo_deadband")
        if not isinstance(deadband, (int, float)) or isinstance(deadband, bool) or deadband not in range(20):
            device.pop("simple_heating_algo_deadband", None)

    async def _fetch_all_consumption(self, devices: dict[str, ModuleData]) -> None:
        """Fetch consumption data using device/module IDs.

        Args:
            devices: The devices of the refresh in progress (not yet published).

        This retrieves sum_boiler_on and sum_boiler_off using the getmeasure endpoint
        with device_id (gateway) and module_id (thermostat) like Vaillant vSmart does.
        Uses 1day scale to get daily totals.

        API response format for getmeasure:
        {
            "body": {
                "1767178800": [sum_boiler_on, sum_boiler_off],
                "1767265200": [sum_boiler_on, sum_boiler_off],
                ...
            }
        }

        Or with list format:
        {
            "body": [
                {
                    "beg_time": 1767178800,
                    "step_time": 86400,
                    "value": [[sum_boiler_on, sum_boiler_off], ...]
                }
            ]
        }
        """
        # Request data for the last 7 days - required by API to return data
        date_begin = int(time.time()) - (7 * 24 * 60 * 60)

        # Find gateway and thermostat pairs
        for device_id, device_data in devices.items():
            device_type = device_data.get("type")
            if device_type != "NAVaillant":
                continue

            # Find the thermostat module linked to this gateway
            module_id = None
            home_id = device_data.get("home_id")
            for mod_id, mod_data in devices.items():
                if mod_data.get("type") == "NAThermVaillant" and mod_data.get("home_id") == home_id:
                    # Check if this thermostat is linked to the gateway
                    bridge = mod_data.get("bridge")
                    if bridge == device_id:
                        module_id = mod_id
                        break

            if not module_id:
                _LOGGER.debug("No thermostat module found for gateway %s", device_id)
                continue

            if self._is_flow_setpoint_enabled(device_id):
                self.flow_setpoint[device_id] = await self._fetch_flow_setpoint(device_id, module_id)
            else:
                self.flow_setpoint.pop(device_id, None)

            if not self._is_consumption_due(device_id):
                continue

            try:
                response = await self.api.get_measure(
                    device_id=device_id,
                    module_id=module_id,
                    scale="1day",
                    measure_types=list(MEASURE_TYPES),
                    date_begin=date_begin,
                )

                body = response.get(KEY_BODY, {})
                _LOGGER.debug("Consumption API response body: %s", redact(body))

                # Handle dict format: {"timestamp": [boiler_on, boiler_off], ...}
                if isinstance(body, dict):
                    # Get the most recent (highest timestamp)
                    if body:
                        timestamps = sorted(body.keys(), reverse=True)
                        for ts in timestamps:
                            # The keys are server-chosen, so a non-numeric one
                            # like "latest" is possible. int() would raise
                            # ValueError, which is not a MigoApiError and would
                            # escape into _async_update_data and fail the whole
                            # refresh rather than skip one reading.
                            if not ts.isdigit():
                                _LOGGER.debug(
                                    "Skipping non-numeric consumption timestamp %r for device %s",
                                    ts,
                                    device_id,
                                )
                                continue
                            values = body[ts]
                            if isinstance(values, list) and len(values) >= 2 and values[0] is not None:
                                record = _consumption_record(values, int(ts))
                                self.consumption[device_id] = record
                                self._consumption_read[device_id] = time.monotonic()
                                _LOGGER.debug("Consumption for device %s: %s", device_id, record)
                                break

                # Handle list format (fallback)
                elif isinstance(body, list) and body:
                    first_entry = body[0]
                    if isinstance(first_entry, dict):
                        series = first_entry.get("value") or []
                        beg_time = first_entry.get("beg_time")
                        step_time = first_entry.get("step_time") or 86400

                        if beg_time is None:
                            # Timestamps below are derived from beg_time. This
                            # used to raise TypeError on `beg_time + ...`, inside
                            # a try that only catches MigoApiError/MigoAuthError,
                            # so it escaped unhandled into _async_update_data.
                            _LOGGER.debug(
                                "Consumption series for device %s carries no beg_time, skipping",
                                device_id,
                            )
                            continue

                        # Find the last non-null value (most recent with data)
                        for i, entry in enumerate(reversed(series)):
                            # The isinstance check is not redundant: the wire
                            # payload is unvalidated and does carry nulls inside
                            # "value". Without it, len(None) raises TypeError,
                            # which escapes the handlers below and fails the
                            # whole refresh instead of one reading.
                            if isinstance(entry, list) and len(entry) >= 2 and entry[0] is not None:
                                timestamp = beg_time + (len(series) - 1 - i) * step_time
                                record = _consumption_record(entry, timestamp)
                                self.consumption[device_id] = record
                                self._consumption_read[device_id] = time.monotonic()
                                _LOGGER.debug("Consumption for device %s: %s", device_id, record)
                                break

            except MigoAuthError:
                # Must reach _async_update_data to trigger reauth
                raise
            except MigoApiError as err:
                _LOGGER.debug("Failed to get consumption for device %s: %s", device_id, err)

    def _is_consumption_due(self, device_id: str) -> bool:
        """Return True when the daily totals of this gateway should be read again.

        They are also read at each refresh in the last half hour of the day, or
        the energy used after the last read would be lost when the day changes.
        """
        last_read = self._consumption_read.get(device_id)
        if last_read is None:
            return True
        now = dt_util.now()
        if (now + CONSUMPTION_INTERVAL).date() != now.date():
            return True
        return time.monotonic() - last_read >= (CONSUMPTION_INTERVAL - CONSUMPTION_MARGIN).total_seconds()

    def _is_flow_setpoint_enabled(self, device_id: str) -> bool:
        """Return whether the requested flow temperature sensor is in use.

        Read from the registry, not from the listeners: enabling the entity
        reloads the entry, and the first refresh comes before its entities.
        """
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, generate_unique_id("flow_setpoint", device_id))
        entry = registry.async_get(entity_id) if entity_id else None
        return entry is not None and entry.disabled_by is None

    async def _fetch_flow_setpoint(self, device_id: str, module_id: str) -> float | None:
        """Read the water temperature the thermostat asks the boiler for.

        None after a failed read, so that an old request does not stay on display.
        """
        now = time.time()
        try:
            response = await self.api.get_measure(
                device_id=device_id,
                module_id=module_id,
                scale="5min",
                measure_types=["flow_setpoint"],
                date_begin=int(now) - 2 * FLOW_MAX_AGE,
            )
        except MigoAuthError:
            raise
        except MigoApiError as err:
            _LOGGER.debug("Failed to get the flow temperature for device %s: %s", device_id, err)
            return None
        return _latest_flow_setpoint(response.get(KEY_BODY), now)

    def get_home(self, home_id: str) -> HomeConfig | None:
        """Get home data by ID.

        Args:
            home_id: The home ID to look up.

        Returns:
            The home data dictionary, or None if not found.
        """
        return self.homes.get(home_id)

    def get_device(self, device_id: str) -> ModuleData | None:
        """Get device/module data by ID.

        Args:
            device_id: The device ID to look up.

        Returns:
            The device data dictionary, or None if not found.
        """
        return self.devices.get(device_id)

    def get_consumption(self, device_id: str) -> ConsumptionData | None:
        """Get consumption data for a device (gateway).

        Args:
            device_id: The gateway device ID (MAC address like '70:ee:50:00:00:01').

        Returns:
            The consumption data dictionary containing sum_boiler_on, sum_boiler_off,
            and timestamp, or None if not found.
        """
        return self.consumption.get(device_id)

    def set_cached_value(self, key: str, value: bool | int | float | str) -> None:
        """Store a value in the optimistic cache.

        Used for config values that the API doesn't return after modification.

        Args:
            key: Cache key (e.g., "heating_curve_70:ee:50:00:00:01").
            value: The value to cache.
        """
        self._config_cache[key] = value
        self._cache_sequence += 1
        self._cache_written[key] = self._cache_sequence

    def get_cached_value(
        self, key: str, default: bool | int | float | str | None = None
    ) -> bool | int | float | str | None:
        """Get a value from the optimistic cache.

        Args:
            key: Cache key to look up.
            default: Default value if key not found.

        Returns:
            The cached value, or default if not found.
        """
        return self._config_cache.get(key, default)

    def clear_cached_value(self, key: str) -> None:
        """Remove a value from the optimistic cache.

        Used after a successful write-and-refresh so API data regains
        authority instead of the cached value shadowing it indefinitely
        (unlike `homes`/`rooms`/`devices`, `_config_cache` is never reset
        wholesale between refreshes).

        Args:
            key: Cache key to remove.
        """
        self._config_cache.pop(key, None)
        self._cache_written.pop(key, None)
