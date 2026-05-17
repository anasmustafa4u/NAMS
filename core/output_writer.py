"""
core/output_writer.py
=====================
Handles saving command output to disk, organized per-device.

Architectural Responsibility
------------------------------
This module answers: "Given device output, persist it in a structured,
recoverable, audit-friendly format."

Why save outputs to disk?
--------------------------
In real network operations, command outputs are critical for:
  1. Compliance auditing  → "What was the routing table on R1 last Tuesday?"
  2. Change verification  → "Compare before/after a maintenance window"
  3. Incident response   → "Replay what the network looked like during an outage"
  4. Trending/analytics  → Feed outputs to Splunk, Elastic, or Grafana

Output folder structure:
  outputs/
  └── R1/                           ← One folder per device ID
      ├── 20260517_223000_show_ip_interface_brief.txt
      └── 20260517_223000_show_version.txt

  The timestamp in the filename is ISO-8601 format (YYYYMMDD_HHMMSS).
  This ensures:
    - Files are naturally sorted chronologically
    - No collision when running multiple times per day
    - Easy identification of when data was collected

Why .txt instead of .json for raw output?
------------------------------------------
Raw Cisco CLI output is NOT structured data — it's fixed-width text designed
for human eyes. We save it as .txt to preserve it exactly.
Stage 3 (TextFSM/Genie parsing) will create companion .json files with the
STRUCTURED version of the same data.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from core.logger import log
from config.settings import BASE_DIR


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

OUTPUTS_ROOT = BASE_DIR / "outputs"


# ---------------------------------------------------------------------------
# Helper: sanitize command for use as a filename
# ---------------------------------------------------------------------------

def _command_to_filename(command: str) -> str:
    """
    Convert a CLI command into a safe filename component.

    Example:
        "show ip interface brief" → "show_ip_interface_brief"
        "show version"            → "show_version"

    Rules:
      - Replace spaces with underscores
      - Remove any character that is not alphanumeric, underscore, or dash
      - Lowercase everything
    """
    safe = command.strip().lower()
    safe = re.sub(r"[^\w\s-]", "", safe)    # Remove special chars
    safe = re.sub(r"\s+", "_", safe)         # Spaces → underscores
    return safe[:80]                          # Cap length to avoid OS limits


# ---------------------------------------------------------------------------
# OutputWriter
# ---------------------------------------------------------------------------

class OutputWriter:
    """
    Manages output file creation and writing for a single device session.

    One OutputWriter instance is created per device per run.
    It creates the device's output directory and provides a save() method
    that is called once per command.

    Usage:
        writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
        writer.save("show ip interface brief", raw_output)
        writer.save("show version", raw_output)
    """

    def __init__(self, device_id: str, device_host: str) -> None:
        self.device_id   = device_id
        self.device_host = device_host

        # Timestamp for this session — shared across all files for this device
        # in this run, so all outputs from one execution share the same prefix.
        self._timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        # Device output directory: outputs/<device_id>/
        self._device_dir = OUTPUTS_ROOT / self._sanitize_id(device_id)
        self._device_dir.mkdir(parents=True, exist_ok=True)

        log.debug(f"OutputWriter ready for {device_id} → {self._device_dir}")

    @staticmethod
    def _sanitize_id(device_id: str) -> str:
        """Remove filesystem-unsafe characters from device IDs."""
        return re.sub(r"[^\w\-]", "_", device_id)

    def save(self, command: str, output: str) -> Path:
        """
        Write command output to a timestamped .txt file.

        Args:
            command : The IOS command string (used to build the filename).
            output  : Raw string output from the device.

        Returns:
            The absolute Path to the saved file.
        """
        filename = f"{self._timestamp}_{_command_to_filename(command)}.txt"
        filepath = self._device_dir / filename

        # Build the file header — matches what an engineer would write in a
        # manual runbook. This makes the file self-documenting.
        header = (
            f"# ============================================================\n"
            f"# NAMS Automated Output Capture\n"
            f"# Device    : {self.device_id} ({self.device_host})\n"
            f"# Command   : {command}\n"
            f"# Captured  : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"# ============================================================\n\n"
        )

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(header)
            f.write(output.strip())
            f.write("\n")

        try:
            display_path = filepath.relative_to(BASE_DIR)
        except ValueError:
            display_path = filepath
        log.info(f"Output saved → {display_path}")
        return filepath

    @property
    def device_dir(self) -> Path:
        """The directory where this device's outputs are stored."""
        return self._device_dir
