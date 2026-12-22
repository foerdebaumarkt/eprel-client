.PHONY: venv fmt lint type test unit deadcode licenses dist package-check

VENV=.venv
PY=$(VENV)/bin/python

# Exactly what uv.lock says, like CI. --locked fails on a lock that no longer
# matches pyproject.toml; run `uv lock` after changing dependencies.
venv:
	uv sync --locked --all-extras

fmt:
	$(PY) -m ruff format

lint:
	$(PY) -m ruff check .

type:
	$(PY) -m mypy .

# Code nothing calls. Paths and threshold live in pyproject under
# [tool.vulture]; tests/ is deliberately not among them. To look below the
# threshold while hunting, say so: `$(PY) -m vulture --min-confidence 0`.
deadcode:
	$(PY) -m vulture

# Every installed package's licence against licenses-allowed.txt. Read from
# the packages' own metadata in .venv, so it needs no network and judges
# exactly what uv.lock installs.
licenses:
	$(PY) -m piplicenses --allow-only="$$(grep -v -e '^\#' -e '^$$' licenses-allowed.txt | paste -sd ';' -)"

unit:
	$(PY) -m pytest -q

test: unit

# The source distribution and the wheel a release publishes, checked the way
# the package index reads them (docs/releasing.md).
dist:
	rm -rf build/release
	uv build --sdist --wheel --out-dir build/release
	$(PY) -m twine check --strict build/release/*

# Build the wheel, install it into an environment of its own and check what
# it brought along (tools/package_smoke.py). Run from build/, so that nothing
# is imported from the checkout.
package-check:
	# What setuptools left from earlier builds goes first: it copies the
	# package to build/lib and never clears it, and it reads the file list of
	# an existing egg-info. Either would put a file into the wheel that the
	# packaging no longer names.
	rm -rf build/dist build/smoke build/lib build/bdist.* src/*.egg-info
	uv build --wheel --out-dir build/dist
	uv venv --python $(PY) build/smoke
	uv pip install --python build/smoke/bin/python build/dist/*.whl
	cd build && smoke/bin/python ../tools/package_smoke.py
