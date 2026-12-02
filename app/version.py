"""App version, set at image build time (scripts/update passes APP_VERSION=$(git describe))."""
import os

APP_VERSION = os.environ.get("APP_VERSION", "dev")
