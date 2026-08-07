"""Nodes cho voice-to-text pipeline: transcribe -> analyze (ý chính + tóm tắt + keywords)."""

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from src.agents.state import AgentState
from src.services.llm import get_llm
from src.services.transcription import transcribe_audio


class ActionItem(BaseModel):
    """Một việc cần làm được chốt trong cuộc họp."""

    task: str = Field(description="Nội dung công việc")
    owner: str = Field(default="", description="Người phụ trách, để trống nếu không nhắc đến")
    deadline: str = Field(default="", description="Thời hạn, để trống nếu không nhắc đến")


class MeetingAnalysis(BaseModel):
    """Kết quả phân tích transcript cuộc họp từ LLM (structured output)."""

    summary: str = Field(description="Tóm tắt nội dung 3-5 câu, cùng ngôn ngữ với transcript")
    main_points: list[str] = Field(description="Tối đa 7 ý chính, mỗi ý 1 câu ngắn gọn")
    action_items: list[ActionItem] = Field(description="Các việc cần làm được chốt trong cuộc họp")
    keywords: list[str] = Field(description="5-10 từ khóa quan trọng nhất, sắp theo độ quan trọng")


# ASR nhận dạng giọng miền Trung / Tây Nguyên kém hơn -> dùng LLM sửa lại theo ngữ cảnh
CORRECTION_PROMPT = """Bạn là chuyên gia tiếng Việt, am hiểu phương ngữ cả ba miền Bắc, Trung, Nam \
và Tây Nguyên. Văn bản dưới đây được nhận dạng tự động từ giọng nói (ASR) nên có nhiều lỗi, \
đặc biệt khi người nói mang giọng địa phương (ví dụ ASR nghe nhầm dấu hỏi/ngã, âm cuối, \
"quý ba" thành "thứ ba", "hạn chót" thành "hàng chót"...).

Nhiệm vụ: sửa lại transcript cho đúng, dựa vào ngữ cảnh toàn bài:
- Sửa các từ bị nhận dạng sai thành từ đúng theo nghĩa của câu
- Giữ nguyên từ phương ngữ người nói dùng thật (mô, tê, răng, rứa, chi, hỉ...), KHÔNG đổi sang từ toàn dân
- Thêm dấu câu, viết hoa cho dễ đọc
- TUYỆT ĐỐI không thêm, bớt hay tóm tắt nội dung

Chỉ trả về transcript đã sửa, không giải thích.

=== TRANSCRIPT ASR ===
{transcript}"""


# Tiêu chí rõ ràng giúp LLM phân biệt ý chính vs nội dung phụ trong cuộc họp
ANALYSIS_PROMPT = """Bạn là trợ lý thư ký cuộc họp. Phân tích transcript dưới đây và trích xuất thông tin.

TIÊU CHÍ XÁC ĐỊNH Ý CHÍNH (main_points) — chỉ lấy những nội dung thuộc các nhóm sau:
- Quyết định đã được chốt, kết luận cuối cùng
- Công việc được giao, ai làm, thời hạn nào
- Số liệu quan trọng: ngân sách, doanh số, KPI, ngày tháng
- Vấn đề / rủi ro được nêu ra và cách giải quyết
- Thay đổi so với kế hoạch trước đó

KHÔNG PHẢI Ý CHÍNH — loại bỏ hoàn toàn:
- Chào hỏi, giới thiệu, xã giao, cảm ơn
- Nói đùa, chuyện ngoài lề, lạc đề
- Câu đệm, ấp úng, nội dung lặp lại
- Thảo luận vòng vo chưa đi đến kết luận (chỉ giữ lại kết luận nếu có)

Lưu ý: transcript được tạo tự động từ giọng nói nên có thể sai chính tả hoặc thiếu dấu câu —
hãy tự suy luận nghĩa đúng theo ngữ cảnh. Giữ nguyên ngôn ngữ gốc của transcript.

=== TRANSCRIPT ===
{transcript}"""


# Transcript dài hơn ngưỡng này (~2000 token) thì phân tích theo map-reduce
# thay vì một lần gọi, và bỏ qua bước LLM sửa toàn văn để tiết kiệm token.
LONG_TRANSCRIPT_CHARS = 8_000
CHUNK_CHARS = 6_000  # ~10-15 phút nói chuyện mỗi đoạn
CHUNK_OVERLAP_CHARS = 300

# Bước MAP: mỗi đoạn chỉ trích "ứng viên ý chính" dạng gạch đầu dòng ngắn — output tối thiểu
MAP_PROMPT = """Đây là đoạn {index}/{total} của transcript một cuộc họp (tạo tự động từ giọng nói, \
có thể sai chính tả — tự suy nghĩa đúng theo ngữ cảnh).

Liệt kê TỐI ĐA 8 gạch đầu dòng, mỗi dòng một câu ngắn, CHỈ gồm:
- Quyết định / kết luận đã chốt
- Việc được giao (kèm người phụ trách, thời hạn nếu có)
- Số liệu quan trọng (ngân sách, doanh số, KPI, ngày tháng)
- Vấn đề / rủi ro được nêu

Bỏ hoàn toàn: chào hỏi, đùa, chuyện ngoài lề, câu đệm, thảo luận vòng vo chưa chốt.
Nếu đoạn này không có gì quan trọng, trả về đúng chữ: KHÔNG CÓ

=== ĐOẠN TRANSCRIPT ===
{chunk}"""

# Bước REDUCE: gộp các ứng viên từ mọi đoạn thành kết quả cuối, có giới hạn cứng
REDUCE_PROMPT = """Bạn là trợ lý thư ký cuộc họp. Dưới đây là các ghi chú đã trích từ từng đoạn \
của một cuộc họp dài, theo đúng thứ tự thời gian.

Hãy tổng hợp thành kết quả cuối cùng:
- Gộp các ghi chú trùng lặp thành một; cùng một chủ đề mà đoạn sau chốt khác đoạn trước
  thì lấy theo ĐOẠN SAU (kết luận muộn hơn thắng)
- main_points: tối đa 7 ý quan trọng nhất, không đưa việc-cần-làm vào đây
- action_items: mọi việc được giao, kèm người phụ trách và thời hạn nếu có
- summary: 3-5 câu. keywords: 5-10 từ khóa.
- Giữ nguyên ngôn ngữ gốc của ghi chú.

=== GHI CHÚ THEO TỪNG ĐOẠN ===
{notes}"""


def split_transcript(text: str, chunk_size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP_CHARS) -> list[str]:
    """Cắt transcript thành các đoạn theo ranh giới câu/từ, có chồng lấn nhẹ."""
    if len(text) <= chunk_size:
        return [text]
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            # lùi về ranh giới câu (hoặc khoảng trắng) gần nhất để không cắt giữa câu
            boundary = text.rfind(". ", start, end)
            if boundary <= start:
                boundary = text.rfind(" ", start, end)
            if boundary > start:
                end = boundary + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


async def transcribe_node(state: AgentState) -> dict:
    """Chuyển audio thành text bằng Whisper (đã khử ồn nếu bật trong config)."""
    audio_path = state.get("audio_path", "")
    if not audio_path or not Path(audio_path).exists():
        return {"error": f"Không tìm thấy file audio: {audio_path}"}

    try:
        # transcribe_audio là blocking (CPU-bound) nên chạy trong thread
        result = await asyncio.to_thread(transcribe_audio, audio_path)
    except Exception as e:
        return {"error": f"Lỗi transcribe: {e}"}

    if not result.text:
        return {"error": "Không nhận diện được giọng nói trong file audio."}

    return {
        "transcript": result.text,
        "language": result.language,
        "duration": result.duration,
    }


async def correct_transcript_node(state: AgentState) -> dict:
    """Sửa lỗi ASR (giọng vùng miền, từ nghe nhầm) bằng LLM trước khi phân tích."""
    transcript = state.get("transcript", "")

    # Sửa toàn văn buộc LLM in lại toàn bộ transcript (output token đắt gấp 4 lần input).
    # Với họp dài, bỏ qua bước này — prompt map/analyze đã tự suy nghĩa đúng khi trích ý.
    if len(transcript) > LONG_TRANSCRIPT_CHARS:
        return {}

    try:
        llm = get_llm()
        corrected = await llm.ainvoke(CORRECTION_PROMPT.format(transcript=transcript))
    except Exception:
        # Bước phụ trợ: nếu LLM lỗi thì giữ transcript gốc và đi tiếp
        return {}

    return {"raw_transcript": transcript, "transcript": corrected.content.strip()}


async def _analyze_map_reduce(transcript: str) -> MeetingAnalysis:
    """Họp dài: trích ứng viên ý chính từng đoạn (song song), rồi gộp một lần cuối."""
    chunks = split_transcript(transcript)
    llm = get_llm()

    responses = await asyncio.gather(
        *(
            llm.ainvoke(MAP_PROMPT.format(index=i, total=len(chunks), chunk=chunk))
            for i, chunk in enumerate(chunks, 1)
        )
    )
    notes = "\n\n".join(
        f"[Đoạn {i}]\n{r.content.strip()}"
        for i, r in enumerate(responses, 1)
        if "KHÔNG CÓ" not in r.content
    )

    reducer = get_llm().with_structured_output(MeetingAnalysis)
    return await reducer.ainvoke(REDUCE_PROMPT.format(notes=notes))


async def analyze_transcript_node(state: AgentState) -> dict:
    """Trích ý chính, tóm tắt, action items và keywords từ transcript bằng LLM."""
    transcript = state.get("transcript", "")

    try:
        if len(transcript) <= LONG_TRANSCRIPT_CHARS:
            llm = get_llm().with_structured_output(MeetingAnalysis)
            analysis: MeetingAnalysis = await llm.ainvoke(
                ANALYSIS_PROMPT.format(transcript=transcript)
            )
        else:
            analysis = await _analyze_map_reduce(transcript)
    except Exception as e:
        return {"error": f"Lỗi LLM khi phân tích: {e}"}

    return {
        "summary": analysis.summary,
        "main_points": analysis.main_points,
        "action_items": [item.model_dump() for item in analysis.action_items],
        "keywords": analysis.keywords,
    }
