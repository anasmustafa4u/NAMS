"""
core/monitor.py
===============
Device Health and Reachability Monitoring Engine — NAMS Stage 5.

Responsibility
--------------
Manages the lifecycle of monitoring a single network device:
  1. Pre-flight check (Ping for reachability)
  2. Data Collection (SSH execution of show commands)
  3. Parsing (Extract metrics via RegEx)
  4. Threshold Evaluation (Compare against limits)
  5. Retry Logic (Fail gracefully on transient errors)

Why Monitoring Matters
----------------------
Networks are dynamic. A switch might be perfectly configured (Stage 4)
and backed up (Stage 3), but if its CPU spikes to 99% due to a routing
loop, the network is effectively down. Proactive monitoring detects
these conditions before users complain.

Polling and Intervals
---------------------
Enterprise systems typically poll devices every 1-5 minutes via SNMP or API.
For CLI-driven monitoring (what we're building here), we gather health
metrics by parsing `show` commands.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple

from netmiko.exceptions import AuthenticationException, NetmikoTimeoutException
from paramiko.ssh_exception import SSHException

from core.connector import DeviceConnector
from core.inventory import InventoryDevice, load_inventory
from core.logger import log
from config.settings import BASE_DIR

# --- Configuration & Thresholds ---
# In a real enterprise, these could be per-device in the inventory.
# For simplicity, we use global environment variables with defaults.
CPU_THRESH_PERCENT = float(os.getenv("CPU_THRESH_PERCENT", "80.0"))
MEM_THRESH_PERCENT = float(os.getenv("MEM_THRESH_PERCENT", "80.0"))
MAX_RETRIES        = int(os.getenv("MAX_RETRIES", "2"))
RETRY_DELAY_SEC    = int(os.getenv("RETRY_DELAY_SEC", "5"))


@dataclass
class Alert:
    """Represents a threshold violation or critical error."""
    severity: str    # CRITICAL, WARNING
    message: str


@dataclass
class MonitorResult:
    """Structured report of a single device's health status."""
    device_id:      str
    device_label:   str
    host:           str
    site:           str
    role:           str
    
    timestamp:      str = field(default_factory=lambda: datetime.now().isoformat())
    
    # Reachability
    reachable:      bool = False
    
    # SSH execution
    ssh_success:    bool = False
    
    # Metrics
    uptime_str:     str = "Unknown"
    cpu_percent:    float = -1.0
    mem_percent:    float = -1.0
    
    # Alerts and Errors
    alerts:         List[Alert] = field(default_factory=list)
    error:          str = ""
    error_type:     str = ""  # PING|AUTH|TIMEOUT|SSH|PARSE|UNKNOWN
    duration_sec:   float = 0.0
    retries_used:   int = 0

    @property
    def is_healthy(self) -> bool:
        """A device is completely healthy if it is reachable, SSH works, and there are no alerts."""
        return self.reachable and self.ssh_success and not self.alerts


# ---------------------------------------------------------------------------
# Metric Parsers
# ---------------------------------------------------------------------------
# Cisco outputs are unstructured text. We use regular expressions to
# extract the specific data points we need.

def parse_uptime(show_version_output: str) -> str:
    """
    Extracts uptime from `show version`.
    Example line: 'router uptime is 2 weeks, 3 days, 14 hours, 3 minutes'
    """
    match = re.search(r"uptime is (.+)", show_version_output)
    if match:
        return match.group(1).strip()
    return "Unknown"


def parse_cpu(show_cpu_output: str) -> float:
    """
    Extracts the 5-minute average CPU utilization.
    Example line: 'CPU utilization for five seconds: 12%/4%; one minute: 15%; five minutes: 11%'
    """
    match = re.search(r"five minutes: (\d+)%", show_cpu_output)
    if match:
        return float(match.group(1))
    return -1.0


def parse_memory(show_mem_output: str) -> float:
    """
    Calculates Processor memory utilization percentage.
    Example line: 'Processor   662C1000   301886400    64350000   237536400   ...'
    Columns: Pool, Head, Total(b), Used(b), Free(b)
    """
    for line in show_mem_output.splitlines():
        if line.strip().startswith("Processor"):
            parts = line.split()
            if len(parts) >= 5:
                try:
                    total_bytes = float(parts[2])
                    used_bytes = float(parts[3])
                    if total_bytes > 0:
                        return (used_bytes / total_bytes) * 100.0
                except ValueError:
                    pass
    return -1.0


# ---------------------------------------------------------------------------
# MonitorManager — Executes the monitoring workflow for a single device
# ---------------------------------------------------------------------------

class MonitorManager:
    def __init__(self, device: InventoryDevice):
        self.device = device
        self.is_mock = os.getenv("MOCK_ROUTER", "").lower() == "true"

    def _ping(self) -> bool:
        """
        ICMP Echo Request to verify reachability.
        Failing fast on ping saves us from waiting 60s for SSH to timeout
        on a device that is completely powered off.
        """
        if self.is_mock:
            # Simulate 100% reachability in mock mode
            return True

        # -c 1 (Linux/Mac: 1 packet), -n 1 (Windows: 1 packet)
        # -W 2 (Mac/Linux timeout), -w 2000 (Windows timeout)
        system = os.name
        if system == "nt":
            cmd = ["ping", "-n", "1", "-w", "2000", self.device.host]
        else:
            cmd = ["ping", "-c", "1", "-W", "2", self.device.host]

        try:
            # We don't need the output, just the exit code (0 = success)
            result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return result.returncode == 0
        except Exception as exc:
            log.warning(f"[{self.device.id}] Ping execution failed: {exc}")
            return False

    def _collect_metrics(self, result: MonitorResult) -> None:
        """Connects via SSH and gathers all required show commands."""
        with DeviceConnector(self.device.to_profile()) as conn:
            log.debug(f"[{self.device.id}] Gathering uptime...")
            out_ver = conn.send_command("show version")
            result.uptime_str = parse_uptime(out_ver)
            
            log.debug(f"[{self.device.id}] Gathering CPU usage...")
            out_cpu = conn.send_command("show processes cpu")
            result.cpu_percent = parse_cpu(out_cpu)
            
            log.debug(f"[{self.device.id}] Gathering Memory usage...")
            out_mem = conn.send_command("show memory")
            result.mem_percent = parse_memory(out_mem)

            result.ssh_success = True

    def _evaluate_thresholds(self, result: MonitorResult) -> None:
        """Check metrics against configured enterprise thresholds."""
        if result.cpu_percent >= CPU_THRESH_PERCENT:
            result.alerts.append(Alert(
                severity="WARNING", 
                message=f"High CPU Utilization: {result.cpu_percent:.1f}% (Threshold: {CPU_THRESH_PERCENT}%)"
            ))
            
        if result.mem_percent >= MEM_THRESH_PERCENT:
            result.alerts.append(Alert(
                severity="WARNING",
                message=f"High Memory Utilization: {result.mem_percent:.1f}% (Threshold: {MEM_THRESH_PERCENT}%)"
            ))

    def run(self) -> MonitorResult:
        """
        Executes the monitoring lifecycle with retry logic.
        Never raises exceptions; returns a populated MonitorResult.
        """
        start_time = time.monotonic()
        result = MonitorResult(
            device_id=self.device.id,
            device_label=self.device.label,
            host=self.device.host,
            site=self.device.site,
            role=self.device.role,
        )

        for attempt in range(MAX_RETRIES + 1):
            result.retries_used = attempt
            result.alerts.clear()
            
            # Step 1: Reachability check
            log.info(f"[{self.device.id}] Monitoring started (Attempt {attempt+1}/{MAX_RETRIES+1})")
            result.reachable = self._ping()
            
            if not result.reachable:
                result.error = "Device unreachable via ICMP Ping"
                result.error_type = "PING"
                result.alerts.append(Alert(severity="CRITICAL", message="Device Unreachable (Ping failed)"))
                log.error(f"[{self.device.id}] ✗ Unreachable.")
                # We can retry pings just in case of transient drops
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY_SEC)
                    continue
                else:
                    break # Give up

            # Step 2 & 3: SSH Data Collection and Parsing
            try:
                self._collect_metrics(result)
                
                # Step 4: Evaluate thresholds
                self._evaluate_thresholds(result)
                
                log.info(f"[{self.device.id}] ✓ Monitoring successful.")
                break # Success, exit retry loop
                
            except AuthenticationException as exc:
                result.error = str(exc)
                result.error_type = "AUTH"
                result.alerts.append(Alert(severity="CRITICAL", message="Authentication Failed"))
                log.error(f"[{self.device.id}] ✗ Authentication failed.")
                break # Don't retry auth failures (prevents account lockouts)
                
            except NetmikoTimeoutException as exc:
                result.error = str(exc)
                result.error_type = "TIMEOUT"
                log.warning(f"[{self.device.id}] ⚠ SSH Timeout.")
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY_SEC)
                    continue
                result.alerts.append(Alert(severity="CRITICAL", message="SSH Connection Timeout"))
                
            except SSHException as exc:
                result.error = str(exc)
                result.error_type = "SSH"
                log.warning(f"[{self.device.id}] ⚠ SSH Protocol Error.")
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY_SEC)
                    continue
                result.alerts.append(Alert(severity="CRITICAL", message="SSH Protocol Error"))
                
            except Exception as exc:
                result.error = str(exc)
                result.error_type = "UNKNOWN"
                log.exception(f"[{self.device.id}] ✗ Unexpected error: {exc}")
                result.alerts.append(Alert(severity="CRITICAL", message=f"Unexpected Error: {exc}"))
                break # Unknown error, don't retry safely

        result.duration_sec = time.monotonic() - start_time
        return result


# ---------------------------------------------------------------------------
# Parallel Runner
# ---------------------------------------------------------------------------

def monitor_all_devices(devices: List[InventoryDevice], max_workers: int = 10) -> List[MonitorResult]:
    """Execute monitoring on all devices in parallel."""
    if not devices:
        log.warning("No devices to monitor.")
        return []

    workers = min(max_workers, len(devices))
    log.info(f"Starting monitoring job: {len(devices)} devices | {workers} workers")

    results: List[MonitorResult] = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="nams-mon") as pool:
        futures = {pool.submit(MonitorManager(d).run): d for d in devices}
        
        for future in as_completed(futures):
            device = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                log.exception(f"Unhandled exception in monitoring thread for {device.id}: {exc}")
                results.append(MonitorResult(
                    device_id=device.id, device_label=device.label, host=device.host,
                    site=device.site, role=device.role, error=str(exc), error_type="FATAL",
                    alerts=[Alert(severity="CRITICAL", message="Fatal thread exception")]
                ))

    return results
