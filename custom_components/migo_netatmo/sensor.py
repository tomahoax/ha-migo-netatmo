"""Sensor platform for MiGO integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    BOILER_MODE_DHW_ONLY,
    BOILER_MODE_FROST_GUARD,
    BOILER_MODE_NORMAL,
    DEVICE_TYPE_GATEWAY,
    DEVICE_TYPE_THERMOSTAT,
    DHW_CONTROLS,
    HEATING_TYPES,
    WH_PER_KWH,
)
from .entity import MigoGatewayEntity, MigoRoomEntity, MigoThermostatEntity
from .entity_descriptions import MigoEntityDescriptionMixin
from .entity_mixin import _MigoDescriptionEntityMixin
from .entity_setup import register_dynamic_entities
from .helpers import (
    derive_boiler_mode,
    generate_unique_id,
    get_devices_by_type,
    get_rooms_for_home,
    safe_float,
)
from .models import ConsumptionData, ModuleData

if TYPE_CHECKING:
    from . import MigoConfigEntry
    from .coordinator import MigoDataUpdateCoordinator

# Coordinator-driven read-only platform
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MigoSensorEntityDescription(MigoEntityDescriptionMixin, SensorEntityDescription):
    """Describes a MiGO sensor entity.

    data_key/unique_id_key/value_fn come from MigoEntityDescriptionMixin,
    shared with binary_sensor.py's MigoBinarySensorEntityDescription.
    """

    extra_attrs_fn: Callable[[ModuleData], dict[str, Any]] | None = None


# Room-based sensor configurations
ROOM_SENSORS: tuple[MigoSensorEntityDescription, ...] = (
    MigoSensorEntityDescription(
        key="temp",
        data_key="therm_measured_temperature",
        unique_id_key="temp",
        translation_key="room_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=safe_float,
        suggested_display_precision=1,
    ),
    MigoSensorEntityDescription(
        key="humidity",
        data_key="humidity",
        unique_id_key="humidity",
        translation_key="room_humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=safe_float,
    ),
)

# Gateway sensor configurations
GATEWAY_SENSORS: tuple[MigoSensorEntityDescription, ...] = (
    MigoSensorEntityDescription(
        key="outdoor_temp",
        data_key="outdoor_temperature",
        unique_id_key="outdoor_temp",
        translation_key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=safe_float,
        suggested_display_precision=1,
    ),
    MigoSensorEntityDescription(
        key="wifi",
        data_key="wifi_strength",
        unique_id_key="wifi",
        translation_key="wifi_strength",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    MigoSensorEntityDescription(
        key="gateway_firmware",
        data_key="firmware_revision",
        unique_id_key="gateway_firmware",
        translation_key="gateway_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda v: str(v) if v is not None else None,
        entity_registry_enabled_default=False,
    ),
)


def _battery_extra_attrs(data: ModuleData) -> dict[str, Any]:
    """Extract battery extra state attributes."""
    attrs: dict[str, Any] = {}
    if (level := data.get("battery_level")) is not None:
        attrs["battery_level_mv"] = level
    if (state := data.get("battery_state")) is not None:
        attrs["battery_state"] = state
    return attrs


# Thermostat sensor configurations
THERMOSTAT_SENSORS: tuple[MigoSensorEntityDescription, ...] = (
    MigoSensorEntityDescription(
        key="battery",
        data_key="battery_percent",
        unique_id_key="battery",
        translation_key="battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        extra_attrs_fn=_battery_extra_attrs,
    ),
    MigoSensorEntityDescription(
        key="rf",
        data_key="rf_strength",
        unique_id_key="rf",
        translation_key="rf_strength",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        # Noisy and of no use to most users: a thermostat is not a device for
        # measuring radio signal strength. Matches wifi_strength on the gateway.
        entity_registry_enabled_default=False,
    ),
    MigoSensorEntityDescription(
        key="thermostat_firmware",
        data_key="firmware_revision",
        unique_id_key="thermostat_firmware",
        translation_key="thermostat_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda v: str(v) if v is not None else None,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MiGO sensor entities."""
    coordinator = entry.runtime_data.coordinator

    def _room_sensors(room_id: str) -> list[SensorEntity]:
        room_data = coordinator.rooms.get(room_id, {})
        sensors: list[SensorEntity] = []
        for description in ROOM_SENSORS:
            # Only add humidity sensor if humidity data is available. Gated
            # on data content, not on the room id: a room that gains
            # humidity reporting later does not get this sensor added
            # retroactively (dynamic-devices targets new ids, not new
            # capabilities on an id already known).
            if description.data_key == "humidity" and "humidity" not in room_data:
                continue
            sensors.append(MigoRoomSensor(coordinator=coordinator, room_id=room_id, description=description))
        return sensors

    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: coordinator.rooms,
        create_entities=_room_sensors,
    )

    # Gateway sensors + consumption (daily boiler runtime): same id-space
    # (device_id via get_devices_by_type(GATEWAY)), created together.
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY),
        create_entities=lambda device_id: [
            *(
                MigoGatewaySensor(coordinator=coordinator, device_id=device_id, description=description)
                for description in GATEWAY_SENSORS
            ),
            MigoBoilerRuntimeSensor(coordinator=coordinator, device_id=device_id),
            MigoFlowSetpointSensor(coordinator=coordinator, device_id=device_id),
            MigoBoilerModeSensor(coordinator=coordinator, device_id=device_id),
            *(
                MigoEnergySensor(coordinator=coordinator, device_id=device_id, description=description)
                for description in ENERGY_SENSORS
            ),
        ],
    )

    # Installed equipment, only when MiGo reports it
    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: [
            device_id
            for device_id, device in get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY).items()
            if coordinator.homes.get(device.get("home_id", ""), {}).get("therm_heating_type")
        ],
        create_entities=lambda device_id: [MigoHeatingTypeSensor(coordinator=coordinator, device_id=device_id)],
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
        create_entities=lambda device_id: [MigoDHWSystemSensor(coordinator=coordinator, device_id=device_id)],
    )

    register_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        get_current_ids=lambda: get_devices_by_type(coordinator, DEVICE_TYPE_THERMOSTAT),
        create_entities=lambda device_id: [
            MigoThermostatSensor(coordinator=coordinator, device_id=device_id, description=description)
            for description in THERMOSTAT_SENSORS
        ],
    )


class MigoRoomSensor(MigoRoomEntity, SensorEntity):
    """MiGO room-based sensor described by an entity description."""

    entity_description: MigoSensorEntityDescription

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        room_id: str,
        description: MigoSensorEntityDescription,
    ) -> None:
        """Initialize the room sensor."""
        super().__init__(coordinator, room_id)
        self.entity_description = description
        self._attr_unique_id = generate_unique_id(description.unique_id_key, room_id)
        room_name = self._room_data.get("name", f"Room {self._room_id}")
        self._attr_translation_placeholders = {"room_name": room_name}

    @property
    @override
    def native_value(self) -> Any:
        """Return the sensor value."""
        value = self._room_data.get(self.entity_description.data_key)
        if self.entity_description.value_fn:
            return self.entity_description.value_fn(value)
        return value


class _MigoDeviceSensorMixin(_MigoDescriptionEntityMixin, SensorEntity):
    """Mixin for device-based sensors, described by a MigoSensorEntityDescription."""

    entity_description: MigoSensorEntityDescription

    @property
    @override
    def native_value(self) -> Any:
        """Return the sensor value."""
        return self._resolve_described_value()

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        if self.entity_description.extra_attrs_fn:
            return self.entity_description.extra_attrs_fn(self._device_data)
        return {}


class MigoGatewaySensor(MigoGatewayEntity, _MigoDeviceSensorMixin):
    """MiGO gateway sensor entity."""

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        description: MigoSensorEntityDescription,
    ) -> None:
        """Initialize the gateway sensor."""
        super().__init__(coordinator, device_id)
        self._init_description_entity(device_id, description)


class MigoThermostatSensor(MigoThermostatEntity, _MigoDeviceSensorMixin):
    """MiGO thermostat sensor entity."""

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        description: MigoSensorEntityDescription,
    ) -> None:
        """Initialize the thermostat sensor."""
        super().__init__(coordinator, device_id)
        self._init_description_entity(device_id, description)


@dataclass(frozen=True, kw_only=True)
class MigoEnergyEntityDescription(SensorEntityDescription):
    """Describes a MiGO energy sensor read from the consumption record.

    value_fn rather than a key string on purpose: a literal key keeps the
    TypedDict access statically checked, where a dynamic key would degrade to
    object and need a cast at every read.
    """

    value_fn: Callable[[ConsumptionData], float | None]
    unique_id_key: str


# Energy actually measured by the boiler, not estimated. These are what the
# Energy dashboard accepts directly: device_class energy in kWh.
#
# The API reports Wh at whole-kWh resolution, split heating vs domestic hot water
# for both gas and electricity, which is exactly the breakdown the MiGO app shows.
ENERGY_SENSORS: tuple[MigoEnergyEntityDescription, ...] = (
    MigoEnergyEntityDescription(
        key="energy_gas_heating",
        unique_id_key="energy_gas_heating",
        translation_key="energy_gas_heating",
        value_fn=lambda c: c.get("sum_energy_gaz_heating"),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
    ),
    MigoEnergyEntityDescription(
        key="energy_gas_hot_water",
        unique_id_key="energy_gas_hot_water",
        translation_key="energy_gas_hot_water",
        value_fn=lambda c: c.get("sum_energy_gaz_hot_water"),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
    ),
    MigoEnergyEntityDescription(
        key="energy_elec_heating",
        unique_id_key="energy_elec_heating",
        translation_key="energy_elec_heating",
        value_fn=lambda c: c.get("sum_energy_elec_heating"),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
    ),
    MigoEnergyEntityDescription(
        key="energy_elec_hot_water",
        unique_id_key="energy_elec_hot_water",
        translation_key="energy_elec_hot_water",
        value_fn=lambda c: c.get("sum_energy_elec_hot_water"),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
    ),
)


class MigoEnergySensor(MigoGatewayEntity, SensorEntity):
    """Daily energy measured by the boiler, in kWh.

    Unlike the runtime sensor beside it, this is directly usable as an Energy
    dashboard source: device_class energy in kWh is accepted both under Gas
    consumption and under Individual devices.

    total_increasing is correct despite the daily reset: Home Assistant handles a
    counter that returns to zero, and the API reports a per-day total.
    """

    entity_description: MigoEnergyEntityDescription

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
        description: MigoEnergyEntityDescription,
    ) -> None:
        """Initialize the energy sensor."""
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = generate_unique_id(description.unique_id_key, device_id)

    @property
    @override
    def native_value(self) -> float | None:
        """Return today's energy in kWh, or None when the API reported nothing.

        The API reports Wh. Dividing loses no precision, since the values are
        always whole kWh.
        """
        consumption = self.coordinator.get_consumption(self._device_id)
        if consumption is None:
            return None
        watt_hours = self.entity_description.value_fn(consumption)
        if watt_hours is None:
            return None
        return watt_hours / WH_PER_KWH


class MigoFlowSetpointSensor(MigoGatewayEntity, SensorEntity):
    """Heating water temperature requested from the boiler. Zero means none.

    Disabled by default: it costs one more request per refresh, which the
    coordinator only makes while this entity is enabled.
    """

    _attr_translation_key = "flow_setpoint"
    _attr_entity_registry_enabled_default = False
    # Diagnostic, so that dashboards do not average it into the room the gateway is in
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: MigoDataUpdateCoordinator, device_id: str) -> None:
        """Initialize the requested flow temperature sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = generate_unique_id("flow_setpoint", device_id)

    @property
    @override
    def native_value(self) -> float | None:
        """Return the newest request, or None when it is old or missing."""
        return self.coordinator.flow_setpoint.get(self._device_id)


class MigoBoilerRuntimeSensor(MigoGatewayEntity, SensorEntity):
    """MiGO daily boiler runtime sensor.

    Reports the daily boiler runtime in seconds. Deliberately NOT eligible for the
    Energy dashboard, and it cannot be made so: that dashboard needs a gas source
    with device_class gas (volume) or energy (kWh), and the API reports how long
    the boiler ran, not how much gas it burned. Users convert runtime to energy
    with a template sensor; see the README.

    total_increasing is still correct here: it gives long-term statistics and
    handles the daily reset.
    The boiler is connected to the gateway, so this sensor belongs to the Gateway device.
    Data is retrieved using the getmeasure API with device_id and module_id.
    """

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_translation_key = "daily_boiler_runtime"
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
    ) -> None:
        """Initialize the boiler runtime sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = generate_unique_id("boiler_runtime", device_id)

    @property
    @override
    def native_value(self) -> float | None:
        """Return the daily boiler runtime in seconds.

        Typed float, not int: the value is unpacked straight out of a JSON array
        whose element type the API does not pin down.
        """
        # Consumption data is now indexed by device_id (gateway)
        consumption = self.coordinator.get_consumption(self._device_id)
        if consumption:
            return consumption.get("sum_boiler_on")
        return None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        consumption = self.coordinator.get_consumption(self._device_id)
        if consumption:
            return {
                "boiler_off_time": consumption.get("sum_boiler_off"),
                "measurement_timestamp": consumption.get("timestamp"),
            }
        return {}


class MigoBoilerModeSensor(MigoGatewayEntity, SensorEntity):
    """MiGO boiler quick-action mode (Normal / DHW only / Frost guard).

    MiGo does not return this as a single field: it is derived from the
    home's `therm_mode` and its rooms' `therm_setpoint_mode`, see
    `helpers.derive_boiler_mode`. Independent of the Away preset, which the
    app lets you combine with any of these three.
    """

    _attr_translation_key = "boiler_mode"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [BOILER_MODE_NORMAL, BOILER_MODE_DHW_ONLY, BOILER_MODE_FROST_GUARD]
    # No _attr_icon here deliberately: a static icon set in code always wins
    # over icons.json, including its per-state "state" mapping - this sensor
    # gets a distinct icon per option (Normal/DHW only/Frost guard) from
    # icons.json instead, which a fixed mdi:radiator would have blocked.

    def __init__(
        self,
        coordinator: MigoDataUpdateCoordinator,
        device_id: str,
    ) -> None:
        """Initialize the boiler mode sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = generate_unique_id("boiler_mode", device_id)

    @property
    @override
    def native_value(self) -> str | None:
        """Return the current boiler mode."""
        home_id = self._device_data.get("home_id")
        if not home_id:
            return None
        home_data = self.coordinator.homes.get(home_id)
        if home_data is None:
            return None

        room_modes = [room.get("therm_setpoint_mode") for room in get_rooms_for_home(self.coordinator, home_id)]
        return derive_boiler_mode(home_data.get("therm_mode"), room_modes)


class MigoHeatingTypeSensor(MigoGatewayEntity, SensorEntity):
    """Kind of heating installed in the home.

    Read-only, like the hot water system below: both describe the equipment,
    and are set in the MiGo app when it is installed.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "heating_type"
    _attr_options = HEATING_TYPES

    def __init__(self, coordinator: MigoDataUpdateCoordinator, device_id: str) -> None:
        """Initialize the heating type sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = generate_unique_id("heating_type", device_id)

    @property
    @override
    def native_value(self) -> str | None:
        """Return the reported type, or None when MiGo itself says "unknown"."""
        heating_type = self.coordinator.homes.get(self._home_id, {}).get("therm_heating_type")
        return heating_type if heating_type in HEATING_TYPES else None


class MigoDHWSystemSensor(MigoGatewayEntity, SensorEntity):
    """Whether the boiler heats water on demand or in a tank."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "dhw_storage"
    _attr_options = DHW_CONTROLS

    def __init__(self, coordinator: MigoDataUpdateCoordinator, device_id: str) -> None:
        """Initialize the hot water system sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = generate_unique_id("dhw_storage", device_id)

    @property
    @override
    def native_value(self) -> str | None:
        """Return the system reported by the gateway."""
        dhw_control = self._device_data.get("dhw_control")
        return dhw_control if dhw_control in DHW_CONTROLS else None
