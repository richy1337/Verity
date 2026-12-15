# Verity Source Code (`src/`)

This directory contains the PoC Python implementation of Verity's local analysis service, offline benchmark auditor, and terminal walkthrough client. See [TraceToDesign.md](TraceToDesign.md) for the explicit mapping to `MG.tex` (`M1`–`M10`) and `MIS.tex`.

## Layout

```text
src/
├── backend/
│   ├── constants.py   # SRS Table 6 & MIS TblConstants thresholds (typing.Final)
│   ├── validation.py  # M4 input validation gate for text and static PNG/JPEG/WebP
│   ├── main.py        # Local FastAPI service (/healthz, /api/v1/analyze) + isolated worker
│   └── py.typed       # PEP 561 typed-package marker
├── benchmark/
│   └── cli.py         # M10 stdlib-only offline metric auditor (verity-bench)
├── poc/
│   └── walkthrough.py # PoC terminal client enforcing M3 display safety invariants
└── TraceToDesign.md   # Module-to-code and MIS-symbol traceability table
```

## Coding Standard & Local Commands

Verity follows **PEP 8** and typed Python (`>=3.11`, pinned `3.12` in `.python-version`), enforced in CI (`.github/workflows/python-ci.yml`) via `pyproject.toml`:

* **Environment & lockfile:** `uv sync --locked` (`uv.lock`)
* **Lint & formatting:** `uv run ruff check src test` and `uv run ruff format --check src test` (100-char lines; rules `E`, `F`, `W`, `I`, `B`, `UP`)
* **Static type checking:** `uv run basedpyright` (`standard` mode)
* **Run local API:** `uv run uvicorn backend.main:app --port 8000`
* **Run offline metric audit:** `uv run verity-bench`
* **Run test suite:** `uv run pytest`
