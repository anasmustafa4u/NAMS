"""
core/backup.py
==============
Automated Configuration Backup Engine — NAMS Stage 3.

Architectural Responsibility
------------------------------
This module is the BACKUP LAYER of NAMS. Its sole concern is:
  "Connect to a device, retrieve its running configuration, validate
   it, and persist it as a timestamped, audit-ready backup file."

Why Configuration Backups Matter in Enterprise Networking
----------------------------------------------------------
In production network environments, the running-config is the single
most critical artifact on any device. It defines:
  - All routing protocols and policies
  - VLAN definitions and trunk configurations
  - ACLs and security policies
  - QoS, NAT, VPN configurations

Without automated backups:
  - A misconfigured `write erase` + reboot destroys weeks of work
  - A failed hardware replacement has no reference config to restore
  - Auditors cannot prove what the network configuration was at any
    given point in time (compliance failure — PCI-DSS, ISO 27001)

With automated backups (what we're building here):
  - Every device config is captured before ANY maintenance window
  - Change management can diff before/after configs automatically
  - Hardware failure recovery time drops from hours to minutes

How Enterprise Backup Restoration Works
-----------------------------------------
  1. Device fails or is misconfigured
  2. Engineer opens the latest backup file for that device
  3. New/reset device is racked and given a management IP
  4. Backup is pushed via Netmiko's `send_config_set()` (Stage 4)
  5. Device is verified with `show running-config` comparison

This module handles steps 1–3's prerequisite: having a valid backup.

Why a dedicated module instead of extending runner.py?
-------------------------------------------------------
Config backups have unique requirements that generic command runners
don't need:
  1. VALIDATION — a backup must be proven non-empty and contain
     recognizable Cisco config markers before we declare success
  2. ROTATION — keep only the last N backups per device to manage
     disk space (runner.py never needs this)
  3. COMPARISON — detect if config changed since last backup (Stage 4)
  4. RETENTION POLICY — enterprise backup policies differ from
     general command output storage
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from netmiko.exceptions import (
    AuthenticationException,
    NetmikoTimeoutException,
)
from paramiko.ssh_exception import SSHException

from core.connector import DeviceConnector
from core.inventory import InventoryDevice
from core.logger import log
from config.settings import BASE_DIR


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BACKUPS_ROOT = BASE_DIR / "backups"

# Command to retrieve the full device configuration.
# `show running-config` outputs the LIVE in-memory configuration.
# This is different from `show startup-config` which is the SAVED config
# (what loads after a reboot). In production, both may differ after
# changes were made but not written to NVRAM with `write memory`.
BACKUP_COMMAND = "show running-config"

# Minimum bytes a valid running-config output must have.
# A real Cisco config is always several KB. If we get < 100 bytes,
# something went wrong (session ended early, paging issue, etc.)
MIN_VALID_BACKUP_BYTES = 100

# How many backup files to keep per device before rotating old ones.
# Set to None to keep all backups (unlimited).
MAX_BACKUPS_PER_DEVICE: Optional[int] = int(os.getenv("MAX_BACKUPS_PER_DEVICE", "10"))

# Cisco running-config always starts with this header line.
# We verify its presence as a sanity check that we got real config output.
CISCO_CONFIG_MARKER = "!"


# ---------------------------------------------------------------------------
# BackupResult — structured result for one device's backup attempt
# ---------------------------------------------------------------------------

@dataclass
class BackupResult:
    """
    Immutable result record for one device's backup operation.

    Contains everything the reporter needs — no further device access required.
    """

    device_id:      str
    device_label:   str
    host:           str
    site:           str
    role:           str

    # Outcome fields (populated after execution)
    success:        bool  = False
    backup_path:    str   = ""          # Absolute path to the saved file
    backup_size_kb: float = 0.0         # File size for display
    checksum:       str   = ""          # SHA-256 hash of config content
    changed:        bool  = False       # True if config differs from last backup
    duration_sec:   float = 0.0

    error:          str   = ""
    error_type:     str   = ""          # "AUTH" | "TIMEOUT" | "SSH" | "IO" | "UNKNOWN"


# ---------------------------------------------------------------------------
# BackupManager — orchestrates backup for a single device
# ---------------------------------------------------------------------------

class BackupManager:
    """
    Manages the full backup lifecycle for ONE device:
      1. Connect via SSH
      2. Execute `show running-config`
      3. Validate the output
      4. Write to timestamped file in backups/<device_id>/
      5. Compute checksum and detect config changes
      6. Rotate old backups if needed
      7. Return a structured BackupResult

    One BackupManager instance = one device = one backup attempt.
    """

    def __init__(self, device: InventoryDevice) -> None:
        self.device = device
        self._timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        # Each device gets its own backup directory
        # Example: backups/R1/
        self._device_backup_dir = BACKUPS_ROOT / self._sanitize(device.id)
        self._device_backup_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _sanitize(name: str) -> str:
        """Make a string safe for use as a directory/file name."""
        import re
        return re.sub(r"[^\w\-]", "_", name)

    def run(self) -> BackupResult:
        """
        Execute the full backup workflow for this device.

        Returns a BackupResult — never raises. All exceptions are caught
        and recorded in the result, so one bad device cannot crash the run.
        """
        result = BackupResult(
            device_id=self.device.id,
            device_label=self.device.label,
            host=self.device.host,
            site=self.device.site,
            role=self.device.role,
        )
        start = time.monotonic()

        try:
            result = self._execute_backup(result)
        except AuthenticationException as exc:
            result.error      = str(exc)
            result.error_type = "AUTH"
            log.error(f"[{self.device.id}] ✗ Authentication FAILED — {self.device.host}")
        except NetmikoTimeoutException as exc:
            result.error      = str(exc)
            result.error_type = "TIMEOUT"
            log.error(f"[{self.device.id}] ✗ Connection TIMEOUT — {self.device.host}")
        except SSHException as exc:
            result.error      = str(exc)
            result.error_type = "SSH"
            log.error(f"[{self.device.id}] ✗ SSH error — {self.device.host}: {exc}")
        except OSError as exc:
            # File write failure — disk full, permission denied, etc.
            result.error      = str(exc)
            result.error_type = "IO"
            log.error(f"[{self.device.id}] ✗ File write ERROR — {exc}")
        except Exception as exc:
            result.error      = str(exc)
            result.error_type = "UNKNOWN"
            log.exception(f"[{self.device.id}] ✗ Unexpected error: {exc}")
        finally:
            result.duration_sec = time.monotonic() - start

        return result

    def _execute_backup(self, result: BackupResult) -> BackupResult:
        """
        Inner execution — raises exceptions so the outer run() can categorize them.
        Separated to keep error-handling logic clean.
        """
        log.info(
            f"[{self.device.id}] Backup started → "
            f"{self.device.host} ({self.device.label})"
        )

        with DeviceConnector(self.device.to_profile()) as conn:
            log.info(f"[{self.device.id}] ✓ SSH connected to {self.device.host}")
            log.info(f"[{self.device.id}] Executing: '{BACKUP_COMMAND}'")

            # Retrieve the full running configuration.
            # `show running-config` can produce 500–5000+ lines on a
            # real enterprise device. Netmiko automatically disables paging
            # (`terminal length 0`) before sending the command.
            raw_config = conn.send_command(BACKUP_COMMAND)

        # ---------------------------------------------------------
        # Validation Step
        # ---------------------------------------------------------
        # Always validate BEFORE writing to disk.
        # Rationale: a corrupt or empty backup is worse than no backup —
        # it gives a false sense of security while providing nothing
        # usable for restoration.
        self._validate_config(raw_config)
        log.info(f"[{self.device.id}] ✓ Config validated ({len(raw_config)} bytes)")

        # ---------------------------------------------------------
        # Persist the backup file
        # ---------------------------------------------------------
        backup_path = self._write_backup(raw_config)

        # ---------------------------------------------------------
        # Checksum — SHA-256 fingerprint of the config content
        # ---------------------------------------------------------
        # The checksum lets us:
        #   1. Verify file integrity after transfer/copy
        #   2. Detect if config changed since last backup (for alerting)
        checksum = hashlib.sha256(raw_config.encode("utf-8")).hexdigest()

        # ---------------------------------------------------------
        # Change detection — compare with the previous backup
        # ---------------------------------------------------------
        changed = self._detect_change(checksum)

        # ---------------------------------------------------------
        # Backup rotation — enforce MAX_BACKUPS_PER_DEVICE
        # ---------------------------------------------------------
        if MAX_BACKUPS_PER_DEVICE:
            self._rotate_backups()

        # ---------------------------------------------------------
        # Populate and return the result
        # ---------------------------------------------------------
        file_size_kb = backup_path.stat().st_size / 1024

        result.success        = True
        result.backup_path    = str(backup_path)
        result.backup_size_kb = round(file_size_kb, 2)
        result.checksum       = checksum[:16] + "…"  # Short display hash
        result.changed        = changed

        status = "CHANGED ⚠" if changed else "unchanged"
        log.info(
            f"[{self.device.id}] ✓ Backup saved → "
            f"{backup_path.relative_to(BASE_DIR)} "
            f"({file_size_kb:.1f} KB) [{status}]"
        )

        return result

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _validate_config(self, raw: str) -> None:
        """
        Validate that the retrieved output is a real Cisco configuration.

        Raises:
            ValueError: If validation fails (backup is NOT written to disk).
        """
        if not raw or not raw.strip():
            raise ValueError(
                f"[{self.device.id}] Received EMPTY output for '{BACKUP_COMMAND}'. "
                f"Aborting backup — writing an empty file would be dangerous."
            )

        if len(raw.encode("utf-8")) < MIN_VALID_BACKUP_BYTES:
            raise ValueError(
                f"[{self.device.id}] Output too small ({len(raw)} bytes < "
                f"{MIN_VALID_BACKUP_BYTES} minimum). Possible session error."
            )

        # Check for at least one Cisco config marker line ("!")
        # Real running-configs always contain these comment/separator lines.
        if CISCO_CONFIG_MARKER not in raw:
            raise ValueError(
                f"[{self.device.id}] Output does not appear to be a Cisco "
                f"running-config (missing '{CISCO_CONFIG_MARKER}' markers). "
                f"Got: {raw[:100]!r}"
            )

    def _write_backup(self, raw_config: str) -> Path:
        """
        Write the configuration to a timestamped backup file.

        Filename format:
            <device_id>_<YYYYMMDD_HHMMSS>_running-config.txt

        Example:
            backups/R1/R1_20260517_230000_running-config.txt

        The header block makes each file SELF-DOCUMENTING — an engineer
        can open any file and immediately know what device it came from,
        when it was captured, and what command produced it.
        """
        filename = (
            f"{self._sanitize(self.device.id)}_"
            f"{self._timestamp}_running-config.txt"
        )
        filepath = self._device_backup_dir / filename

        header = (
            "! ============================================================\n"
            "! NAMS Automated Configuration Backup\n"
            f"! Device ID  : {self.device.id}\n"
            f"! Device     : {self.device.label}\n"
            f"! Host       : {self.device.host}\n"
            f"! Site       : {self.device.site} / {self.device.role}\n"
            f"! Captured   : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"! Command    : {BACKUP_COMMAND}\n"
            "! ============================================================\n"
            "!\n"
        )

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(header)
            f.write(raw_config.strip())
            f.write("\n")

        return filepath

    def _detect_change(self, new_checksum: str) -> bool:
        """
        Compare the new backup's checksum against the most recent previous
        backup to detect whether the configuration has changed.

        Returns:
            True  → config changed since last backup (alert-worthy)
            False → config is identical to last backup (no change)

        The checksum file is a tiny sidecar file that stores just the
        hash of the last backup. This avoids re-reading multi-KB backup
        files for comparison.
        """
        checksum_file = self._device_backup_dir / ".last_checksum"

        changed = False
        if checksum_file.exists():
            last_checksum = checksum_file.read_text().strip()
            changed = last_checksum != new_checksum
            if changed:
                log.warning(
                    f"[{self.device.id}] ⚠ Config CHANGED since last backup! "
                    f"(Previous hash: {last_checksum[:12]}… "
                    f"New hash: {new_checksum[:12]}…)"
                )
        else:
            log.info(f"[{self.device.id}] First backup — no previous checksum.")

        # Always write the latest checksum
        checksum_file.write_text(new_checksum)
        return changed

    def _rotate_backups(self) -> None:
        """
        Delete the oldest backup files if we exceed MAX_BACKUPS_PER_DEVICE.

        Why rotation matters:
          A device backed up hourly generates 24 files/day = 8,760/year.
          For 100 devices, that's 876,000 files per year.
          Rotation keeps disk usage predictable and manageable.

        We sort by modification time and delete the oldest files first.
        The .last_checksum sidecar file is never deleted.
        """
        backups = sorted(
            [f for f in self._device_backup_dir.glob("*.txt")],
            key=lambda f: f.stat().st_mtime,
        )

        excess = len(backups) - MAX_BACKUPS_PER_DEVICE
        if excess > 0:
            for old_file in backups[:excess]:
                old_file.unlink()
                log.info(
                    f"[{self.device.id}] Rotated old backup: {old_file.name}"
                )


# ---------------------------------------------------------------------------
# Parallel backup runner — public API used by stage3_backup.py
# ---------------------------------------------------------------------------

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List


def backup_all_devices(
    devices: List[InventoryDevice],
    max_workers: int = 10,
) -> List[BackupResult]:
    """
    Run configuration backups on ALL devices in parallel.

    Architecture mirrors runner.py's run_all_devices() for consistency.
    Each device's backup runs in its own thread. Failures are isolated.

    Args:
        devices     : Loaded InventoryDevice list from inventory.py
        max_workers : Thread pool size (default 10)

    Returns:
        List of BackupResult objects in completion order.
    """
    if not devices:
        log.warning("No devices to back up.")
        return []

    workers = min(max_workers, len(devices))
    log.info(
        f"Starting backup: {len(devices)} devices | "
        f"{workers} parallel workers"
    )

    results: List[BackupResult] = []

    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="nams-backup"
    ) as pool:
        futures = {
            pool.submit(BackupManager(device).run): device
            for device in devices
        }

        for future in as_completed(futures):
            device = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                log.exception(
                    f"Unhandled exception in backup thread for {device.id}: {exc}"
                )
                results.append(BackupResult(
                    device_id=device.id,
                    device_label=device.label,
                    host=device.host,
                    site=device.site,
                    role=device.role,
                    error=str(exc),
                    error_type="FATAL",
                ))

    succeeded = sum(1 for r in results if r.success)
    log.info(f"Backup complete: {succeeded}/{len(devices)} succeeded")
    return results
