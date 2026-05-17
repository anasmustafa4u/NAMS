"""
tests/test_backup.py
====================
Unit tests for core/backup.py

Tests validate:
  - Successful backup creates a file with correct content
  - Validation rejects empty output
  - Validation rejects output too small
  - Validation rejects output missing Cisco markers
  - Change detection: first run is always False, second run detects change
  - Backup rotation deletes oldest files when limit exceeded
  - Auth / Timeout exceptions are captured in BackupResult
  - BackupResult fields are correctly populated on success
"""

import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from core.backup import BackupManager, BackupResult, backup_all_devices
from core.inventory import InventoryDevice


# ---------------------------------------------------------------------------
# Sample data
# ---------------------------------------------------------------------------

VALID_CONFIG = (
    "!\n"
    "hostname R1\n"
    "!\n"
    "interface GigabitEthernet0/0\n"
    " ip address 192.168.1.1 255.255.255.0\n"
    " no shutdown\n"
    "!\n"
    "line vty 0 4\n"
    " login local\n"
    "!\n"
    "end\n"
)

EMPTY_CONFIG    = ""
TOO_SMALL_CONFIG = "!\n"   # Only 2 bytes — below MIN_VALID_BACKUP_BYTES
NO_MARKER_CONFIG = (
    "version 17.9\n"
    "hostname R1\n"
    "interface GigabitEthernet0/0\n"
    " ip address 192.168.1.1 255.255.255.0\n"
    " no shutdown\n"
    "line vty 0 4\n"
    " login local\n"
    " transport input ssh\n"
    "end\n"
    # Note: no '!' separator lines — this is what the validator must reject
)


def _make_device(device_id="R1", host="192.168.1.1") -> InventoryDevice:
    return InventoryDevice(
        {
            "id": device_id,
            "host": host,
            "username": "admin",
            "password": "cisco",
            "site": "TEST",
            "role": "router",
            "commands": ["show running-config"],
        },
        defaults={},
    )


# ---------------------------------------------------------------------------
# BackupManager unit tests
# ---------------------------------------------------------------------------

class TestBackupManagerValidation:
    """Tests for the _validate_config method."""

    def setup_method(self):
        """Patch BACKUPS_ROOT so tests write to tmp, not the real project."""
        self._patcher = patch("core.backup.BACKUPS_ROOT", Path("/tmp/nams_test_backups"))
        self._patcher.start()

    def teardown_method(self):
        self._patcher.stop()

    def _make_manager(self) -> BackupManager:
        return BackupManager(_make_device())

    def test_valid_config_passes(self):
        """Well-formed config should not raise."""
        mgr = self._make_manager()
        mgr._validate_config(VALID_CONFIG)  # Should not raise

    def test_empty_config_raises(self):
        """Empty string must be rejected."""
        mgr = self._make_manager()
        with pytest.raises(ValueError, match="EMPTY"):
            mgr._validate_config(EMPTY_CONFIG)

    def test_too_small_config_raises(self):
        """Output under the byte threshold must be rejected."""
        mgr = self._make_manager()
        with pytest.raises(ValueError, match="too small"):
            mgr._validate_config(TOO_SMALL_CONFIG)

    def test_no_cisco_marker_raises(self):
        """Output without '!' Cisco marker lines must be rejected."""
        mgr = self._make_manager()
        with pytest.raises(ValueError, match="Cisco"):
            mgr._validate_config(NO_MARKER_CONFIG)


class TestBackupManagerChangeDetection:
    """Tests for config change detection between runs."""

    def test_first_run_not_changed(self, tmp_path):
        """First backup for a device should never be flagged as changed."""
        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            mgr = BackupManager(_make_device())
            changed = mgr._detect_change("abc123")
        assert changed is False

    def test_same_checksum_not_changed(self, tmp_path):
        """Second run with identical checksum → not changed."""
        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            mgr = BackupManager(_make_device())
            mgr._detect_change("abc123")   # First run
            changed = mgr._detect_change("abc123")  # Second run, same hash
        assert changed is False

    def test_different_checksum_is_changed(self, tmp_path):
        """Second run with different checksum → changed."""
        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            mgr = BackupManager(_make_device())
            mgr._detect_change("abc123")         # First run
            changed = mgr._detect_change("xyz999")  # Different hash
        assert changed is True


class TestBackupManagerRotation:
    """Tests for the backup file rotation logic."""

    def test_rotation_removes_oldest(self, tmp_path):
        """When MAX_BACKUPS_PER_DEVICE=3 and 4 files exist, oldest is deleted."""
        with patch("core.backup.BACKUPS_ROOT", tmp_path), \
             patch("core.backup.MAX_BACKUPS_PER_DEVICE", 3):
            mgr = BackupManager(_make_device())
            # Create 4 dummy backup files
            for i in range(4):
                f = mgr._device_backup_dir / f"R1_2026050{i}_running-config.txt"
                f.write_text("dummy")

            mgr._rotate_backups()

            remaining = list(mgr._device_backup_dir.glob("*.txt"))
            assert len(remaining) == 3


class TestBackupManagerRun:
    """End-to-end BackupManager.run() tests with mocked SSH."""

    @patch("core.backup.DeviceConnector")
    def test_successful_backup(self, mock_connector, tmp_path):
        """Full happy-path backup should return success=True with valid fields."""
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = VALID_CONFIG
        mock_connector.return_value = mock_conn

        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            result = BackupManager(_make_device()).run()

        assert result.success is True
        assert result.backup_size_kb > 0
        assert result.checksum != ""
        assert Path(result.backup_path).exists()

    @patch("core.backup.DeviceConnector")
    def test_auth_failure_captured(self, mock_connector, tmp_path):
        """AuthenticationException → error_type='AUTH', success=False."""
        from netmiko.exceptions import AuthenticationException
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=AuthenticationException("bad creds"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn

        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            result = BackupManager(_make_device()).run()

        assert result.success is False
        assert result.error_type == "AUTH"

    @patch("core.backup.DeviceConnector")
    def test_timeout_failure_captured(self, mock_connector, tmp_path):
        """NetmikoTimeoutException → error_type='TIMEOUT', success=False."""
        from netmiko.exceptions import NetmikoTimeoutException
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=NetmikoTimeoutException("timeout"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn

        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            result = BackupManager(_make_device()).run()

        assert result.success is False
        assert result.error_type == "TIMEOUT"

    @patch("core.backup.DeviceConnector")
    def test_backup_file_has_header(self, mock_connector, tmp_path):
        """Saved backup file must contain the NAMS header block."""
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = VALID_CONFIG
        mock_connector.return_value = mock_conn

        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            result = BackupManager(_make_device()).run()

        content = Path(result.backup_path).read_text()
        assert "NAMS Automated Configuration Backup" in content
        assert "192.168.1.1" in content

    @patch("core.backup.DeviceConnector")
    def test_parallel_backup_all_devices(self, mock_connector, tmp_path):
        """backup_all_devices() should return one result per device."""
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = VALID_CONFIG
        mock_connector.return_value = mock_conn

        devices = [_make_device("R1", "192.168.1.1"), _make_device("R2", "192.168.2.1")]

        with patch("core.backup.BACKUPS_ROOT", tmp_path):
            results = backup_all_devices(devices, max_workers=2)

        assert len(results) == 2
        assert all(r.success for r in results)
