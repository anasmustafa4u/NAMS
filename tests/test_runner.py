"""
tests/test_runner.py
====================
Unit tests for core/runner.py

Tests validate:
  - Successful multi-device execution produces DeviceResult objects
  - Failed devices are captured without crashing the run
  - Parallel execution returns results for ALL devices
  - Correct error_type categorization per exception
"""

import pytest
from unittest.mock import patch, MagicMock

from core.runner import run_all_devices, DeviceResult
from core.inventory import InventoryDevice


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_device(device_id: str, host: str) -> InventoryDevice:
    """Create a minimal InventoryDevice for testing."""
    raw = {
        "id": device_id,
        "host": host,
        "username": "admin",
        "password": "cisco",
        "site": "TEST",
        "role": "router",
        "commands": ["show ip interface brief", "show version"],
    }
    return InventoryDevice(raw, defaults={})


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestRunAllDevices:

    @patch("core.runner.DeviceConnector")
    @patch("core.runner.OutputWriter")
    def test_successful_run_returns_results(self, mock_writer, mock_connector):
        """All devices should produce a DeviceResult with success=True."""
        # Setup mock SSH connection
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.return_value = "GigabitEthernet0/0  up  up"
        mock_connector.return_value = mock_conn

        # Setup mock writer
        mock_writer_instance = MagicMock()
        mock_writer_instance.save.return_value = "/fake/path/output.txt"
        mock_writer.return_value = mock_writer_instance

        devices = [_make_device("R1", "192.168.1.1"), _make_device("R2", "192.168.2.1")]
        results = run_all_devices(devices, max_workers=2)

        assert len(results) == 2
        assert all(r.success for r in results)
        assert all(r.commands_run == 2 for r in results)

    def test_empty_device_list_returns_empty(self):
        """Empty input should return empty output gracefully."""
        results = run_all_devices([], max_workers=5)
        assert results == []

    @patch("core.runner.DeviceConnector")
    @patch("core.runner.OutputWriter")
    def test_auth_failure_captured(self, mock_writer, mock_connector):
        """AuthenticationException should set error_type='AUTH' and success=False."""
        from netmiko.exceptions import AuthenticationException

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=AuthenticationException("Bad creds"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn
        mock_writer.return_value = MagicMock()

        devices = [_make_device("R_BAD", "10.0.0.99")]
        results = run_all_devices(devices)

        assert len(results) == 1
        assert results[0].success is False
        assert results[0].error_type == "AUTH"

    @patch("core.runner.DeviceConnector")
    @patch("core.runner.OutputWriter")
    def test_timeout_failure_captured(self, mock_writer, mock_connector):
        """NetmikoTimeoutException should set error_type='TIMEOUT'."""
        from netmiko.exceptions import NetmikoTimeoutException

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=NetmikoTimeoutException("Timeout"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn
        mock_writer.return_value = MagicMock()

        devices = [_make_device("R_SLOW", "10.0.0.100")]
        results = run_all_devices(devices)

        assert results[0].error_type == "TIMEOUT"
        assert results[0].success is False

    @patch("core.runner.DeviceConnector")
    @patch("core.runner.OutputWriter")
    def test_one_failure_does_not_stop_others(self, mock_writer, mock_connector):
        """A failure on one device must not affect results for other devices."""
        from netmiko.exceptions import AuthenticationException

        call_count = {"n": 0}

        def side_effect(*args, **kwargs):
            call_count["n"] += 1
            mock = MagicMock()
            if call_count["n"] == 1:
                # First device: fail
                mock.__enter__ = MagicMock(side_effect=AuthenticationException("fail"))
            else:
                # Second device: succeed
                inner = MagicMock()
                inner.send_command.return_value = "ok"
                mock.__enter__ = MagicMock(return_value=inner)
            mock.__exit__ = MagicMock(return_value=False)
            return mock

        mock_connector.side_effect = side_effect
        mock_writer_instance = MagicMock()
        mock_writer_instance.save.return_value = "/fake/path.txt"
        mock_writer.return_value = mock_writer_instance

        devices = [_make_device("FAIL", "10.0.0.1"), _make_device("OK", "10.0.0.2")]
        results = run_all_devices(devices, max_workers=2)

        assert len(results) == 2
        successes = [r for r in results if r.success]
        failures  = [r for r in results if not r.success]
        assert len(successes) == 1
        assert len(failures)  == 1
