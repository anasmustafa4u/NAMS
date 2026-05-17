"""
core/logger.py
==============
Centralized logging setup using Loguru.

Why Loguru over the standard `logging` module?
------------------------------------------------
Standard logging requires ~15 lines of boilerplate (handlers, formatters,
levels). Loguru gives you beautiful, colored, structured logs in 3 lines
while remaining fully compatible with existing logging.Logger calls.

Log levels (in increasing severity):
  DEBUG    → Detailed diagnostic info (e.g., raw SSH bytes)
  INFO     → Normal operational messages (connected, command sent)
  WARNING  → Unexpected but recoverable (retry attempt)
  ERROR    → A specific operation failed (auth failure)
  CRITICAL → System cannot continue (no devices reachable)
"""

import sys
from pathlib import Path

from loguru import logger

# Import settings — this also triggers .env loading
from config.settings import LOG_LEVEL, LOG_FILE, BASE_DIR


def setup_logger() -> None:
    """
    Configure Loguru with two sinks:
      1. Console (stderr) — colored, human-readable, for development
      2. File             — structured, rotation-enabled, for audit trails

    Call this ONCE at application startup (in main.py).
    """

    # Remove Loguru's default handler so we control all output
    logger.remove()

    # ----------------------------------------------------------------
    # Sink 1: Console — colored output for the developer/operator
    # ----------------------------------------------------------------
    logger.add(
        sys.stderr,
        level=LOG_LEVEL,
        # Format breakdown:
        #   {time}     → Timestamp
        #   {level}    → Log level (INFO, ERROR, etc.)
        #   {name}     → Module name (e.g., core.connector)
        #   {function} → Function where log was called
        #   {line}     → Line number — invaluable for debugging
        #   {message}  → The actual log message
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> "
            "— <level>{message}</level>"
        ),
        colorize=True,
    )

    # ----------------------------------------------------------------
    # Sink 2: File — persistent, rotated log for audit & post-mortem
    # ----------------------------------------------------------------
    log_path = BASE_DIR / LOG_FILE
    logger.add(
        log_path,
        level=LOG_LEVEL,
        format=(
            "{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | "
            "{name}:{function}:{line} — {message}"
        ),
        rotation="5 MB",    # Create a new log file every 5 MB
        retention="14 days", # Delete logs older than 14 days automatically
        compression="zip",   # Compress rotated logs to save disk space
        enqueue=True,        # Thread-safe: writes happen in a background queue
    )

    logger.info(f"Logger initialized. Level={LOG_LEVEL}, File={log_path}")


# Make the configured logger importable from anywhere:
#   from core.logger import log
#   log.info("Connected to device")
log = logger
