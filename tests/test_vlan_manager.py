"""
tests/test_vlan_manager.py — Unit tests for core/vlan_manager.py
"""
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from core.vlan_manager import (
    VlanDefinition, PortConfig, VlanConfig, SwitchVlanConfig,
    load_vlan_config, build_vlan_commands, build_port_commands,
    parse_vlan_brief, VlanManager, configure_vlans_on_all_switches,
    _validate_vlan_definition, _validate_port_config,
)
from core.inventory import InventoryDevice


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

VALID_VLAN_JSON = {
    "vlans": [
        {"id": 10, "name": "MANAGEMENT", "description": "Mgmt"},
        {"id": 20, "name": "USERS",      "description": "Users"},
    ],
    "switches": [
        {
            "device_id": "SW1",
            "description": "Test switch",
            "ports": [
                {"interface": "GigabitEthernet0/1", "mode": "access", "vlan": 20},
                {"interface": "GigabitEthernet0/2", "mode": "trunk",
                 "allowed_vlans": [10, 20], "native_vlan": 10},
            ],
        }
    ],
}

SHOW_VLAN_BRIEF = (
    "VLAN Name                             Status    Ports\n"
    "---- -------------------------------- --------- ------\n"
    "1    default                          active    Gi0/0\n"
    "10   MANAGEMENT                       active    \n"
    "20   USERS                            active    Gi0/1\n"
    "1002 fddi-default                     act/unsup \n"
)


@pytest.fixture
def vlan_json_file(tmp_path) -> Path:
    f = tmp_path / "vlan_config.json"
    f.write_text(json.dumps(VALID_VLAN_JSON))
    return f


def _make_device(device_id="SW1") -> InventoryDevice:
    return InventoryDevice(
        {"id": device_id, "host": "192.168.1.10", "username": "admin",
         "password": "cisco", "site": "HQ", "role": "switch"},
        defaults={},
    )


# ---------------------------------------------------------------------------
# Validation tests
# ---------------------------------------------------------------------------

class TestVlanValidation:
    def test_valid_vlan_passes(self):
        _validate_vlan_definition(VlanDefinition(id=10, name="USERS"))

    def test_vlan_id_too_low(self):
        with pytest.raises(ValueError, match="out of range"):
            _validate_vlan_definition(VlanDefinition(id=1, name="TEST"))

    def test_reserved_vlan(self):
        with pytest.raises(ValueError, match="reserved"):
            _validate_vlan_definition(VlanDefinition(id=1002, name="TEST"))

    def test_vlan_name_too_long(self):
        with pytest.raises(ValueError, match="invalid"):
            _validate_vlan_definition(VlanDefinition(id=10, name="A" * 33))

    def test_vlan_name_special_chars(self):
        with pytest.raises(ValueError, match="invalid"):
            _validate_vlan_definition(VlanDefinition(id=10, name="MY VLAN"))

    def test_access_port_missing_vlan(self):
        with pytest.raises(ValueError, match="must specify 'vlan'"):
            _validate_port_config(
                PortConfig(interface="Gi0/1", mode="access"),
                known_vlan_ids={10, 20}
            )

    def test_access_port_undefined_vlan(self):
        with pytest.raises(ValueError, match="not defined"):
            _validate_port_config(
                PortConfig(interface="Gi0/1", mode="access", vlan=99),
                known_vlan_ids={10, 20}
            )

    def test_trunk_port_empty_allowed_vlans(self):
        with pytest.raises(ValueError, match="must specify 'allowed_vlans'"):
            _validate_port_config(
                PortConfig(interface="Gi0/5", mode="trunk", allowed_vlans=[]),
                known_vlan_ids={10, 20}
            )

    def test_invalid_mode(self):
        with pytest.raises(ValueError, match="mode must be"):
            _validate_port_config(
                PortConfig(interface="Gi0/1", mode="hybrid"),
                known_vlan_ids={10}
            )


# ---------------------------------------------------------------------------
# Command builder tests
# ---------------------------------------------------------------------------

class TestCommandBuilders:
    def test_vlan_commands_length(self):
        vlans = [VlanDefinition(10, "MGMT"), VlanDefinition(20, "USERS")]
        cmds = build_vlan_commands(vlans)
        # 2 lines per VLAN: "vlan <id>" + " name <name>"
        assert len(cmds) == 4

    def test_vlan_commands_content(self):
        cmds = build_vlan_commands([VlanDefinition(10, "MANAGEMENT")])
        assert "vlan 10" in cmds
        assert " name MANAGEMENT" in cmds

    def test_access_port_commands(self):
        ports = [PortConfig(interface="GigabitEthernet0/1", mode="access", vlan=20)]
        cmds = build_port_commands(ports)
        assert "interface GigabitEthernet0/1" in cmds
        assert " switchport mode access" in cmds
        assert " switchport access vlan 20" in cmds
        assert " no shutdown" in cmds

    def test_trunk_port_commands(self):
        ports = [PortConfig(
            interface="GigabitEthernet0/5", mode="trunk",
            allowed_vlans=[10, 20, 30], native_vlan=99
        )]
        cmds = build_port_commands(ports)
        assert " switchport mode trunk" in cmds
        assert " switchport trunk allowed vlan 10,20,30" in cmds
        assert " switchport trunk native vlan 99" in cmds

    def test_description_in_commands(self):
        ports = [PortConfig(
            interface="Gi0/1", mode="access", vlan=20,
            description="PC-01 workstation"
        )]
        cmds = build_port_commands(ports)
        assert " description PC-01 workstation" in cmds

    def test_trunk_allowed_vlans_sorted(self):
        """Allowed VLANs should be in sorted numeric order in the command."""
        ports = [PortConfig(
            interface="Gi0/5", mode="trunk", allowed_vlans=[30, 10, 20]
        )]
        cmds = build_port_commands(ports)
        trunk_cmd = next(c for c in cmds if "allowed vlan" in c)
        assert "10,20,30" in trunk_cmd


# ---------------------------------------------------------------------------
# Parser tests
# ---------------------------------------------------------------------------

class TestParseVlanBrief:
    def test_parses_active_vlans(self):
        ids = parse_vlan_brief(SHOW_VLAN_BRIEF)
        assert 10 in ids
        assert 20 in ids

    def test_skips_unsupported_vlans(self):
        ids = parse_vlan_brief(SHOW_VLAN_BRIEF)
        assert 1002 not in ids   # act/unsup reserved VLANs excluded

    def test_empty_output_returns_empty(self):
        assert parse_vlan_brief("") == []


# ---------------------------------------------------------------------------
# load_vlan_config tests
# ---------------------------------------------------------------------------

class TestLoadVlanConfig:
    def test_loads_valid_file(self, vlan_json_file):
        cfg = load_vlan_config(vlan_json_file)
        assert len(cfg.vlans) == 2
        assert "SW1" in cfg.switches

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_vlan_config(tmp_path / "missing.json")

    def test_invalid_vlan_id_raises(self, tmp_path):
        bad = {**VALID_VLAN_JSON, "vlans": [{"id": 1, "name": "DEFAULT"}]}
        f = tmp_path / "bad.json"
        f.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            load_vlan_config(f)


# ---------------------------------------------------------------------------
# VlanManager end-to-end tests
# ---------------------------------------------------------------------------

class TestVlanManager:
    @patch("core.vlan_manager.DeviceConnector")
    @patch("core.vlan_manager.OutputWriter")
    def test_successful_run(self, mock_writer, mock_connector, tmp_path, vlan_json_file):
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = SHOW_VLAN_BRIEF
        mock_conn.send_config_set.return_value = "[OK]"
        mock_connector.return_value = mock_conn

        mock_w = MagicMock()
        mock_w.save.return_value = tmp_path / "out.txt"
        mock_writer.return_value = mock_w

        cfg = load_vlan_config(vlan_json_file)
        result = VlanManager(_make_device("SW1"), cfg).run()

        assert result.success is True
        assert 10 in result.vlans_verified
        assert 20 in result.vlans_verified

    def test_dry_run_does_not_connect(self, vlan_json_file):
        """dry_run=True must not create any SSH connection."""
        cfg = load_vlan_config(vlan_json_file)
        with patch("core.vlan_manager.DeviceConnector") as mock_dc:
            result = VlanManager(_make_device("SW1"), cfg, dry_run=True).run()
        mock_dc.assert_not_called()
        assert result.success is True
        assert result.dry_run is True

    def test_device_not_in_config_fails(self, vlan_json_file):
        """Device without a vlan_config entry should get VALIDATE error."""
        cfg = load_vlan_config(vlan_json_file)
        result = VlanManager(_make_device("ROUTER1"), cfg).run()
        assert result.success is False
        assert result.error_type == "VALIDATE"

    @patch("core.vlan_manager.DeviceConnector")
    @patch("core.vlan_manager.OutputWriter")
    def test_auth_failure_captured(self, mock_writer, mock_connector, vlan_json_file):
        from netmiko.exceptions import AuthenticationException
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=AuthenticationException("bad"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn
        mock_writer.return_value = MagicMock()

        cfg = load_vlan_config(vlan_json_file)
        result = VlanManager(_make_device("SW1"), cfg).run()
        assert result.success is False
        assert result.error_type == "AUTH"

    @patch("core.vlan_manager.DeviceConnector")
    @patch("core.vlan_manager.OutputWriter")
    def test_parallel_runner(self, mock_writer, mock_connector, vlan_json_file):
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = SHOW_VLAN_BRIEF
        mock_conn.send_config_set.return_value = "[OK]"
        mock_connector.return_value = mock_conn
        mock_writer.return_value = MagicMock(save=MagicMock(return_value=Path("/tmp/x")))

        cfg = load_vlan_config(vlan_json_file)
        devices = [_make_device("SW1"), _make_device("ROUTER1")]
        results = configure_vlans_on_all_switches(devices, cfg, max_workers=2)

        # SW1 is in config, ROUTER1 is not → only SW1 should be in results
        assert len(results) == 1
        assert results[0].device_id == "SW1"
