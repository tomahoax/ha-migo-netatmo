"""Select platform for MiGO integration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, override

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DEVICE_TYPE_GATEWAY,
    DHW_CONTROL_TANK,
    DHW_CONTROLS,
    DOMAIN,
    FEATURE_WEEKLY_SCHEDULE,
    HEATING_ALGORITHMS,
    HEATING_TYPES,
    SCHEDULE_TYPE_THERM,
)
from .entity import MigoGatewayControlEntity, MigoHomeControlEntity
from .entity_setup import register_dynamic_entities
from .helpers import (
    generate_unique_id,
    get_devices_by_type,
    get_event_schedule,
    get_heating_algorithm,
    get_home_id_or_raise,
    weekly_transitions,
)

if TYPE_CHECKING:
    from . import MigoConfigEntry
    from .api import MigoApi
    from .coordinator import MigoDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# Serialise write commands against the cloud API
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MiGO select entities."""
    data = entry.runtime_data
    coordinator = data.coordinator

    def _schedule_select(home_id: str) -> list[SelectEntity]:
        # Only add the schedule select if therm-type schedules are available.
        # This is gated on data content, not on the home_id itself: if a home
        # gains its first therm schedule after having already been seen, this
        # entity does not appear retroactively (dynamic-devices targets new
        # ids, not new capabilities on an id already known).
        schedules = coordinator.homes.get(home_id, {}).get("schedules", [])
        if not any(s.get("type") == SCHEDULE_TYPE_THERM for s in schedules):
            return []
        return [MigoScheduleSelect(coordinator=coordinator, home_id=home_id, api=data.api)]

    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: coordinator.homes,
        create_entities=_schedule_select,
    )

    # Only for a gateway that reports its algorithm, so the select never has
    # to guess a state.
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: [
            device_id
            for device_id, device in get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY).items()
            if device.get("therm_heating_algorithm") in HEATING_ALGORITHMS
        ],
        create_entities=lambda device_id: [
            MigoHeatingAlgorithmSelect(coordinator=coordinator, device_id=device_id, api=data.api)
        ],
    )

    # The same applies to the two equipment settings.
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: [
            device_id
            for device_id, device in get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY).items()
            if coordinator.homes.get(device.get("home_id", ""), {}).get("therm_heating_type")
        ],
        create_entities=lambda device_id: [
            MigoHeatingTypeSelect(coordinator=coordinator, device_id=device_id, api=data.api)
        ],
    )
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: [
            device_id
            for device_id, device in get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY).items()
            if device.get("dhw_control") in DHW_CONTROLS
        ],
        create_entities=lambda device_id: [
            MigoDHWSystemSelect(coordinator=coordinator, device_id=device_id, api=data.api)
        ],
    )


class MigoScheduleSelect(MigoHomeControlEntity, SelectEntity):
    """MiGO Schedule select entity."""

    _attr_translation_key = "schedule"
    _attr_supported_features = FEATURE_WEEKLY_SCHEDULE

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        home_id: str,
        api: MigoApi,
    ) -> None:
        """Initialize the schedule select entity."""
        super().__init__(coordinator, home_id, api)
        self._attr_unique_id = generate_unique_id("schedule", home_id)

    @property
    @override
    def options(self) -> list[str]:
        """Return the list of available schedules."""
        schedules = self._home_data.get("schedules", [])
        # Only return heating schedules (type: therm)
        return [s.get("name", f"Schedule {s.get('id')}") for s in schedules if s.get("type") == SCHEDULE_TYPE_THERM]

    @property
    @override
    def current_option(self) -> str | None:
        """Return the currently active schedule."""
        schedules = self._home_data.get("schedules", [])
        for schedule in schedules:
            if schedule.get("type") == SCHEDULE_TYPE_THERM and schedule.get("selected"):
                return schedule.get("name", f"Schedule {schedule.get('id')}")
        return None

    async def async_get_weekly_schedule(self) -> ServiceResponse:
        """Return the active week from the last completed coordinator refresh."""
        home = self.coordinator.data.get("homes", {}).get(self._home_id, {})
        try:
            (heating,) = (
                s for s in home.get("schedules", []) if s.get("type") == SCHEDULE_TYPE_THERM and s.get("selected")
            )
            water = get_event_schedule(home)
            return {
                "heating": weekly_transitions(heating),
                "hot_water": weekly_transitions(water) if water is not None else None,
            }
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unsupported_schedule") from err

    def _get_schedule_id_by_name(self, name: str) -> str | None:
        """Get schedule ID from its name."""
        schedules = self._home_data.get("schedules", [])
        for schedule in schedules:
            if schedule.get("type") == SCHEDULE_TYPE_THERM:
                schedule_name = schedule.get("name", f"Schedule {schedule.get('id')}")
                if schedule_name == name:
                    return schedule.get("id")
        return None

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the active schedule."""
        schedule_id = self._get_schedule_id_by_name(option)
        if not schedule_id:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="schedule_not_found",
                translation_placeholders={"schedule": option},
            )

        _LOGGER.debug(
            "Switching to schedule %s (id=%s) for home %s",
            option,
            schedule_id,
            self._home_id,
        )
        await self._call_api_and_refresh(
            self._api.switch_home_schedule,
            home_id=self._home_id,
            schedule_id=schedule_id,
        )
        _LOGGER.debug("Schedule switched to %s for home %s", option, self._home_id)


class MigoHeatingAlgorithmSelect(MigoGatewayControlEntity, SelectEntity):
    """MiGO heating algorithm select entity."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "heating_algorithm"
    _attr_options = HEATING_ALGORITHMS

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        api: MigoApi,
    ) -> None:
        """Initialize the heating algorithm select entity."""
        super().__init__(coordinator, device_id, api)
        self._attr_unique_id = generate_unique_id("heating_algorithm", device_id)

    @property
    @override
    def current_option(self) -> str | None:
        """Return the algorithm reported by the gateway."""
        algorithm = get_heating_algorithm(self.coordinator, self._device_id)
        return algorithm if algorithm in HEATING_ALGORITHMS else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the heating algorithm."""
        await self._call_api_optimistically(
            self._api.set_heating_algorithm,
            cache_key=f"heating_algorithm_{self._device_id}",
            optimistic_value=option,
            # The availability of the hysteresis number depends on it.
            on_optimistic=self.coordinator.async_update_listeners,
            # Kept until a later refresh reports the algorithm, so that number
            # does not read the old one while the refresh is debounced.
            clear_cache_on_success=False,
            device_id=self._device_id,
            algorithm=option,
        )


class MigoHeatingTypeSelect(MigoGatewayControlEntity, SelectEntity):
    """Kind of heating installed in the home.

    Disabled by default: it describes the installation, so it is set once.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "heating_type"
    _attr_options = HEATING_TYPES

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        api: MigoApi,
    ) -> None:
        """Initialize the heating type select entity."""
        super().__init__(coordinator, device_id, api)
        self._attr_unique_id = generate_unique_id("heating_type", device_id)

    @property
    @override
    def current_option(self) -> str | None:
        """Return the reported type, or None when MiGo itself says "unknown"."""
        heating_type = self.coordinator.homes.get(self._home_id, {}).get("therm_heating_type")
        return heating_type if heating_type in HEATING_TYPES else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the heating type."""
        await self._call_api_and_refresh(self._api.set_heating_type, device_id=self._device_id, heating_type=option)


class MigoDHWSystemSelect(MigoGatewayControlEntity, SelectEntity):
    """Whether the boiler heats water on demand or in a tank.

    Disabled by default, like the heating type.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "dhw_storage"
    _attr_options = DHW_CONTROLS

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        api: MigoApi,
    ) -> None:
        """Initialize the hot water system select entity."""
        super().__init__(coordinator, device_id, api)
        self._attr_unique_id = generate_unique_id("dhw_storage", device_id)

    @property
    @override
    def current_option(self) -> str | None:
        """Return the system reported by the gateway."""
        dhw_control = self._device_data.get("dhw_control")
        return dhw_control if dhw_control in DHW_CONTROLS else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Change the hot water system."""
        await self._call_api_and_refresh(
            self._api.set_dhw_storage,
            home_id=get_home_id_or_raise(self._device_data, "device", self._device_id),
            module_id=self._device_id,
            use_water_tank=option == DHW_CONTROL_TANK,
        )
