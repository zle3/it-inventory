"""Settings read from the environment."""
import os

# PostgreSQL in Docker (see docker-compose.yml); SQLite file for local development.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./dev.db")
# Outbound Lenovo lookups can be switched off (tests, offline use).
LENOVO_LOOKUP = os.environ.get("LENOVO_LOOKUP", "1") == "1"
# Host headers the app answers to. Blocks DNS-rebinding pages from reaching the app through the browser.
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
