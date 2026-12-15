# Verity Frozen Model & Calibration Artifacts (`models/`)

This directory defines the local artifact contract shared between offline training & evaluation (`M10`, `src/benchmark/`) and runtime detector/policy loading (`M7`/`M9`, `src/backend/`).

## Directory Layout

```text
models/
├── README.md                # This artifact contract specification
├── text_ai/                 # AI-generated text detector artifacts (M7a, TODO(#117))
│   ├── thresholds.json      # Frozen ThresholdProfile manifest (SHA-256 verified)
│   └── <local weights>      # Untracked local weights / tokenizer / adapters (never committed)
└── fraud/                   # Fraud & scam risk Option A artifacts (M7b, TODO(#118))
    ├── thresholds.json      # Frozen ThresholdProfile manifest (SHA-256 verified)
    └── <local weights>      # Untracked local weights / vectorizer / adapters (never committed)
```

> **Note:** Statistical AI-image classification is formally retired in Rev 0 (`M8`); image analysis uses local in-memory `C2PA` / `EXIF` provenance checks plus optional `FR8`-consented external SynthID checks, so no `models/image/` classifier directory is maintained here.

## `thresholds.json` Schema

Each task directory stores a frozen `thresholds.json` file serialized and verified by `benchmark.calibration.ThresholdProfile` (`src/benchmark/calibration.py`):

| Field | Type | Constraints / Description |
| :--- | :--- | :--- |
| `model_id` | `string` | Non-empty identifier for the exact trained model checkpoint or pipeline. |
| `task` | `"ai_text" \| "fraud_risk"` | Detector track identifier matching `M7`/`M9` and backend `TrackAssessment.track`. |
| `artifact_version` | `string` | Semantic or release version tag (e.g., `"0.1.0-smoke"`, `"1.0.0-rev0"`). |
| `tau_low` | `number` | Lower abstention threshold (`0.0 <= tau_low <= 0.5`). Probabilities `<= tau_low` map to lower-signal assessment. |
| `tau_high` | `number` | Upper abstention threshold (`0.5 <= tau_high <= 1.0`). Probabilities `>= tau_high` map to higher-signal assessment. |
| `temperature` | `number` | Strictly positive (`> 0.0`) scalar logit temperature fitted on the calibration split. |
| `validation_metrics` | `object` | Recorded held-out validation `SliceMetrics` (`macro_f1`, `coverage`, `assessed_fpr`, `all_item_fpr`, `forced_macro_f1`, `full_population_macro_f1`, `roc_auc`, `brier`, `ece`, ceiling-aware `delta` / `relative_error_reduction`, and `feasible`). |
| `known_slice_limitations` | `string[]` | Plain-language disclosure of subgroup, domain, or fairness limitations (e.g., ESL slices, short text, missing hostname). |
| `sha256` | `string` | 64-character lowercase hex SHA-256 integrity digest covering all other fields. |

Probabilities strictly between `tau_low` and `tau_high` (`tau_low < p < tau_high`) must abstain (`status="inconclusive"`) per `FR4`, `SR1`, and `INV2`.

### Example `thresholds.json`

```json
{
  "artifact_version": "0.1.0-smoke",
  "known_slice_limitations": [
    "Fast TF-IDF smoke artifact for scaffolding verification only; not gated for production."
  ],
  "model_id": "verity-text-ai-tfidf-lr-smoke",
  "sha256": "<64-hex-sha256-of-canonical-body>",
  "task": "ai_text",
  "tau_high": 0.72,
  "tau_low": 0.28,
  "temperature": 1.15,
  "validation_metrics": {
    "all_item_fpr": 0.03,
    "assessed_fpr": 0.035,
    "brier": 0.06,
    "coverage": 0.88,
    "ece": 0.04,
    "feasible": true,
    "forced_macro_f1": 0.91,
    "full_population_macro_f1": 0.86,
    "macro_f1": 0.94,
    "roc_auc": 0.97
  }
}
```

## SHA-256 Verification Rule

1. **Canonical Digest:** `ThresholdProfile.compute_sha256()` serializes all fields **excluding** `"sha256"` using compact, key-sorted ASCII JSON (`json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")`) and hashes the bytes with SHA-256.
2. **Load-Time Verification:** `ThresholdProfile.load(path)` validates the exact schema keys, recomputes the canonical SHA-256 over the JSON object without `"sha256"`, and compares it with the stored `"sha256"` using constant-time `hmac.compare_digest`. Any missing hash, extra/missing field, or edited value raises `ArtifactIntegrityError` (`ValueError`).
3. **Fail-Safe Runtime Behavior (`INV2`, `H10`):** If `thresholds.json` is absent, fails SHA-256 verification, or records `feasible=false`, the backend policy (`M9`) must **never** emit a directional high/low assessment and must fall back to `status="inconclusive"` with `LIMIT_NO_GUARANTEE`.

## Weight & Binary Policy (Out of Git)

- **Never commit raw model weights or serialized binary artifacts** (`.safetensors`, `.bin`, `.pt`, `.onnx`, `.joblib`, `.pkl`, tokenizer vocabularies, or dataset payloads) into git.
- Reproducible model weights are either:
  1. Built locally via `uv run python -m benchmark.train_text_ai` (`TODO(#117)`) or `uv run python -m benchmark.train_fraud` (`TODO(#118)`), or
  2. Downloaded at setup time from a pinned, SHA-256-verified release artifact.
- Only documentation and, once frozen and audited against SRS Table 6 gates (`MIN_F1_SCORE = 0.80`, `MIN_COVERAGE = 0.70`, `MAX_FPR = 0.10`), lightweight JSON manifests belong in version control.
