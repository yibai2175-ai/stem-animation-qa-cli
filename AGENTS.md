# AGENTS.md - stem-animation-qa-cli

## 1. Architecture & Key Paths
- `stem_qa/`: Core package (`checks.py` for `latex`, `safe_zone`, `numerical`, `audio`, `glyphs` checks; `cli.py` for `stem-qa` entry point; `__main__.py` and `__init__.py`).
- `tests/test_qa.py`: Pure-stdlib `unittest` suite covering all 5 QA modules, CLI flags, and report formats.
- `examples/`: Reference render manifests (`clean_manifest.json`, `buggy_manifest.json`).
- `action.yml`, `pyproject.toml`, `.github/workflows/ci.yml`: Composite GitHub Action, package metadata, and Python 3.11-3.13 CI matrix.

## 2. Verification Commands
- Run unit tests (stdlib only, zero warnings): `python3 -W error::RuntimeWarning -m unittest -v tests/test_qa.py`
- Run CLI smoke check: `python3 -m stem_qa check examples/clean_manifest.json --format markdown`
- Verify CLI version/entrypoint: `python3 -m stem_qa --version`

## 3. Non-Negotiable Invariants
- **Zero required runtime dependencies**: Core `stem_qa` and CLI must run on Python 3.9+ standard library only (`dependencies = []` in `pyproject.toml`); keep `fontTools` and `numpy` strictly optional extras.
- **Deterministic QA & strict warnings**: Maintain reproducible check codes, exit codes, and `text`/`json`/`markdown` outputs under `-W error::RuntimeWarning`.
- **Action & manifest contract**: Keep `action.yml` inputs/outputs aligned with `stem_qa/cli.py` and keep `examples/clean_manifest.json` passing cleanly.
- **Commercial copy & public OPSEC**: Never reintroduce retired recurring subscription pricing wording; never commit internal Drive IDs, private emails/drafts, local machine paths, or personal identifying info.
