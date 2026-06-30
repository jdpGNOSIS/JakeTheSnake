"""Run via `python -m jts` — starts the production server."""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from run import main as run_main

run_main()
