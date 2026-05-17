"""
config/settings.py
==================
Central configuration loader for NAMS.

Why a dedicated settings module?
---------------------------------
- Single source of truth for all configuration values
- All environment variables are read and validated HERE, not scattered across
  the codebase. If a variable is missing, you get a clear error at startup
  rather than a cryptic AttributeError deep in the code.
- The rest of the application imports from this module, making testing easy
  (just mock this module's values).

Networking concept — Why environment variables for credentials?
----------------------------------------------------------------
In real network operations, devices hold critical infrastructure access.
Hardcoding credentials means anyone with repo access can access your devices.
Environment variables separate secrets from code — a core DevSecOps principle.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Load .env file into os.environ
# ---------------------------------------------------------------------------
# find_dotenv() searches upward from the current directory to locate .env
# override=False means existing shell variables take precedence over .env
# This lets you override settings per-session without editing files.
BASE_DIR = Path(__file__).resolve().parent.parent  # Project root
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)


def _require(key: str) -> str:
    """Read a required environment variable; raise clearly if missing."""
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"[NAMS] Required environment variable '{key}' is not set.\n"
            f"  → Copy .env.example to .env and fill in your values."
        )
    return value


# ---------------------------------------------------------------------------
# Device Connection Settings
# ---------------------------------------------------------------------------
DEVICE_HOST: str = _require("DEVICE_HOST")
DEVICE_PORT: int = int(os.getenv("DEVICE_PORT", "22"))
DEVICE_USERNAME: str = _require("DEVICE_USERNAME")
DEVICE_PASSWORD: str = _require("DEVICE_PASSWORD")
DEVICE_SECRET: str = os.getenv("DEVICE_SECRET", "")   # Optional if priv 15
DEVICE_TYPE: str = os.getenv("DEVICE_TYPE", "cisco_ios")

# SSH timing (seconds)
SSH_TIMEOUT: int = int(os.getenv("SSH_TIMEOUT", "30"))
CMD_TIMEOUT: int = int(os.getenv("CMD_TIMEOUT", "60"))

# ---------------------------------------------------------------------------
# Logging Settings
# ---------------------------------------------------------------------------
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE: str = os.getenv("LOG_FILE", "logs/nams.log")
LOG_DIR: Path = BASE_DIR / Path(LOG_FILE).parent

# Ensure log directory exists (won't fail if already present)
LOG_DIR.mkdir(parents=True, exist_ok=True)
