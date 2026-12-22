# Contributing

Issues and pull requests are welcome.

## Before you start

For anything larger than a fix, open an issue first and say what you want to
change. That saves you work if the change does not fit.

## Local workflow

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer, on Linux,
macOS or Windows.

```bash
make venv            # uv sync --locked --all-extras: exactly what uv.lock says
make lint type test
```

The same checks run on every pull request (see `docs/ci-cd.md`), and a pull
request is merged only when they pass. Workflows on a first pull request from
a new contributor start after a maintainer has approved the run.

## What a pull request should hold

- One change, with a test that fails without it.
- No editor-specific files (`docs/editor-agnostic.md`).
- No secrets, in code, tests or logs. gitleaks scans every commit.
- A change to dependencies comes with the updated `uv.lock` (`uv lock`).
- A new dependency whose licence is not in `licenses-allowed.txt` fails the
  `licenses` check. Say in the pull request why the licence is acceptable
  before adding it to the list.

## Licence

Contributions are accepted under the Apache License 2.0, the licence of this
repository (`LICENSE`).

## Security problems

Not in an issue: see `SECURITY.md`.
