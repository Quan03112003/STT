"""Sửa transcript ASR bằng LLM cho mọi ngữ cảnh (họp, tin tức, podcast...).

Thiết kế:
1. LLM sửa từ nghe nhầm THEO NGỮ CẢNH + chấm câu (không fix cứng theo video).
2. Glossary (data/glossary.txt) — từ đúng theo domain: tên kênh, thương hiệu,
   thuật ngữ marketing/IT... do người dùng bổ sung dần, dùng chung mọi file audio.
3. Chốt an toàn: nếu LLM viết lại quá tay / mất chữ -> trả về bản gốc Whisper.
"""

from difflib import SequenceMatcher
from pathlib import Path

from src.services.llm import get_llm, has_llm_key

GLOSSARY_PATH = Path(__file__).resolve().parents[2] / "data" / "glossary.txt"

CORRECT_PROMPT = """Bạn là biên tập viên tiếng Việt chuyên xử lý transcript nhận dạng giọng nói (ASR).
Transcript có thể thuộc bất kỳ ngữ cảnh nào: cuộc họp kinh doanh, họp kỹ thuật, tin tức, podcast, tin nhắn thoại.

NHIỆM VỤ (theo thứ tự):
1. Sửa từ ASR nghe nhầm thành từ ĐÚNG dựa vào ngữ cảnh cả bài (từ đồng âm, sai dấu thanh, dính/tách chữ sai)
2. Thuật ngữ tiếng Anh bị ASR phiên âm sai thành cụm tiếng Việt VÔ NGHĨA -> viết lại đúng tiếng Anh.
   Cách nhận biết: cụm từ vô nghĩa trong câu + phát âm gần giống một từ tiếng Anh thông dụng hoặc từ trong danh sách từ đúng.
   Ví dụ: "dịch linh"/"đét lai" -> "deadline"; "phép bắt"/"phít bách" -> "feedback"; "tim mình" -> "team mình"; "re pop" -> "report"; "sờ prin" -> "sprint"
3. Thêm dấu chấm, phẩy, hỏi; viết hoa đầu câu và tên riêng; xuống dòng sau mỗi câu

NGUYÊN TẮC BẮT BUỘC:
- Chỉ sửa khi CHẮC CHẮN sai theo ngữ cảnh; còn nghi ngờ thì GIỮ NGUYÊN từ gốc
- Không bỏ ý, không bỏ câu, không tóm tắt, không thêm thông tin mới
- Số từ đầu ra phải xấp xỉ bản gốc (chênh lệch chủ yếu do dấu câu)
- Tên riêng / tên kênh / thuật ngữ lạ: KHÔNG tự bịa tên mới; chỉ chuẩn hóa nếu khớp danh sách từ đúng (nếu có) hoặc hiển nhiên theo ngữ cảnh
{glossary_block}{context_block}
Chỉ trả về transcript đã sửa, không giải thích.

=== TRANSCRIPT ===
{transcript}"""


def can_punctuate() -> bool:
    return has_llm_key()


def load_glossary() -> list[str]:
    """Đọc danh sách từ đúng (mỗi dòng một từ/cụm). Dòng bắt đầu # là comment."""
    if not GLOSSARY_PATH.exists():
        return []
    terms = []
    for line in GLOSSARY_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(line)
    return terms


def _word_list(text: str) -> list[str]:
    return [w.strip(".,!?;:\"'()") for w in text.lower().split() if w.strip()]


def _preserve_content(raw: str, corrected: str) -> str:
    """Chốt an toàn: LLM mất chữ / viết lại quá nhiều -> giữ bản gốc."""
    raw_words = _word_list(raw)
    out_words = _word_list(corrected)
    if not raw_words or not out_words:
        return corrected or raw

    # Mất quá nhiều chữ = đã tóm tắt
    if len(out_words) < len(raw_words) * 0.9:
        return raw

    # Viết lại quá tay: đo độ tương đồng chuỗi từ (sửa hợp lệ chỉ đổi ít từ)
    similarity = SequenceMatcher(None, raw_words, out_words).ratio()
    if similarity < 0.75:
        return raw

    return corrected


async def punctuate_transcript(transcript: str, context_hint: str = "") -> str:
    """Sửa từ nghe nhầm theo ngữ cảnh + chấm câu, không làm mất nghĩa.

    Args:
        transcript: text thô từ Whisper.
        context_hint: gợi ý ngữ cảnh, vd "cuộc họp marketing", "bản tin thời sự".
    """
    if not transcript.strip():
        return transcript

    glossary = load_glossary()
    glossary_block = ""
    if glossary:
        glossary_block = (
            "\nDANH SÁCH TỪ ĐÚNG (ưu tiên dùng khi gặp từ gần giống): "
            + ", ".join(glossary)
            + "\n"
        )
    context_block = f"\nNGỮ CẢNH: {context_hint}\n" if context_hint else ""

    llm = get_llm(temperature=0.0)
    result = await llm.ainvoke(
        CORRECT_PROMPT.format(
            glossary_block=glossary_block,
            context_block=context_block,
            transcript=transcript,
        )
    )
    return _preserve_content(transcript, result.content.strip())
