#!/usr/bin/env bash
# Tải model sherpa-onnx cho speaker diarization (chạy 1 lần) — macOS / Linux.
# Bản tương đương của download_diarization_models.ps1 (Windows).
#
#   bash scripts/download_diarization_models.sh
#
# Model tải về nằm ở models/ — thư mục này đã được .gitignore, không commit.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="$ROOT/models/diarization"
mkdir -p "$OUT_DIR"

BASE_SEG="https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models"
BASE_EMB="https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models"

SEG_URL="$BASE_SEG/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
EMB_URL="$BASE_EMB/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
TEST_URL="$BASE_SEG/0-four-speakers-zh.wav"

SEG_TAR="$OUT_DIR/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEG_DIR="$OUT_DIR/sherpa-onnx-pyannote-segmentation-3-0"
EMB_ONNX="$OUT_DIR/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
TEST_WAV="$OUT_DIR/0-four-speakers-zh.wav"

# Tải qua file .part rồi mới đổi tên: nếu mạng đứt giữa chừng, lần chạy sau sẽ tải lại
# thay vì thấy file cụt mà tưởng đã xong (bản .ps1 chỉ kiểm tra sự tồn tại).
tai_neu_thieu() {
  local url="$1" dest="$2"
  if [ -s "$dest" ]; then
    echo "  có sẵn: $(basename "$dest")"
    return
  fi
  echo "  đang tải: $(basename "$dest")"
  # -sS thay vì --progress-bar: thanh tiến trình dùng \r nên khi log ra file hoặc chạy
  # trong CI sẽ phình thành hàng chục nghìn dòng rác. -S vẫn hiện lỗi nếu tải hỏng.
  curl -fL -sS -o "$dest.part" "$url"
  mv "$dest.part" "$dest"
}

echo "Tải model diarization về $OUT_DIR"

tai_neu_thieu "$EMB_URL" "$EMB_ONNX"
tai_neu_thieu "$TEST_URL" "$TEST_WAV"

if [ -s "$SEG_DIR/model.onnx" ]; then
  echo "  có sẵn: sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
else
  tai_neu_thieu "$SEG_URL" "$SEG_TAR"
  echo "  đang giải nén..."
  # -j = bz2; tar của macOS (bsdtar) và Linux (GNU tar) đều hiểu cờ này
  tar -xjf "$SEG_TAR" -C "$OUT_DIR"
  rm -f "$SEG_TAR"
fi

echo
echo "Kiểm tra:"
thieu=0
for f in "$SEG_DIR/model.onnx" "$EMB_ONNX"; do
  if [ -s "$f" ]; then
    # stat khác cú pháp giữa macOS (-f%z) và Linux (-c%s)
    kb=$(stat -f%z "$f" 2>/dev/null || stat -c%s "$f")
    printf "  OK   %-58s %s KB\n" "${f#"$ROOT"/}" "$((kb / 1024))"
  else
    printf "  MẤT  %s\n" "${f#"$ROOT"/}"
    thieu=1
  fi
done

if [ "$thieu" -ne 0 ]; then
  echo
  echo "Thiếu file — chạy lại script này." >&2
  exit 1
fi

cat <<'EOF'

Xong. Đường dẫn mặc định trong src/config.py đã trỏ đúng chỗ này, không cần đặt gì thêm.

Nếu chạy trên macOS, thêm vào .env của bạn (KHÔNG commit — .env đã gitignore):

    WHISPER_DEVICE=cpu           # CTranslate2 không hỗ trợ Metal/MPS của Apple
    WHISPER_COMPUTE_TYPE=int8
    WHISPER_CPU_THREADS=4        # whisper 4 + sherpa 4 = 8, khớp số nhân M1 Pro
    DIARIZATION_NUM_THREADS=4    # để mặc định 8 sẽ thành 12 thread trên 8 nhân

Mặc định trong code vẫn là cuda — máy Windows của nhóm không bị ảnh hưởng.
EOF
