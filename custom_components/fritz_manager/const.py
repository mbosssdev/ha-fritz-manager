"""Constants for FRITZ! Manager."""

from datetime import timedelta

DOMAIN = "fritz_manager"
DEFAULT_HOST = "192.168.178.1"
SCAN_INTERVAL = timedelta(seconds=30)
# Channels and calls change slowly: read them only every tenth time.
EXTRAS_EVERY = 10
