"""Agent CURATOR — làm sạch transcript thô của PhoWhisper.

Đầu vào : `Segment.text_raw`  (Tiến ghi)
Đầu ra  : `Segment.text_cleaned` (Hùng ghi)

RÀNG BUỘC SỐNG CÒN — vi phạm là hỏng toàn bộ tính năng trích dẫn:
1. Số đoạn ra PHẢI bằng số đoạn vào (ánh xạ 1-1).
2. Mã đoạn (`S12`) phải giữ nguyên, không đổi thứ tự.
3. `start_ms`/`end_ms` KHÔNG được đụng tới.
4. Không gộp, không tách, không thêm, không bớt nội dung.

Vì LLM hay vi phạm (1) và (2), agent này tự kiểm tra và retry; thất bại thì fallback
về `text_raw` chứ không bao giờ để mất dữ liệu.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from src.agents.formatting import Segment, as_numbered_transcript, batched
from src.services.llm import get_structured_llm
from src.services.punctuation import load_glossary

logger = logging.getLogger(__name__)

# Gom nhiều đoạn mỗi lần gọi để LLM có ngữ cảnh sửa đúng (đoạn 5 giây đứng một mình
# thì không đủ thông tin để biết "vi mờ đê" là "ViMD"). Nhưng lô quá lớn thì LLM hay
# bỏ sót dòng — 8 là mức cân bằng.
BATCH_SIZE = 8

# Chạy song song vài lô, nhưng không quá nhiều để tránh rate limit của provider.
MAX_CONCURRENCY = 4

# Tắt được để đo xem glossary đóng góp bao nhiêu (script dùng cờ --no-glossary).
USE_GLOSSARY = True


class CuratedSegment(BaseModel):
    id: str = Field(description="Mã đoạn giữ NGUYÊN như đầu vào, ví dụ S12")
    text: str = Field(description="Nội dung đoạn đó sau khi sửa, KHÔNG gộp với đoạn khác")


class CuratedBatch(BaseModel):
    segments: list[CuratedSegment] = Field(
        description="Danh sách đoạn đã sửa, đúng bằng số đoạn đầu vào và đúng thứ tự"
    )


CURATOR_PROMPT = """Bạn là chuyên gia tiếng Việt, am hiểu phương ngữ cả ba miền Bắc, Trung, Nam và Tây Nguyên.

Dưới đây là các đoạn transcript được nhận dạng tự động từ giọng nói (ASR) trong một cuộc họp.
Văn bản còn thô: thiếu dấu câu, không viết hoa, và nhiều từ bị nghe nhầm.

NHIỆM VỤ — sửa từng đoạn cho đúng và dễ đọc:
1. Thêm dấu câu, viết hoa đầu câu và tên riêng.
2. Sửa từ bị ASR nghe nhầm dựa vào ngữ cảnh toàn bộ các đoạn.
   Dấu hiệu nhận biết: một cụm tiếng Việt VÔ NGHĨA nằm giữa câu có nghĩa — gần như chắc chắn
   đó là thuật ngữ bị ASR phiên âm sai. Xử lý theo ĐÚNG 3 TẦNG, xét lần lượt từ trên xuống:

   TẦNG 1 — Khớp DANH SÁCH TỪ ĐÚNG bên dưới:
     Nếu cụm đó phát âm gần giống một mục trong danh sách → BẮT BUỘC dùng đúng từ trong danh sách.
     Ví dụ: "phai tiu" → "fine-tune", "đíp xích" → "DeepSeek", "phô uýt pơ" → "PhoWhisper".

   TẦNG 2 — Không có trong danh sách, nhưng là thuật ngữ CÔNG NGHỆ PHỔ BIẾN TOÀN CẦU:
     Nếu ngữ cảnh câu nói rõ ràng đang đề cập một thuật ngữ IT/công nghệ mà thế giới đều dùng,
     hãy tự chuẩn hoá về từ gốc tiếng Anh, kể cả khi nó không có trong danh sách.
     Ví dụ: "nét di ét" → "Next.js", "cu bơ nê tít" → "Kubernetes", "đốc cơ" → "Docker",
            "ép bét đinh" → "embedding", "ây pi ai" → "API", "ka sờ" → "cache".

   TẦNG 3 — Tên riêng lạ hoàn toàn, không chắc chắn:
     GIỮ NGUYÊN như ASR nghe được. TUYỆT ĐỐI không bịa ra một tên mới nghe cho hợp lý —
     thà để cụm vô nghĩa còn hơn gán sai tên một sản phẩm/người/tổ chức.

   - Số đọc thành chữ thì viết lại thành số: "mười lăm tháng chín" → "15/9".
3. GIỮ NGUYÊN từ phương ngữ người nói dùng thật (mô, tê, răng, rứa, chi, ni, bựa, hỉ...).
   Đây là cách họ nói, KHÔNG đổi sang từ toàn dân.

TUYỆT ĐỐI KHÔNG ĐƯỢC:
- Gộp hai đoạn làm một, hoặc tách một đoạn thành hai.
- Bỏ sót đoạn nào, kể cả đoạn chỉ có một hai từ hoặc nghe vô nghĩa.
- Thêm nội dung mới, tóm tắt, hay diễn giải lại ý.
- Đổi mã đoạn (S0, S1...) hoặc đổi thứ tự.

Đầu vào có đúng {n} đoạn. Đầu ra PHẢI có đúng {n} đoạn, cùng mã, cùng thứ tự.
{glossary_block}
=== CÁC ĐOẠN CẦN SỬA ===
{transcript}"""


def _glossary_block() -> str:
    """Danh sách từ đúng của dự án, nạp từ `data/glossary.txt`.

    Đây là thứ DUY NHẤT sửa được các danh từ riêng như "PhoWhisper", "ViMD" — không model
    ASR nào (kể cả model tiếng Anh) tự đoán ra được vì chúng không phải từ có sẵn.
    """
    terms = load_glossary() if USE_GLOSSARY else []
    if not terms:
        return ""
    return (
        "\n=== DANH SÁCH TỪ ĐÚNG (tên riêng & thuật ngữ của dự án) ===\n"
        + ", ".join(terms)
        + "\n"
    )


# ---------------------------------------------------------------------------
# GUARD chống bịa từ — chạy sau LLM, thuần Python, miễn phí
# ---------------------------------------------------------------------------

TECH_TERMS_PATH = Path(__file__).resolve().parents[3] / "data" / "tech_terms.txt"

# Từ chức năng tiếng Việt viết bằng chữ Latin — không tính là "thuật ngữ mới".
_BO_QUA = {"ok", "oke", "a", "à", "ừ", "ạ", "nhé", "thì", "là", "có", "không"}


@lru_cache(maxsize=1)
def _tech_terms() -> set[str]:
    """Vốn từ công nghệ phổ biến toàn cầu (tầng 2). Mỗi dòng nhiều từ, cách nhau khoảng trắng."""
    if not TECH_TERMS_PATH.exists():
        return set()
    words: set[str] = set()
    for line in TECH_TERMS_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            words.update(w.lower() for w in line.split())
    return words


@lru_cache(maxsize=1)
def _allowed_terms() -> set[str]:
    """Hợp của 2 từ điển: tên riêng dự án (tầng 1) + thuật ngữ toàn cầu (tầng 2)."""
    project = {w.lower() for term in load_glossary() for w in term.split()}
    return project | _tech_terms() | _BO_QUA


def _tokens(text: str) -> set[str]:
    """Các token 'kiểu Latin' — bỏ dấu tiếng Việt thì không đổi, tức là từ nước ngoài.

    Dấu câu CUỐI từ phải cắt bỏ: Curator có nhiệm vụ thêm dấu câu, nên nếu giữ lại thì
    mọi từ cuối câu ("host." vs "host") đều bị coi là từ mới — guard sẽ báo nhầm hàng loạt.
    Dấu chấm GIỮA từ thì giữ, vì đó là một phần của tên thật ("Next.js", "Node.js").
    """
    out = set()
    for w in re.findall(r"[A-Za-zÀ-ỹ][\w.\-]*", text):
        w = w.rstrip(".-")  # "host." -> "host"; "Next.js" giữ nguyên
        if not w:
            continue
        no_mark = "".join(c for c in unicodedata.normalize("NFD", w) if not unicodedata.combining(c))
        if no_mark == w and re.fullmatch(r"[A-Za-z][\w.\-]*", w):
            out.add(w.lower())
    return out


def guard_invented_terms(segments: list[Segment]) -> list[str]:
    """Phát hiện từ Curator TỰ BỊA: có trong bản sạch, không có trong bản thô, và không
    nằm trong từ điển nào.

    Ngưỡng tương đồng ngữ âm KHÔNG dùng được ở đây — đã đo và không tách được:
    "vơ i a mờ" -> WER chỉ đạt 0.00 (đúng) trong khi "ép bét đinh" -> API đạt 0.40 (bịa),
    vì từ viết tắt đọc rời từng chữ cái thì so ngữ âm vô nghĩa. Kiểm tra theo từ điển
    thì tất định và giải thích được.

    Đoạn vi phạm bị trả về `text_raw` — thà để cụm vô nghĩa còn hơn gán sai tên.
    """
    allowed = _allowed_terms()
    vi_pham: list[str] = []
    for s in segments:
        moi = _tokens(s.text_cleaned) - _tokens(s.text_raw)
        bia = {w for w in moi if w not in allowed}
        if bia:
            vi_pham.append(f"{s.id}: {sorted(bia)}")
            logger.warning("Curator bịa từ ở %s: %s -> trả về text_raw", s.id, sorted(bia))
            s.text_cleaned = s.text_raw
    return vi_pham


async def _curate_batch(batch: list[Segment], attempt: int = 1) -> dict[str, str]:
    """Làm sạch một lô. Trả về {segment_id: text_cleaned}. Lỗi thì trả về dict rỗng."""
    llm = get_structured_llm(CuratedBatch, temperature=0.0)
    prompt = CURATOR_PROMPT.format(
        n=len(batch),
        glossary_block=_glossary_block(),
        transcript=as_numbered_transcript(batch, use_cleaned=False),
    )

    try:
        result: CuratedBatch = await llm.ainvoke(prompt)
    except Exception as exc:  # lỗi mạng / parse / rate limit
        logger.warning("Curator lô %s lỗi (lần %d): %s", batch[0].id, attempt, exc)
        return await _retry_or_give_up(batch, attempt)

    got = {s.id: s.text.strip() for s in result.segments if s.text.strip()}
    expected = {s.id for s in batch}
    missing = expected - got.keys()
    extra = got.keys() - expected

    if missing or extra:
        logger.warning(
            "Curator lô %s sai ánh xạ (lần %d): thiếu=%s thừa=%s",
            batch[0].id,
            attempt,
            sorted(missing),
            sorted(extra),
        )
        # Giữ lại phần LLM trả đúng — chỉ những đoạn thiếu mới phải fallback.
        partial = {k: v for k, v in got.items() if k in expected}
        return await _retry_or_give_up(batch, attempt, partial)

    return got


async def _retry_or_give_up(
    batch: list[Segment], attempt: int, partial: dict[str, str] | None = None
) -> dict[str, str]:
    """Thử lại 1 lần. Vẫn hỏng thì trả về phần đã lấy được (có thể rỗng).

    Không vứt cả lô: 7/8 đoạn đúng mà bỏ hết là lãng phí một lần gọi LLM đã trả tiền.
    """
    if attempt >= 2:
        logger.error(
            "Curator bỏ lô %s sau 2 lần thử — giữ được %d/%d đoạn",
            batch[0].id,
            len(partial or {}),
            len(batch),
        )
        return partial or {}
    await asyncio.sleep(1.0)
    retried = await _curate_batch(batch, attempt + 1)
    return retried or (partial or {})


async def curate_segments(segments: list[Segment]) -> list[Segment]:
    """Làm sạch toàn bộ transcript, ghi vào `text_cleaned` tại chỗ.

    Đoạn nào LLM xử lý hỏng sẽ nhận `text_cleaned = text_raw` — pipeline phía sau vẫn
    chạy được, chỉ là đoạn đó chưa được làm sạch.
    """
    if not segments:
        return segments

    lots = batched(segments, BATCH_SIZE)
    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async def run(lot: list[Segment]) -> dict[str, str]:
        async with sem:
            return await _curate_batch(lot)

    results = await asyncio.gather(*(run(lot) for lot in lots))

    cleaned: dict[str, str] = {}
    for r in results:
        cleaned.update(r)

    for s in segments:
        s.text_cleaned = cleaned.get(s.id, s.text_raw)  # fallback: giữ nguyên bản thô

    guard_invented_terms(segments)

    n_failed = sum(1 for s in segments if s.id not in cleaned)
    if n_failed:
        logger.warning("Curator: %d/%d đoạn giữ nguyên text_raw", n_failed, len(segments))

    return segments


def curate_segments_sync(segments: list[Segment]) -> list[Segment]:
    """Bản đồng bộ cho script CLI và RQ worker."""
    return asyncio.run(curate_segments(segments))
