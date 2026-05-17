"""
tests/conftest.py
=================
Pytest shared fixtures and session-wide setup.

conftest.py is automatically discovered by pytest — no imports needed.
Fixtures defined here are available to ALL test files in the tests/ directory.

Key fixture here: mock_env
  - Injects fake environment variables BEFORE config/settings.py is imported
  - Prevents the EnvironmentError that fires when DEVICE_HOST isn't in .env
  - This is the correct way to test modules that read env vars at import time
"""

import os
import sys
import pytest


# ---------------------------------------------------------------------------
# session-scoped env patch — runs ONCE before any tests are collected
# ---------------------------------------------------------------------------

def pytest_configure(config):
    """
    Called very early by pytest, before test collection.
    We set fake env vars here so that when settings.py is imported
    during collection, it finds valid values and doesn't raise.

    MOCK_ROUTER is explicitly set to False so that connector tests
    exercise real mock patching (unittest.mock) rather than the
    global env-level shortcut.
    """
    os.environ.setdefault("DEVICE_HOST",     "192.168.1.1")
    os.environ.setdefault("DEVICE_USERNAME", "test_user")
    os.environ.setdefault("DEVICE_PASSWORD", "test_pass")
    os.environ.setdefault("DEVICE_SECRET",   "test_secret")
    os.environ.setdefault("DEVICE_TYPE",     "cisco_ios")
    os.environ.setdefault("SSH_TIMEOUT",     "10")
    os.environ.setdefault("CMD_TIMEOUT",     "30")
    os.environ.setdefault("LOG_LEVEL",       "DEBUG")
    os.environ.setdefault("LOG_FILE",        "logs/test_nams.log")

    # Disable mock mode during tests — individual tests that need it
    # can set os.environ["MOCK_ROUTER"] = "true" inside the test itself.
    os.environ["MOCK_ROUTER"] = "false"
