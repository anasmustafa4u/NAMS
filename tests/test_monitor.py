"""
tests/test_monitor.py — Unit tests for core/monitor.py
"""
import pytest
from unittest.mock import patch, MagicMock

from core.monitor import (
    parse_uptime, parse_cpu, parse_memory,
    MonitorManager, MonitorResult, monitor_all_devices
)
from core.inventory import InventoryDevice

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SHOW_VERSION = """
Cisco IOS Software, IOSv Software (VIOS-ADVENTERPRISEK9-M), Version 15.9(3)M2, RELEASE SOFTWARE (fc1)
router uptime is 2 weeks, 3 days, 14 hours, 3 minutes
System returned to ROM by reload
"""

SHOW_CPU = """
CPU utilization for five seconds: 12%/4%; one minute: 15%; five minutes: 82%
 PID Runtime(ms)     Invoked      uSecs   5Sec   1Min   5Min TTY Process
   1           0           2          0  0.00%  0.00%  0.00%   0 Chunk Manager
"""

SHOW_MEMORY = """
                Head    Total(b)     Used(b)     Free(b)   Lowest(b)  Largest(b)
Processor   662C1000   300000000   240000000    60000000   230000000   235000000
      I/O   7D9A4000    39714000     9102000    30612000    29000000    30000000
"""

def _make_device(device_id="R1") -> InventoryDevice:
    return InventoryDevice(
        {"id": device_id, "host": "192.168.1.1", "username": "admin",
         "password": "cisco", "site": "HQ", "role": "router"},
        defaults={},
    )


# ---------------------------------------------------------------------------
# Parser Tests
# ---------------------------------------------------------------------------
def test_parse_uptime():
    assert parse_uptime(SHOW_VERSION) == "2 weeks, 3 days, 14 hours, 3 minutes"
    assert parse_uptime("No uptime string here") == "Unknown"

def test_parse_cpu():
    assert parse_cpu(SHOW_CPU) == 82.0
    assert parse_cpu("Invalid output") == -1.0

def test_parse_memory():
    # 240000000 / 300000000 = 80.0%
    assert parse_memory(SHOW_MEMORY) == 80.0
    assert parse_memory("Invalid output") == -1.0


# ---------------------------------------------------------------------------
# Manager Tests
# ---------------------------------------------------------------------------
class TestMonitorManager:
    @patch("core.monitor.subprocess.run")
    def test_ping_success(self, mock_run):
        mock_run.return_value.returncode = 0
        mgr = MonitorManager(_make_device())
        mgr.is_mock = False
        assert mgr._ping() is True

    @patch("core.monitor.subprocess.run")
    def test_ping_failure(self, mock_run):
        mock_run.return_value.returncode = 1
        mgr = MonitorManager(_make_device())
        mgr.is_mock = False
        assert mgr._ping() is False

    @patch("core.monitor.DeviceConnector")
    def test_successful_run(self, mock_connector):
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.side_effect = [SHOW_VERSION, SHOW_CPU, SHOW_MEMORY]
        mock_connector.return_value = mock_conn

        mgr = MonitorManager(_make_device())
        mgr.is_mock = True  # bypass ping
        
        # Test with thresholds that won't trigger alerts
        with patch("core.monitor.CPU_THRESH_PERCENT", 90.0), \
             patch("core.monitor.MEM_THRESH_PERCENT", 90.0):
            result = mgr.run()

        assert result.reachable is True
        assert result.ssh_success is True
        assert result.is_healthy is True
        assert result.cpu_percent == 82.0
        assert result.mem_percent == 80.0
        assert len(result.alerts) == 0

    @patch("core.monitor.DeviceConnector")
    def test_threshold_alerts(self, mock_connector):
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.send_command.side_effect = [SHOW_VERSION, SHOW_CPU, SHOW_MEMORY]
        mock_connector.return_value = mock_conn

        mgr = MonitorManager(_make_device())
        mgr.is_mock = True
        
        # Test with strict thresholds that WILL trigger alerts
        with patch("core.monitor.CPU_THRESH_PERCENT", 50.0), \
             patch("core.monitor.MEM_THRESH_PERCENT", 50.0):
            result = mgr.run()

        assert result.is_healthy is False
        assert len(result.alerts) == 2
        assert any("CPU" in a.message for a in result.alerts)
        assert any("Memory" in a.message for a in result.alerts)

    @patch("core.monitor.MonitorManager._ping")
    def test_ping_failure_triggers_retry(self, mock_ping):
        # Ping fails 3 times
        mock_ping.side_effect = [False, False, False]
        mgr = MonitorManager(_make_device())
        
        with patch("core.monitor.MAX_RETRIES", 2), \
             patch("core.monitor.time.sleep") as mock_sleep:
            result = mgr.run()
            
        assert result.reachable is False
        assert result.retries_used == 2
        assert mock_sleep.call_count == 2
        assert result.error_type == "PING"
        assert len(result.alerts) == 1

    @patch("core.monitor.MonitorManager._ping")
    @patch("core.monitor.DeviceConnector")
    def test_auth_failure_no_retry(self, mock_connector, mock_ping):
        mock_ping.return_value = True
        from netmiko.exceptions import AuthenticationException
        
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(side_effect=AuthenticationException("bad"))
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_connector.return_value = mock_conn
        
        mgr = MonitorManager(_make_device())
        with patch("core.monitor.MAX_RETRIES", 2), \
             patch("core.monitor.time.sleep") as mock_sleep:
            result = mgr.run()

        assert result.ssh_success is False
        assert result.error_type == "AUTH"
        assert result.retries_used == 0  # No retry for Auth!
        assert mock_sleep.call_count == 0


def test_monitor_all_devices():
    devices = [_make_device("R1"), _make_device("R2")]
    
    with patch("core.monitor.MonitorManager.run") as mock_run:
        res1 = MonitorResult("R1", "R1", "host", "site", "role", reachable=True, ssh_success=True)
        res2 = MonitorResult("R2", "R2", "host", "site", "role", reachable=False, ssh_success=False)
        mock_run.side_effect = [res1, res2]
        
        results = monitor_all_devices(devices, max_workers=2)
        
    assert len(results) == 2
    assert any(r.device_id == "R1" and r.is_healthy for r in results)
    assert any(r.device_id == "R2" and not r.is_healthy for r in results)
