# Verity Source Code (`src/`)

This directory contains Verity's Rev 0 Chrome Manifest V3 extension scaffold, local Python FastAPI analysis service, offline benchmark/calibration harness, and the archived PoC terminal walkthrough reference. See [TraceToDesign.md](TraceToDesign.md) for the explicit mapping to `MG.tex` (`M1`–`M10`) and `MIS.tex`, and [models/README.md](../models/README.md) for the frozen artifact manifest specification.

## Layout

```text
src/
├── extension/                     # M1-M3 Chrome MV3 extension (TypeScript + Vite + Vitest)
│   ├── public/
│   │   ├── manifest.json          # MV3 manifest (activeTab, contextMenus, sidePanel; no <all_urls>)
│   │   └── icons/                 # Extension toolbar & panel PNG icons (16, 48, 128 px)
│   ├── src/
│   │   ├── constants.ts           # SRS Table 6 constants mirror
│   │   ├── types.ts               # Shared API contract matching src/backend/schemas.py
│   │   ├── bridge.ts              # M1 localhost HTTP client & restricted-URL detector
│   │   ├── background.ts          # M1 MV3 service worker (contextMenus + sidePanel)
│   │   ├── content.ts             # M1 on-demand DOM selection reader
│   │   ├── consent.ts             # M2 code-point bounds, FR8 SynthID & Fraud Option A consent
│   │   ├── result_card.ts         # M3 5-state result card state machine (INV1-INV3)
│   │   └── sidepanel/             # M2/M3 Side Panel shell (index.html, main.ts, styles.css)
│   └── test/                      # Vitest unit tests (bridge, consent, result_card)
├── backend/                       # M4-M9 local Python FastAPI analysis service
│   ├── constants.py               # SRS Table 6 & MIS TblConstants thresholds (typing.Final)
│   ├── schemas.py                 # Canonical Pydantic v2 API contracts
│   ├── validation.py              # M4 text, static PNG/JPEG/WebP, and Option A hostname gate
│   ├── coordinator.py             # M5 RequestCoordinator slot & lifecycle scaffold
│   ├── ephemeral.py               # M6 WorkerLease / EphemeralStore cleanup contract
│   ├── policy.py                  # M9 AssessmentPolicy & fail-safe abstention scaffold
│   ├── detectors/
│   │   ├── text_ai.py             # M7a AI-text observed signals & detector interface
│   │   ├── fraud.py               # M7b Fraud Option A detector interface
│   │   └── image_provenance.py    # M8 C2PA/EXIF provenance & FR8-gated SynthID interface
│   ├── main.py                    # Local FastAPI service (/healthz, /api/v1/analyze) + CORS
│   └── py.typed                   # PEP 561 typed-package marker
├── benchmark/                     # M10 offline evaluation, calibration & training templates
│   ├── cli.py                     # Stdlib-only offline metric auditor (verity-bench)
│   ├── calibration.py             # Platt/temperature calibration, ECE, slice metrics, ThresholdProfile
│   ├── train_text_ai.py           # AI-text training & calibration CLI template (TODO(#117))
│   └── train_fraud.py             # Fraud Option A training & calibration CLI template (TODO(#118))
├── poc/                           # Archived PoC reference (preserved intact, not deleted)
│   └── walkthrough.py             # Archived PoC terminal client enforcing M3 invariants
└── TraceToDesign.md               # Module-to-code and MIS-symbol traceability table
```

## Coding Standard & Local Commands

### Python Backend & Offline Benchmark (`uv`)

Verity follows **PEP 8** and typed Python (`>=3.11`, pinned `3.12` in `.python-version`), enforced in CI (`.github/workflows/python-ci.yml`) via `pyproject.toml`:

```bash
uv sync --locked
uv run ruff check src test
uv run ruff format --check src test
uv run basedpyright
uv run pytest -v
uv run uvicorn backend.main:app --port 8000
uv run verity-bench
uv run python -m benchmark.train_text_ai --fast-baseline --output-dir /tmp/verity-text-smoke
uv run python -m benchmark.train_fraud --fast-baseline --output-dir /tmp/verity-fraud-smoke
```

### Chrome MV3 Extension (`npm`)

Enforced in CI (`.github/workflows/extension-checks.yml`) inside `src/extension/`:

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
