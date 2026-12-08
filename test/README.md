# Automated Tests & Verification (`test/`)

Automated test suites, specification auditors, and synthetic fixture generators for Verity.

## Layout

```text
test/
├── conftest.py                  # Shared pytest helpers (SAMPLE_TEXT, in-memory make_image)
├── unit/
│   ├── test_constants.py        # Locks backend.constants to SRS Table 6 & MIS TblConstants
│   └── test_validation.py       # M4 text/image boundary and adversarial input tests
├── integration/
│   └── test_api.py              # FastAPI TestClient checks, privacy non-echo, worker timeout kill
├── poc/
│   ├── test_benchmark_audit.py  # M10 metric formula unit test & Fall pilot artifact replay
│   └── test_walkthrough.py      # M3 result-card display safety invariants
├── documentation/
│   ├── verify_specification.py  # Executable SRS & HazardAnalysis guard/formula/SR1-SR9 audit
│   └── verify_design.py         # Executable MG & MIS trace, DAG, lifecycle & constant audit
└── fixtures/
    ├── generate.py              # Deterministic synthetic V&V fixture builder (--seed 42)
    └── README.md                # Fixture inventory and manual dataset freeze notes
```

## Running Locally

```bash
uv sync --locked
uv run pytest
uv run ruff check src test
uv run ruff format --check src test
uv run basedpyright
python3 test/documentation/verify_specification.py --with-hazard
python3 test/documentation/verify_design.py
```
