#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Validate names before downloading anything. No arguments keeps the small default.
models=$(python3.14 - src/grid_metering/models.json "$@" <<'PYMODELS'
import json
import sys
from pathlib import Path
models = json.loads(Path(sys.argv[1]).read_text())
names = sys.argv[2:] or ["qwen-0.5b"]
for name in names:
    if name not in models:
        sys.exit(f"Unknown model: {name}. Choose from {', '.join(models)}")
for name in names:
    row = models[name]
    print(row["repo"], row["revision"], row["file"], row["sha256"])
PYMODELS
)
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) platform=macos-arm64; hash=a77377f3fca27822741380d15297ae9373f5ae3c931f8a7509c1b2439f36e046 ;;
  Darwin-x86_64) platform=macos-x64; hash=697061d53311453339395f8ef6c1cde6b80f08be54a70af2b10d500141713041 ;;
  Linux-x86_64) platform=ubuntu-x64; hash=ea00e343f1c68645d38dd42198cecb8139bc48c4c37f4156205cb87ab468b9fb ;;
  Linux-aarch64) platform=ubuntu-arm64; hash=2bfec8c0e3c976110f189ff813252b9b38c1abe0a01b6855d54e54998fa2b168 ;;
  *) echo "Set LLAMA_SERVER and MODEL_PATH for this platform." >&2; exit 1 ;;
esac
tmp=$(mktemp -d .download.XXXXXX)
trap 'rm -rf "$tmp"' EXIT
verify() { echo "$1  $2" | shasum -a 256 -c -; }
if [[ ! -x llama-b12994/llama-server ]]; then
  curl -fLsS --retry 3 --retry-all-errors "https://github.com/ggml-org/llama.cpp/releases/download/b12994/llama-b12994-bin-$platform.tar.gz" -o "$tmp/bin.tgz"
  verify "$hash" "$tmp/bin.tgz"
  tar xzf "$tmp/bin.tgz" -C "$tmp"
  mv "$tmp/llama-b12994" .
fi
model_dir="${GRID_MODEL_DIR:-models}"
mkdir -p "$model_dir"
while read -r repo revision model model_hash; do
  if [[ ! -f "$model_dir/$model" ]] || ! verify "$model_hash" "$model_dir/$model" 2>/dev/null; then
    curl -fLsS --retry 3 --retry-all-errors "https://huggingface.co/$repo/resolve/$revision/$model" -o "$tmp/model"
    verify "$model_hash" "$tmp/model"
    mv "$tmp/model" "$model_dir/$model"
  fi
done <<< "$models"
