"""
core/connector.py
=================
SSH connection manager for Cisco network devices using Netmiko.

Networking Concepts Explained
------------------------------
SSH (Secure Shell, RFC 4251):
  - An encrypted protocol that replaces Telnet for remote device management.
  - Uses asymmetric cryptography for host verification, then symmetric keys
    for the session.
  - Port 22 by default on Cisco devices.

Cisco IOS CLI Modes:
  - User EXEC (>)      → Read-only, very limited commands
  - Privileged EXEC (#) → Full show commands, diagnosis (reached via `enable`)
  - Global Config (config)# → Configuration mode

Why Netmiko?
  - Raw SSH (Paramiko) sends keystrokes and reads raw bytes — you must
    handle device-specific prompts, timing, and paging yourself.
  - Netmiko abstracts all of that: it knows Cisco's prompts, automatically
    handles `enable`, sends `terminal length 0` (disables paging), and
    waits for the correct prompt before returning output.

Architecture — Context Manager Pattern:
  - We implement __enter__ / __exit__ so callers can use `with` blocks.
  - This GUARANTEES the SSH connection is closed even if an exception occurs.
  - This is the same pattern as Python's built-in `open()` for files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

from netmiko import ConnectHandler
from netmiko.exceptions import (
    AuthenticationException,
    NetmikoTimeoutException,
    NetmikoAuthenticationException,
)
from paramiko.ssh_exception import SSHException

from core.logger import log
from config import settings



# ---------------------------------------------------------------------------
# Mock data helper — returns realistic IOS output without a real device
# ---------------------------------------------------------------------------

def _get_mock_output(command: str, host: str) -> str:
    """
    Return realistic Cisco IOS CLI output for a given command.
    Used when MOCK_ROUTER=True is set in .env.

    Each host gets slightly varied data so multi-device output files
    look authentically different — useful for Stage 2 demo screenshots.
    """
    # Use the last octet of an IP or the last char of a hostname to vary output
    _seed = host.split(".")[-1] if "." in host else host[-1]

    _interface_brief = {
        "default": (
            "Interface              IP-Address      OK? Method Status                Protocol\n"
            "GigabitEthernet0/0     192.168.1.1     YES NVRAM  up                    up\n"
            "GigabitEthernet0/1     10.0.0.1        YES NVRAM  up                    up\n"
            "GigabitEthernet0/2     unassigned      YES unset  administratively down  down\n"
            "Loopback0              1.1.1.1         YES NVRAM  up                    up\n"
        ),
        "R2": (
            "Interface              IP-Address      OK? Method Status                Protocol\n"
            "GigabitEthernet0/0     192.168.2.1     YES NVRAM  up                    up\n"
            "GigabitEthernet0/1     172.16.0.1      YES NVRAM  up                    up\n"
            "Serial0/0/0            10.10.10.1      YES NVRAM  up                    up\n"
            "Loopback0              2.2.2.2         YES NVRAM  up                    up\n"
        ),
        "SW1": (
            "Interface              IP-Address      OK? Method Status                Protocol\n"
            "Vlan1                  192.168.1.10    YES NVRAM  up                    up\n"
            "Vlan10                 10.10.0.1       YES NVRAM  up                    up\n"
            "GigabitEthernet0/1     unassigned      YES unset  up                    up\n"
            "GigabitEthernet0/2     unassigned      YES unset  up                    up\n"
            "GigabitEthernet0/3     unassigned      YES unset  down                  down\n"
        ),
    }

    _show_version = (
        f"Cisco IOS XE Software, Version 17.09.01a\n"
        f"Cisco IOS Software [Cupertino], Virtual XE Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), "
        f"Version 17.9.1a, RELEASE SOFTWARE (fc3)\n"
        f"Technical Support: http://www.cisco.com/techsupport\n"
        f"Copyright (c) 1986-2022 by Cisco Systems, Inc.\n"
        f"Compiled Tue 20-Sep-22 05:58 by mcpre\n\n"
        f"ROM: IOS-XE ROMMON\n\n"
        f"NAMS-{host} uptime is 2 days, 14 hours, 33 minutes\n"
        f"System returned to ROM by reload\n"
        f"System image file is 'bootflash:/packages.conf'\n\n"
        f"cisco CSR1000V (VXE) processor with 2168667K/6147K bytes of memory.\n"
        f"Processor board ID 9KIBQAQ3OPE\n"
        f"4 Gigabit Ethernet interfaces\n"
        f"32768K bytes of non-volatile configuration memory.\n"
        f"3018864K bytes of physical memory.\n"
        f"Configuration register is 0x2102\n"
    )

    cmd_lower = command.strip().lower()

    if "interface brief" in cmd_lower:
        # Return device-specific or default interface table
        for key in _interface_brief:
            if key.lower() in host.lower():
                return _interface_brief[key]
        return _interface_brief["default"]

    elif "show version" in cmd_lower:
        return _show_version

    elif "running-config" in cmd_lower or "running config" in cmd_lower:
        # Realistic mock running-config. MUST contain '!' markers so the
        # backup validator recognises this as a real Cisco configuration.
        return (
            "!\n"
            "! Last configuration change at 22:00:01 UTC Sun May 17 2026\n"
            "! NVRAM config last updated at 21:55:00 UTC Sun May 17 2026\n"
            "!\n"
            f"version 17.9\n"
            "service timestamps debug datetime msec\n"
            "service timestamps log datetime msec\n"
            "service password-encryption\n"
            "!\n"
            f"hostname NAMS-{host}\n"
            "!\n"
            "ip domain-name nams.local\n"
            "!\n"
            "username cisco privilege 15 password 7 0822455D0A16\n"
            "!\n"
            "ip ssh version 2\n"
            "ip ssh time-out 60\n"
            "!\n"
            "interface GigabitEthernet0/0\n"
            " ip address 192.168.1.1 255.255.255.0\n"
            " no shutdown\n"
            "!\n"
            "interface Loopback0\n"
            " ip address 1.1.1.1 255.255.255.255\n"
            "!\n"
            "router ospf 1\n"
            " router-id 1.1.1.1\n"
            " network 192.168.1.0 0.0.0.255 area 0\n"
            "!\n"
            "line vty 0 4\n"
            " login local\n"
            " transport input ssh\n"
            "!\n"
            "end\n"
        )

    elif "vlan brief" in cmd_lower or "vlan br" in cmd_lower:
        # Mock output for `show vlan brief`.
        # Reflects the VLANs defined in vlan_config.json (10, 20, 30, 40, 99).
        # Format matches real Cisco IOS output exactly — fixed-width columns.
        return (
            "VLAN Name                             Status    Ports\n"
            "---- -------------------------------- --------- -------------------------------\n"
            "1    default                          active    Gi0/0\n"
            "10   MANAGEMENT                       active    \n"
            "20   USERS                            active    Gi0/1\n"
            "30   SERVERS                          active    Gi0/2\n"
            "40   VOICE                            active    \n"
            "99   NATIVE                           active    \n"
            "1002 fddi-default                     act/unsup \n"
            "1003 token-ring-default               act/unsup \n"
            "1004 fddinet-default                  act/unsup \n"
            "1005 trnet-default                    act/unsup \n"
        )

    elif "processes cpu" in cmd_lower:
        # Mock output for CPU utilization
        return (
            "CPU utilization for five seconds: 12%/4%; one minute: 15%; five minutes: 11%\n"
            " PID Runtime(ms)     Invoked      uSecs   5Sec   1Min   5Min TTY Process\n"
            "   1           0           2          0  0.00%  0.00%  0.00%   0 Chunk Manager\n"
            "   2           0           2          0  0.00%  0.00%  0.00%   0 Load Meter\n"
        )

    elif "show memory" in cmd_lower:
        # Mock output for Memory utilization
        return (
            "                Head    Total(b)     Used(b)     Free(b)   Lowest(b)  Largest(b)\n"
            "Processor   662C1000   301886400    64350000   237536400   230000000   235000000\n"
            "      I/O   7D9A4000    39714000     9102000    30612000    29000000    30000000\n"
        )

    else:
        return f"% Mock: No output defined for '{command}'\n"




# ---------------------------------------------------------------------------
# DeviceProfile — Structured device credential container
# ---------------------------------------------------------------------------

@dataclass
class DeviceProfile:
    """
    Immutable data container for a single network device's connection details.

    Using a dataclass instead of a plain dict provides:
      - Type hints (IDE autocomplete, mypy checking)
      - Clear documentation of required fields
      - Automatic __repr__ for debugging (but we override to hide passwords)
    """

    host: str
    username: str
    password: str
    device_type: str = "cisco_ios"
    port: int = 22
    secret: str = ""         # Enable/secret password
    timeout: int = 30        # Connection timeout (seconds)
    session_log: Optional[str] = None  # Optional: log all SSH I/O to a file

    def __repr__(self) -> str:
        """Never expose passwords in logs or debug output."""
        return (
            f"DeviceProfile(host={self.host!r}, user={self.username!r}, "
            f"device_type={self.device_type!r}, port={self.port})"
        )

    def to_netmiko_dict(self) -> dict:
        """
        Convert this profile to the dictionary format Netmiko expects.

        Netmiko's ConnectHandler accepts keyword arguments matching Cisco
        SSH parameters. We map our clean dataclass fields to that format.
        """
        params = {
            "device_type":  self.device_type,
            "host":         self.host,
            "username":     self.username,
            "password":     self.password,
            "port":         self.port,
            "timeout":      self.timeout,
            # `secret` is the enable password — used to enter privileged mode
            "secret":       self.secret,
            # `global_delay_factor` multiplies all internal timing delays.
            # 1 = normal, 2 = for slow/laggy devices. Good for GNS3/Packet Tracer.
            "global_delay_factor": 2,
            # Disable host key checking in lab environments.
            # In production, REMOVE this and use known_hosts verification.
            "conn_timeout": self.timeout,
        }
        # Only add session log if specified (useful for deep debugging)
        if self.session_log:
            params["session_log"] = self.session_log
        return params


# ---------------------------------------------------------------------------
# DeviceConnector — SSH session lifecycle manager
# ---------------------------------------------------------------------------

class DeviceConnector:
    """
    Manages the full lifecycle of an SSH session to a network device.

    Usage (context manager — recommended):
    ----------------------------------------
        with DeviceConnector(profile) as conn:
            output = conn.send_command("show ip interface brief")

    Usage (manual — use only if you need fine-grained control):
    ----------------------------------------
        conn = DeviceConnector(profile)
        conn.connect()
        output = conn.send_command("show ip interface brief")
        conn.disconnect()
    """

    def __init__(self, profile: DeviceProfile) -> None:
        self.profile = profile
        self._connection: Optional[ConnectHandler] = None   # Netmiko handle
        self._is_connected: bool = False

    # ------------------------------------------------------------------
    # Context Manager Protocol
    # ------------------------------------------------------------------

    def __enter__(self) -> "DeviceConnector":
        """Called when entering a `with` block — establishes SSH connection."""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        """
        Called when leaving a `with` block (even on exception).
        Always disconnect cleanly.
        Return False = don't suppress any exceptions (let them propagate).
        """
        self.disconnect()
        return False  # Do not suppress exceptions

    # ------------------------------------------------------------------
    # Connection Management
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """
        Establish SSH session to the device.

        Raises:
            AuthenticationException  → Wrong username/password or secret
            NetmikoTimeoutException  → Device unreachable or slow
            SSHException             → SSH protocol-level failure
            Exception                → Any other unexpected error
        """
        if os.getenv("MOCK_ROUTER", "").lower() == "true":
            log.warning("MOCK_ROUTER is enabled. Simulating successful connection without network.")
            self._is_connected = True
            return

        log.info(f"Attempting SSH connection → {self.profile}")

        try:
            # ConnectHandler is Netmiko's main entry point.
            # It performs the full SSH handshake, logs in, enters enable
            # mode (if secret is set), and sends `terminal length 0`
            # to prevent IOS from paginating long outputs.
            self._connection = ConnectHandler(**self.profile.to_netmiko_dict())

            # Enter privileged EXEC mode if a secret/enable password is set.
            # In privileged mode (prompt ends with #) you can run all show
            # commands. Without it, you're stuck at user mode (prompt: >).
            if self.profile.secret:
                log.debug("Entering privileged EXEC mode (enable)...")
                self._connection.enable()

            self._is_connected = True
            prompt = self._connection.find_prompt()
            log.info(
                f"✓ Connected to {self.profile.host} | "
                f"Prompt: {prompt!r} | "
                f"Device type: {self.profile.device_type}"
            )

        except AuthenticationException as exc:
            # Authentication failed — wrong credentials or AAA server rejected
            log.error(
                f"Authentication FAILED for {self.profile.host}. "
                f"Check username/password/secret in .env → {exc}"
            )
            raise

        except NetmikoTimeoutException as exc:
            # TCP connection timed out — device unreachable or firewall blocking
            log.error(
                f"Connection TIMEOUT to {self.profile.host}:{self.profile.port}. "
                f"Verify: (1) device is powered on, (2) IP is correct, "
                f"(3) SSH is enabled on device → {exc}"
            )
            raise

        except SSHException as exc:
            # SSH protocol error — often means SSH is disabled on the device
            # Fix: `ip ssh version 2` on the Cisco device
            log.error(
                f"SSH protocol error on {self.profile.host}. "
                f"Ensure SSH is configured: `crypto key generate rsa` "
                f"and `ip ssh version 2` → {exc}"
            )
            raise

        except Exception as exc:
            # Catch-all for unexpected failures — log with full traceback
            log.exception(f"Unexpected error connecting to {self.profile.host}: {exc}")
            raise

    def disconnect(self) -> None:
        """
        Cleanly close the SSH session and free resources.
        Safe to call multiple times (idempotent).
        """
        if self._connection and self._is_connected:
            try:
                self._connection.disconnect()
                self._is_connected = False
                log.info(f"SSH session closed for {self.profile.host}")
            except Exception as exc:
                # Disconnect rarely fails, but log it if it does
                log.warning(f"Error during disconnect from {self.profile.host}: {exc}")

    # ------------------------------------------------------------------
    # Command Execution
    # ------------------------------------------------------------------

    def send_command(self, command: str, expect_string: Optional[str] = None) -> str:
        """
        Send a single show/exec command and return the device output.

        Args:
            command       : The IOS command string (e.g., "show ip interface brief")
            expect_string : Optional regex for a custom end-of-output marker.
                            Netmiko waits for the device prompt by default.

        Returns:
            Raw string output from the device (without the command echo or prompt)

        Raises:
            RuntimeError             → Called before connect()
            NetmikoTimeoutException  → Device didn't respond within cmd_timeout
        """
        if not self._is_connected:
            raise RuntimeError(
                "send_command() called before connect(). "
                "Use 'with DeviceConnector(profile) as conn:' pattern."
            )

        if os.getenv("MOCK_ROUTER", "").lower() == "true":
            log.info(f"→ [MOCK] Intercepted command: '{command}'")
            return _get_mock_output(command, self.profile.host)


        log.debug(f"→ Sending command: '{command}' to {self.profile.host}")

        try:
            # send_command() sends the command and blocks until it sees
            # the device prompt (or expect_string) in the returned text.
            # It automatically strips the command echo and trailing prompt.
            output = self._connection.send_command(
                command_string=command,
                expect_string=expect_string,
                read_timeout=float(settings.CMD_TIMEOUT),
            )
            log.debug(f"← Received {len(output)} chars from {self.profile.host}")
            return output

        except NetmikoTimeoutException as exc:
            log.error(
                f"Command '{command}' timed out on {self.profile.host}. "
                f"Try increasing CMD_TIMEOUT in .env → {exc}"
            )
            raise

        except Exception as exc:
            log.exception(f"Error executing '{command}' on {self.profile.host}: {exc}")
            raise

    # ------------------------------------------------------------------
    # Configuration Execution — WRITE OPERATIONS
    # ------------------------------------------------------------------

    def send_config_set(
        self,
        config_commands: list,
        save_config: bool = False,
    ) -> str:
        """
        Send configuration commands to the device in config-terminal mode.

        Critical difference from send_command():
        -----------------------------------------
        send_command()    → EXEC mode   → read-only (show, ping, traceroute)
        send_config_set() → CONFIG mode → write operations (changes running-config)

        Netmiko's send_config_set() automatically:
          1. Enters global config mode: `configure terminal`
          2. Sends each command in the list sequentially
          3. Exits config mode: `end`

        This means your command list should NOT include 'configure terminal'
        or 'end' — Netmiko handles those for you.

        Why this matters for safety:
        ------------------------------
        Unlike send_command(), mistakes here CHANGE THE DEVICE STATE.
        Always use dry_run=True in VlanManager when testing to see the
        command list without actually sending it.

        Args:
            config_commands : Ordered list of IOS configuration commands.
                              Example: ["vlan 10", " name MANAGEMENT",
                                        "interface Gi0/1", " switchport mode access"]
            save_config     : If True, runs `write memory` after applying.
                              Writes running-config to startup-config (NVRAM).
                              Without this, config is lost on reboot.

        Returns:
            String output from the device (echoed commands + any IOS messages).

        Raises:
            RuntimeError             → Called before connect()
            NetmikoTimeoutException  → Device unresponsive during config push
        """
        if not self._is_connected:
            raise RuntimeError(
                "send_config_set() called before connect(). "
                "Use 'with DeviceConnector(profile) as conn:' pattern."
            )

        if os.getenv("MOCK_ROUTER", "").lower() == "true":
            log.info(
                f"→ [MOCK] Would apply {len(config_commands)} config commands "
                f"to {self.profile.host}"
            )
            for cmd in config_commands:
                log.debug(f"  [MOCK CONFIG] {cmd}")

            result = (
                f"[MOCK] configure terminal\n"
                + "\n".join(f"[MOCK] {cmd}" for cmd in config_commands)
                + "\n[MOCK] end\n"
                + f"[MOCK] Applied {len(config_commands)} commands successfully."
            )
            if save_config:
                result += "\n[MOCK] write memory\n[MOCK] Building configuration...\n[OK]"
            return result

        log.debug(
            f"→ Sending {len(config_commands)} config commands "
            f"to {self.profile.host}"
        )

        # send_config_set() enters conf-t, sends all commands, then exits.
        # It returns the combined output from all command echoes.
        output = self._connection.send_config_set(config_commands)

        if save_config:
            # save_config() runs `write memory` / `copy run start` automatically,
            # choosing the right command based on the device_type.
            save_output = self._connection.save_config()
            log.info(f"✓ Configuration saved to NVRAM on {self.profile.host}")
            output += f"\n{save_output}"

        log.debug(
            f"← Config push complete on {self.profile.host} "
            f"({len(output)} chars returned)"
        )
        return output

    # ------------------------------------------------------------------
    # Convenience Properties
    # ------------------------------------------------------------------


    @property
    def is_connected(self) -> bool:
        """True if an active SSH session exists."""
        return self._is_connected

    @property
    def hostname(self) -> str:
        """Device IP/hostname from the profile."""
        return self.profile.host


# ---------------------------------------------------------------------------
# Factory function — creates a DeviceProfile from environment variables
# ---------------------------------------------------------------------------

def create_profile_from_env() -> DeviceProfile:
    """
    Build a DeviceProfile by reading all values from environment variables
    (loaded via config/settings.py from .env).

    This keeps main.py clean — it just calls this function and gets a ready
    profile without caring about WHERE the values come from.
    """
    return DeviceProfile(
        host=settings.DEVICE_HOST,
        port=settings.DEVICE_PORT,
        username=settings.DEVICE_USERNAME,
        password=settings.DEVICE_PASSWORD,
        secret=settings.DEVICE_SECRET,
        device_type=settings.DEVICE_TYPE,
        timeout=settings.SSH_TIMEOUT,
    )
