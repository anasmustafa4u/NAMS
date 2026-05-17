"""
tests/test_output_writer.py
===========================
Unit tests for core/output_writer.py

Tests validate:
  - Output directory is created per device
  - Files are written with correct content
  - Multiple commands produce multiple files
  - Filenames are safe (no special chars)
  - Headers are present in saved files
"""

import pytest
from pathlib import Path
from unittest.mock import patch

from core.output_writer import OutputWriter, _command_to_filename


class TestCommandToFilename:
    """Tests for the filename sanitization helper."""

    def test_spaces_become_underscores(self):
        assert _command_to_filename("show ip interface brief") == "show_ip_interface_brief"

    def test_special_chars_removed(self):
        result = _command_to_filename("show version | include IOS")
        assert "|" not in result

    def test_lowercase_output(self):
        result = _command_to_filename("SHOW VERSION")
        assert result == result.lower()

    def test_long_command_truncated(self):
        long_cmd = "show " + "a" * 200
        result = _command_to_filename(long_cmd)
        assert len(result) <= 80


class TestOutputWriter:
    """Tests for the OutputWriter class."""

    def test_creates_device_directory(self, tmp_path):
        """Writer should create outputs/<device_id>/ directory."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
            assert writer.device_dir.exists()
            assert writer.device_dir.is_dir()

    def test_save_creates_file(self, tmp_path):
        """save() should create a .txt file."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
            path = writer.save("show version", "Cisco IOS XE 17.9")
            assert path.exists()
            assert path.suffix == ".txt"

    def test_saved_file_contains_output(self, tmp_path):
        """The raw output should appear in the saved file."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
            path = writer.save("show version", "Cisco IOS XE 17.9")
            content = path.read_text()
            assert "Cisco IOS XE 17.9" in content

    def test_saved_file_has_header(self, tmp_path):
        """Saved files should contain a NAMS header block."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
            path = writer.save("show version", "some output")
            content = path.read_text()
            assert "NAMS Automated Output Capture" in content
            assert "192.168.1.1" in content

    def test_multiple_commands_create_multiple_files(self, tmp_path):
        """Each save() call should produce a separate file."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(device_id="R1", device_host="192.168.1.1")
            writer.save("show version", "version output")
            writer.save("show ip interface brief", "interface output")
            files = list(writer.device_dir.glob("*.txt"))
            assert len(files) == 2

    def test_device_id_special_chars_sanitized(self, tmp_path):
        """Device IDs with special chars should be filesystem-safe."""
        with patch("core.output_writer.OUTPUTS_ROOT", tmp_path):
            writer = OutputWriter(
                device_id="sandbox-iosxe-latest-1.cisco.com",
                device_host="1.2.3.4"
            )
            # Directory should exist and not crash the OS
            assert writer.device_dir.exists()
