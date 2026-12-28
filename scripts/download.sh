#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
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
  curl -fLsS --retry 2 "https://github.com/ggml-org/llama.cpp/releases/download/b12994/llama-b12994-bin-$platform.tar.gz" -o "$tmp/bin.tgz"
  verify "$hash" "$tmp/bin.tgz"
  tar xzf "$tmp/bin.tgz" -C "$tmp"
  mv "$tmp/llama-b12994" .
fi
model=qwen2.5-0.5b-instruct-q4_k_m.gguf
model_hash=74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db
mkdir -p models
if [[ ! -f "models/$model" ]] || ! verify "$model_hash" "models/$model" 2>/dev/null; then
  curl -fLsS --retry 2 "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/$model" -o "$tmp/model"
  verify "$model_hash" "$tmp/model"
  mv "$tmp/model" "models/$model"
fi
