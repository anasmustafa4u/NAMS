"""
core/vlan_manager.py
====================
VLAN Configuration and Switch Port Automation Engine — NAMS Stage 4.

Why VLAN Automation Matters at Enterprise Scale
------------------------------------------------
Manual VLAN configuration on 200 switches is:
  - Error-prone: one typo breaks connectivity for an entire floor
  - Time-consuming: 15-30 minutes per switch × 200 = days of work
  - Inconsistent: human operators create config drift between switches
  - Undocumented: no central record of what was configured where

Automated VLAN management:
  - Deploys identical config to 200 switches in ~60 seconds
  - Config-as-code: vlan_config.json IS the documentation
  - Validates before pushing, verifies after pushing
  - Produces an audit log of every change

How Enterprise Companies Use VLAN Segmentation
-----------------------------------------------
  VLAN 10 MANAGEMENT : Only admins and monitoring systems. Strict ACL.
  VLAN 20 USERS      : Employee workstations. Cannot reach server VLANs directly.
  VLAN 30 SERVERS    : App/DB servers. Firewall controls inbound from USERS.
  VLAN 40 VOICE      : VoIP. QoS marks traffic as CS3/EF for low latency.
  VLAN 99 NATIVE     : Trunk native VLAN. Never VLAN 1 (security baseline).

Access vs Trunk Ports — The Core Concept
------------------------------------------
  ACCESS port: one device, one VLAN, no 802.1Q tag on the wire.
    PC → Gi0/1 (access, VLAN 20) → switch adds tag internally
  
  TRUNK port: multiple VLANs, 802.1Q tags on EVERY frame.
    Switch-A Gi0/5 ←→ Switch-B Gi0/1: frames tagged with VLAN ID
    Only allowed_vlans cross the trunk — security principle.

Architectural Responsibility of This Module
-------------------------------------------
  1. Load and validate vlan_config.json (VlanConfig dataclasses)
  2. Build IOS configuration command lists (deterministic, testable)
  3. Apply commands via DeviceConnector.send_config_set()
  4. Verify results with `show vlan brief`
  5. Return structured VlanResult for reporting
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from netmiko.exceptions import AuthenticationException, NetmikoTimeoutException
from paramiko.ssh_exception import SSHException

from core.connector import DeviceConnector
from core.inventory import InventoryDevice, load_inventory
from core.output_writer import OutputWriter
from core.logger import log
from config.settings import BASE_DIR

VLAN_CONFIG_PATH = BASE_DIR / "data" / "vlan_config.json"

# IOS VLAN ID constraints
VLAN_MIN, VLAN_MAX = 2, 4094
RESERVED_VLANS = {1, 1002, 1003, 1004, 1005}

# Valid VLAN name: 1-32 chars, alphanumeric + underscore/hyphen
VLAN_NAME_RE = re.compile(r"^[\w\-]{1,32}$")


# ---------------------------------------------------------------------------
# Data Classes — typed containers for vlan_config.json
# ---------------------------------------------------------------------------

@dataclass
class VlanDefinition:
    """One VLAN entry from the 'vlans' list in vlan_config.json."""
    id:          int
    name:        str
    description: str = ""


@dataclass
class PortConfig:
    """Configuration for one switch port."""
    interface:    str
    mode:         str                     # "access" | "trunk"
    vlan:         Optional[int]  = None   # access mode: the single VLAN
    allowed_vlans: List[int]     = field(default_factory=list)  # trunk mode
    native_vlan:  Optional[int]  = None   # trunk mode native VLAN
    description:  str            = ""


@dataclass
class SwitchVlanConfig:
    """All VLAN/port assignments for one switch."""
    device_id:   str
    description: str
    ports:       List[PortConfig] = field(default_factory=list)


@dataclass
class VlanConfig:
    """Complete parsed vlan_config.json."""
    vlans:    List[VlanDefinition]
    switches: Dict[str, SwitchVlanConfig]  # keyed by device_id


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class VlanResult:
    """Structured outcome for one switch's VLAN configuration run."""
    device_id:          str
    device_label:       str
    host:               str
    site:               str
    success:            bool         = False
    dry_run:            bool         = False
    vlans_targeted:     List[int]    = field(default_factory=list)
    vlans_verified:     List[int]    = field(default_factory=list)
    ports_configured:   List[str]    = field(default_factory=list)
    commands_generated: int          = 0
    verification_output: str         = ""
    config_output_path:  str         = ""
    error:              str          = ""
    error_type:         str          = ""  # AUTH|TIMEOUT|SSH|VALIDATE|UNKNOWN
    duration_sec:       float        = 0.0


# ---------------------------------------------------------------------------
# vlan_config.json Loader
# ---------------------------------------------------------------------------

def load_vlan_config(path: Optional[Path] = None) -> VlanConfig:
    """
    Parse vlan_config.json into typed VlanConfig dataclasses.

    Raises:
        FileNotFoundError : File doesn't exist.
        ValueError        : Invalid VLAN IDs, reserved VLANs, bad modes.
    """
    config_path = path or VLAN_CONFIG_PATH
    if not config_path.exists():
        raise FileNotFoundError(
            f"VLAN config not found: {config_path}\n"
            f"  → Create data/vlan_config.json from scratch or copy the example."
        )

    with open(config_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    # --- Parse VLANs ---
    vlans: List[VlanDefinition] = []
    for entry in raw.get("vlans", []):
        vlan = VlanDefinition(
            id=int(entry["id"]),
            name=entry["name"],
            description=entry.get("description", ""),
        )
        _validate_vlan_definition(vlan)
        vlans.append(vlan)

    # --- Parse switches ---
    switches: Dict[str, SwitchVlanConfig] = {}
    known_vlan_ids = {v.id for v in vlans}

    for sw_entry in raw.get("switches", []):
        device_id = sw_entry["device_id"]
        ports: List[PortConfig] = []

        for p in sw_entry.get("ports", []):
            port = PortConfig(
                interface=p["interface"],
                mode=p["mode"].lower(),
                vlan=p.get("vlan"),
                allowed_vlans=p.get("allowed_vlans", []),
                native_vlan=p.get("native_vlan"),
                description=p.get("description", ""),
            )
            _validate_port_config(port, known_vlan_ids)
            ports.append(port)

        switches[device_id] = SwitchVlanConfig(
            device_id=device_id,
            description=sw_entry.get("description", ""),
            ports=ports,
        )

    log.info(
        f"VLAN config loaded: {len(vlans)} VLANs, "
        f"{len(switches)} switch(es) defined"
    )
    return VlanConfig(vlans=vlans, switches=switches)


def _validate_vlan_definition(vlan: VlanDefinition) -> None:
    """Validate a single VLAN definition. Raises ValueError on any issue."""
    if not VLAN_MIN <= vlan.id <= VLAN_MAX:
        raise ValueError(
            f"VLAN ID {vlan.id} is out of range ({VLAN_MIN}-{VLAN_MAX})."
        )
    if vlan.id in RESERVED_VLANS:
        raise ValueError(
            f"VLAN {vlan.id} is reserved by Cisco IOS and cannot be configured."
        )
    if not VLAN_NAME_RE.match(vlan.name):
        raise ValueError(
            f"VLAN {vlan.id} name '{vlan.name}' is invalid. "
            f"Use 1-32 alphanumeric chars, hyphens, or underscores."
        )


def _validate_port_config(port: PortConfig, known_vlan_ids: set) -> None:
    """Validate a port configuration entry. Raises ValueError on issues."""
    if port.mode not in ("access", "trunk"):
        raise ValueError(
            f"Interface {port.interface}: mode must be 'access' or 'trunk', "
            f"got '{port.mode}'."
        )

    if port.mode == "access":
        if port.vlan is None:
            raise ValueError(
                f"Access port {port.interface} must specify 'vlan'."
            )
        if port.vlan not in known_vlan_ids:
            raise ValueError(
                f"Access port {port.interface}: VLAN {port.vlan} is not defined "
                f"in the 'vlans' list. Define it first."
            )

    if port.mode == "trunk":
        if not port.allowed_vlans:
            raise ValueError(
                f"Trunk port {port.interface} must specify 'allowed_vlans'. "
                f"Allowing ALL VLANs is a security risk — always be explicit."
            )
        for vid in port.allowed_vlans:
            if vid not in known_vlan_ids:
                raise ValueError(
                    f"Trunk port {port.interface}: VLAN {vid} in allowed_vlans "
                    f"is not defined in the 'vlans' list."
                )


# ---------------------------------------------------------------------------
# Command Builders — pure functions, no side effects
# ---------------------------------------------------------------------------

def build_vlan_commands(vlans: List[VlanDefinition]) -> List[str]:
    """
    Generate IOS VLAN database configuration commands.

    IOS VLAN Configuration Mode:
      vlan <id>       → enters VLAN sub-config mode
       name <name>    → sets the VLAN name (indented space is cosmetic)

    These commands create the VLAN in the VLAN database AND set its name.
    VLANs that don't exist yet are created automatically.

    Returns:
        Ordered list of IOS commands ready for send_config_set().
    """
    commands: List[str] = []
    for vlan in vlans:
        commands.append(f"vlan {vlan.id}")
        commands.append(f" name {vlan.name}")
    return commands


def build_port_commands(ports: List[PortConfig]) -> List[str]:
    """
    Generate interface-level VLAN assignment commands.

    ACCESS PORT commands:
      switchport mode access          → sets port to access mode
      switchport access vlan <id>     → assigns the single VLAN
      no shutdown                     → ensures port is up

    TRUNK PORT commands:
      switchport mode trunk           → enables 802.1Q trunk encapsulation
      switchport trunk allowed vlan   → RESTRICT which VLANs cross this link
        <10,20,30>                      (never use 'all' — security baseline)
      switchport trunk native vlan 99 → sets native VLAN (untagged frames)
      no shutdown

    Why we configure trunks AFTER creating VLANs:
      IOS validates that allowed VLANs exist in the VLAN database.
      If we tried to assign a trunk to VLAN 20 before creating VLAN 20,
      the command would fail with "VLAN 20 not found in VLAN database".

    Returns:
        Ordered list of IOS commands ready for send_config_set().
    """
    commands: List[str] = []
    for port in ports:
        commands.append(f"interface {port.interface}")

        if port.description:
            commands.append(f" description {port.description}")

        if port.mode == "access":
            commands.append(" switchport mode access")
            commands.append(f" switchport access vlan {port.vlan}")

        elif port.mode == "trunk":
            allowed_str = ",".join(str(v) for v in sorted(port.allowed_vlans))
            commands.append(" switchport mode trunk")
            commands.append(f" switchport trunk allowed vlan {allowed_str}")
            if port.native_vlan:
                commands.append(
                    f" switchport trunk native vlan {port.native_vlan}"
                )

        commands.append(" no shutdown")

    return commands


# ---------------------------------------------------------------------------
# VLAN Verification Parser
# ---------------------------------------------------------------------------

def parse_vlan_brief(output: str) -> List[int]:
    """
    Extract VLAN IDs from the output of `show vlan brief`.

    Output format (fixed-width columns):
        VLAN Name                             Status    Ports
        ---- -------------------------------- --------- ------
        1    default                          active
        10   MANAGEMENT                       active
        20   USERS                            active    Gi0/1

    Returns:
        List of active VLAN IDs present on the device.
    """
    vlan_ids: List[int] = []
    for line in output.splitlines():
        # Skip header lines and blank lines
        if not line or line.startswith("VLAN") or line.startswith("----"):
            continue
        parts = line.split()
        if parts and parts[0].isdigit():
            vid = int(parts[0])
            status = parts[2] if len(parts) > 2 else ""
            # Only count active VLANs (not act/unsup reserved ones)
            if "active" == status:
                vlan_ids.append(vid)
    return vlan_ids


# ---------------------------------------------------------------------------
# VlanManager — one instance per switch per run
# ---------------------------------------------------------------------------

class VlanManager:
    """
    Manages the full VLAN configuration lifecycle for ONE switch:
      1. Look up this switch's config in VlanConfig
      2. Build VLAN creation commands
      3. Build port assignment commands
      4. [Optional] Dry-run: print commands without sending
      5. Apply commands via send_config_set()
      6. Verify with `show vlan brief`
      7. Save verification output to file
      8. Return structured VlanResult

    Why separate VLAN and port commands into two send_config_set() calls?
    -----------------------------------------------------------------------
    IOS validates VLAN existence during interface configuration. If VLAN 20
    doesn't exist when we run `switchport access vlan 20`, the command may
    silently fail or produce a warning. By sending VLAN creation first in
    its own config block, we ensure all VLANs are in the database before
    we configure any ports.
    """

    def __init__(
        self,
        device: InventoryDevice,
        vlan_config: VlanConfig,
        dry_run: bool = False,
        save_config: bool = False,
    ) -> None:
        self.device      = device
        self.vlan_config = vlan_config
        self.dry_run     = dry_run
        self.save_config = save_config
        self._writer     = OutputWriter(
            device_id=device.id, device_host=device.host
        )

    def run(self) -> VlanResult:
        """Execute VLAN configuration for this switch. Never raises."""
        result = VlanResult(
            device_id=self.device.id,
            device_label=self.device.label,
            host=self.device.host,
            site=self.device.site,
            dry_run=self.dry_run,
        )
        start = time.monotonic()

        try:
            result = self._execute(result)
        except ValueError as exc:
            result.error      = str(exc)
            result.error_type = "VALIDATE"
            log.error(f"[{self.device.id}] ✗ Validation error: {exc}")
        except AuthenticationException as exc:
            result.error      = str(exc)
            result.error_type = "AUTH"
            log.error(f"[{self.device.id}] ✗ Authentication FAILED")
        except NetmikoTimeoutException as exc:
            result.error      = str(exc)
            result.error_type = "TIMEOUT"
            log.error(f"[{self.device.id}] ✗ Connection TIMEOUT")
        except SSHException as exc:
            result.error      = str(exc)
            result.error_type = "SSH"
            log.error(f"[{self.device.id}] ✗ SSH error: {exc}")
        except Exception as exc:
            result.error      = str(exc)
            result.error_type = "UNKNOWN"
            log.exception(f"[{self.device.id}] ✗ Unexpected error: {exc}")
        finally:
            result.duration_sec = time.monotonic() - start

        return result

    def _execute(self, result: VlanResult) -> VlanResult:
        """Inner execution — raises so run() can categorize exceptions."""
        # Step 1: Find this switch's config
        switch_cfg = self.vlan_config.switches.get(self.device.id)
        if not switch_cfg:
            raise ValueError(
                f"Device '{self.device.id}' has no VLAN configuration in "
                f"data/vlan_config.json. Add a 'switches' entry for it."
            )

        # Step 2: Build command lists
        vlan_cmds = build_vlan_commands(self.vlan_config.vlans)
        port_cmds = build_port_commands(switch_cfg.ports)
        all_cmds  = vlan_cmds + port_cmds

        result.vlans_targeted   = [v.id for v in self.vlan_config.vlans]
        result.ports_configured = [p.interface for p in switch_cfg.ports]
        result.commands_generated = len(all_cmds)

        log.info(
            f"[{self.device.id}] Generated {len(all_cmds)} commands "
            f"({len(vlan_cmds)} VLAN + {len(port_cmds)} port)"
        )

        if self.dry_run:
            # DRY RUN: log all commands without touching the device
            log.warning(f"[{self.device.id}] DRY RUN — commands will NOT be applied")
            for cmd in all_cmds:
                log.info(f"  [DRY-RUN] {cmd}")
            result.success = True
            return result

        # Step 3: Apply configuration
        with DeviceConnector(self.device.to_profile()) as conn:
            log.info(f"[{self.device.id}] ✓ Connected — applying VLAN config")

            # 3a: Create VLANs first
            log.info(f"[{self.device.id}] Pushing {len(vlan_cmds)} VLAN commands")
            conn.send_config_set(vlan_cmds)
            log.info(f"[{self.device.id}] ✓ VLANs created")

            # 3b: Configure ports (VLANs now exist in the database)
            log.info(f"[{self.device.id}] Pushing {len(port_cmds)} port commands")
            conn.send_config_set(port_cmds, save_config=self.save_config)
            log.info(
                f"[{self.device.id}] ✓ Ports configured"
                + (" + saved to NVRAM" if self.save_config else "")
            )

            # Step 4: Verify — `show vlan brief` confirms VLANs exist
            log.info(f"[{self.device.id}] Verifying with 'show vlan brief'")
            vlan_output = conn.send_command("show vlan brief")
            result.verification_output = vlan_output

            active_vlans = parse_vlan_brief(vlan_output)
            result.vlans_verified = [
                vid for vid in result.vlans_targeted
                if vid in active_vlans
            ]
            missing = set(result.vlans_targeted) - set(result.vlans_verified)
            if missing:
                log.warning(
                    f"[{self.device.id}] ⚠ VLANs not found after config: {missing}"
                )
            else:
                log.info(
                    f"[{self.device.id}] ✓ All "
                    f"{len(result.vlans_verified)} VLANs verified"
                )

            # Step 5: Save verification output to file
            saved = self._writer.save("show vlan brief", vlan_output)
            result.config_output_path = str(saved)

        result.success = True
        return result


# ---------------------------------------------------------------------------
# Parallel runner
# ---------------------------------------------------------------------------

def configure_vlans_on_all_switches(
    devices: List[InventoryDevice],
    vlan_config: VlanConfig,
    dry_run: bool = False,
    save_config: bool = False,
    max_workers: int = 10,
) -> List[VlanResult]:
    """
    Apply VLAN configuration to all matching switches in parallel.

    Only devices that appear in vlan_config.switches are processed.
    Other devices (routers, firewalls) are skipped with a log message.

    Scaling to 100+ switches:
      Set max_workers=50 or higher based on your machine's RAM.
      Each SSH session uses ~5-10 MB. At 50 workers: ~500 MB peak.
      For 1000+ switches, replace with a queue-based Celery worker pool.
    """
    # Filter to only switches defined in vlan_config.switches
    target_devices = [
        d for d in devices
        if d.id in vlan_config.switches
    ]
    skipped = [d.id for d in devices if d.id not in vlan_config.switches]
    if skipped:
        log.info(
            f"Skipping {len(skipped)} device(s) with no VLAN config: "
            f"{', '.join(skipped)}"
        )

    if not target_devices:
        log.warning("No devices match the VLAN config. Nothing to configure.")
        return []

    workers = min(max_workers, len(target_devices))
    log.info(
        f"Starting VLAN config: {len(target_devices)} switch(es) | "
        f"{workers} parallel workers | "
        f"dry_run={dry_run}"
    )

    results: List[VlanResult] = []
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="nams-vlan"
    ) as pool:
        futures = {
            pool.submit(
                VlanManager(device, vlan_config, dry_run, save_config).run
            ): device
            for device in target_devices
        }
        for future in as_completed(futures):
            device = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                log.exception(
                    f"Unhandled exception in VLAN thread for {device.id}: {exc}"
                )
                results.append(VlanResult(
                    device_id=device.id,
                    device_label=device.label,
                    host=device.host,
                    site=device.site,
                    error=str(exc),
                    error_type="FATAL",
                ))

    succeeded = sum(1 for r in results if r.success)
    log.info(
        f"VLAN config complete: {succeeded}/{len(results)} succeeded"
    )
    return results
