"""Run a scanner over copies of the changed files.

The copies are regular files in a temporary directory, named by FangerGate: no
path, configuration or ignore file of the audited repository reaches the disk.
"""

import os
import subprocess
import tempfile
from pathlib import Path


def run_scanner(argv: list[str], files: dict[str, bytes], output: bool = True) -> str:
    """Write `files` under target/, run argv there and return its output."""
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory, "target")
        target.mkdir()
        for name, content in files.items():
            (target / name).write_bytes(content)
        # A bare environment: the scanner never sees a token.
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": directory,
            "SEMGREP_SEND_METRICS": "off",
            "SEMGREP_ENABLE_VERSION_CHECK": "0",
        }
        done = subprocess.run(
            argv,
            cwd=directory,
            env=env,
            stdout=subprocess.PIPE if output else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=600,
        )
        return (done.stdout or b"").decode()
