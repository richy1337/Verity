# Verity Proof of Concept

**Team 23 · December 2, 2026 · 5:45–6:00 p.m. · ITB/201.** Run the software on one team laptop. Rehearse the handoffs and keep the live demo within five minutes. Use the terminal and GitHub. The course checklist calls for a slide-free demo.

## Set up and check the demo laptop

Install uv before the session. From the repository root, install the locked Python 3.12 environment. [uv installation instructions](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv sync --locked --managed-python
uv run --locked uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Leave the server running. Open a second terminal at the repository root:

```sh
curl --fail --silent --show-error http://127.0.0.1:8000/healthz
```

Expect `{"status":"ok"}`. Increase the terminal font size before rehearsing. These commands use the project checkout and local dependencies after setup. Keep the exact commit and a second tested laptop handy if the demo device changes.

## Live rehearsal

The timed demonstration runs about 3 minutes 39 seconds after setup. Keep the detailed benchmark results and CI links handy for questions.

1. **0:00–1:01 · Calvin · Risk and user workflow.** “Our biggest risk is falsely flagging authentic writing or photography. Verity shows where each signal comes from and abstains when it has insufficient evidence.” Run the two live checks below. Point out the observed signals, the `inconclusive` status, and the next verification step. The JPEG reports the absence of EXIF camera metadata. The runtime currently covers EXIF observations. C2PA credential verification is future work.

   ```sh
   samples=docs/Presentations/D0_ProofOfConceptDemo/samples
   uv run --locked python -m poc.walkthrough text "$samples/repair-cafe.txt"
   uv run --locked python -m poc.walkthrough image "$samples/blue-marble.jpg"
   ```

2. **1:01–2:00 · Raymond · Pilot results.** Run the benchmark command below. It recomputes held-out metrics from saved predictions. The Fall report's experiment scripts can rerun the original training and inference with the documented datasets and pinned dependencies. A November 30 CPU rerun reproduced the saved predictions, split manifests, and non-runtime metrics for both pilots with the pinned packages. For questions about pretrained detectors, keep the [offline comparison](../../CDs/MLReport/experiment/README.md#pretrained-comparisons) available.

   ```sh
   uv run --locked verity-bench
   ```

   The Development Plan requires assessed macro-F1 of at least 0.80, coverage of at least 70%, both false-positive rates of at most 10%, and a gain of at least 0.10 over the baseline on the same assessed items. The same-source text pilot reached 0.991 macro-F1 at 80.9% coverage, but gained only 0.007. The Wikipedia slice falsely flagged 5 of 27 assessed human answers (18.5%). Held-out medicine assessed 67.4% of human answers and 99.6% of ChatGPT answers. The Wikipedia slice is a source audit. ESL and formal prose still need their own labelled slices. The image pilot assessed 43 of 64 items, had 0.581 macro-F1 versus 0.650 for the colour baseline, and falsely flagged 11 of 23 assessed authentic images (47.8%). The JPEG-60 run reused the same 64 inputs. These labels measure synthetic origin in the pilot datasets. Editing, authenticity, and cross-generator reliability require additional evaluation.

3. **2:00–2:48 · Jaden · Rejection and timeout.** The first command should exit with status 1 and display `HTTP 422, text_too_short`. The second runs the real API timeout path with a test-induced stall, checks that the result is `failed`, and confirms that the worker exited before the API returned. The test uses a shortened deadline so it fits the demo.

   ```sh
   uv run --locked python -m poc.walkthrough text "$samples/short-text.txt"
   uv run --locked pytest test/integration/test_api.py::test_timeout_stops_worker_before_returning_failed
   ```

4. **2:48–3:39 · Richard · Verification and decision.** Run `uv run --locked pytest`, show the local test results, and explain the decision: keep directional output disabled while the planned detectors, baselines, and subgroup audits are still unverified. Bring evidence to the TA before changing the Rev 0 scope or acceptance requirements. In Rev 0, connect the Chromium workflow and complete the lifecycle, provenance, and reproducibility checks. Be ready to show the GitHub Actions runs and explain how a PR gets tested.

The [Development Plan](../../DevelopmentPlan/DevelopmentPlan.tex) defines the risk, acceptance gates, and detector comparisons. The [Fall report](../../../pdfs/CDs/MLReport/main.pdf) and [experiment instructions](../../CDs/MLReport/experiment/README.md) explain what was measured. The [PoC Productivity Report](../../../pdfs/projMngmnt/POC_Productivity_Rep.pdf) described the offline walkthrough before the local API merged. The live API now demonstrates descriptive signals and abstention. The full browser integration and validated classification remain outside this demo.

## Examples and rehearsal checks

Use the prepared examples to show the display for a flagged `completed` result or if the local service is unavailable. The renderer labels them as example responses. The short repair café passage is fictional. The 640 × 640 Blue Marble JPEG is from NASA's Apollo 17 archive, image AS17-148-22727. [NASA archive](https://images.nasa.gov/details/as17-148-22727) · [NASA media usage guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/)

```sh
uv run --locked python -m poc.walkthrough examples docs/Presentations/D0_ProofOfConceptDemo/samples/example-responses.json
```

Before rehearsal, run the CI checks and generate the synthetic verification fixtures into a temporary directory:

```sh
uv lock --check
uv run --locked ruff check src test
uv run --locked ruff format --check src test
uv run --locked basedpyright
uv run --locked pytest
uv run --locked python test/documentation/verify_specification.py --with-hazard
uv run --locked python test/documentation/verify_design.py
uv run --locked python test/fixtures/generate.py --seed 42 --output "$(mktemp -d)"
```

## Interview and code review

- **What does the PoC establish?** The service can validate a selection and explain observed signals without giving a direction. The pilots show where a directional detector would be unreliable. The offline pretrained comparison uses the original PoC samples. Revision 0 still needs representative subgroup and manipulation validation.
- **Where is the code?** `src/poc/walkthrough.py` submits one local request and displays the matching response. `src/backend/main.py` validates inside a separate worker and stops the worker on timeout. `src/benchmark/cli.py` counts outcomes from saved predictions and compares metrics on identical assessed rows.
- **Why report two false-positive rates?** Both count the same false flags. The assessed rate divides by authentic items that received a direction. The all-eligible rate divides by every eligible authentic item. Coverage shows how often the candidate gave a direction.

## Course records

- **Track real work.** Show a closed peer issue and the PR that addressed it, such as [#87](https://github.com/richy1337/Verity/issues/87) and [#93](https://github.com/richy1337/Verity/pull/93). Show the [CI runs](https://github.com/richy1337/Verity/actions) and the [PoC milestone](https://github.com/richy1337/Verity/milestone/3). Explain how the team reviews and tests changes and how each member contributed.
- **Record the rehearsal.** Use the team-meeting issue template for the actual agenda and attendees. Include the tested commit, laptop, elapsed time, and any follow-up with one owner. The course outline requires an agenda and attendee record for all team meetings. GitHub has two team-meeting issues and a TA meeting issue. The Productivity Report identifies gaps in lecture and informal meeting logging. Bring the existing records and confirm how to handle those gaps with the TA.
- **Confirm individual items.** Every member checks their own Avenue Team Contribution Survey status and prepares to explain their own changes. Confirm any evaluation-ticket requirement in Avenue or with the TA. Keep attendance and evaluator feedback pending until the meeting takes place.
