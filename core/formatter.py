"""
core/formatter.py
=================
Output formatting utilities for NAMS CLI output.

Why a dedicated formatter module?
-----------------------------------
- Keeps display logic separate from connection/network logic (Separation of
  Concerns — a key software engineering principle)
- Easy to swap Rich for another library (e.g., tabulate, curses) in the future
- Reusable across multiple scripts and stages

Rich library concepts used here:
  - Console  → The main output object (writes to stdout with color support)
  - Panel    → A bordered box around content
  - Table    → Grid with styled headers and rows
  - Syntax   → Code/text with syntax highlighting
  - Spinner  → Animated progress indicator during long operations
"""

import re
from typing import List, Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box
from rich.text import Text
from rich.rule import Rule

# Shared console instance — use this everywhere for consistent output
console = Console()


# ---------------------------------------------------------------------------
# Banner / Header
# ---------------------------------------------------------------------------

def print_banner() -> None:
    """Display the NAMS application banner on startup."""
    banner_text = Text()
    banner_text.append("  NAMS  ", style="bold white on blue")
    banner_text.append("  Network Automation & Monitoring System", style="bold cyan")
    banner_text.append("\n  Stage 1 — SSH Connectivity Engine", style="dim")

    console.print(
        Panel(
            banner_text,
            border_style="blue",
            padding=(1, 4),
        )
    )


def print_section(title: str) -> None:
    """Print a visual section separator with a title."""
    console.print(Rule(f"[bold cyan]{title}[/bold cyan]", style="blue"))


# ---------------------------------------------------------------------------
# Connection Status
# ---------------------------------------------------------------------------

def print_connection_status(host: str, success: bool, detail: str = "") -> None:
    """
    Display a colored connection status line.

    Args:
        host    : Device IP or hostname
        success : True = connected, False = failed
        detail  : Optional extra info (prompt string, error message)
    """
    if success:
        status = Text("✓ CONNECTED", style="bold green")
        host_text = Text(host, style="bold white")
        console.print(f"  {status}  →  {host_text}  {detail}")
    else:
        status = Text("✗ FAILED", style="bold red")
        console.print(f"  {status}    →  {host}  [red]{detail}[/red]")


# ---------------------------------------------------------------------------
# `show ip interface brief` Parser & Formatter
# ---------------------------------------------------------------------------

def parse_interface_brief(raw_output: str) -> List[dict]:
    """
    Parse raw `show ip interface brief` output into a list of dictionaries.

    Cisco IOS output format (fixed-width columns):
    -----------------------------------------------
    Interface           IP-Address      OK? Method Status    Protocol
    GigabitEthernet0/0  192.168.1.1     YES NVRAM  up        up
    GigabitEthernet0/1  unassigned      YES unset  down      down

    We use a regular expression to extract each row's fields.
    This is a simplified parser — Stage 3 will use TextFSM/Genie for
    vendor-agnostic structured parsing.

    Args:
        raw_output: Raw string from `send_command("show ip interface brief")`

    Returns:
        List of dicts, one per interface row.
    """
    interfaces = []

    # Strategy: parse line-by-line, skipping the header row.
    # IOS `show ip interface brief` always has these fixed columns:
    #   Interface | IP-Address | OK? | Method | Status | Protocol
    # The tricky part: "Status" can be "administratively down" (two words).
    # So we can't simply split on whitespace — we need to handle the
    # multi-word status field.
    #
    # Approach: match the first four fields normally (\S+), then capture
    # everything up to the LAST whitespace-separated token as Status,
    # and the final token as Protocol.
    pattern = re.compile(
        r"^"                 # Start of line
        r"(\S+)"             # 1: Interface name
        r"\s+"
        r"(\S+)"             # 2: IP address (or 'unassigned')
        r"\s+"
        r"(YES|NO)"          # 3: OK?
        r"\s+"
        r"(\S+)"             # 4: Method
        r"\s+"
        r"(.+?)"             # 5: Status — non-greedy, can contain spaces
        r"\s{2,}"            # Separator: two or more spaces before Protocol
        r"(\S+)"             # 6: Protocol
        r"\s*$",             # End of line
        re.MULTILINE,
    )

    for match in pattern.finditer(raw_output):
        interface, ip, ok, method, status, protocol = match.groups()
        interfaces.append(
            {
                "interface": interface,
                "ip_address": ip,
                "ok": ok,
                "method": method,
                "status": status.strip(),
                "protocol": protocol,
            }
        )

    return interfaces


def print_interface_table(raw_output: str, device_host: str) -> None:
    """
    Parse and display `show ip interface brief` output as a Rich table.

    Args:
        raw_output  : Raw string from the device
        device_host : IP/hostname label for the table title
    """
    interfaces = parse_interface_brief(raw_output)

    if not interfaces:
        # Fallback: if parsing failed, just dump the raw output in a panel
        console.print(
            Panel(
                raw_output,
                title=f"[bold]Raw Output — {device_host}[/bold]",
                border_style="yellow",
            )
        )
        console.print("[yellow]  ⚠ Could not parse structured output. "
                      "Showing raw output above.[/yellow]")
        return

    # Build the Rich table
    table = Table(
        title=f"[bold]Interface Status — {device_host}[/bold]",
        box=box.ROUNDED,
        border_style="blue",
        header_style="bold cyan",
        show_lines=False,
    )

    # Define columns
    table.add_column("Interface",  style="bold white",  min_width=24)
    table.add_column("IP Address", style="cyan",        min_width=16)
    table.add_column("OK?",        justify="center",    min_width=5)
    table.add_column("Method",     style="dim",         min_width=8)
    table.add_column("Status",     min_width=20)
    table.add_column("Protocol",   justify="center",    min_width=10)

    # Populate rows with color-coded status
    for iface in interfaces:
        # Color Status column based on value
        status_val = iface["status"].lower()
        if status_val == "up":
            status_cell = "[bold green]up[/bold green]"
        elif "admin" in status_val:
            status_cell = "[bold yellow]administratively down[/bold yellow]"
        else:
            status_cell = "[bold red]down[/bold red]"

        # Color Protocol column
        proto_val = iface["protocol"].lower()
        protocol_cell = (
            "[bold green]up[/bold green]"
            if proto_val == "up"
            else "[bold red]down[/bold red]"
        )

        # OK? column color
        ok_cell = (
            "[green]YES[/green]" if iface["ok"] == "YES" else "[red]NO[/red]"
        )

        table.add_row(
            iface["interface"],
            iface["ip_address"],
            ok_cell,
            iface["method"],
            status_cell,
            protocol_cell,
        )

    console.print(table)
    console.print(
        f"  [dim]Total interfaces: {len(interfaces)} | "
        f"Up: {sum(1 for i in interfaces if i['status'] == 'up')} | "
        f"Down: {sum(1 for i in interfaces if i['status'] != 'up')}[/dim]\n"
    )


def print_raw_output(command: str, output: str, host: str) -> None:
    """
    Print raw command output in a styled panel.
    Used for commands that don't have a structured parser yet.
    """
    console.print(
        Panel(
            output.strip(),
            title=f"[bold cyan]{command}[/bold cyan]  ·  [dim]{host}[/dim]",
            border_style="cyan",
            padding=(0, 1),
        )
    )


def print_error(message: str) -> None:
    """Print a styled error message."""
    console.print(f"\n  [bold red]✗ ERROR:[/bold red] {message}\n")


def print_success(message: str) -> None:
    """Print a styled success message."""
    console.print(f"\n  [bold green]✓[/bold green] {message}\n")
