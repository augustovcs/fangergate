"""Run a scanner over copies of the changed files.

The copies are regular files in a temporary directory, named by FangerGate: no
path, configuration or ignore file of the audited repository reaches the disk.
"""

import os
import subprocess
import tempfile
from pathlib import Path


def run_scanner(argv: list[str], files: dict[str, bytes]) -> str:
    """Write `files` under target/, run argv there and return its output."""
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory, "target")
        target.mkdir()
        for name, content in files.items():
            (target / name).write_bytes(content)
        # A bare environment: the scanner never sees a token.
        env = {"PATH": os.environ.get("PATH", ""), "HOME": directory}
        return subprocess.run(
            argv,
            cwd=directory,
            env=env,
            capture_output=True,
            check=True,
            timeout=600,
        ).stdout.decode()
