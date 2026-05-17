"""
tests/test_formatter.py
=======================
Unit tests for core/formatter.py — specifically the interface parser.
"""

import pytest
from core.formatter import parse_interface_brief


# Realistic `show ip interface brief` output from a Cisco IOS router.
# IMPORTANT: Cisco IOS uses FIXED-WIDTH columns.
# The "Status" and "Protocol" columns are separated by 2+ spaces.
# "administratively down" is followed by a single space then "down" —
# but there are 2+ spaces between "down" (status) and "down" (protocol).
SAMPLE_OUTPUT = (
    "Interface              IP-Address      OK? Method Status                Protocol\n"
    "GigabitEthernet0/0     192.168.1.1     YES NVRAM  up                    up\n"
    "GigabitEthernet0/1     10.0.0.1        YES NVRAM  up                    up\n"
    "GigabitEthernet0/2     unassigned      YES unset  administratively down  down\n"
    "Loopback0              1.1.1.1         YES NVRAM  up                    up\n"
)

EMPTY_OUTPUT = """\
Interface              IP-Address      OK? Method Status                Protocol
"""


class TestParseInterfaceBrief:

    def test_parses_correct_count(self):
        """Should parse all 4 interface rows."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        assert len(result) == 4

    def test_parses_ip_address(self):
        """First interface should have correct IP."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        assert result[0]["ip_address"] == "192.168.1.1"

    def test_parses_unassigned(self):
        """Interfaces without IPs should have 'unassigned'."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        assert result[2]["ip_address"] == "unassigned"

    def test_admin_down_status(self):
        """Admin down interface should capture full status string."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        assert "administratively down" in result[2]["status"].lower()

    def test_loopback_interface(self):
        """Loopback interface should be parsed correctly."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        loopback = next(
            (i for i in result if "Loopback" in i["interface"]), None
        )
        assert loopback is not None
        assert loopback["ip_address"] == "1.1.1.1"

    def test_empty_output_returns_empty_list(self):
        """Header-only output should return an empty list."""
        result = parse_interface_brief(EMPTY_OUTPUT)
        assert result == []

    def test_interface_names_present(self):
        """All interface names should be non-empty strings."""
        result = parse_interface_brief(SAMPLE_OUTPUT)
        for iface in result:
            assert isinstance(iface["interface"], str)
            assert len(iface["interface"]) > 0
