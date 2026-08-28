#!/usr/bin/env bash
# Provision the pinned demo-only Live ASR model before starting the worker.
# The worker never downloads models at runtime.
set -euo pipefail

MODEL_DIR="${ZIPFORMER_MODEL_DIR:-models/zipformer-30m-rnnt-streaming-6000h}"
BASE_URL="https://huggingface.co/hynt/Zipformer-30M-RNNT-Streaming-6000h/resolve/main"
mkdir -p "$MODEL_DIR"

download_file() {
  local name="$1"
  local expected_sha="$2"
  local target="$MODEL_DIR/$name"
  if [[ -f "$target" ]] && [[ "$(shasum -a 256 "$target" | awk '{print $1}')" == "$expected_sha" ]]; then
    echo "OK $name"
    return
  fi
  curl --fail --location --retry 3 "$BASE_URL/$name" --output "$target.part"
  local actual_sha
  actual_sha="$(shasum -a 256 "$target.part" | awk '{print $1}')"
  if [[ "$actual_sha" != "$expected_sha" ]]; then
    echo "Checksum mismatch for $name" >&2
    exit 1
  fi
  mv "$target.part" "$target"
  echo "Downloaded $name"
}

download_file config.json ca8171f8bbd516c050b627582f2125c8f5f1f6ed967ab41b0fa9aae2cf61b492
download_file encoder-epoch-31-avg-11-chunk-32-left-128.fp16.onnx 49577079b22ace4ade7a994743279ce9128c92803dd04b5e7ead809a30107358
download_file decoder-epoch-31-avg-11-chunk-32-left-128.fp16.onnx 12274189a3ef638905e0d966a4f1ab090c96447f165190c4aa6b8053ac49b014
download_file joiner-epoch-31-avg-11-chunk-32-left-128.fp16.onnx 54f469ec6841deca336e33808514640be9bc1cb222dedfda312cdb2155ae37df

echo "ZipFormer Live model is ready at $MODEL_DIR"
echo "License: CC-BY-NC-ND-4.0 (demo/research only; review before commercial use)."
