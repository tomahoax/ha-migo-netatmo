"""Tests for entity.py/entity_device_info.py's device-info helpers."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

from custom_components.migo_netatmo.entity import (
    MigoDeviceEntity,
    MigoHomeEntity,
    MigoRoomEntity,
    MigoThermostatEntity,
    MigoThermostatHomeEntity,
)
from custom_components.migo_netatmo.entity_device_info import (
    _entity_config_entry_id,
    _resolve_via_device_id,
    build_gateway_device_info,
    build_thermostat_device_info,
)

# mock_coordinator fixture lives in conftest.py, shared across test modules.


def _fields(info) -> dict:
    """DeviceInfo as a dict: a dataclass on HA >= 2026.12, a TypedDict before."""
    return info.as_dict() if hasattr(info, "as_dict") else dict(info)


class TestResolveViaDeviceId:
    """Tests for _resolve_via_device_id.

    Regression guard: `via_device` (the identifiers-tuple form) has been
    removed from `DeviceInfo` entirely as of the versions this integration
    now targets - see `entity_device_info.py`'s module docstring for the
    full back-and-forth history. All four `device_info` properties that
    link to a parent gateway now resolve `via_device_id` through this
    function instead.

    Uses `async_get_device_by_identifier` (config-entry-scoped), not
    `async_get_device` - the latter is ambiguous across config entries and
    is itself deprecated.
    """

    def test_none_when_hass_not_set(self):
        """No hass yet (as in every device_info test in this file, none of which set it)."""
        assert _resolve_via_device_id(None, "entry_1", "gateway_001") is None

    def test_none_when_config_entry_id_not_set(self):
        """No platform/config entry yet either - same "not fully added" case."""
        hass = MagicMock()
        assert _resolve_via_device_id(hass, None, "gateway_001") is None

    def test_none_when_gateway_not_registered(self):
        """The gateway device hasn't been registered yet - omit rather than raise."""
        hass = MagicMock()
        with patch("custom_components.migo_netatmo.entity_device_info.dr.async_get") as mock_async_get:
            mock_async_get.return_value.async_get_device_by_identifier.return_value = None
            assert _resolve_via_device_id(hass, "entry_1", "gateway_001") is None

    def test_returns_registry_device_id_when_found(self):
        """Resolves to the registry's own internal device_id, not the identifiers tuple."""
        hass = MagicMock()
        with patch("custom_components.migo_netatmo.entity_device_info.dr.async_get") as mock_async_get:
            mock_async_get.return_value.async_get_device_by_identifier.return_value = MagicMock(
                id="internal_device_id_123"
            )
            result = _resolve_via_device_id(hass, "entry_1", "gateway_001")

        assert result == "internal_device_id_123"
        mock_async_get.return_value.async_get_device_by_identifier.assert_called_once_with(
            ("migo_netatmo", "gateway_001"), "entry_1"
        )


class TestEntityConfigEntryId:
    """Tests for _entity_config_entry_id."""

    def test_none_when_platform_not_set(self):
        """Matches every other test's entity construction - no platform, no crash."""
        entity = MagicMock(spec=[])
        assert _entity_config_entry_id(entity) is None

    def test_none_when_platform_has_no_config_entry(self):
        entity = MagicMock()
        entity.platform.config_entry = None
        assert _entity_config_entry_id(entity) is None

    def test_returns_platform_config_entry_id(self):
        entity = MagicMock()
        entity.platform.config_entry.entry_id = "entry_123"
        assert _entity_config_entry_id(entity) == "entry_123"


class TestThermostatEntityDeviceInfo:
    """Tests for MigoThermostatEntity.device_info's via_device_id linkage."""

    def test_omits_via_device_id_without_hass(self, mock_coordinator):
        """No hass set (matches every other test's entity construction) - no crash, just omitted."""
        mock_coordinator.devices["module_789"]["bridge"] = "gateway_001"
        entity = MigoThermostatEntity(mock_coordinator, "module_789")
        info = entity.device_info
        assert "via_device_id" not in _fields(info)

    def test_sets_via_device_id_when_gateway_registered(self, mock_coordinator):
        """Links to the parent gateway's registry device_id when it can be resolved."""
        mock_coordinator.devices["module_789"]["bridge"] = "gateway_001"
        entity = MigoThermostatEntity(mock_coordinator, "module_789")
        entity.hass = MagicMock()
        entity.platform = MagicMock()
        entity.platform.config_entry.entry_id = "entry_1"

        with patch("custom_components.migo_netatmo.entity_device_info.dr.async_get") as mock_async_get:
            mock_async_get.return_value.async_get_device_by_identifier.return_value = MagicMock(
                id="internal_gateway_id"
            )
            info = entity.device_info

        assert _fields(info)["via_device_id"] == "internal_gateway_id"


class TestDeviceInfoNoDictAccess:
    """Regression: builders must not trigger HA's dict-style DeviceInfo deprecation."""

    def test_gateway(self, mock_coordinator, caplog):
        mock_coordinator.devices["aa:bb:cc:dd:ee:ff"] = {
            "firmware_revision": 42,
            "hardware_version": 3,
            "oem_serial": "SN1",
        }
        with caplog.at_level(logging.DEBUG):
            info = build_gateway_device_info(mock_coordinator, "aa:bb:cc:dd:ee:ff", "home_123")
        fields = _fields(info)
        assert fields["connections"] == {("mac", "aa:bb:cc:dd:ee:ff")}
        assert fields["sw_version"] == "42"
        assert fields["hw_version"] == "3"
        assert fields["serial_number"] == "SN1"
        assert "device infos are dataclasses" not in caplog.text

    def test_thermostat(self, mock_coordinator, caplog):
        mock_coordinator.devices["aa:bb:cc:dd:ee:01"] = {"firmware_revision": 7, "bridge": "gateway_001"}
        with (
            caplog.at_level(logging.DEBUG),
            patch("custom_components.migo_netatmo.entity_device_info._resolve_via_device_id", return_value="gw_id"),
        ):
            info = build_thermostat_device_info(mock_coordinator, "aa:bb:cc:dd:ee:01", "home_123")
        fields = _fields(info)
        assert fields["connections"] == {("mac", "aa:bb:cc:dd:ee:01")}
        assert fields["via_device_id"] == "gw_id"
        assert fields["sw_version"] == "7"
        assert "device infos are dataclasses" not in caplog.text


class TestAvailabilityWhenVanished:
    """An entity whose room/device/home left the coordinator data is unavailable."""

    @staticmethod
    def _coordinator(mock_coordinator: MagicMock) -> MagicMock:
        mock_coordinator.last_update_success = True
        return mock_coordinator

    def test_room_entity(self, mock_coordinator: MagicMock) -> None:
        coordinator = self._coordinator(mock_coordinator)
        entity = MigoRoomEntity(coordinator, "room_456")
        assert entity.available
        saved = coordinator.rooms.pop("room_456")
        assert not entity.available
        # Checked before _ignore_reachable: a vanished room is not "unreachable".
        entity._ignore_reachable = True
        assert not entity.available
        coordinator.rooms["room_456"] = saved
        assert entity.available

    def test_device_entity(self, mock_coordinator: MagicMock) -> None:
        coordinator = self._coordinator(mock_coordinator)
        entity = MigoDeviceEntity(coordinator, "module_789")
        assert entity.available
        saved = coordinator.devices.pop("module_789")
        assert not entity.available
        entity._ignore_reachable = True
        assert not entity.available
        coordinator.devices["module_789"] = saved
        assert entity.available

    def test_home_entities(self, mock_coordinator: MagicMock) -> None:
        coordinator = self._coordinator(mock_coordinator)
        for cls in (MigoHomeEntity, MigoThermostatHomeEntity):
            entity = cls(coordinator, "home_123")
            assert entity.available
            saved = coordinator.homes.pop("home_123")
            assert not entity.available
            coordinator.homes["home_123"] = saved
            assert entity.available
