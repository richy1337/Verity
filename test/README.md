# Automated Tests & Verification (`test/`)

Automated Python test suites, executable specification/design auditors, and synthetic fixture generators for Verity. Extension unit tests live alongside the TypeScript workspace under `src/extension/test/`.

> **Archived PoC Reference:** `test/poc/` (`test_benchmark_audit.py`, `test_walkthrough.py`) is preserved intact as the **archived PoC reference** regression suite covering `src/poc/walkthrough.py` and the Fall pilot replay; it is not deleted and continues to run in `pytest`.

## Layout

```text
test/
├── conftest.py                           # Shared pytest helpers (SAMPLE_TEXT, in-memory make_image)
├── unit/
│   ├── test_constants.py                 # Locks backend.constants to SRS Table 6 & MIS TblConstants
│   ├── test_validation.py                # M4 text/image boundary and adversarial input tests
│   ├── test_rev0_backend_scaffold.py     # Rev 0 schemas, validate_hostname, CORS & M5-M9 contracts
│   └── test_calibration.py               # M10 calibration, ECE, threshold search, SHA-256 & CLIs
├── integration/
│   └── test_api.py                       # FastAPI TestClient checks, privacy non-echo, timeout kill
├── poc/                                  # Archived PoC reference (preserved intact, not deleted)
│   ├── test_benchmark_audit.py           # M10 metric formula unit test & Fall pilot artifact replay
│   └── test_walkthrough.py               # M3 terminal result-card display safety invariants
├── documentation/
│   ├── verify_specification.py           # Executable SRS & HazardAnalysis guard/formula/SR1-SR9 audit
│   └── verify_design.py                  # Executable MG & MIS trace, DAG, lifecycle & constant audit
└── fixtures/
    ├── generate.py                       # Deterministic synthetic V&V fixture builder (--seed 42)
    └── README.md                         # Fixture inventory and manual dataset freeze notes
```

## Running Locally

### Python Tests, Lint & Type Checks (`uv`)

```bash
uv sync --locked
uv run ruff check src test
uv run ruff format --check src test
uv run basedpyright
uv run pytest -v
```

### Chrome MV3 Extension Tests & Build (`npm`)

```bash
cd src/extension
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```

### Specification & Design Audits

```bash
python3 test/documentation/verify_specification.py --with-hazard
python3 test/documentation/verify_design.py
```
