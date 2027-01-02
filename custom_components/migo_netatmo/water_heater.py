"""Water heater platform for MiGO: the domestic hot water of the boiler."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, override

from homeassistant.components.water_heater import (
    ATTR_OPERATION_MODE,
    STATE_ECO,
    STATE_PERFORMANCE,
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_WHOLE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DEVICE_TYPE_GATEWAY, DHW_TEMP_MAX, DHW_TEMP_MIN, DHW_TEMP_STEP, DOMAIN
from .entity import MigoGatewayControlEntity
from .entity_setup import register_dynamic_entities
from .helpers import (
    dhw_always_on_cache_key,
    dhw_temperature_cache_key,
    generate_unique_id,
    get_devices_by_type,
    get_home_id_or_raise,
    safe_float,
)

if TYPE_CHECKING:
    from . import MigoConfigEntry
    from .api import MigoApi
    from .coordinator import MigoDataUpdateCoordinator

# Serialise write commands against the cloud API
PARALLEL_UPDATES = 1

# Home Assistant only allows its own operation modes: eco follows the weekly
# schedule, performance is the MiGo app's "always on".
ALWAYS_ON_BY_MODE: Final = {STATE_ECO: False, STATE_PERFORMANCE: True}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MiGO water heater entities."""
    data = entry.runtime_data
    coordinator = data.coordinator
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY),
        create_entities=lambda device_id: [MigoWaterHeater(coordinator=coordinator, device_id=device_id, api=data.api)],
    )


class MigoWaterHeater(MigoGatewayControlEntity, WaterHeaterEntity):
    """Hot water target temperature and mode.

    MiGo reports no water temperature and cannot switch hot water off, so the
    entity offers neither. Shares its optimistic values with the DHW
    temperature number and the DHW always on switch.
    """

    _attr_translation_key = "hot_water"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = DHW_TEMP_MIN
    _attr_max_temp = DHW_TEMP_MAX
    _attr_target_temperature_step = DHW_TEMP_STEP
    _attr_precision = PRECISION_WHOLE
    _attr_operation_list = list(ALWAYS_ON_BY_MODE)
    _attr_supported_features = WaterHeaterEntityFeature.TARGET_TEMPERATURE | WaterHeaterEntityFeature.OPERATION_MODE

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        api: MigoApi,
    ) -> None:
        """Initialize the water heater."""
        super().__init__(coordinator, device_id, api)
        self._attr_unique_id = generate_unique_id("water_heater", device_id)

    # No @override: the base member does not exist at the Home Assistant floor.
    @property
    def native_target_temperature(self) -> float | None:
        """Return the target temperature, or None when MiGo does not report it."""
        cached = self.coordinator.get_cached_value(dhw_temperature_cache_key(self._device_id))
        return safe_float(self._device_data.get("dhw_setpoint_temperature") if cached is None else cached)

    # Older Home Assistant versions have no native_* water heater temperature
    # API. Drop once hacs.json's floor has it.
    if not TYPE_CHECKING and not hasattr(WaterHeaterEntity, "native_temperature_unit"):
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
        target_temperature = native_target_temperature

    @property
    @override
    def current_operation(self) -> str | None:
        """Return the mode, or None when MiGo does not report it."""
        always_on: object = self.coordinator.get_cached_value(dhw_always_on_cache_key(self._device_id))
        if always_on is None:
            always_on = self._device_data.get("dhw_always_on")
        if always_on is None:
            return None
        return STATE_PERFORMANCE if always_on else STATE_ECO

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target temperature, and the mode when the action gives one."""
        temperature = round(kwargs[ATTR_TEMPERATURE])
        # Home Assistant does not check the range of a water heater.
        if not DHW_TEMP_MIN <= temperature <= DHW_TEMP_MAX:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="hot_water_out_of_range",
                translation_placeholders={"min": str(DHW_TEMP_MIN), "max": str(DHW_TEMP_MAX)},
            )
        if (mode := kwargs.get(ATTR_OPERATION_MODE)) is not None:
            await self.async_handle_set_operation_mode(mode)
        await self._call_api_optimistically(
            self._api.set_dhw_temperature,
            cache_key=dhw_temperature_cache_key(self._device_id),
            optimistic_value=temperature,
            on_optimistic=self.coordinator.async_update_listeners,
            clear_cache_on_success=False,
            home_id=get_home_id_or_raise(self._device_data, "device", self._device_id),
            module_id=self._device_id,
            temperature=temperature,
        )

    @override
    async def async_set_operation_mode(self, operation_mode: str) -> None:
        """Follow the schedule (eco) or keep hot water always on (performance)."""
        always_on = ALWAYS_ON_BY_MODE[operation_mode]
        await self._call_api_optimistically(
            self._api.set_dhw_always_on,
            cache_key=dhw_always_on_cache_key(self._device_id),
            optimistic_value=always_on,
            on_optimistic=self.coordinator.async_update_listeners,
            clear_cache_on_success=False,
            home_id=get_home_id_or_raise(self._device_data, "device", self._device_id),
            module_id=self._device_id,
            enabled=always_on,
        )
