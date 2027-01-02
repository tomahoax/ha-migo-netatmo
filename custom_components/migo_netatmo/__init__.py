"""The MiGo (Netatmo) integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_platform_entity_service
from homeassistant.helpers.typing import ConfigType

from .api import MigoApi, MigoApiError, MigoAuthError
from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_USER_PREFIX,
    DEVICE_TYPE_GATEWAY,
    DOMAIN,
    FEATURE_WEEKLY_SCHEDULE,
)
from .coordinator import MigoDataUpdateCoordinator
from .helpers import get_devices_by_type

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.CLIMATE,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class MigoData:
    """Runtime data for the MiGO integration."""

    api: MigoApi
    coordinator: MigoDataUpdateCoordinator


MigoConfigEntry = ConfigEntry[MigoData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions once, independently of the number of configured accounts."""
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        "get_weekly_schedule",
        entity_domain=Platform.SELECT,
        schema={},
        func="async_get_weekly_schedule",
        required_features=[FEATURE_WEEKLY_SCHEDULE],
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MigoConfigEntry) -> bool:
    """Set up MiGO from a config entry."""
    session = async_get_clientsession(hass)

    api = MigoApi(
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        session=session,
        client_id=entry.data.get(CONF_CLIENT_ID),
        client_secret=entry.data.get(CONF_CLIENT_SECRET),
        user_prefix=entry.data.get(CONF_USER_PREFIX),
    )

    try:
        await api.authenticate()
    except MigoAuthError as err:
        raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
    except MigoApiError as err:
        raise ConfigEntryNotReady(f"Error connecting to API: {err}") from err

    coordinator = MigoDataUpdateCoordinator(hass, api, entry)

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = MigoData(api=api, coordinator=coordinator)

    # Register each gateway device up front, before platforms are forwarded.
    # Home Assistant forwards all platforms concurrently
    # (async_forward_entry_setups), so without this a thermostat/room-owning
    # entity's device_info (which links to its parent gateway via
    # `via_device_id`, looking the gateway up in the device registry - see
    # entity_device_info._resolve_via_device_id) could run before any
    # gateway-owning platform has registered the gateway device, silently
    # omitting the parent link for that session (the lookup returns None
    # rather than raising, so nothing breaks - the link is just missing
    # until the next reload). This avoids that race entirely instead of
    # relying on it. The gateway platform's own entities still register the
    # full DeviceInfo (name, model, connections, ...) afterwards - the
    # registry merges it into this same device, matched by identifiers.
    device_registry = dr.async_get(hass)
    for gateway_id in get_devices_by_type(coordinator, DEVICE_TYPE_GATEWAY):
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, gateway_id)},
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _register_stale_device_removal(hass, entry, coordinator)

    # Options changes reload the entry automatically via OptionsFlowWithReload

    return True


def _register_stale_device_removal(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    coordinator: MigoDataUpdateCoordinator,
) -> None:
    """Drop devices the API has stopped reporting, on every successful refresh.

    Satisfies the "stale-devices" quality-scale rule the way it prefers: the
    homesdata response is a full snapshot of the account, so a device that
    disappears from it is genuinely gone and can be removed without asking the
    user. async_remove_config_entry_device is kept as well, for the case of a
    device the API still reports but the user no longer wants.

    This lives here rather than in the coordinator on purpose: a coordinator
    should not be mutating the device registry mid-fetch. A listener runs only
    after a refresh the coordinator already considered successful.
    """

    @callback
    def _remove_stale_devices() -> None:
        # Guards against deleting everything on a bad refresh. The coordinator
        # publishes homes/rooms/devices only once a refresh fully succeeded, so
        # a failed refresh keeps the previous data; these checks stay as defence
        # in depth (e.g. a first refresh that failed leaves the stores empty).
        if not coordinator.last_update_success:
            return
        known_ids = set(coordinator.devices) | set(coordinator.homes)
        if not known_ids:
            return

        device_registry = dr.async_get(hass)
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
            if any(domain == DOMAIN and identifier in known_ids for domain, identifier in device.identifiers):
                continue
            _LOGGER.debug(
                "Removing device %s (%s): no longer reported by the API",
                device.name,
                device.identifiers,
            )
            device_registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)

    # Run once now: the first refresh happened before this listener existed, so
    # devices that vanished while the entry was unloaded would otherwise linger
    # until the next polling cycle.
    _remove_stale_devices()
    entry.async_on_unload(coordinator.async_add_listener(_remove_stale_devices))


async def async_unload_entry(hass: HomeAssistant, entry: MigoConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # The API object stays reachable through entry.runtime_data after unload,
        # holding a live password and both tokens. Hygiene, not a vulnerability.
        entry.runtime_data.api.clear_credentials()
    return unloaded


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: MigoConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Allow removing a device that the API no longer reports."""
    coordinator = entry.runtime_data.coordinator

    # Refuse while the caches cannot be trusted. The coordinator keeps the
    # previous data when a refresh fails, but the stores are empty if no refresh
    # ever succeeded. Without this guard, every device would look unreported
    # then, and a user could delete a live one.
    if not coordinator.last_update_success or not (coordinator.devices or coordinator.homes):
        return False

    known_ids = set(coordinator.devices) | set(coordinator.homes)
    return not any(domain == DOMAIN and identifier in known_ids for domain, identifier in device_entry.identifiers)
