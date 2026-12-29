"""Pinned model artifacts shared by the downloader and inference executor."""
import json
import os
from pathlib import Path

MODELS = json.loads(Path(__file__).with_name("models.json").read_text())
ROOT = Path(__file__).resolve().parents[2]


def model_path(name):
    directory = Path(os.getenv("GRID_MODEL_DIR", ROOT / "models"))
    return directory / MODELS[name]["file"]
