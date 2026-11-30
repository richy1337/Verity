"""Compare CLIP candidates with baselines on the frozen Tiny-GenImage pilot."""

import argparse
import gzip
import hashlib
import json
import platform
from io import BytesIO
from pathlib import Path

import numpy as np
import PIL
import sklearn
import torch
import torchvision
import transformers
from PIL import Image, ImageOps
from run_image import describe, fit
from run_text import CEILING, DELTA, FLOOR, SEED, TARGET, choose_margin, decision_masks, outputs
from torchvision.models import ResNet18_Weights, resnet18
from transformers import CLIPModel, CLIPProcessor

FROZEN = Path(__file__).resolve().parent / "image"
CLIP_MODEL = "openai/clip-vit-base-patch32"
CLIP_REVISION = "3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268"
CLIP_FILES = {
    "config.json": "b575ef3c36f2a057fa19e221650105052d61cc9c1a972ec15019c6261ec98770",
    "merges.txt": "f526393189112391ce6f9795d4695f704121ce452c3aad1f5335cc41337eba85",
    "preprocessor_config.json": "910e70b3956ac9879ebc90b22fb3bc8a75b6a0677814500101a4c072bd7857bd",
    "pytorch_model.bin": "a63082132ba4f97a80bea76823f544493bffa8082296d62d71581a4feff1576f",
    "special_tokens_map.json": "f8c0d6c39aee3f8431078ef6646567b0aba7f2246e9c54b8b99d55c22b707cbf",
    "tokenizer.json": "b556ac8c99757ffb677208af34bc8c6721572114111a6e0aaf5fa69ff0b8d842",
    "tokenizer_config.json": "34b7336e4bee12e0a9730eaf5189f582ef3c3eea5027f65730e5717256755aad",
    "vocab.json": "5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363",
}
RESNET_URL = "https://download.pytorch.org/models/resnet18-f37072fd.pth"
RESNET_SHA = "f37072fd47e89c5e827621c5baffa7500819f7896bbacec160b1a16c560e07ec"
PROMPTS = ("a photograph taken with a camera", "an AI-generated image")
THRESHOLD_STEP = 5  # Hundredths of the score.


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_gzip(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


def load_images(rows, cache):
    images = []
    for row in rows:
        path = cache / f"{row['source']}-{row['row']}.image"
        if not path.is_file():
            raise ValueError(f"Missing {path}. Populate the image cache with run_image.py.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != row["sha256"]:
            raise ValueError(f"Cached image differs from the frozen sample: {path.name}")
        with Image.open(BytesIO(content)) as decoded:
            images.append(ImageOps.exif_transpose(decoded).convert("RGB"))
    return images


def jpeg60(image):
    recoded = BytesIO()
    image.save(recoded, format="JPEG", quality=60)
    with Image.open(recoded) as altered:
        return altered.convert("RGB")


def colour_features(images):
    return np.vstack(
        [describe(image.resize((64, 64), Image.Resampling.BILINEAR))[:6] for image in images]
    )


def class_labels(rows):
    return np.array([row["label"] for row in rows])


@torch.inference_mode()
def clip_scores(images, model, processor, device):
    scores = []
    for start in range(0, len(images), 16):
        inputs = processor(
            text=list(PROMPTS), images=images[start : start + 16], padding=True, return_tensors="pt"
        ).to(device)
        logits = model(**inputs).logits_per_image
        scores.append((logits[:, 1] - logits[:, 0]).cpu().numpy())
    return np.concatenate(scores).reshape(-1, 1)


@torch.inference_mode()
def clip_embeddings(images, model, processor, device):
    features = []
    for start in range(0, len(images), 16):
        inputs = processor(images=images[start : start + 16], return_tensors="pt").to(device)
        embeddings = model.get_image_features(pixel_values=inputs["pixel_values"])
        features.append(torch.nn.functional.normalize(embeddings, dim=-1).cpu().numpy())
    return np.vstack(features)


@torch.inference_mode()
def resnet_features(images, model, transform, device):
    features = []
    for start in range(0, len(images), 16):
        batch = torch.stack([transform(image) for image in images[start : start + 16]])
        features.append(model(batch.to(device)).cpu().numpy())
    return np.vstack(features)


def gates(metrics):
    return {
        "macro_f1": metrics["macro_f1"] is not None and metrics["macro_f1"] >= TARGET,
        "coverage": metrics["coverage"] >= FLOOR,
        "assessed_fpr": metrics["assessed_fpr"] is not None and metrics["assessed_fpr"] <= CEILING,
        "all_item_fpr": metrics["all_item_fpr"] is not None and metrics["all_item_fpr"] <= CEILING,
        "delta": metrics["delta"] is not None and metrics["delta"] >= DELTA,
    }


def choose_thresholds(y, p, baseline):
    """Choose two score cutoffs using validation only."""
    trials = []
    for low in range(0, 51, THRESHOLD_STEP):
        for high in range(50, 101, THRESHOLD_STEP):
            thresholds = (low / 100, high / 100)
            result = outputs(y, p, None, baseline, thresholds=thresholds)
            result["thresholds"] = thresholds
            trials.append(result)

    covered = [row for row in trials if row["coverage"] >= FLOOR]
    feasible = [
        row
        for row in covered
        if row["assessed_fpr"] is not None
        and row["assessed_fpr"] <= CEILING
        and row["all_item_fpr"] <= CEILING
    ]
    passing = [row for row in feasible if all(gates(row).values())]
    if feasible:
        return max(passing or feasible, key=lambda row: (row["macro_f1"], row["coverage"])), True
    return min(
        covered,
        key=lambda row: (
            row["assessed_fpr"] if row["assessed_fpr"] is not None else 1.0,
            -row["macro_f1"],
            -row["coverage"],
        ),
    ), False


def compare_baseline(y, p, margin, predicted, thresholds=None):
    metrics = outputs(y, p, margin, predicted, thresholds=thresholds)
    return {
        key: metrics[key] for key in ("baseline_same_items_f1", "baseline_forced_macro_f1", "delta")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, help="Image byte cache populated by run_image.py")
    parser.add_argument("clip_directory", type=Path, help="Files from the pinned CLIP revision")
    parser.add_argument("resnet_weights", type=Path, help="Official ResNet-18 ImageNet weights")
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda"), default="cpu")
    parser.add_argument("--candidate", choices=("prompts", "embedding-head"), default="prompts")
    args = parser.parse_args()

    for name, expected in CLIP_FILES.items():
        if checksum(args.clip_directory / name) != expected:
            raise ValueError(f"CLIP {name} does not match the pinned checkpoint.")
    if checksum(args.resnet_weights) != RESNET_SHA:
        raise ValueError("ResNet-18 weights do not match the pinned checkpoint.")
    torch.set_num_threads(2)
    device = torch.device(args.device)
    clip = (
        CLIPModel.from_pretrained(args.clip_directory, local_files_only=True, use_safetensors=False)
        .eval()
        .to(device)
    )
    processor = CLIPProcessor.from_pretrained(
        args.clip_directory, local_files_only=True, use_fast=False
    )
    resnet = resnet18()
    resnet.load_state_dict(torch.load(args.resnet_weights, map_location="cpu", weights_only=True))
    resnet.fc = torch.nn.Identity()
    resnet = resnet.eval().to(device)
    transform = ResNet18_Weights.IMAGENET1K_V1.transforms()

    manifest = FROZEN / "split_manifest.json.gz"
    rows = read_gzip(manifest)
    splits = {
        name: [row for row in rows if row["split"] == name]
        for name in ("train", "validate", "test")
    }
    train = load_images(splits["train"], args.cache)
    y_train = class_labels(splits["train"])
    # Only the logistic heads are fitted. Both encoders stay fixed.
    clip_features = clip_embeddings if args.candidate == "embedding-head" else clip_scores
    clip_head = fit(clip_features(train, clip, processor, device), y_train)
    resnet_head = fit(resnet_features(train, resnet, transform, device), y_train)
    colour_head = fit(colour_features(train), y_train)

    val = load_images(splits["validate"], args.cache)
    y_val = class_labels(splits["validate"])
    p_val = clip_head.predict_proba(clip_features(val, clip, processor, device))[:, 1]
    b_val = resnet_head.predict(resnet_features(val, resnet, transform, device))
    if args.candidate == "embedding-head":
        validation, validation_feasible = choose_thresholds(y_val, p_val, b_val)
    else:
        validation, validation_feasible = choose_margin(y_val, p_val, b_val)
    margin = validation.get("margin")
    thresholds = validation.get("thresholds")

    test_rows = splits["test"]
    test_images = load_images(test_rows, args.cache)
    y = class_labels(test_rows)
    frozen_colour = {
        (row["variant"], row["sha256"]): row["baseline"]
        for row in read_gzip(FROZEN / "predictions.json.gz")
    }
    metrics, predictions = {}, []
    # JPEG-60 is a paired stress condition on the same held-out source images.
    for name, images in (("test", test_images), ("jpeg60", [jpeg60(im) for im in test_images])):
        p = clip_head.predict_proba(clip_features(images, clip, processor, device))[:, 1]
        resnet_predictions = resnet_head.predict(resnet_features(images, resnet, transform, device))
        colour = colour_head.predict(colour_features(images))
        expected = [frozen_colour[name, row["sha256"]] for row in test_rows]
        if not np.array_equal(colour, expected):
            raise ValueError(f"The {name} colour baseline differs from the recorded pilot.")
        exif = np.array([int(not image.getexif()) for image in images])
        result = outputs(y, p, margin, resnet_predictions, thresholds=thresholds)
        result["gates"] = gates(result)
        result["colour_baseline"] = compare_baseline(y, p, margin, colour, thresholds)
        result["exif_presence_baseline"] = compare_baseline(y, p, margin, exif, thresholds)
        metrics[name] = result
        assessed, positive = decision_masks(p, margin, thresholds)
        for row, score, base, colour_label, exif_label, known, flag in zip(
            test_rows, p, resnet_predictions, colour, exif, assessed, positive, strict=True
        ):
            predictions.append(
                {
                    "variant": name,
                    "sha256": row["sha256"],
                    "label": row["label"],
                    "generator": row["generator"],
                    "probability": float(score),
                    "baseline": int(base),
                    "colour_baseline": int(colour_label),
                    "exif_presence_baseline": int(exif_label),
                    "outcome": int(flag) if known else "abstain",
                }
            )

    summary = {
        "dataset": "TheKernel01/Tiny-GenImage",
        "manifest_sha256": checksum(manifest),
        "model": CLIP_MODEL,
        "revision": CLIP_REVISION,
        "weights_sha256": CLIP_FILES["pytorch_model.bin"],
        "prompts_in_label_order": PROMPTS,
        "calibration": "Standardized two-prompt logit difference and L2 logistic fit on train.",
        "primary_baseline": "Frozen ResNet-18 ImageNet-1K V1 with train-only L2 logistic head.",
        "baseline_weights": RESNET_URL,
        "baseline_weights_sha256": RESNET_SHA,
        "colour_baseline": "Original Fall pilot baseline, verified against saved decisions.",
        "exif_presence_baseline": "Offline comparison that flags every image without EXIF.",
        "split_counts": {name: len(split) for name, split in splits.items()},
        "seed": SEED,
        "device": args.device,
        "margin": margin,
        "validation": validation,
        "validation_feasible": validation_feasible,
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
            "transformers": transformers.__version__,
            "numpy": np.__version__,
            "pillow": PIL.__version__,
            "sklearn": sklearn.__version__,
        },
        "metrics": metrics,
    }
    if args.candidate == "embedding-head":
        del summary["prompts_in_label_order"]
        summary.update(
            candidate=args.candidate,
            calibration="L2 logistic head on normalized CLIP embeddings, fitted on train.",
            thresholds=thresholds,
            threshold_grid_step=THRESHOLD_STEP / 100,
            held_out_status="Repeat evaluation on the original PoC test sample.",
        )
    args.output.mkdir(parents=True, exist_ok=True)
    metrics_path = args.output / "metrics.json"
    metrics_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    encoded = (json.dumps(predictions, indent=2) + "\n").encode("utf-8")
    (args.output / "predictions.json.gz").write_bytes(gzip.compress(encoded, mtime=0))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
