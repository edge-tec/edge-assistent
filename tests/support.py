"""Configure console logging before API imports can open the production log."""
import logging

logging.basicConfig(level=logging.WARNING)

from api.server import app  # noqa: E402, F401
