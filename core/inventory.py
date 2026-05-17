"""
core/inventory.py
=================
Device Inventory Loader — reads devices.json and produces a validated list
of DeviceProfile objects ready for SSH connection.

Architectural Responsibility
------------------------------
This module is the SINGLE POINT OF TRUTH for "what devices exist."
It answers: "Given a JSON file on disk, give me typed Python objects I can
work with in the rest of the application."

Why separate from connector.py?
---------------------------------
Separation of Concerns (SoC) — a core software engineering principle:
  - inventory.py  → WHAT devices exist (data layer)
  - connector.py  → HOW to connect to them (transport layer)
  - runner.py     → WHEN and in what order to connect (orchestration layer)

This means:
  - In Stage 3, we can swap JSON for YAML or a database with zero changes to
    connector.py or runner.py
  - We can filter/sort devices here without touching anything downstream

Enterprise context:
  In production NetOps (Network Operations), the device inventory is usually
  stored in a CMDB (Configuration Management Database) like ServiceNow or
  NetBox. This module's role here mirrors a CMDB client — it abstracts the
  source of device truth behind a clean Python API.

Scaling note:
  This module loads the full inventory into memory at startup. For 10,000+
  devices, Stage 4 would replace this with a paginated CMDB API client that
  yields device batches, keeping memory usage constant.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional

from core.connector import DeviceProfile
from core.logger import log
from config.settings import BASE_DIR


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_INVENTORY_PATH = BASE_DIR / "data" / "devices.json"

# Commands to run on EVERY device unless a device overrides them
DEFAULT_COMMANDS = [
    "show ip interface brief",
    "show version",
]


# ---------------------------------------------------------------------------
# InventoryDevice — raw data container parsed from JSON
# ---------------------------------------------------------------------------

class InventoryDevice:
    """
    Holds ALL metadata for one device as parsed from devices.json.

    Why not just use DeviceProfile?
    ---------------------------------
    DeviceProfile only holds SSH connection parameters.
    InventoryDevice also holds business metadata (site, role, tags, label)
    that is irrelevant to SSH but critical for reporting, filtering, and
    future features like VLAN automation targeting specific sites or roles.
    """

    def __init__(self, raw: dict, defaults: dict) -> None:
        # Required fields
        self.id:          str = raw.get("id", raw.get("host", "UNKNOWN"))
        self.host:        str = raw["host"]  # Raise KeyError if missing

        # Optional — fall back to defaults from the "defaults" block
        self.label:       str  = raw.get("label", self.host)
        self.username:    str  = raw.get("username", os.getenv("DEVICE_USERNAME", ""))
        self.password:    str  = raw.get("password", os.getenv("DEVICE_PASSWORD", ""))
        self.secret:      str  = raw.get("secret",   os.getenv("DEVICE_SECRET",   ""))
        self.device_type: str  = raw.get("device_type", defaults.get("device_type", "cisco_ios"))
        self.port:        int  = int(raw.get("port", defaults.get("port", 22)))
        self.timeout:     int  = int(raw.get("timeout", defaults.get("timeout", 30)))
        self.commands:    list = raw.get("commands", defaults.get("commands", DEFAULT_COMMANDS))

        # Business metadata (for reporting and future filtering)
        self.site:        str  = raw.get("site", "UNKNOWN")
        self.role:        str  = raw.get("role", "unknown")
        self.tags:        list = raw.get("tags", [])

    def __repr__(self) -> str:
        return f"InventoryDevice(id={self.id!r}, host={self.host!r}, site={self.site!r})"

    def to_profile(self) -> DeviceProfile:
        """
        Convert this inventory entry to a DeviceProfile for SSH connection.
        This is the bridge between the data layer and the transport layer.
        """
        return DeviceProfile(
            host=self.host,
            username=self.username,
            password=self.password,
            secret=self.secret,
            device_type=self.device_type,
            port=self.port,
            timeout=self.timeout,
        )


# ---------------------------------------------------------------------------
# Inventory loader
# ---------------------------------------------------------------------------

def load_inventory(
    path: Optional[Path] = None,
    filter_site: Optional[str] = None,
    filter_role: Optional[str] = None,
    filter_tags: Optional[List[str]] = None,
) -> List[InventoryDevice]:
    """
    Load and validate the device inventory from a JSON file.

    Supports filtering so Stage 2 runner can target subsets:
      load_inventory(filter_site="HQ")          → only HQ devices
      load_inventory(filter_role="router")       → only routers
      load_inventory(filter_tags=["core"])       → only core-tagged devices

    Args:
        path        : Path to devices.json. Defaults to data/devices.json.
        filter_site : Only include devices matching this site string.
        filter_role : Only include devices matching this role string.
        filter_tags : Only include devices that have ALL of these tags.

    Returns:
        Validated list of InventoryDevice objects.

    Raises:
        FileNotFoundError : Inventory file doesn't exist.
        KeyError          : A device entry is missing the required 'host' field.
        json.JSONDecodeError : The file is not valid JSON.
    """
    inventory_path = path or DEFAULT_INVENTORY_PATH

    if not inventory_path.exists():
        raise FileNotFoundError(
            f"Device inventory not found: {inventory_path}\n"
            f"  → Create data/devices.json using data/devices.json.example as template."
        )

    log.info(f"Loading device inventory from: {inventory_path}")

    with open(inventory_path, "r", encoding="utf-8") as f:
        raw_data = json.load(f)

    # Read the 'defaults' block — values shared across all devices
    defaults = raw_data.get("defaults", {})
    raw_devices = raw_data.get("devices", [])

    if not raw_devices:
        log.warning("Device inventory is empty — no devices found in 'devices' array.")
        return []

    devices: List[InventoryDevice] = []
    errors = 0

    for i, raw in enumerate(raw_devices):
        try:
            device = InventoryDevice(raw, defaults)

            # --- Apply filters ---
            # These allow targeting specific subsets without editing the JSON.
            # In enterprise automation, this is how you run commands on
            # "all edge routers in the Singapore site" for example.
            if filter_site and device.site.upper() != filter_site.upper():
                continue
            if filter_role and device.role.lower() != filter_role.lower():
                continue
            if filter_tags:
                # Require ALL specified tags to be present
                if not all(tag in device.tags for tag in filter_tags):
                    continue

            devices.append(device)
            log.debug(f"  Loaded: {device}")

        except KeyError as exc:
            # Don't fail the entire run — skip the bad entry and continue
            log.error(
                f"Device entry #{i} in inventory is missing required field {exc}. "
                f"Skipping entry: {raw}"
            )
            errors += 1

    log.info(
        f"Inventory loaded: {len(devices)} devices ready "
        f"({errors} skipped due to errors)"
    )
    return devices
