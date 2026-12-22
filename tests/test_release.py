"""Releases: the tag check, the notes and what the workflow may publish."""

from __future__ import annotations

import doctest
import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")


def _tool(path: str) -> ModuleType:
    file = ROOT / "tools" / path
    spec = importlib.util.spec_from_file_location(file.stem, file)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A doctest looks its module up by name.
    sys.modules[file.stem] = module
    spec.loader.exec_module(module)
    return module


def _job(name: str) -> str:
    """The text of one job of the release workflow."""
    jobs = RELEASE.split("\njobs:\n", 1)[1]
    found = re.search(rf"^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", jobs, re.MULTILINE | re.DOTALL)
    assert found is not None, name
    return found.group(1)


LOG = (
    "# Changelog\n\n## Unreleased\n\n"
    "## 0.1.1 – 2027-01-10\n\nA fix.\n\n### Fixed\n\nThe fix.\n\n"
    "## 0.1.0 – 2026-12-22\n\nThe first.\n"
)


def test_the_examples_in_the_release_tool_hold() -> None:
    """The tools are no package, so pytest does not collect their examples."""
    assert doctest.testmod(_tool("release.py")).failed == 0


def test_a_tag_is_released_only_as_the_packages_version() -> None:
    problems = _tool("release.py").problems

    assert problems("v0.1.1", "0.1.1", LOG) == []
    assert problems("v0.1.2", "0.1.1", LOG) == [
        "the tag v0.1.2 is not the version of the package, 0.1.1",
        "the changelog's newest release is not 0.1.2: its section with the date is missing",
    ]
    assert problems("0.1.1", "0.1.1", LOG) == [
        "the tag 0.1.1 is not of the form v<major>.<minor>.<patch>"
    ]
    assert problems("v0.1.1rc1", "0.1.1", LOG) != []


def test_the_changelog_has_to_name_the_release() -> None:
    tool = _tool("release.py")
    unreleased = "# Changelog\n\n## Unreleased\n\nNot dated yet.\n"

    assert tool.problems("v0.1.0", "0.1.0", unreleased) == [
        "the changelog's newest release is not 0.1.0: its section with the date is missing"
    ]
    # Only the newest release can be tagged.
    assert tool.problems("v0.1.0", "0.1.0", LOG) == [
        "the changelog's newest release is not 0.1.0: its section with the date is missing"
    ]
    assert tool.notes(LOG, "0.1.1") == "A fix.\n\n### Fixed\n\nThe fix."
    assert tool.notes(LOG, "0.1.0") == "The first."
    with pytest.raises(ValueError, match=r"no section for 0\.0\.9"):
        tool.notes(LOG, "0.0.9")


def test_the_workflow_starts_on_a_version_tag_and_checks_it_first() -> None:
    trigger = RELEASE.split("\npermissions:", 1)[0]
    assert "tags:\n      - 'v[0-9]+.[0-9]+.[0-9]+'" in trigger
    assert "branches:" not in trigger
    assert "workflow_dispatch" not in trigger

    build = _job("build")
    check = build.index("tools/release.py check")
    assert "git merge-base --is-ancestor" in build
    for later in ("pytest", "make dist", "make package-check"):
        assert build.index(later) > check, later


def test_nothing_leaves_a_repository_that_is_not_public() -> None:
    """The index is the way out, and the job that takes it runs only for a
    public repository. No other job may ask for the token it publishes with."""
    public = "needs.build.outputs.public == 'true' && github.event.repository.private == false"
    jobs = re.findall(r"^  (\w+):\n", RELEASE.split("\njobs:\n", 1)[1], re.MULTILINE)
    assert "pypi" in jobs

    for name in jobs:
        job = _job(name)
        if name == "pypi":
            condition = re.search(r"^    if: (.+)$", job, re.MULTILINE)
            assert condition is not None
            assert public in condition.group(1)
            assert "pypa/gh-action-pypi-publish@" in job
        else:
            assert "id-token: write" not in job, name
            assert "pypa/gh-action-pypi-publish@" not in job, name
    assert "permissions: {}" in RELEASE
    # The answer the job runs on is GitHub's, asked in the build job.
    assert 'gh api "repos/${GITHUB_REPOSITORY}" --jq .private' in _job("build")


def test_the_index_takes_the_package_without_a_stored_secret() -> None:
    pypi = _job("pypi")

    assert "name: pypi" in pypi
    assert "id-token: write" in pypi
    assert "secrets." not in RELEASE
    assert "password:" not in RELEASE


def test_the_github_release_names_only_a_package_the_index_has() -> None:
    release = _job("release")

    assert "needs: [build, pypi]" in release
    assert "needs.pypi.result == 'success' || needs.pypi.result == 'skipped'" in release
