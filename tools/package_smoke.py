#!/usr/bin/env python3
"""Check an installed eprel-client: what the wheel brought along.

The tests run against the checkout, where every file is present. A wheel
carries only what the packaging names, so a file left out of it shows up
first on a user's machine. This is run with the interpreter of an environment
the built wheel was installed into (``make package-check``), from outside the
checkout.
"""

from __future__ import annotations

import subprocess
import sys
from importlib import metadata, resources
from pathlib import Path

import eprel_client

SOURCES = Path(__file__).resolve().parents[1] / "src"


def main() -> int:
    installed = Path(eprel_client.__file__).resolve()
    if SOURCES in installed.parents:
        print(f"eprel_client was imported from the checkout's sources: {installed}")
        return 1

    problems: list[str] = []

    # The marker that the package is typed.
    if not resources.files("eprel_client").joinpath("py.typed").is_file():
        problems.append("py.typed is missing")

    distribution = metadata.distribution("eprel-client")
    # The licence and the notice (pyproject.toml, license-files).
    shipped = {Path(str(file)).name for file in distribution.files or ()}
    for name in ("LICENSE", "NOTICE"):
        if name not in shipped:
            problems.append(f"{name} is missing from the wheel")
    if "qr" not in (distribution.metadata.get_all("Provides-Extra") or []):
        problems.append("the extra [qr] is not declared")

    # The command, as the script the wheel installs and as `python -m`.
    command = Path(sys.executable).with_name("eprel")
    for call in ([str(command), "--help"], [sys.executable, "-m", "eprel_client", "--help"]):
        result = subprocess.run(call, capture_output=True, text=True, check=False)
        if result.returncode != 0 or "check-key" not in result.stdout:
            problems.append(f"{' '.join(call[-3:])} failed: {result.stderr.strip()}")

    for problem in problems:
        print(problem)
    if not problems:
        print(f"eprel-client {distribution.version} installed with everything it needs")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
