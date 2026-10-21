"""The tests. Importing them installs the guard (guard/sitecustomize.py) in
the test process, so no test starts a real terminal, ssh, systemd or
notify-send."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "tests_guard", Path(__file__).resolve().parent / "guard" / "sitecustomize.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)
guard.install()
