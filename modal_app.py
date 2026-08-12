"""PhoWhisper chạy trên GPU thuê của Modal — dùng để ĐO thời gian, chưa nối vào backend.

    modal run modal_app.py --audio data/mock/hop.mp3

VÌ SAO CÓ FILE NÀY: máy Mac (M1) không chạy được GPU cho faster-whisper — CTranslate2 chỉ
hỗ trợ CPU và CUDA, không có Metal/MPS. Muốn biết PhoWhisper trên GPU nhanh cỡ nào thì phải
mượn GPU ở đâu đó. Xem `docs/architecture/11-han-che-va-huong-mo-rong.md` §1b.

FILE NÀY CỐ Ý ĐỘC LẬP VỚI `src/`
Không import gì từ `src.services.transcription` dù có sẵn `collect_timed_words()` ở đó, vì
kéo nó vào là kéo theo cả `src.config` (đọc .env), `noisereduce`, `scipy`... vào container.
Đổi lại phải chép lại ~15 dòng gom từ. Chấp nhận đánh đổi đó để container chỉ cần đúng
`faster-whisper`, build nhanh và không phụ thuộc cấu hình máy local.

ĐỌC SỐ ĐO THẾ NÀO — ba con số tách bạch, đừng gộp:
    t_gpu     : thời gian model chạy thật, ĐO BÊN TRONG container. Đây là con số trả lời
                câu hỏi "GPU nhanh cỡ nào", so trực tiếp được với CPU.
    t_nap     : nạp model vào VRAM. Chỉ tốn ở container lạnh, các lần sau bằng 0.
    t_tong    : tính từ máy bạn — gồm cả truyền file lên/xuống. Đây mới là thứ người dùng
                cuối cảm nhận được.
"""

import time

import modal

# Ảnh nền có sẵn cuDNN 9 — CTranslate2 >= 4.5 bắt buộc cần. Dùng debian_slim rồi pip
# nvidia-cudnn-cu12 cũng được, nhưng phải tự chỉnh LD_LIBRARY_PATH cho trình liên kết
# động thấy .so; lấy ảnh có sẵn thì bớt một chỗ dễ hỏng.
CUDA_IMAGE = "nvidia/cuda:12.6.2-cudnn-runtime-ubuntu22.04"

MODEL = "diepho/PhoWhisper-medium-ct2"
GPU = "T4"  # rẻ nhất, đủ cho medium int8_float16. Đổi "L4"/"A10G" nếu muốn so thêm.


def _tai_model() -> None:
    """Tải sẵn weights vào ảnh lúc build, để container lạnh không phải tải 3 GB từ HuggingFace."""
    from faster_whisper import WhisperModel

    WhisperModel(MODEL, device="cpu", compute_type="int8")


image = (
    modal.Image.from_registry(CUDA_IMAGE, add_python="3.11")
    .pip_install("faster-whisper>=1.1.0")
    .run_function(_tai_model)
)

app = modal.App("p034-stt-gpu", image=image)


@app.cls(gpu=GPU, image=image, scaledown_window=300)
class PhoWhisperGPU:
    @modal.enter()
    def nap(self) -> None:
        """Chạy MỘT LẦN mỗi container. Model nằm lại trong VRAM cho các lần gọi sau."""
        from faster_whisper import WhisperModel

        t0 = time.perf_counter()
        self.model = WhisperModel(MODEL, device="cuda", compute_type="int8_float16")
        self.t_nap = time.perf_counter() - t0
        # Đếm để biết lần gọi này là container lạnh hay đã ấm — không có cờ này thì
        # số đo cold/warm lẫn vào nhau và mất hết ý nghĩa.
        self.so_lan_goi = 0

    def _chay(self, audio_bytes: bytes, beam_size: int):
        """Lõi dùng chung cho cả `transcribe` (trả 1 lần) lẫn `transcribe_stream` (trả dần).

        Là generator: yield từng mốc tiến độ, cuối cùng yield dict kết quả. Nhờ vậy hai
        method public không phải chép lại logic, và bản đo `modal run` vẫn giữ nguyên.
        """
        import tempfile

        from faster_whisper.audio import decode_audio

        lan_dau = self.so_lan_goi == 0
        self.so_lan_goi += 1

        with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
            f.write(audio_bytes)
            path = f.name

        t0 = time.perf_counter()
        audio = decode_audio(path, sampling_rate=16000)
        t_decode = time.perf_counter() - t0
        do_dai = len(audio) / 16000

        t0 = time.perf_counter()
        segments, _ = self.model.transcribe(
            audio,
            language="vi",
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            beam_size=beam_size,
            temperature=0.0,
            condition_on_previous_text=False,
            no_speech_threshold=0.5,
            word_timestamps=True,  # BẮT BUỘC — cần để ghép với diarization
        )

        # transcribe() trả generator: đoạn chỉ thực sự được giải mã khi ta duyệt tới.
        # Mốc `segment.end` chính là vị trí đã xử lý trên trục thời gian -> tiến độ THẬT,
        # không phải ước lượng theo thời gian trôi.
        tu = []
        moc_cuoi = -1
        for s in segments:
            for w in s.words or []:
                tu.append({"text": w.word.strip(), "start": float(w.start), "end": float(w.end)})
            if do_dai > 0:
                pt = min(99, int(float(s.end) * 100 / do_dai))
                if pt > moc_cuoi:  # chỉ báo khi số thực sự tăng, đỡ spam
                    moc_cuoi = pt
                    yield {"loai": "tien_do", "phan_tram": pt}

        t_gpu = time.perf_counter() - t0

        yield {
            "loai": "ket_qua",
            "words": tu,
            "text": " ".join(w["text"] for w in tu),
            "audio_duration_s": do_dai,
            "t_gpu_s": t_gpu,
            "t_decode_s": t_decode,
            "t_nap_model_s": self.t_nap if lan_dau else 0.0,
            "container_lanh": lan_dau,
            "gpu": GPU,
            "beam_size": beam_size,
        }

    @modal.method()
    def transcribe(self, audio_bytes: bytes, beam_size: int = 5) -> dict:
        """Trả kết quả một lần. Dùng cho `modal run` đo tốc độ."""
        for buoc in self._chay(audio_bytes, beam_size):
            if buoc["loai"] == "ket_qua":
                return buoc
        raise RuntimeError("không nhận được kết quả")

    @modal.method()
    def transcribe_stream(self, audio_bytes: bytes, beam_size: int = 5):
        """Trả dần tiến độ rồi tới kết quả — gọi từ client bằng `.remote_gen()`.

        Backend dùng bản này để vẽ thanh tiến trình; không có nó thì STT chỉ là một cú gọi
        im lặng kéo dài, giao diện chẳng biết đang tới đâu.
        """
        yield from self._chay(audio_bytes, beam_size)


@app.local_entrypoint()
def main(audio: str, beam_size: int = 5, lan: int = 2) -> None:
    """Gọi `lan` lần liên tiếp: lần đầu container lạnh, các lần sau ấm."""
    from pathlib import Path

    du_lieu = Path(audio).read_bytes()
    print(f"file: {audio} · {len(du_lieu) / 1024 / 1024:.1f} MB · beam={beam_size} · gpu={GPU}\n")

    may = PhoWhisperGPU()
    for i in range(1, lan + 1):
        t0 = time.perf_counter()
        r = may.transcribe.remote(du_lieu, beam_size=beam_size)
        t_tong = time.perf_counter() - t0

        nhan = "LẠNH" if r["container_lanh"] else "ấm"
        print(f"--- lần {i} ({nhan}) ---")
        print(f"  audio                : {r['audio_duration_s']:7.1f}s")
        print(f"  nạp model vào VRAM   : {r['t_nap_model_s']:7.1f}s")
        print(f"  decode audio         : {r['t_decode_s']:7.1f}s")
        print(f"  CHẠY GPU             : {r['t_gpu_s']:7.1f}s   <-- con số cần")
        print(f"  tổng (gồm truyền file): {t_tong:6.1f}s")
        print(f"  tỉ lệ so thời gian thật: {r['t_gpu_s'] / r['audio_duration_s']:.3f}x")
        print(f"  số từ                : {len(r['words'])}\n")
