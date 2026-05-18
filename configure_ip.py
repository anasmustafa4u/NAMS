#!/usr/bin/env python3
"""
configure_ip.py
===============
NAMS Utility — Interface IP Configuration Tool.

This script allows a network manager to dynamically configure or update
IP addresses on specific router/switch interfaces. It connects securely via
SSH, pushes configuration commands, and runs a diagnostic show command
to verify the changes instantly.

Run:
    python configure_ip.py --interface GigabitEthernet0/1 --ip 10.0.99.1 --mask 255.255.255.0
"""

import sys
import argparse
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from core.logger import setup_logger, log
from core.connector import DeviceConnector, create_profile_from_env
from core.formatter import print_banner, print_section, print_error, print_success

console = Console()

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="configure_ip.py",
        description="NAMS Network Manager Utility — Interface IP Configurator"
    )
    parser.add_argument(
        "--interface",
        required=True,
        help="Interface to configure (e.g., GigabitEthernet0/1, Loopback1)"
    )
    parser.add_argument(
        "--ip",
        required=True,
        help="New IP address to assign (e.g., 10.0.99.1)"
    )
    parser.add_argument(
        "--mask",
        default="255.255.255.0",
        help="Subnet mask (default: 255.255.255.0)"
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save configuration changes to startup-config (write memory)"
    )
    return parser.parse_args()

def configure_interface_ip():
    args = _parse_args()
    
    print_banner()
    console.print(Panel(
        f"[bold white]IP Interface Configuration Tool[/bold white]\n"
        f"[cyan]Targeting:[/cyan] [bold]{args.interface}[/bold] ➔ [green]{args.ip} {args.mask}[/green]",
        title="🌐 NAMS Provisioning Engine",
        border_style="cyan"
    ))

    # 1. Load profile
    try:
        profile = create_profile_from_env()
    except EnvironmentError as exc:
        print_error(str(exc))
        sys.exit(1)

    # 2. Construct the configuration commands
    # To configure an IP on a Cisco interface, we enter config mode, select the interface,
    # apply the IP address, and make sure it is turned on with 'no shutdown'.
    config_cmds = [
        f"interface {args.interface}",
        f"ip address {args.ip} {args.mask}",
        "no shutdown"
    ]

    console.print(f"  [cyan]Generated commands to be sent:[/cyan]")
    for cmd in config_cmds:
        console.print(f"    [dim]➔[/dim] [yellow]{cmd}[/yellow]")
    console.print()

    # 3. Connect and Apply
    print_section("Applying Configuration Changes")
    try:
        with DeviceConnector(profile) as conn:
            console.print(f"  [green]✓[/green] SSH connected to [bold]{profile.host}[/bold]...")
            
            # Send config commands
            output = conn.send_config_set(config_cmds, save_config=args.save)
            
            console.print()
            console.print(Panel(
                output,
                title="Cisco Router Config Session Log",
                border_style="dim"
            ))
            
            # 4. Verify the changes live
            print_section("Verifying Interface State")
            console.print("  Retrieving updated interface table...")
            verify_output = conn.send_command("show ip interface brief")
            
            # Parse and display inside a beautiful table
            from core.formatter import print_interface_table
            print_interface_table(verify_output, profile.host)
            
            print_success(f"IP address successfully applied to {args.interface}!")

    except Exception as exc:
        log.exception(f"IP configuration failed: {exc}")
        print_error(f"Failed to apply IP configuration: {exc}")
        sys.exit(1)

if __name__ == "__main__":
    setup_logger()
    configure_interface_ip()
