"""Environment-backed constants for cumplo-investor."""

import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

# Basics
PROJECT_ID = os.getenv("PROJECT_ID", "")
LOG_FORMAT = "\n%(levelname)s: %(message)s"
IS_TESTING = bool(os.getenv("IS_TESTING"))
TIMEZONE = ZoneInfo("America/Santiago")

# Firestore
INVESTING_DATABASE = os.getenv("INVESTING_DATABASE", "investing")
