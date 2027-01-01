# Releasing Porsche Connect for Home Assistant

## Normal releases

1. Update `pyporscheconnectapi` to the same exact version in both
   `custom_components/porscheconnect/manifest.json` and `requirements_test.txt`.
   CI rejects missing, duplicate, unpinned or mismatching requirements.
2. Describe user-visible changes in the first prose paragraph of each PR.
3. When ready to release, change `version` in the manifest to the next version
   and merge the reviewed PR into `main`. For a version-only PR, use the title
   `Version X.Y.Z`; these PRs are excluded from the prose summaries.
4. **Validate and release** tests the release helper, validates the manifest and
   dependency pins, and runs the integration suite with its existing 80% coverage
   requirement on Python 3.14. Ruff linting/formatting, HACS validation and
   Hassfest must also succeed. Every validator checks the same exact commit.
5. Only after all checks pass does the publisher create the version tag at that
   commit, create a draft GitHub release, and publish it. HACS uses the tagged
   integration files; no PyPI publishing or additional ZIP asset is needed.

The manifest is the only integration version source. CI never bumps it.
Ordinary merges retaining an already-published version run validation but do not
edit its release, move its tag, or publish another version. The library version
and integration version are independent: installing library 0.2.12 does not mean
the integration version must also be 0.2.12.

For this rollout, the manifest stays at the already-published 0.1.13. After the
automation and dependency update are reviewed and merged, a separate bump to
0.1.14 can release the new library dependency to HACS users.

## Explicit tags and prereleases

A maintainer can instead push a version tag naming a commit containing this
workflow. Tags must exactly match the manifest, without a `v` prefix. Versions
must be canonical public PEP 440 versions with three release components, e.g.
`0.1.14`, `0.1.14rc1` or `0.1.14.dev1`. Local versions, epochs, aliases and
incomplete versions are rejected. Prerelease/dev versions become GitHub
prereleases, not stable HACS updates.

Tags receive the same full validation as `main`. Existing unpublished tags,
including annotated tags, must resolve to the validated commit; a collision
fails rather than moving the tag. Never reuse a published version for different
source code.

## Notes, permissions and recovery

- This replaces Release Drafter; there is no separate release-event uploader or
  workflow dispatch. The old untagged Release Drafter draft is not reused or
  modified. It can be discarded manually without touching any published release.
- Notes use `.github/RELEASE_TEMPLATE.md`: the first prose paragraph from non-bot
  PRs touching the integration or its test dependency file, followed by GitHub's
  generated changelog. Empty descriptions fall back to their titles. If no
  summaries exist, a nonempty fallback is used.
- Validation has only `contents: read`. PRs and forks cannot enter the publisher.
  Publishing is restricted to pushes in `CJNE/ha-porscheconnect`, and has
  `contents: write` for tags/releases and `pull-requests: read` for notes. It uses
  `GITHUB_TOKEN`; no PAT, PyPI credential or new repository secret is required.
- Publisher jobs serialize by version and do not cancel an active publisher.
  They recheck the release after acquiring the lock. A published version is
  terminal and is never edited by a later run.
- If tag creation, draft creation or finalization fails, fix the underlying
  issue and rerun the failed job. A matching tag/draft is reused. Draft lookup
  uses authenticated paginated release listings because the by-tag API does not
  return drafts. Unrelated drafts are ignored. API/network errors fail closed.
- Jobs have explicit 5/10/15-minute timeouts. A timeout may leave a tag or draft;
  use the same rerun procedure. Never delete or move a published tag to recover.
- Local helper tests stub every GitHub operation. Actual Actions scheduling,
  repository permissions, HACS discovery and publication require GitHub and
  cannot be proved by those offline tests.

## Local checks

Use Python 3.14 for the integration test suite:

```sh
python -m pip install -r requirements_test.txt
python -m pytest tests
```

Run the isolated, offline release-helper suite separately (no Home Assistant
installation or GitHub token is needed):

```sh
python -m pip install packaging pytest pyyaml
python -m pytest -c .github/scripts/tests/pytest.ini .github/scripts/tests
python .github/scripts/release.py version
```
