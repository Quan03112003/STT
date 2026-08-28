#!/usr/bin/env bash
# Chạy backend (8000) + frontend (3000) cùng lúc, Ctrl+C để tắt cả hai.
set -e

cd "$(dirname "$0")"

if [ -f .venv/bin/activate ]; then
  source .venv/bin/activate
fi

cleanup() {
  echo ""
  echo "Đang tắt backend + frontend + workers..."
  kill 0
}
trap cleanup EXIT INT TERM

# Redis là broker của hàng đợi RQ. Không có nó thì nút chạy STT/tóm tắt sẽ báo lỗi
# ngay khi bấm (chứ không treo âm thầm như bản BackgroundTasks cũ).
if ! docker compose up -d redis 2>/dev/null; then
  echo "⚠️  Không khởi động được Redis — hãy bật Docker Desktop rồi chạy lại."
  echo "    Backend vẫn chạy được, nhưng nút voice-to-text / tóm tắt sẽ báo lỗi."
fi

echo "Backend  -> http://localhost:8000/docs"
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000 &

# Worker chạy TIẾN TRÌNH RIÊNG, cố ý KHÔNG có --reload: job STT dài 15-20 phút,
# reload giữa chừng là giết đúng cái mà việc tách worker ra định tránh.
echo "Worker   -> hàng đợi RQ 'audio'"
python scripts/rq_worker.py &

# Chỉ được có MỘT streaming worker: decoder state nằm trong RAM tiến trình, hai worker cùng
# đọc một consumer group sẽ chia nhỏ audio của CÙNG một câu nói vào hai decoder khác nhau —
# ra hai utterance_id, transcript nhân đôi và lệch thứ tự. Đã đo được 3 worker cùng sống vì
# mỗi lần chạy lại dev.sh (hoặc thoát bằng SIGKILL, trap không kịp chạy) lại bỏ sót worker cũ.
# Cùng ý tưởng với guard cổng 3000 của frontend ngay bên dưới.
if pgrep -f "[s]treaming_stt_worker.py" >/dev/null 2>&1; then
  echo "Stream   -> đã có worker đang chạy (PID $(pgrep -f '[s]treaming_stt_worker.py' | tr '\n' ' ')) — không tạo bản trùng"
  echo "            Muốn khởi động lại sạch: pkill -f streaming_stt_worker.py"
else
  echo "Stream   -> Redis Streams + ZipFormer CPU Live ASR"
  python scripts/streaming_stt_worker.py &
fi

echo "Frontend -> http://localhost:3000"
(cd frontend && npm run dev) &

wait
