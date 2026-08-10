"""Schema JSON bàn giao: speakers + turns (scope STT/diarize → teammate biên bản)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.services.diarize_stt import SpeakerTurn


@dataclass
class SpeakerInfo:
    name: str
    role: str = ""

    def to_dict(self) -> dict[str, str]:
        d = {"name": self.name}
        if self.role:
            d["role"] = self.role
        return d


@dataclass
class TranscriptTurn:
    speaker: str
    text: str
    start: float
    duration: float
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "speaker": self.speaker,
            "name": self.name,
            "text": self.text,
            "start": round(self.start, 3),
            "duration": round(self.duration, 3),
        }


@dataclass
class MeetingTranscript:
    """Hợp đồng bàn giao cho teammate làm biên bản."""

    meeting_id: str
    audio_file: str
    duration_s: float
    speakers: dict[str, SpeakerInfo] = field(default_factory=dict)
    turns: list[TranscriptTurn] = field(default_factory=list)
    enroll_dir: str = ""
    mode: str = "align"

    def to_dict(self) -> dict[str, Any]:
        return {
            "meeting_id": self.meeting_id,
            "audio_file": self.audio_file,
            "duration_s": round(self.duration_s, 3),
            "mode": self.mode,
            "enroll_dir": self.enroll_dir,
            "speakers": {k: v.to_dict() for k, v in sorted(self.speakers.items())},
            "turns": [t.to_dict() for t in self.turns],
        }


def parse_speaker_map(raw: dict[str, Any]) -> dict[str, SpeakerInfo]:
    """
    Chấp nhận:
      {"SPEAKER_00": "Nguyễn A"}
      {"SPEAKER_00": {"name": "Nguyễn A", "role": "Chủ tịch"}}
    """
    out: dict[str, SpeakerInfo] = {}
    for key, val in raw.items():
        sp = str(key).strip()
        if not sp:
            continue
        if isinstance(val, str):
            out[sp] = SpeakerInfo(name=val.strip())
        elif isinstance(val, dict):
            name = str(val.get("name") or val.get("label") or "").strip()
            role = str(val.get("role") or "").strip()
            if name:
                out[sp] = SpeakerInfo(name=name, role=role)
        else:
            continue
    return out


def load_speaker_map(path: str | Path) -> dict[str, SpeakerInfo]:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("speaker_map phải là object JSON")
    # cho phép bọc {"speakers": {...}}
    if "speakers" in data and isinstance(data["speakers"], dict):
        data = data["speakers"]
    return parse_speaker_map(data)


def draft_from_turns(
    turns: list[SpeakerTurn] | list[dict],
    *,
    meeting_id: str,
    audio_file: str,
    duration_s: float,
    mode: str = "align",
    enroll_dir: str = "",
) -> MeetingTranscript:
    """Tạo transcript nháp: speakers chỉ có id, name trống hoặc = id."""
    speaker_ids: set[str] = set()
    tlist: list[TranscriptTurn] = []
    for t in turns:
        if isinstance(t, SpeakerTurn):
            sp, text, start, dur = t.speaker, t.text, t.start, t.duration
        else:
            sp = str(t["speaker"])
            text = str(t.get("text") or "")
            start = float(t.get("start") or 0)
            dur = float(t.get("duration") or 0)
        speaker_ids.add(sp)
        tlist.append(
            TranscriptTurn(
                speaker=sp, name="", text=text, start=start, duration=dur
            )
        )
    speakers = {sp: SpeakerInfo(name="") for sp in sorted(speaker_ids)}
    return MeetingTranscript(
        meeting_id=meeting_id,
        audio_file=audio_file,
        duration_s=duration_s,
        speakers=speakers,
        turns=tlist,
        enroll_dir=enroll_dir,
        mode=mode,
    )


def apply_speaker_map(
    transcript: MeetingTranscript,
    speaker_map: dict[str, SpeakerInfo],
) -> MeetingTranscript:
    """Gán tên/role từ map vào speakers + turns."""
    speakers = dict(transcript.speakers)
    for sp, info in speaker_map.items():
        speakers[sp] = info
    # giữ SPEAKER chưa map
    for sp in list(speakers):
        if sp not in speaker_map and not speakers[sp].name:
            speakers[sp] = SpeakerInfo(name="")

    turns: list[TranscriptTurn] = []
    for t in transcript.turns:
        info = speakers.get(t.speaker) or SpeakerInfo(name="")
        turns.append(
            TranscriptTurn(
                speaker=t.speaker,
                name=info.name,
                text=t.text,
                start=t.start,
                duration=t.duration,
            )
        )
    return MeetingTranscript(
        meeting_id=transcript.meeting_id,
        audio_file=transcript.audio_file,
        duration_s=transcript.duration_s,
        speakers=speakers,
        turns=turns,
        enroll_dir=transcript.enroll_dir,
        mode=transcript.mode,
    )


def load_transcript(path: str | Path) -> MeetingTranscript:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    # hỗ trợ file chỉ là mảng turns (legacy .diarize.json)
    if isinstance(data, list):
        return draft_from_turns(
            data,
            meeting_id=Path(path).stem,
            audio_file="",
            duration_s=0.0,
        )
    raw_speakers = data.get("speakers") or {}
    speakers: dict[str, SpeakerInfo] = {}
    for sp, val in raw_speakers.items():
        if isinstance(val, str):
            speakers[sp] = SpeakerInfo(name=val)
        elif isinstance(val, dict):
            speakers[sp] = SpeakerInfo(
                name=str(val.get("name") or ""),
                role=str(val.get("role") or ""),
            )
    turns = [
        TranscriptTurn(
            speaker=str(t.get("speaker") or ""),
            name=str(t.get("name") or ""),
            text=str(t.get("text") or ""),
            start=float(t.get("start") or 0),
            duration=float(t.get("duration") or 0),
        )
        for t in (data.get("turns") or [])
    ]
    return MeetingTranscript(
        meeting_id=str(data.get("meeting_id") or Path(path).stem),
        audio_file=str(data.get("audio_file") or ""),
        duration_s=float(data.get("duration_s") or 0),
        speakers=speakers,
        turns=turns,
        enroll_dir=str(data.get("enroll_dir") or ""),
        mode=str(data.get("mode") or "align"),
    )


def write_transcript(path: str | Path, transcript: MeetingTranscript) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(transcript.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out


def write_speaker_map_template(
    path: str | Path,
    speaker_ids: list[str],
) -> Path:
    """Ghi template map để thư ký điền tên."""
    payload = {sp: {"name": "", "role": ""} for sp in sorted(speaker_ids)}
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
