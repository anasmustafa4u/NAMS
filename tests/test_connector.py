"""
tests/test_connector.py
=======================
Unit tests for core/connector.py

Why unit tests?
---------------
- Verifies your logic works WITHOUT needing a real Cisco device
- Uses `unittest.mock` to simulate (mock) Netmiko's behavior
- Industry practice: CI/CD pipelines run tests on every commit

Run with:
    pytest tests/ -v
"""

import pytest
from unittest.mock import MagicMock, patch

# Import the modules under test
from core.connector import DeviceProfile, DeviceConnector


# ---------------------------------------------------------------------------
# Test DeviceProfile
# ---------------------------------------------------------------------------

class TestDeviceProfile:
    """Tests for the DeviceProfile data container."""

    def test_default_values(self):
        """Verify default port and device_type are set correctly."""
        profile = DeviceProfile(
            host="192.168.1.1",
            username="admin",
            password="cisco",
        )
        assert profile.port == 22
        assert profile.device_type == "cisco_ios"
        assert profile.secret == ""

    def test_repr_hides_password(self):
        """Security: password must NOT appear in string representation."""
        profile = DeviceProfile(
            host="10.0.0.1",
            username="admin",
            password="supersecret",
        )
        repr_string = repr(profile)
        assert "supersecret" not in repr_string
        assert "10.0.0.1" in repr_string

    def test_to_netmiko_dict_keys(self):
        """Verify all required Netmiko keys are present."""
        profile = DeviceProfile(
            host="10.0.0.1",
            username="admin",
            password="cisco",
        )
        netmiko_dict = profile.to_netmiko_dict()
        required_keys = ["device_type", "host", "username", "password", "port"]
        for key in required_keys:
            assert key in netmiko_dict, f"Missing key: {key}"


# ---------------------------------------------------------------------------
# Test DeviceConnector (using mocks — no real device needed)
# ---------------------------------------------------------------------------

class TestDeviceConnector:
    """Tests for DeviceConnector SSH session management."""

    def _make_profile(self) -> DeviceProfile:
        return DeviceProfile(
            host="192.168.1.1",
            username="admin",
            password="cisco",
            secret="cisco",
        )

    @patch("core.connector.ConnectHandler")  # Replace real SSH with a mock
    def test_connect_success(self, mock_handler):
        """Verify successful connection sets is_connected=True."""
        # Configure mock to behave like a real Netmiko connection
        mock_conn = MagicMock()
        mock_conn.find_prompt.return_value = "Router#"
        mock_handler.return_value = mock_conn

        profile = self._make_profile()
        connector = DeviceConnector(profile)
        connector.connect()

        assert connector.is_connected is True
        mock_handler.assert_called_once()  # Ensure ConnectHandler was called

    @patch("core.connector.ConnectHandler")
    def test_send_command_returns_output(self, mock_handler):
        """Verify send_command returns device output correctly."""
        mock_conn = MagicMock()
        mock_conn.find_prompt.return_value = "Router#"
        # Simulate device returning interface brief output
        mock_conn.send_command.return_value = (
            "GigabitEthernet0/0  192.168.1.1  YES NVRAM up  up"
        )
        mock_handler.return_value = mock_conn

        profile = self._make_profile()
        with DeviceConnector(profile) as conn:
            output = conn.send_command("show ip interface brief")

        assert "GigabitEthernet" in output
        mock_conn.send_command.assert_called_once()

    @patch("core.connector.ConnectHandler")
    def test_send_command_before_connect_raises(self, mock_handler):
        """Verify send_command raises RuntimeError if called before connect."""
        profile = self._make_profile()
        connector = DeviceConnector(profile)
        # Don't call connect() — should raise

        with pytest.raises(RuntimeError, match="called before connect"):
            connector.send_command("show ip interface brief")

    @patch("core.connector.ConnectHandler")
    def test_context_manager_disconnects_on_exception(self, mock_handler):
        """Verify __exit__ calls disconnect even when an exception occurs."""
        mock_conn = MagicMock()
        mock_conn.find_prompt.return_value = "Router#"
        mock_conn.send_command.side_effect = Exception("Simulated error")
        mock_handler.return_value = mock_conn

        profile = self._make_profile()

        with pytest.raises(Exception, match="Simulated error"):
            with DeviceConnector(profile) as conn:
                conn.send_command("show version")

        # disconnect() must have been called despite the exception
        mock_conn.disconnect.assert_called_once()

    @patch("core.connector.ConnectHandler")
    def test_authentication_exception_propagates(self, mock_handler):
        """Verify AuthenticationException is not silently swallowed."""
        from netmiko.exceptions import AuthenticationException
        mock_handler.side_effect = AuthenticationException("Bad credentials")

        profile = self._make_profile()
        connector = DeviceConnector(profile)

        with pytest.raises(AuthenticationException):
            connector.connect()

        assert connector.is_connected is False
