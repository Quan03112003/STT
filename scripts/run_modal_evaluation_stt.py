"""Run PhoWhisper+diarization on Modal and persist the complete evaluation prediction."""

from __future__ import annotations

import json
from pathlib import Path

from src.modal.modal_app import PhoWhisperGPU, app


@app.local_entrypoint(name="evaluation_stt")
def main(audio: str, output: str, beam_size: int = 5, hotwords: str = "") -> None:
    source = Path(audio)
    if not source.is_file():
        raise FileNotFoundError(source)
    worker = PhoWhisperGPU()
    result = worker.transcribe.remote(
        source.read_bytes(), beam_size=beam_size, hotwords=hotwords, language="vi"
    )
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)


@app.local_entrypoint(name="evaluation_pipeline")
def pipeline(audio: str, output: str, beam_size: int = 5, hotwords: str = "") -> None:
    """Persist aligned speaker turns in addition to raw PhoWhisper words."""

    source = Path(audio)
    if not source.is_file():
        raise FileNotFoundError(source)
    result = None
    for event in PhoWhisperGPU().pipeline_stream.remote_gen(
        source.read_bytes(), beam_size=beam_size, hotwords=hotwords, language="vi"
    ):
        if event.get("loai") == "ket_qua":
            result = event
    if result is None:
        raise RuntimeError("Modal pipeline did not return a result")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)
