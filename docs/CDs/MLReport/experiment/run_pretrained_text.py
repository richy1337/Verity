"""Evaluate frozen RoBERTa on the archived HC3 PoC splits."""

import argparse
import gzip
import hashlib
import json
import platform
import time
from pathlib import Path

import numpy as np
import run_text as pilot
import torch
import transformers
from scipy.special import expit
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, f1_score
from transformers import RobertaForSequenceClassification, RobertaTokenizerFast

MODEL = "openai-community/roberta-base-openai-detector"
REVISION = "6cba99c003b711c7fe94f8a3aa2be35a792cb6fa"
FILES = {
    "config.json": "bd2b40605e167659786107548562d94a87a3cb50c084ccc386d7177ccfb1d268",
    "tokenizer.json": "847bbeab6174d66a88898f729d52fa8d355fafe1bea101cf960dd404581df70e",
    "tokenizer_config.json": "994f46754c5bf4014f1aa92d34b1374319c3a6b3f702105cd5b742beaecd18ce",
    "vocab.json": "9e7f63c2d15d666b52e21d250d2e513b87c9b713cfa6987a82ed89e5e6e50655",
    "merges.txt": "1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5",
    "model.safetensors": "3abd6d2b005f5876b945cb5b68ddde04f6e28fbd9c5d6dc5adfb06ba647e0546",
}
ARCHIVE = Path(__file__).resolve().with_name("text")
SPLITS = ("train", "calibrate", "validate", "test", "held_domain")
MAX_TOKENS = 512


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_archive(name):
    with gzip.open(ARCHIVE / name, "rt", encoding="utf-8") as file:
        return json.load(file)


def identity(item):
    return {
        "id": item.identity,
        "group": item.group,
        "source": item.domain,
        "split": item.split,
        "label": item.label,
    }


def score(items, tokenizer, detector, device, batch_size):
    # Reserve space for the start and end tokens. Count truncated examples explicitly.
    content_limit = MAX_TOKENS - tokenizer.num_special_tokens_to_add(pair=False)
    tokens = tokenizer(
        [item.text for item in items],
        add_special_tokens=False,
        return_attention_mask=False,
        verbose=False,
    )["input_ids"]
    windows = [tokenizer.build_inputs_with_special_tokens(row[:content_limit]) for row in tokens]
    order = sorted(range(len(windows)), key=lambda index: len(windows[index]))
    scores = np.empty(len(items))
    with torch.inference_mode():
        for start in range(0, len(order), batch_size):
            indexes = order[start : start + batch_size]
            inputs = tokenizer.pad(
                {"input_ids": [windows[index] for index in indexes]}, return_tensors="pt"
            ).to(device)
            logits = detector(**inputs).logits
            # The model's Fake label is index 0. The benchmark's generated label is 1.
            scores[indexes] = (logits[:, 0] - logits[:, 1]).cpu().numpy()
    if not np.isfinite(scores).all():
        raise RuntimeError("RoBERTa produced a non-finite score.")
    return scores, sum(len(row) > content_limit for row in tokens)


def metrics_for_split(items, logits, probabilities, baseline, majority, margin):
    labels = pilot.label_array(items)
    measured = pilot.outputs(labels, probabilities, margin, baseline)
    selected = np.abs(probabilities - 0.5) >= margin
    measured["majority_same_items_f1"] = (
        float(
            f1_score(
                labels[selected],
                np.full(int(selected.sum()), majority),
                labels=[0, 1],
                average="macro",
                zero_division=0,
            )
        )
        if selected.any()
        else None
    )
    measured["uncalibrated_brier"] = float(brier_score_loss(labels, expit(logits)))
    measured["gates"] = {
        "macro_f1": measured["macro_f1"] is not None and measured["macro_f1"] >= pilot.TARGET,
        "coverage": measured["coverage"] >= pilot.FLOOR,
        "assessed_fpr": measured["assessed_fpr"] is not None
        and measured["assessed_fpr"] <= pilot.CEILING,
        "all_item_fpr": measured["all_item_fpr"] is not None
        and measured["all_item_fpr"] <= pilot.CEILING,
        "delta": measured["delta"] is not None and measured["delta"] >= pilot.DELTA,
    }
    masks = {
        name: np.array([item.domain == name for item in items])
        for name in sorted({item.domain for item in items})
    }
    short = np.array([len(item.text) < 300 for item in items])
    if short.any():
        masks["150_to_299_chars"] = short
    measured["slices"] = {
        name: pilot.outputs(labels[mask], probabilities[mask], margin, baseline[mask])
        for name, mask in masks.items()
    }
    return measured


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, help="Original HC3 all.jsonl")
    parser.add_argument("checkpoint", type=Path, help="Directory with the pinned model files")
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda"), default="cpu")
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    if sha256(args.corpus) != pilot.SOURCE_SHA:
        raise SystemExit("Unexpected HC3 corpus checksum.")
    for name, expected in FILES.items():
        if sha256(args.checkpoint / name) != expected:
            raise SystemExit(f"Unexpected checkpoint checksum for {name}.")

    items, _ = pilot.load_items(args.corpus)
    if [identity(item) for item in items] != read_archive("split_manifest.json.gz"):
        raise SystemExit("Reconstructed HC3 rows differ from the archived split manifest.")
    splits = {name: [item for item in items if item.split == name] for name in SPLITS}
    train_y = pilot.label_array(splits["train"])
    majority = int(np.bincount(train_y).argmax())
    baseline = pilot.model("word", (1, 2)).fit([item.text for item in splits["train"]], train_y)
    held_items = splits["test"] + splits["held_domain"]
    baseline_held = baseline.predict([item.text for item in held_items])
    archived_baseline = read_archive("predictions.json.gz")
    if len(held_items) != len(archived_baseline) or any(
        any(row[key] != value for key, value in identity(item).items()) or row["baseline"] != value
        for item, value, row in zip(held_items, baseline_held, archived_baseline, strict=True)
    ):
        raise SystemExit("Reconstructed word baseline differs from the archived predictions.")

    tokenizer = RobertaTokenizerFast.from_pretrained(args.checkpoint, local_files_only=True)
    detector = (
        RobertaForSequenceClassification.from_pretrained(
            args.checkpoint, local_files_only=True, use_safetensors=True, dtype=torch.float32
        )
        .to(args.device)
        .eval()
    )
    if detector.config.id2label != {0: "Fake", 1: "Real"}:
        raise RuntimeError("Unexpected RoBERTa label order.")
    calibrator = LogisticRegression(C=pilot.L2_C, solver="lbfgs", random_state=pilot.SEED)
    truncated, seconds, metrics, predictions = {}, {}, {}, []
    for name in SPLITS[1:]:
        part = splits[name]
        print(f"Scoring {name}: {len(part)} HC3 answers on {args.device}.", flush=True)
        start = time.perf_counter()
        logits, truncated[name] = score(part, tokenizer, detector, args.device, args.batch_size)
        seconds[name] = time.perf_counter() - start
        if name == "calibrate":
            calibrator.fit(logits.reshape(-1, 1), pilot.label_array(part))
            continue
        probabilities = calibrator.predict_proba(logits.reshape(-1, 1))[:, 1]
        base = baseline.predict([item.text for item in part])
        if name == "validate":
            validation, feasible = pilot.choose_margin(pilot.label_array(part), probabilities, base)
            margin = validation["margin"]
            continue

        metrics[name] = metrics_for_split(part, logits, probabilities, base, majority, margin)
        for item, logit, probability, baseline_label in zip(
            part, logits, probabilities, base, strict=True
        ):
            outcome = int(probability >= 0.5) if abs(probability - 0.5) >= margin else "abstain"
            predictions.append(
                {
                    **identity(item),
                    "length": len(item.text),
                    "raw_logit": float(logit),
                    "probability": float(probability),
                    "baseline": int(baseline_label),
                    "outcome": outcome,
                }
            )

    summary = {
        "dataset": pilot.SOURCE,
        "dataset_sha256": pilot.SOURCE_SHA,
        "split_manifest_sha256": sha256(ARCHIVE / "split_manifest.json.gz"),
        "split_counts": {name: len(part) for name, part in splits.items()},
        "baseline": "word (1,2) TF-IDF + L2 LR; matches archived held-out predictions",
        "majority_train_label": majority,
        "model": {
            "id": MODEL,
            "revision": REVISION,
            "license": "MIT",
            "files_sha256": FILES,
            "max_tokens": MAX_TOKENS,
        },
        "truncated_counts": truncated,
        "calibration": {
            "method": "sigmoid on calibrate split",
            "C": pilot.L2_C,
            "coefficient": float(calibrator.coef_[0, 0]),
            "intercept": float(calibrator.intercept_[0]),
        },
        "margin": margin,
        "validation_feasible": feasible,
        "validation": validation,
        "metrics": metrics,
        "runtime": {
            "device": args.device,
            "dtype": "float32",
            "batch_size": args.batch_size,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "numpy": np.__version__,
            "scipy": pilot.scipy.__version__,
            "scikit_learn": pilot.sklearn.__version__,
            "model_score_seconds": seconds,
        },
    }
    args.output.mkdir(parents=True, exist_ok=True)
    metrics_path = args.output / "metrics.json"
    metrics_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    encoded = (json.dumps(predictions, indent=2) + "\n").encode("utf-8")
    (args.output / "predictions.json.gz").write_bytes(gzip.compress(encoded, mtime=0))
    print(f"Verified {len(predictions)} held-out predictions. Metrics: {metrics_path}")


if __name__ == "__main__":
    main()
