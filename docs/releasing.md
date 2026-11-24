# Releasing phasekit to PyPI

The Python implementation is published on PyPI as `phasekit` (PLAN.md §3, D3) by
[.github/workflows/publish.yml](../.github/workflows/publish.yml), with
[trusted publishing](https://docs.pypi.org/trusted-publishers/): no API token is stored
anywhere. The workflow runs only when a tag matching `v*` is pushed. Only the owner pushes
tags; no agent tags, pushes or uploads (AGENT-RULES, rule 8).

## Once: let PyPI trust the workflow

1. On PyPI, under *Your account → Publishing*, add a pending publisher (the project does not
   exist yet, so it is "pending" until the first upload creates it):
   - PyPI project name: `phasekit`
   - Owner: `RobertoReale`, repository: `phasekit`
   - Workflow name: `publish.yml`
   - Environment name: `pypi`
2. On GitHub, under *Settings → Environments*, create the environment `pypi`. Adding yourself
   as a required reviewer there makes every upload wait for your approval as well as for the
   tag.

## Each release

1. The version is in three places, which must agree: `version` in `pyproject.toml`, `VERSION`
   in `src/phasekit/config.py` and `$script:PhaseKitVersion` in `lib/PhaseKit.ps1`
   (`tests/version.tests.ps1` fails when they differ, or when `CHANGELOG.md` has no entry for
   the version). Give the release its date in `CHANGELOG.md`.
2. Check the package locally, the same way CI and the publish workflow do:

   ```sh
   uv build --out-dir dist
   uv run --no-project python tools/wheel-smoke.py dist
   ```

   `tools/wheel-smoke.py` installs the wheel in a clean venv and runs `phasekit version`, then
   `phasekit init` and `phasekit lint` in an empty folder.
3. Commit, push `main`, and wait for the `tests` workflow to be green on all three platforms
   (its `package` job runs the same check there).
4. Tag the commit with the version and push the tag:

   ```sh
   git tag v2.0.0
   git push origin v2.0.0
   ```

The workflow builds the sdist and the wheel, refuses a tag that does not name the version it
built (`v2.0.1` on a 2.0.0 tree uploads nothing), runs the same check on the wheel, and only
then uploads both files from a separate job, the only one allowed to request the PyPI token.
