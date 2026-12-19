"""Specify history and held-out scenes before invoking any models."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/raw/AZmiruSS"
PAIRS = (1, 2, 3, 4)


def input_names(pair, history=(1, 2)):
    if pair not in PAIRS or not history or not set(history) <= set(PAIRS):
        raise ValueError("Unknown pair or empty history")
    if pair in history or len(set(history)) != len(history):
        raise ValueError("History must be distinct and exclude the test pair")

    def original(i):
        suffix = "JPG" if i in (1, 2) else "jpg"
        return f"pair{i}/org{i}.{suffix}"

    names = [name for i in history for name in (original(i), f"pair{i}/ext{i}.jpg")]
    return (*names, original(pair))


def fold_history(pair):
    return tuple(i for i in PAIRS if i != pair)


def prepare_inputs(source, folder, pair=3, history=(1, 2)):
    from PIL import Image, ImageOps

    # Encode fresh RGB images without EXIF or embedded thumbnails.
    paths = []
    for index, filename in enumerate(input_names(pair, history), 1):
        path = folder / f"input{index}.png"
        with Image.open(source / filename) as image:
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            rgb.info.clear()
            rgb.save(path)
        paths.append(str(path.resolve()))
    return paths
