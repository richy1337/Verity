# Fall ML report experiments

Both pilots run on CPU. These are measurements for the Fall report, with full product acceptance left to the V&V Plan. The text pilot compares word and character TF–IDF with logistic regression. The image pilot tests simple colour, gradient and frequency features.

## Replay

Use Python 3.12 and install the recorded versions.

```sh
work=$(mktemp -d)
python -m pip install -r requirements.txt
curl -fL https://huggingface.co/datasets/Hello-SimpleAI/HC3/resolve/main/all.jsonl -o "$work/hc3.jsonl"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python run_text.py "$work/hc3.jsonl" "$work/text-replay"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python run_image.py "$work/tiny-images" "$work/image-replay"
```

The text script verifies the HC3 checksum before reading any rows. The source was the [HC3 English release](https://huggingface.co/datasets/Hello-SimpleAI/HC3). Its general terms are CC BY-SA 4.0, with stricter original source terms taking precedence.

The image script fetches the documented sample windows from the [Tiny-GenImage dataset viewer](https://huggingface.co/datasets/TheKernel01/Tiny-GenImage) and caches the served bytes locally. The mirror lists CC BY-NC-SA 4.0. Compare the row identities and SHA-256 hashes in the replay's split manifest against the recorded manifest before comparing metrics. Delete the local input cache and rerun if it contains a partial download. The repository ships no benchmark inputs.

## Evidence

- `text/metrics.json` records splits, exclusions, fit settings, validation selection, held-out results and execution environment. A second run on the same host reproduced the prediction and split manifests byte for byte and matched every metric after excluding timing.
- `image/metrics.json` records the image sample, duplicate screen and held-out outcomes, including its paired JPEG re-encoding test. The image margin missed the validation FPR gate and is a comparison setting.
- Each `predictions.json.gz` holds the scored held-out outcomes and baseline decisions. Each `split_manifest.json.gz` holds the recorded identities and split assignments. Decompress with `gzip -dc`. The outputs do not include raw answers, prompts or image payloads.
- False-positive counts, confusion counts and assessed macro-F1 were independently recomputed from each held-out prediction file. The text overlap screen covers exact normalized answers and the specified word-trigram threshold. The image screen covers byte identity and nearby difference hashes. Neither screen measures all forms of semantic duplication.

## Pretrained comparisons

These experiments score the frozen Fall samples with pretrained weights. The original predictions and manifests stay in place so the comparison can be audited. Models and benchmark inputs stay outside the repository. Inference runs locally.

- **Text** uses OpenAI's GPT-2 RoBERTa detector. The detector learned to distinguish GPT-2 from WebText. HC3 tests transfer to ChatGPT answers. Fit a sigmoid on the original calibration split, choose an abstention margin on validation, and apply the frozen settings to both held-out splits. Compare to the archived word TF–IDF baseline and report a train-majority diagnostic. The model scores up to 512 tokens per answer and the results count truncated answers. [Pinned RoBERTa model](https://huggingface.co/openai-community/roberta-base-openai-detector/tree/6cba99c003b711c7fe94f8a3aa2be35a792cb6fa)
- **Image** uses OpenAI's CLIP ViT-B/32 with fixed prompts for a camera photograph and an AI-generated image. Fit the score calibration on training images and choose the abstention margin on validation. Use the same settings for the clean and JPEG-60 copies of the 64 held-out images. Compare the original colour baseline, a simple EXIF-absence diagnostic, and a logistic head fitted on frozen ImageNet ResNet-18 embeddings. [Pinned CLIP model](https://huggingface.co/openai/clip-vit-base-patch32/tree/3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268) · [ResNet-18 weights](https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.resnet18.html)

Both runners check the frozen input identities. Candidate and baseline macro-F1 use the same assessed rows. The Development Plan gates are macro-F1 of at least 0.80, coverage of at least 70%, both false-positive rates at most 10%, and macro-F1 gain of at least 0.10. If validation can't reach the false-positive cap at the required coverage, the runner records the fallback margin and its failed validation gate.

Use Python 3.12 from this directory and reuse the `$work` directory from the replay above. Install the optional dependencies and download the pinned checkpoints into `$work`.

```sh
python -m pip install -r requirements-pretrained.txt

hf download openai-community/roberta-base-openai-detector \
  config.json tokenizer.json tokenizer_config.json vocab.json merges.txt model.safetensors \
  --revision 6cba99c003b711c7fe94f8a3aa2be35a792cb6fa --local-dir "$work/roberta"
hf download openai/clip-vit-base-patch32 \
  config.json preprocessor_config.json tokenizer.json tokenizer_config.json \
  special_tokens_map.json vocab.json merges.txt pytorch_model.bin \
  --revision 3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268 --local-dir "$work/clip"
curl -fL https://download.pytorch.org/models/resnet18-f37072fd.pth \
  -o "$work/resnet18-f37072fd.pth"

python run_pretrained_text.py "$work/hc3.jsonl" "$work/roberta" "$work/text-results"
python run_pretrained_image.py "$work/tiny-images" "$work/clip" \
  "$work/resnet18-f37072fd.pth" "$work/image-results"
```

The runners keep the model weights fixed. In review, walk through four steps. Verify sample hashes, get one score per item, fit calibration and set the abstention margin using the development splits, then compare on identical assessed rows. Assessed FPR divides false flags by assessed authentic items. All-item FPR divides the same count by all eligible authentic items.

The text runner supports `--device mps` on Apple hardware with Metal access, which speeds up the same comparison. OpenAI describes CLIP as a research model and puts deployment outside its scope. The held-out guarantees cover this experiment’s fitting and threshold selection. Overlap with the original pretraining corpora remains unknown. HC3 source names are source labels, and representative ESL and formal prose need separately labelled slices. The Tiny-GenImage pilot has 32 authentic test images for the paired compression check, below the V&V Plan’s minimum of 50. The live PoC continues to report observations and abstain. For product validation, the team still needs representative writing and photo groups, provenance checks, and the planned source-disjoint manipulation tests.

### November 30 results

- **RoBERTa, HC3 same-source** assessed 590/834 (70.7%). Macro-F1 was 0.974, assessed FPR was 1.15% (3/260), and all-item FPR was 0.72% (3/417). The gain over word TF–IDF was +0.0396.
- **RoBERTa, held-out medicine** assessed 1,684/2,378 (70.8%). Macro-F1 was 0.984, assessed FPR was 0.24% (2/822), and all-item FPR was 0.17% (2/1,189). The gain was +0.0125. Both text splits missed the +0.10 gain gate. Coverage was 22.0% and 42.7% on the respective 150–299-character slices. [Text metrics](pretrained_text/metrics.json)
- **CLIP, clean Tiny-GenImage** assessed 49/64 (76.6%). Macro-F1 was 0.692, assessed FPR was 44.4% (12/27), and all-item FPR was 37.5% (12/32). The gain over ResNet-18 was +0.263.
- **CLIP, paired JPEG-60** assessed 55/64 (85.9%). Macro-F1 was 0.593, assessed FPR was 55.2% (16/29), and all-item FPR was 50.0% (16/32). The gain over ResNet-18 was +0.094. Both image conditions missed F1 and FPR gates. JPEG-60 also missed the gain gate. Against the original colour baseline, the gains were +0.0855 clean and −0.0611 JPEG-60. The image validation could not meet the coverage and FPR gates together. [Image metrics](pretrained_image/metrics.json)

An independent replay checked every held-out ID, baseline decision, gate, and metric against the saved evidence. All 3,212 text answers and both variants of the 64 test images scored successfully.

## Follow-up model improvements

The text follow-up fits one logistic regression on two numbers per answer, the frozen RoBERTa logit and the word TF–IDF model’s score. It fits those two coefficients on the original calibration split and chooses the abstention margin on validation.

The image follow-up fits one logistic regression on frozen CLIP image features using the 96 training images. Separate low and high thresholds allow the model to demand stronger evidence before flagging an image. The threshold pair is selected on the 32 validation images. [CLIP linear-probe example](https://github.com/openai/CLIP#linear-probe-evaluation)

Reuse the same corpus, image cache, and model files from the pretrained comparison.

```sh
python run_pretrained_text.py "$work/hc3.jsonl" "$work/roberta" \
  "$work/improved-text" --combine-word-score
python run_pretrained_image.py "$work/tiny-images" "$work/clip" \
  "$work/resnet18-f37072fd.pth" "$work/improved-image" --candidate embedding-head
```

The follow-ups use the original benchmarks again. We chose the approaches after seeing the first candidates’ results, fitted scores and selected thresholds on development data, and then scored the historical test sets with the frozen settings. These are exploratory comparisons. Confirmatory acceptance requires fresh held-out data and the planned subgroup checks.

### Text score blend results

Validation selected a 0.48 abstention margin. Compared with RoBERTa alone, the blend assessed more answers with fewer false flags on both historical splits.

- **HC3 same-source** assessed 610/834 (73.1%, up from 70.7%). Macro-F1 rose from 0.974 to 0.998 and assessed FPR fell from 1.15% to 0% (0/278).
- **Held-out medicine** assessed 1,919/2,378 (80.7%, up from 70.8%). Macro-F1 rose from 0.984 to 0.999 and assessed FPR fell from 0.24% to 0.13% (1/787).

On both splits, the blend’s assessments agreed with the word baseline on every assessed row. The gain over that baseline is therefore 0.000 and misses +0.10. Full-population macro-F1 improved from 0.806 to 0.842 and from 0.816 to 0.885. [Text follow-up metrics](improved_text/metrics.json)

### Image embedding head results

Validation chose 0.50 as the low cutoff and 0.95 as the high cutoff. The runner assesses scores below or at the low cutoff as authentic and scores at or above the high cutoff as generated. Scores between them abstain.

- **Clean** assessed 48/64 (75.0%). Macro-F1 rose from 0.692 to 0.829. The assessed FPR fell from 44.4% to 23.8% (5/21), and the all-item FPR fell from 37.5% to 15.6% (5/32). Both remain above 10%.
- **Paired JPEG-60** assessed 53/64 (82.8%). Macro-F1 rose from 0.593 to 0.886. Assessed FPR fell from 55.2% to 3.8% (1/26), and all-item FPR fell from 50.0% to 3.1% (1/32). The gain over ResNet-18 was +0.304, so all numeric gates passed on these reused pairs. The 32 authentic originals are below the V&V minimum of 50 for a representative slice.

Both variants also improved macro-F1 when measured on the common set of rows assessed by both candidates. [Image follow-up metrics](improved_image/metrics.json)
