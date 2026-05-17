"""
core/runner.py
==============
Multi-Device Execution Engine for NAMS Stage 2.

Architectural Responsibility
------------------------------
This module is the ORCHESTRATION LAYER. It coordinates:
  1. Which devices to connect to (from inventory)
  2. What commands to run (from each device's command list)
  3. How to run them (serially or in parallel)
  4. Where to save results (via OutputWriter)
  5. What to report when done (DeviceResult summary)

Why ThreadPoolExecutor for parallelism?
-----------------------------------------
Python has a Global Interpreter Lock (GIL) that prevents true CPU-level
parallelism in threads. HOWEVER — SSH connections are I/O-bound:
  - Your code sits idle waiting for the network to respond (~100-500ms)
  - During that idle time, other threads CAN run
  - ThreadPoolExecutor lets 10, 50, or 100 SSH sessions run concurrently,
    all waiting for their respective devices simultaneously

For 4 devices at 3 seconds each:
  - Serial execution: 4 × 3s = 12 seconds
  - Parallel (4 workers): ≈ 3 seconds total

For 100 devices, this difference is CRITICAL in enterprise automation.

Why not asyncio (async/await) instead?
-----------------------------------------
asyncio would require async-compatible SSH libraries (asyncssh).
Netmiko is synchronous. Threads let us use the battle-tested Netmiko
library in parallel without rewriting everything.

Why not multiprocessing?
-----------------------------------------
Each SSH connection is lightweight (a few MB). Spawning 100 OS processes
for 100 devices would waste huge amounts of memory. Threads share memory
and are far more efficient for I/O-bound network tasks.

Enterprise scaling to 100+ devices:
--------------------------------------
Change MAX_WORKERS from 10 to 50 (or more based on your machine's RAM).
In production, Cisco NSO or Ansible also use thread pools under the hood.
For 10,000+ devices, we'd add work queues (Celery + Redis) so multiple
servers share the load — that's Stage 5/6 territory.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List, Dict, Optional

from netmiko.exceptions import (
    AuthenticationException,
    NetmikoTimeoutException,
)
from paramiko.ssh_exception import SSHException

from core.connector import DeviceConnector, DeviceProfile
from core.inventory import InventoryDevice
from core.output_writer import OutputWriter
from core.logger import log


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Maximum simultaneous SSH connections.
# 10 is safe for most laptops/lab environments.
# In production, tune this based on: RAM, NIC bandwidth, device capacity.
MAX_WORKERS = int(os.getenv("MAX_WORKERS", "10"))


# ---------------------------------------------------------------------------
# DeviceResult — result container for one device's execution
# ---------------------------------------------------------------------------

@dataclass
class DeviceResult:
    """
    Holds the outcome of running all commands on one device.

    This immutable result record is passed to the reporter/formatter,
    keeping reporting logic completely separate from execution logic.
    """

    device_id:      str
    device_label:   str
    host:           str
    site:           str
    role:           str
    success:        bool = False
    error:          str  = ""
    error_type:     str  = ""   # "AUTH", "TIMEOUT", "SSH", "UNKNOWN"
    commands_run:   int  = 0
    commands_saved: List[str] = field(default_factory=list)  # Saved file paths
    duration_sec:   float = 0.0


# ---------------------------------------------------------------------------
# Single-device worker — runs on one thread
# ---------------------------------------------------------------------------

def _run_device(device: InventoryDevice) -> DeviceResult:
    """
    Execute all configured commands on a single device.

    This function runs in a worker thread from the ThreadPoolExecutor.
    It is designed to NEVER raise an unhandled exception — all errors are
    caught and recorded in the DeviceResult, so one failed device never
    crashes the entire run.

    Args:
        device: An InventoryDevice loaded from the inventory.

    Returns:
        A DeviceResult capturing success or failure details.
    """
    result = DeviceResult(
        device_id=device.id,
        device_label=device.label,
        host=device.host,
        site=device.site,
        role=device.role,
    )

    start_time = time.monotonic()
    writer = OutputWriter(device_id=device.id, device_host=device.host)

    try:
        log.info(f"[{device.id}] Starting → {device.host} ({device.label})")
        profile = device.to_profile()

        with DeviceConnector(profile) as conn:
            log.info(f"[{device.id}] ✓ Connected to {device.host}")

            for command in device.commands:
                log.info(f"[{device.id}] Running: '{command}'")

                try:
                    output = conn.send_command(command)
                    saved_path = writer.save(command, output)
                    result.commands_saved.append(str(saved_path))
                    result.commands_run += 1
                    log.info(f"[{device.id}] ✓ Saved output for '{command}'")

                except Exception as cmd_exc:
                    # Log and skip the failed command; don't abort the device
                    log.error(
                        f"[{device.id}] Command '{command}' failed: {cmd_exc}"
                    )
                    # Still count it, just don't save (nothing to save)

        result.success = True
        result.duration_sec = time.monotonic() - start_time
        log.info(
            f"[{device.id}] ✓ Done in {result.duration_sec:.2f}s | "
            f"{result.commands_run}/{len(device.commands)} commands saved"
        )

    # ------------------------------------------------------------------
    # Per-device error handling — each maps to a specific error_type
    # so the summary table can show meaningful failure categories
    # ------------------------------------------------------------------

    except AuthenticationException as exc:
        result.error      = str(exc)
        result.error_type = "AUTH"
        log.error(f"[{device.id}] ✗ Authentication FAILED on {device.host}")

    except NetmikoTimeoutException as exc:
        result.error      = str(exc)
        result.error_type = "TIMEOUT"
        log.error(f"[{device.id}] ✗ Connection TIMEOUT on {device.host}")

    except SSHException as exc:
        result.error      = str(exc)
        result.error_type = "SSH"
        log.error(f"[{device.id}] ✗ SSH error on {device.host}: {exc}")

    except Exception as exc:
        result.error      = str(exc)
        result.error_type = "UNKNOWN"
        log.exception(f"[{device.id}] ✗ Unexpected error on {device.host}: {exc}")

    finally:
        if result.duration_sec == 0.0:
            result.duration_sec = time.monotonic() - start_time

    return result


# ---------------------------------------------------------------------------
# Multi-device runner — the main public API of this module
# ---------------------------------------------------------------------------

def run_all_devices(
    devices: List[InventoryDevice],
    max_workers: int = MAX_WORKERS,
) -> List[DeviceResult]:
    """
    Execute commands on all devices in parallel using a thread pool.

    This is the main entry point called by stage2_runner.py.

    How it works:
      1. Submit each device to the ThreadPoolExecutor as a Future
      2. as_completed() returns each Future as soon as its thread finishes
      3. Results are collected into a list and returned when ALL finish

    Args:
        devices     : List of InventoryDevice objects from load_inventory()
        max_workers : Thread pool size. Default: MAX_WORKERS env var (10).

    Returns:
        List of DeviceResult objects, one per device, in completion order.
    """
    if not devices:
        log.warning("No devices to process. Returning empty results.")
        return []

    # Cap workers at number of devices (no point spinning up extra threads)
    actual_workers = min(max_workers, len(devices))
    log.info(
        f"Starting parallel execution: {len(devices)} devices | "
        f"{actual_workers} concurrent workers"
    )

    results: List[DeviceResult] = []
    overall_start = time.monotonic()

    # ThreadPoolExecutor is a context manager — threads are cleanly shut
    # down when we exit the `with` block, even if an exception occurs.
    with ThreadPoolExecutor(max_workers=actual_workers, thread_name_prefix="nams-worker") as pool:
        # Submit all device jobs to the thread pool
        # Each call to pool.submit() returns a Future immediately
        future_to_device: Dict = {
            pool.submit(_run_device, device): device
            for device in devices
        }

        # Process results AS THEY COMPLETE (not in submission order)
        # This gives live progress feedback for slow/failing devices
        for future in as_completed(future_to_device):
            device = future_to_device[future]
            try:
                result = future.result()  # Get the DeviceResult
                results.append(result)
            except Exception as exc:
                # This should never happen since _run_device catches everything,
                # but we handle it defensively
                log.exception(
                    f"Unexpected unhandled exception for {device.id}: {exc}"
                )
                results.append(DeviceResult(
                    device_id=device.id,
                    device_label=device.label,
                    host=device.host,
                    site=device.site,
                    role=device.role,
                    error=str(exc),
                    error_type="FATAL",
                ))

    total_time = time.monotonic() - overall_start
    successful = sum(1 for r in results if r.success)
    log.info(
        f"Execution complete: {successful}/{len(devices)} succeeded | "
        f"Total time: {total_time:.2f}s"
    )

    return results
