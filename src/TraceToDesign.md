# Traceability Between Source Code and Design Modules

This table maps Verity's current PoC source files in `src/` to the modules in the Module Guide (`docs/Design/SoftArchitecture/MG.tex`) and the exported symbols/operations in the Module Interface Specification (`docs/Design/SoftDetailedDes/MIS.tex`).

## Module and MIS Symbol Mapping

| Design Module | Status (PoC) | Code File(s) | MIS Symbol / Operation Mapping |
| :--- | :--- | :--- | :--- |
| **Shared Constants** (`MIS TblConstants`) | Implemented | `src/backend/constants.py` | All 16 symbolic thresholds (`MIN_TEXT_LENGTH`, `MAX_TEXT_LENGTH`, `MAX_IMAGE_SIZE`, `MIN_IMAGE_DIM`, `MAX_IMAGE_DIM`, `MAX_RESPONSE_TIME`, `MAX_CONCURRENT_REQS`, `MAX_DELIVERY_RECORD_AGE`, `MAX_RETENTION_TIME`, `MAX_UI_RENDER_LATENCY`, `MAX_CANCEL_UI_LATENCY`, `MIN_F1_SCORE`, `MIN_COVERAGE`, `MAX_FPR`, `MIN_BASELINE_DELTA`, `MAX_REPRO_DELTA`) plus `LIMIT_NO_GUARANTEE`. |
| **M1** Browser and host bridge | Planned (Rev 0 extension) | `src/poc/walkthrough.py` *(PoC terminal stand-in)* | `send` → `submit()` (local HTTP POST over `127.0.0.1`); `draw` → `main()` terminal rendering. `readSelection` and `sendCancel` move into `src/extension/` for Rev 0. |
| **M2** Selection and consent | Planned (Rev 0 extension) | `src/poc/walkthrough.py` *(PoC CLI input boundary)* | `begin` / `authorize` → bounded local file selection in `submit()` (`max_bytes + 1` pre-read); explicit consent preview moves into `src/extension/` for Rev 0. |
| **M3** Result card | PoC terminal prototype | `src/poc/walkthrough.py` | `accept` / `reject` display invariants → `result_lines()` and `display_text()` (source tag mapping, mandatory false-positive warning on `direction="higher"`, non-assessment field suppression, `LIMIT_NO_GUARANTEE`). |
| **M4** Input validation | Implemented | `src/backend/validation.py` | `validate` → `validate_text()`, `validate_image()`, `_sniff()`; return types `Item | Reason` → `ImageInfo | Rejection` (and `Rejection | None` for text). |
| **M5** Request coordinator | PoC vertical slice | `src/backend/main.py` | `admit` / `advance` → `analyze()`, `_check_in_worker()`, `_malformed()`, `_failed()`, `healthz()`, `_WORKER_SLOTS`. In-flight `cancel` and `status` polling endpoints are scheduled for Rev 0. |
| **M6** Temporary content | PoC subprocess isolation | `src/backend/main.py` | `hold` / `borrow` / `release` → private `stdin` pipe + isolated child process in `_check_in_worker()` with hard `worker.kill()` + `await worker.wait()` in `finally:` so raw payloads never persist to disk or outlive the deadline. |
| **M7** Text signals | PoC observed signals | `src/backend/main.py` | `extractText` → `_text_signals()` (`text.vocabulary_diversity`, `text.burstiness`). Calibrated ML detector remains disabled pending `NFR1` benchmark gates (Rev 0). |
| **M8** Image signals and provenance | PoC observed signals | `src/backend/main.py`, `src/backend/validation.py` | `extractImage` → `_check()` image branch + `validate_image()` (`image.container`, `image.exif`). C2PA provenance and validated visual detector are scheduled for Rev 0. |
| **M9** Assessment policy | Fail-safe PoC policy | `src/backend/main.py` | `assess` → `analyze()` fail-safe abstention (`status="inconclusive"` with `LIMIT_NO_GUARANTEE` and `VERIFY_STEP`; never emits a directional verdict without a passing calibrated detector, per `INV2`). |
| **M10** Offline evaluation | Implemented (audit replay) | `src/benchmark/cli.py` | `recompute` → `audit()`, `measure()`, `macro_f1()`, `verify()`, `report()`, `main()` (`verity-bench` entry point). Full `evaluate` training/inference harness runs offline via `docs/CDs/MLReport/experiment/` and expands in Rev 0. |

## Verification Traceability

* `test/unit/test_constants.py` — locks `src/backend/constants.py` to SRS Table 6 and MIS `TblConstants`.
* `test/unit/test_validation.py` — tests `M4` boundaries and adversarial inputs (`FR2`, `SR6`, `H2`, `H7`).
* `test/integration/test_api.py` — tests `M5`/`M6` API contracts, non-echoing `422` errors (`FR9`), and subprocess kill-on-timeout (`FR6`, `SR8`).
* `test/poc/test_benchmark_audit.py` — tests `M10` metric formulas and committed Fall pilot artifact replay (`NFR1`, `NFR7`, `H10`).
* `test/poc/test_walkthrough.py` — tests `M3` result-card rendering invariants (`FR3(d)`, `FR5`, `FR7`, `INV2`, `SR2`–`SR5`).
