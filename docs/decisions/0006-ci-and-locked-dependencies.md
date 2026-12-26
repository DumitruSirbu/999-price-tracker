# 0006 CI, lint, type check, locked dependencies (2026-12-06)

**Decision.** GitHub Actions on every PR, push to main and weekly. One job: install from hash-locked
requirements, check the locks match pyproject.toml, `ruff check`, `mypy`, pytest against a Postgres 16 service
(so the database tests run, not skip), `pip-audit` on each lock file. A second job builds both Docker images and
runs them with `--network none` as a smoke test.

- **Never 999.md from CI.** `tests/conftest.py` makes every non-loopback socket connection raise;
  `tests/test_offline_guard.py` proves the guard (it went red with the guard removed). Its httpx probe targets
  192.0.2.1 (TEST-NET), never 999.md, so even a broken guard sends nothing there.
- **Locks**: pip-tools (`pip-compile --generate-hashes`) from pyproject.toml into requirements/scraper.txt,
  dashboard.txt, dev.txt, compiled for Python 3.12 (the Docker images' version). Chosen over uv because
  Dependabot updates pip-compile files. setuptools is in the locks so the project installs with
  `--no-build-isolation` and nothing is downloaded unchecked. Native installs on the Mac may keep using
  `pip install -e '.[dev]'`; the locks are linux/3.12-resolved.
- **Ruff rules**: E, W, F, B, UP, I, S. House style kept: E501, E702, E731, E741 ignored; `ruff format` not
  enforced (it would rewrite ~30 files). Bandit's S608 (SQL from f-strings) fired on 18 lines; each was read:
  the interpolated parts are column lists, whitelisted ORDER BY (SORTS) and WHERE fragments built in code,
  values always bound as %s. Each carries `# noqa: S608` so a new one still gets flagged.
- **mypy**: default mode (only annotated functions checked), no stubs required. Cheap now; stricter later if wanted.
- Not done: SHA-pinning the Docker base image (python:3.12-slim floats on patch releases, which is wanted for
  security fixes); coverage thresholds; pre-commit hooks (Dima doesn't run tools locally).

**Exception, 2026-12-26 (Dima).** pip-audit ignores CVE-2026-137940 while Pillow is locked at 13.0.0: a crash in
`ImageMath` division, which neither this code nor imagehash uses, with no fixed release published yet. Every other
finding still fails CI. Update to Pillow 13.1.0 (scheduled for 2 January 2027) and delete the exception from ci.yml.
