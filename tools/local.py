"""Run the whole app on this computer with a local Postgres: python tools/local.py

Needs the packages in requirements-dev.txt, and NVIDIA_API_KEY in the environment for live rounds.
"""

import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from tools.local_postgres import local_postgres  # noqa: E402

os.environ["DATABASE_URL"] = local_postgres()
os.environ.setdefault("HOST", "127.0.0.1")  # only this computer can reach it
runpy.run_module("impostor", run_name="__main__")
