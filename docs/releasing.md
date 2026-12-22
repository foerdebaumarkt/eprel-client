# Releasing

For maintainers: how a version is released, what the workflow does with it,
and what has to be set up once outside the repository.

A release is a tag `v<version>` on `main`. Everything else follows from the
tag: `.github/workflows/release.yml` builds the package, publishes it on the
Python Package Index and creates the GitHub release. Nobody builds or
uploads a package by hand.

## Cutting a release

1. **Look at what the package installs.** For each package under
   `dependencies` and `optional-dependencies` in `pyproject.toml`, see when it
   was last released and whether its repository is still worked on. One
   without a release for more than a year needs a decision before this
   release: replace it, or keep it and say why in the pull request.
   Dependabot proposes new versions and reports known vulnerabilities, but a
   package nobody maintains any more gets neither, so it looks like one that
   needs nothing.
2. **Choose the version** by what changed since the last release. Before 1.0
   a minor version may break; a patch version never does.
3. **Open a pull request** that sets `version` in `pyproject.toml`, refreshes
   `uv.lock` (`uv lock`) and turns the changelog's "Unreleased" section into
   the release's: a new heading `## <version> – <date>` under an empty
   "Unreleased". Directly under the heading, one short paragraph says what
   the release is about as a whole. "Breaking" holds only what breaks a
   caller's code: a change to an exported name, an exception class, or the
   command's options, output or exit codes.
4. **Merge it**, and wait for the checks on `main`.
5. **Tag the merge commit** and push the tag:

   ```bash
   git tag -a v0.1.0 -m "eprel-client 0.1.0" <commit on main>
   git push origin v0.1.0
   ```

6. **Watch the run** of `release` under Actions. The job that publishes waits
   for an approval if its environment asks for one (see below).

A tag cannot be released twice, and a version once on the index cannot be
replaced. If a release is wrong, fix it and release the next patch version.

**A re-run of the workflow** gets through to a job that failed: the `release`
job finds the release an earlier attempt created, uploads its files again and
leaves its text as it is.

## What the workflow does

| Job | Does | Runs |
| --- | --- | --- |
| `build` | checks the tag, runs the tests, builds the source distribution and the wheel and checks them as the index reads them (`make dist`), installs the wheel by itself and checks what it brought along (`make package-check`) | always |
| `pypi` | publishes the distributions on the Python Package Index | only for a public repository |
| `release` | creates the GitHub release: the changelog's section as its text, the distributions as its files | when `build` passed and `pypi` passed or was skipped |

**The tag is checked before anything is built** (`tools/release.py check`).
It is released only if

- it has the form `v<major>.<minor>.<patch>`,
- it is the `version` in `pyproject.toml`,
- the changelog's newest release section is this version, with its date,
- its commit is on `main`.

A tag that fails one of these releases nothing; delete it and set it right.

**`make package-check`** installs the built wheel into an environment of its
own and runs `tools/package_smoke.py` there, outside the checkout: the
package is not imported from `src/`, it carries `py.typed`, `LICENSE` and
`NOTICE`, it declares the extra `[qr]`, and both `eprel --help` and
`python -m eprel_client --help` work.

**Nothing leaves a private repository.** `build` asks GitHub whether the
repository is public, and `pypi` runs only if it is. In a private repository
a tag gives a GitHub release with the built files and nothing else. The
package index is a second lock: it takes a package only from this workflow
in this repository (see below).

**The package is published without a stored secret.** The index trusts the
workflow itself ("trusted publishing"): GitHub signs a short-lived token
that says which repository, workflow and environment is asking, and the
index checks it against what its project settings name. There is no API
token to leak or to rotate.

## Set up once

These are settings outside the repository's files. Until they are made, a
release stops at the job that needs them.

**On the Python Package Index** (<https://pypi.org/manage/account/publishing/>),
a pending publisher for the project `eprel-client`:

| Field | Value |
| --- | --- |
| PyPI project name | `eprel-client` |
| Owner | `foerdebaumarkt` |
| Repository name | `eprel-client` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

**In the repository's settings:**

- **Environments:** `pypi`, restricted to tags `v*`, with the people who have
  to approve a deployment.
- **Tags:** a rule that only maintainers create tags `v*`.
- **Code security:** private vulnerability reporting, secret scanning with
  push protection and Dependabot alerts switched on. Code scanning runs from
  `codeql.yml` once the repository is public and needs no switch.
- **Branch rule for `main`:** the required checks as before (`pytest`,
  `pre-commit`, `licenses`, `gitleaks`, `zizmor`).
