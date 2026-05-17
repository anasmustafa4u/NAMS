"""
main.py
=======
NAMS — Stage 1: SSH Connectivity Engine
Entry point for the Network Automation & Monitoring System.

What this script does:
-----------------------
1. Initializes logging (console + rotating file)
2. Loads device credentials from .env
3. Establishes an SSH session to a Cisco device via Netmiko
4. Executes `show ip interface brief`
5. Parses and displays the output as a formatted table
6. Handles and reports all errors with actionable guidance

Run:
    python main.py

Prerequisites:
    cp .env.example .env  # then fill in real credentials
    pip install -r requirements.txt
"""

import sys
import time

from netmiko.exceptions import (
    AuthenticationException,
    NetmikoTimeoutException,
)
from paramiko.ssh_exception import SSHException

# Core NAMS modules
from core.logger import setup_logger, log
from core.connector import DeviceConnector, create_profile_from_env
from core.formatter import (
    console,
    print_banner,
    print_section,
    print_connection_status,
    print_interface_table,
    print_raw_output,
    print_error,
    print_success,
)


# ===========================================================================
# Constants — commands to execute on the device
# ===========================================================================

# The primary command for Stage 1.
# `show ip interface brief` displays:
#   - All interfaces (physical + logical)
#   - Their assigned IP addresses
#   - Layer 1 Status (up/down = physical cable/signal)
#   - Layer 2 Protocol (up/down = data link layer negotiation)
PRIMARY_COMMAND = "show ip interface brief"

# Additional diagnostic commands (optional, shown as raw output)
EXTRA_COMMANDS = [
    "show version",         # IOS version, uptime, hardware model
    "show ip route",        # Routing table
]


# ===========================================================================
# Core workflow functions
# ===========================================================================

def run_stage1() -> int:
    """
    Execute the full Stage 1 workflow.

    Returns:
        0 on success, 1 on failure (for use as a shell exit code).
    """
    # -----------------------------------------------------------------------
    # Step 1: Print startup banner
    # -----------------------------------------------------------------------
    print_banner()
    console.print()

    # -----------------------------------------------------------------------
    # Step 2: Load device profile from .env
    # -----------------------------------------------------------------------
    print_section("Loading Device Profile")
    try:
        profile = create_profile_from_env()
        console.print(f"  [cyan]Target device:[/cyan]  [bold]{profile.host}[/bold]")
        console.print(f"  [cyan]Device type  :[/cyan]  {profile.device_type}")
        console.print(f"  [cyan]SSH port     :[/cyan]  {profile.port}")
        console.print(f"  [cyan]Username     :[/cyan]  {profile.username}")
        console.print()
    except EnvironmentError as exc:
        # Missing required .env variable — give the user an actionable message
        print_error(str(exc))
        console.print(
            "  [yellow]Fix:[/yellow] Run `cp .env.example .env` "
            "and fill in your device credentials.\n"
        )
        return 1

    # -----------------------------------------------------------------------
    # Step 3: Connect via SSH
    # -----------------------------------------------------------------------
    print_section("Establishing SSH Connection")
    start_time = time.monotonic()  # High-resolution timer for latency measurement

    try:
        # The `with` statement ensures disconnect() is always called,
        # even if an exception occurs mid-session.
        with DeviceConnector(profile) as conn:
            elapsed_connect = time.monotonic() - start_time
            print_connection_status(
                host=conn.hostname,
                success=True,
                detail=f"[dim](connected in {elapsed_connect:.2f}s)[/dim]",
            )
            console.print()

            # -----------------------------------------------------------
            # Step 4: Execute primary command
            # -----------------------------------------------------------
            print_section(f"Executing: {PRIMARY_COMMAND}")
            console.print(f"  [dim]Sending command to device...[/dim]")

            cmd_start = time.monotonic()
            raw_output = conn.send_command(PRIMARY_COMMAND)
            cmd_elapsed = time.monotonic() - cmd_start

            console.print(
                f"  [dim]Response received in {cmd_elapsed:.2f}s | "
                f"{len(raw_output)} characters[/dim]\n"
            )

            # -----------------------------------------------------------
            # Step 5: Parse and display formatted output
            # -----------------------------------------------------------
            print_section("Interface Summary")
            print_interface_table(raw_output, profile.host)

            # -----------------------------------------------------------
            # Step 6: (Optional) Run extra diagnostic commands
            # -----------------------------------------------------------
            run_extras = False  # Set to True to enable additional commands
            if run_extras:
                for cmd in EXTRA_COMMANDS:
                    print_section(f"Executing: {cmd}")
                    output = conn.send_command(cmd)
                    print_raw_output(cmd, output, profile.host)
                    console.print()

            # Session closes automatically here via __exit__
            total_elapsed = time.monotonic() - start_time
            print_success(
                f"Stage 1 complete — session with {profile.host} "
                f"finished in {total_elapsed:.2f}s"
            )
            return 0

    # -----------------------------------------------------------------------
    # Error handling — each case gives specific, actionable guidance
    # -----------------------------------------------------------------------

    except AuthenticationException:
        # SSH connected but credentials were rejected by the device
        print_error(
            f"Authentication failed for {profile.host}.\n\n"
            "  [bold]Troubleshooting checklist:[/bold]\n"
            "    1. Verify DEVICE_USERNAME and DEVICE_PASSWORD in .env\n"
            "    2. Verify DEVICE_SECRET (enable password) in .env\n"
            "    3. Check the device has `username <user> password <pass>` configured\n"
            "    4. Check AAA / RADIUS is not blocking the login\n"
            "    5. Packet Tracer: use `username cisco password cisco` on the device"
        )
        print_connection_status(profile.host, success=False, detail="Authentication failed")
        return 1

    except NetmikoTimeoutException:
        # TCP connection timed out — most common beginner issue
        print_error(
            f"Connection timed out reaching {profile.host}:{profile.port}.\n\n"
            "  [bold]Troubleshooting checklist:[/bold]\n"
            "    1. Can you ping the device? → `ping {profile.host}`\n"
            "    2. Is SSH enabled on device? → `ip ssh version 2`\n"
            "    3. Is the VTY line configured for SSH?\n"
            "       → `line vty 0 4 / transport input ssh`\n"
            "    4. Is there a firewall blocking port 22?\n"
            "    5. Packet Tracer: ensure the device is fully booted\n"
            "    6. Try increasing SSH_TIMEOUT in .env (current: "
            f"{profile.timeout}s)"
        )
        print_connection_status(profile.host, success=False, detail="Connection timeout")
        return 1

    except SSHException as exc:
        print_error(
            f"SSH protocol error: {exc}\n\n"
            "  [bold]Likely causes:[/bold]\n"
            "    1. SSH not configured on device: `crypto key generate rsa modulus 2048`\n"
            "    2. SSH version mismatch: `ip ssh version 2`\n"
            "    3. Packet Tracer limitation (supports SSH v1 only in some versions)"
        )
        return 1

    except KeyboardInterrupt:
        console.print("\n  [yellow]⚠ Interrupted by user (Ctrl+C)[/yellow]\n")
        log.warning("Session interrupted by user")
        return 1

    except Exception as exc:
        # Unexpected error — log full traceback for debugging
        log.exception(f"Unexpected error in run_stage1(): {exc}")
        print_error(f"An unexpected error occurred: {exc}")
        return 1


# ===========================================================================
# Entry point
# ===========================================================================

if __name__ == "__main__":
    # Initialize the logger FIRST — before any other imports might log
    setup_logger()
    log.info("=" * 60)
    log.info("NAMS Stage 1 — Starting")
    log.info("=" * 60)

    # Run the main workflow and exit with its return code
    # This lets shell scripts check `if [ $? -eq 0 ]` for success
    exit_code = run_stage1()

    log.info(f"NAMS Stage 1 — Finished with exit code {exit_code}")
    sys.exit(exit_code)
