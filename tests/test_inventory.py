"""
tests/test_inventory.py
=======================
Unit tests for core/inventory.py

Tests validate:
  - Correct JSON parsing into InventoryDevice objects
  - Defaults inheritance from the 'defaults' block
  - Filtering by site, role, and tags
  - Graceful handling of missing 'host' fields (skipped, not crashed)
  - FileNotFoundError for missing inventory file
"""

import json
import pytest
from pathlib import Path

from core.inventory import load_inventory, InventoryDevice


# ---------------------------------------------------------------------------
# Fixture: write a temporary devices.json for each test
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_inventory(tmp_path) -> Path:
    """Write a minimal test inventory JSON and return its path."""
    data = {
        "defaults": {
            "device_type": "cisco_ios",
            "port": 22,
            "timeout": 30,
            "commands": ["show ip interface brief"]
        },
        "devices": [
            {
                "id": "R1",
                "label": "Router One",
                "host": "192.168.1.1",
                "username": "admin",
                "password": "cisco",
                "secret": "cisco",
                "site": "HQ",
                "role": "router",
                "tags": ["core", "gateway"]
            },
            {
                "id": "R2",
                "label": "Router Two",
                "host": "192.168.2.1",
                "username": "admin",
                "password": "cisco",
                "secret": "cisco",
                "site": "BRANCH",
                "role": "router",
                "tags": ["edge"]
            },
            {
                "id": "SW1",
                "label": "Switch One",
                "host": "192.168.1.10",
                "username": "admin",
                "password": "cisco",
                "secret": "cisco",
                "site": "HQ",
                "role": "switch",
                "tags": ["access"]
            },
            {
                # Bad entry — missing 'host' — should be skipped gracefully
                "id": "BAD",
                "label": "Broken entry"
            }
        ]
    }
    inventory_file = tmp_path / "devices.json"
    inventory_file.write_text(json.dumps(data))
    return inventory_file


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestLoadInventory:

    def test_loads_valid_devices(self, temp_inventory):
        """Should load 3 valid devices and skip 1 bad entry."""
        devices = load_inventory(path=temp_inventory)
        assert len(devices) == 3

    def test_device_fields_populated(self, temp_inventory):
        """First device should have all expected fields."""
        devices = load_inventory(path=temp_inventory)
        r1 = next(d for d in devices if d.id == "R1")
        assert r1.host == "192.168.1.1"
        assert r1.site == "HQ"
        assert r1.role == "router"
        assert "core" in r1.tags

    def test_defaults_inherited(self, temp_inventory):
        """Devices without explicit device_type should inherit from defaults."""
        devices = load_inventory(path=temp_inventory)
        assert all(d.device_type == "cisco_ios" for d in devices)

    def test_filter_by_site(self, temp_inventory):
        """filter_site='HQ' should return only R1 and SW1."""
        devices = load_inventory(path=temp_inventory, filter_site="HQ")
        assert len(devices) == 2
        assert all(d.site == "HQ" for d in devices)

    def test_filter_by_role(self, temp_inventory):
        """filter_role='switch' should return only SW1."""
        devices = load_inventory(path=temp_inventory, filter_role="switch")
        assert len(devices) == 1
        assert devices[0].id == "SW1"

    def test_filter_by_tags(self, temp_inventory):
        """filter_tags=['core'] should return only R1."""
        devices = load_inventory(path=temp_inventory, filter_tags=["core"])
        assert len(devices) == 1
        assert devices[0].id == "R1"

    def test_filter_site_case_insensitive(self, temp_inventory):
        """Site filter should be case-insensitive."""
        devices = load_inventory(path=temp_inventory, filter_site="hq")
        assert len(devices) == 2

    def test_missing_file_raises(self, tmp_path):
        """Should raise FileNotFoundError for a non-existent inventory."""
        with pytest.raises(FileNotFoundError):
            load_inventory(path=tmp_path / "missing.json")

    def test_to_profile_conversion(self, temp_inventory):
        """InventoryDevice.to_profile() should return a valid DeviceProfile."""
        from core.connector import DeviceProfile
        devices = load_inventory(path=temp_inventory)
        profile = devices[0].to_profile()
        assert isinstance(profile, DeviceProfile)
        assert profile.host == devices[0].host
        assert profile.port == devices[0].port


class TestInventoryDevice:

    def test_repr_shows_id_and_host(self):
        """repr should expose id and host for debugging."""
        device = InventoryDevice(
            {"id": "R1", "host": "10.0.0.1", "site": "HQ", "role": "router"},
            defaults={}
        )
        r = repr(device)
        assert "R1" in r
        assert "10.0.0.1" in r
