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
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from src.agents.formatting import Block, Segment, as_numbered_transcript, batched_by_block
from src.agents.nodes.curator_guard import guard_batch
from src.agents.nodes.curator_router import load_router_config, route_targets
from src.config import get_settings
from src.services.agent_telemetry_service import invoke_agent_llm
from src.services.llm import get_structured_llm
from src.services.punctuation import load_glossary
from src.services.risk_assessor_router import load_risk_router_config, score_segments

logger = logging.getLogger(__name__)

# Gom nhiều đoạn mỗi lần gọi để LLM có ngữ cảnh sửa đúng (đoạn 5 giây đứng một mình
# thì không đủ thông tin để biết "vi mờ đê" là "ViMD"). Nhưng lô quá lớn thì LLM hay
# bỏ sót dòng — 8 là mức cân bằng.
BATCH_SIZE = 8

# Chạy song song vài lô, nhưng không quá nhiều để tránh rate limit của provider.
MAX_CONCURRENCY = 4

# Tắt được để đo xem glossary đóng góp bao nhiêu (script dùng cờ --no-glossary).
USE_GLOSSARY = True

BACKEND_DEEPSEEK = "deepseek"
BACKEND_QWEN = "qwen"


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


def _norm_word(w: str) -> str:
    return w.strip(".,!?;:\"'()").lower().rstrip(".-")


def _is_latin(w: str) -> bool:
    """Từ 'kiểu Latin' — bỏ dấu tiếng Việt thì không đổi, tức là từ nước ngoài."""
    no_mark = "".join(c for c in unicodedata.normalize("NFD", w) if not unicodedata.combining(c))
    return no_mark == w and bool(re.fullmatch(r"[A-Za-z][\w.\-]*", w))


def revert_suspicious_spans(raw: str, cleaned: str, allowed: set[str]) -> tuple[str, list[str]]:
    """Hoàn nguyên ĐÚNG CỤM chứa từ nghi bịa, giữ nguyên các chỗ sửa đúng khác trong câu.

    Trước đây guard trả về cả câu `text_raw` khi phát hiện một từ lạ. Với câu như:

        thô   : bách en thì mình vẫn chạy sờ pờ ring bút kết nối pốt gờ rít nhé
        sạch  : Backend thì mình vẫn chạy Spring Boot kết nối PostgreSQL nhé

    chỉ vì "Boot" không có trong từ điển mà mất luôn hai chỗ sửa đúng (Backend, PostgreSQL).

    Cách làm: căn hai chuỗi bằng `SequenceMatcher` theo từ, rồi chỉ hoàn nguyên những cụm
    (opcode replace/insert) có chứa từ nghi bịa.
    """
    rw, cw = raw.split(), cleaned.split()
    rn, cn = [_norm_word(w) for w in rw], [_norm_word(w) for w in cw]
    trong_ban_tho = set(rn)

    ket_qua: list[str] = []
    bia: list[str] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, rn, cn).get_opcodes():
        if tag in ("equal", "delete"):
            ket_qua.extend(cw[j1:j2] if tag == "equal" else [])
            continue
        # cụm bị thay/chèn: có từ Latin nào vừa mới xuất hiện mà không nằm trong từ điển?
        nghi = sorted(
            {
                w
                for w in cn[j1:j2]
                if w and _is_latin(w) and w not in allowed and w not in trong_ban_tho
            }
        )
        if nghi:
            bia.extend(nghi)
            ket_qua.extend(rw[i1:i2])  # chỉ hoàn nguyên cụm này
        else:
            ket_qua.extend(cw[j1:j2])
    return " ".join(ket_qua), bia


def guard_invented_terms(segments: list[Segment]) -> list[str]:
    """Chặn từ Curator TỰ BỊA: xuất hiện ở bản sạch, không có ở bản thô, không có trong
    từ điển nào (`glossary.txt` cho tên riêng dự án + `tech_terms.txt` cho thuật ngữ chung).

    Ngưỡng tương đồng ngữ âm KHÔNG dùng được ở đây — đã đo và không tách được:
    "vơ i a mờ" -> WER chỉ đạt 0.00 (đúng) trong khi "ép bét đinh" -> API đạt 0.40 (bịa),
    vì từ viết tắt đọc rời từng chữ cái thì so ngữ âm vô nghĩa. Kiểm tra theo từ điển thì
    tất định và giải thích được.

    Hoàn nguyên ở mức CỤM TỪ, không phải cả câu — xem `revert_suspicious_spans`.
    """
    allowed = _allowed_terms()
    vi_pham: list[str] = []
    for s in segments:
        moi, bia = revert_suspicious_spans(s.text_raw, s.text_cleaned, allowed)
        if bia:
            vi_pham.append(f"{s.id}: {bia}")
            logger.warning("Curator bịa từ ở %s: %s -> hoàn nguyên cụm đó", s.id, bia)
            s.text_cleaned = moi
    return vi_pham


async def _curate_batch_deepseek(batch: list[Segment], attempt: int = 1) -> list[tuple[str, str]]:
    """Làm sạch một lô. Trả về [(segment_id, text_cleaned)] THEO ĐÚNG THỨ TỰ MODEL SINH RA.

    Phải giữ thứ tự chứ không trả dict: `curator_guard.check_structure` cần thấy đảo thứ tự
    và id bịa thêm, mà dict thì xoá sạch hai bằng chứng đó.
    """
    llm = get_structured_llm(CuratedBatch, temperature=0.0)
    prompt = CURATOR_PROMPT.format(
        n=len(batch),
        glossary_block=_glossary_block(),
        transcript=as_numbered_transcript(batch, use_cleaned=False),
    )

    try:
        result: CuratedBatch | None = await invoke_agent_llm(
            llm,
            prompt,
            agent_name="Curator",
        )
    except Exception as exc:  # lỗi mạng / parse / rate limit
        logger.warning("Curator lô %s lỗi (lần %d): %s", batch[0].id, attempt, exc)
        return await _retry_or_give_up(batch, attempt)

    if result is None:
        # `with_structured_output(method="function_calling")` không phải lúc nào cũng raise
        # khi LLM không gọi đúng function — có lúc trả về None thẳng (model trả lời bằng
        # text thường thay vì tool call). KHÔNG được để lọt xuống `result.segments` bên
        # dưới: đó là AttributeError trên None, nằm ngoài try/except này, sập cả pipeline
        # dù retry/fallback đã có sẵn cho đúng tình huống "LLM trả lời hỏng".
        logger.warning("Curator lô %s: LLM không trả về kết quả hợp lệ (lần %d)", batch[0].id, attempt)
        return await _retry_or_give_up(batch, attempt)

    got = [(s.id, s.text.strip()) for s in result.segments if s.text.strip()]
    expected = {s.id for s in batch}
    got_ids = {i for i, _ in got}
    missing = expected - got_ids
    extra = got_ids - expected

    if missing or extra:
        logger.warning(
            "Curator lô %s sai ánh xạ (lần %d): thiếu=%s thừa=%s",
            batch[0].id,
            attempt,
            sorted(missing),
            sorted(extra),
        )
        # Giữ lại phần LLM trả đúng — chỉ những đoạn thiếu mới phải fallback.
        partial = [(k, v) for k, v in got if k in expected]
        return await _retry_or_give_up(batch, attempt, partial)

    return got


async def _retry_or_give_up(
    batch: list[Segment], attempt: int, partial: list[tuple[str, str]] | None = None
) -> list[tuple[str, str]]:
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
        return partial or []
    await asyncio.sleep(1.0)
    retried = await _curate_batch_deepseek(batch, attempt + 1)
    return retried or (partial or [])


# ---------------------------------------------------------------------------
# TẦNG PROVIDER — DeepSeek vs Qwen trên cùng một lô
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CuratorVariant:
    """Kết quả của MỘT backend Curator trên MỘT lô, để đối chiếu.

    `cleaned` luôn dùng được: backend hỏng thì đây là dict rỗng, và `curate_segments` sẽ
    tự rơi về `text_raw` đúng như cam kết cũ. Phân biệt hỏng hay không đọc ở `ok`/`error`.

    Đúng MỘT variant có `used=True` — bản thật sự ghi vào `text_cleaned`.
    """

    backend: str
    model: str
    cleaned: dict[str, str]
    latency_ms: int
    ok: bool
    error: str | None = None
    used: bool = False
    meta: dict | None = None
    # Đúng thứ tự model sinh ra, kèm cả id lạ nếu có — `cleaned` đã mất hai thông tin đó nên
    # không dùng để kiểm tra cấu trúc được.
    ordered: tuple[tuple[str, str], ...] = ()


def _nhan_model(backend: str) -> str:
    if backend == BACKEND_QWEN:
        from src.services.modal_curator import MODEL_LABEL

        return MODEL_LABEL
    return get_settings().model_name


async def _curate_batch_qwen(batch: list[Segment]) -> tuple[list[tuple[str, str]], dict]:
    """Gọi Qwen trên Modal cho một lô. Trả `([(id, text)] theo thứ tự model, meta)`.

    KHÔNG lọc id lạ ở đây nữa. Trước kia lọc ngay tại chỗ nghĩa là "Qwen bịa thêm một đoạn"
    trông y hệt "Qwen trả đúng" — bằng chứng bị xoá trước khi guard kịp nhìn. Giờ trả nguyên
    văn, và `curator_guard.check_structure` mới là chỗ phát hiện rồi cho CẢ LÔ rơi về
    `text_raw`. Bất biến 1-1 vẫn được giữ, chỉ là do đúng một chỗ giữ.
    """
    from src.services.modal_curator import curate_batch_modal

    payload = await curate_batch_modal(
        [{"id": s.id, "start_ms": s.start_ms, "text": s.text_raw} for s in batch]
    )
    ordered = [
        (str(r.get("id")), str(r.get("text") or "").strip())
        for r in payload.get("segments", [])
    ]
    return ordered, dict(payload.get("meta") or {})


async def _chay_backend(backend: str, batch: list[Segment]) -> CuratorVariant:
    """Chạy một backend trên một lô, đo thời gian, KHÔNG cho lỗi thoát ra ngoài."""
    t0 = time.perf_counter()
    meta: dict | None = None
    try:
        if backend == BACKEND_QWEN:
            ordered, meta = await _curate_batch_qwen(batch)
        else:
            ordered = await _curate_batch_deepseek(batch)
    except Exception as exc:
        logger.warning("Curator (%s) lô %s lỗi: %s", backend, batch[0].id, exc)
        return CuratorVariant(
            backend=backend,
            model=_nhan_model(backend),
            cleaned={},
            latency_ms=int((time.perf_counter() - t0) * 1000),
            ok=False,
            error=str(exc)[:500],
        )
    hop_le = {s.id for s in batch}
    return CuratorVariant(
        backend=backend,
        model=_nhan_model(backend),
        # `cleaned` chỉ để in log/đối chiếu nên vẫn lọc về id hợp lệ; `ordered` giữ nguyên văn.
        cleaned={i: x for i, x in ordered if i in hop_le and x},
        latency_ms=int((time.perf_counter() - t0) * 1000),
        ok=True,
        meta=meta,
        ordered=tuple(ordered),
    )


def _danh_dau(v: CuratorVariant, *, dung: bool) -> CuratorVariant:
    return CuratorVariant(
        backend=v.backend,
        model=v.model,
        cleaned=v.cleaned,
        latency_ms=v.latency_ms,
        ok=v.ok,
        error=v.error,
        used=dung,
        meta=v.meta,
        ordered=v.ordered,
    )


async def _curate_batch(batch: list[Segment]) -> tuple[CuratorVariant, list[CuratorVariant]]:
    """Một lô -> (bản được chọn, các variant). Đúng một variant có `used=True`.

    HAI CHẾ ĐỘ, ĐỪNG TRỘN:

        production (mặc định) — chỉ chạy `CURATOR_BACKEND`. Một lượt gọi model, y như trước.
        compare (`CURATOR_COMPARE=true`) — chạy CẢ HAI song song để đối chiếu.

    Ở chế độ compare KHÔNG có chuyện rơi sang backend kia: bản đem đi dùng luôn là của
    backend chính, kể cả khi nó lỗi. Cho phép thay thế là làm hỏng biến kiểm soát — và
    nguy hiểm hơn, là âm thầm đổi hành vi production sang Qwen.
    """
    settings = get_settings()
    chinh = settings.curator_backend

    if not settings.curator_compare:
        dau = _danh_dau(await _chay_backend(chinh, batch), dung=True)
        return dau, [dau]

    phu = BACKEND_QWEN if chinh == BACKEND_DEEPSEEK else BACKEND_DEEPSEEK
    ket_qua = await asyncio.gather(
        *(_chay_backend(b, batch) for b in (chinh, phu))
    )
    variants = [_danh_dau(v, dung=v.backend == chinh) for v in ket_qua]
    return next(v for v in variants if v.used), variants


# ---------------------------------------------------------------------------
# LOG ĐỐI CHIẾU — in ra terminal để NGƯỜI đọc, không phải để máy parse
# ---------------------------------------------------------------------------

_VACH = "=" * 60
_GACH = "-" * 60


def _cat(text: str) -> str:
    """Cắt bớt theo `CURATOR_DEBUG_TRUNCATE_CHARS`, trừ khi bật debug đầy đủ.

    Transcript là dữ liệu người dùng nên mặc định KHÔNG đổ hết ra log production.
    `CURATOR_DEBUG_FULL_IO=true` là công tắc cố ý, dùng khi đang ngồi soi tại máy.
    """
    settings = get_settings()
    if settings.curator_debug_full_io:
        return text
    gioi_han = settings.curator_debug_truncate_chars
    if len(text) <= gioi_han:
        return text
    return text[:gioi_han] + f"\n... (cắt {len(text) - gioi_han} ký tự, đặt CURATOR_DEBUG_FULL_IO=true để xem đủ)"


def _ban_ra(cleaned: dict[str, str], lot: list[Segment]) -> str:
    return "\n".join(f"[{seg.id}] {cleaned.get(seg.id, '(thiếu -> giữ text_raw)')}" for seg in lot)


def _so_sanh(lot: list[Segment], a: CuratorVariant, b: CuratorVariant) -> str:
    """Vài con số cấu trúc để soi nhanh. KHÔNG dùng LLM chấm điểm.

    Đo những thứ Curator KHÔNG được phép làm hỏng: số đoạn (ánh xạ 1-1), chữ số và token
    Latin (tên riêng/thuật ngữ) — đó là chỗ hallucination hiện ra rõ nhất.
    """

    def so(d: dict[str, str]) -> set[str]:
        return set(re.findall(r"\d+(?:[.,/]\d+)*", " ".join(d.values())))

    def latin(d: dict[str, str]) -> set[str]:
        return {w.lower() for w in re.findall(r"\b[A-Za-z][A-Za-z0-9.+#-]*\b", " ".join(d.values()))}

    tho = {seg.id: seg.text_raw for seg in lot}
    dong = []
    dong.append(f"{'chỉ số':<26}{'thô':>10}{a.backend:>14}{b.backend:>14}")
    dong.append(f"{'số đoạn':<26}{len(lot):>10}{len(a.cleaned):>14}{len(b.cleaned):>14}")
    dong.append(
        f"{'độ dài ký tự':<26}{sum(len(v) for v in tho.values()):>10}"
        f"{sum(len(v) for v in a.cleaned.values()):>14}"
        f"{sum(len(v) for v in b.cleaned.values()):>14}"
    )
    dong.append(f"{'chữ số giữ lại':<26}{len(so(tho)):>10}{len(so(a.cleaned)):>14}{len(so(b.cleaned)):>14}")
    dong.append(
        f"{'token Latin':<26}{len(latin(tho)):>10}{len(latin(a.cleaned)):>14}{len(latin(b.cleaned)):>14}"
    )
    dong.append(f"{'latency_ms':<26}{'-':>10}{a.latency_ms:>14}{b.latency_ms:>14}")

    # Token Latin MỚI so với bản thô = ứng viên bịa từ. Đây là thứ `guard_invented_terms`
    # sẽ hoàn nguyên, nhưng ở đây in ra để thấy backend nào bịa nhiều hơn.
    for v in (a, b):
        moi = sorted(latin(v.cleaned) - latin(tho))
        if moi:
            dong.append(f"  {v.backend}: token Latin mới = {moi[:12]}")
    khac = sum(1 for k in a.cleaned if k in b.cleaned and a.cleaned[k] != b.cleaned[k])
    dong.append(f"  số đoạn hai backend cho kết quả KHÁC nhau: {khac}")
    return "\n".join(dong)


def _ghi_log_doi_chieu(
    lots: list[list[Segment]],
    results: list[tuple[dict[str, str], list[CuratorVariant]]],
    nguon: dict | None,
) -> None:
    """In bảng đối chiếu khi chạy nhiều hơn 1 backend. Chạy 1 backend thì im lặng."""
    if not any(len(v) > 1 for _, v in results):
        return

    meta = nguon or {}
    print(_VACH)
    print("[CURATOR INPUT — FROM PHOWHISPER]")
    print()
    print(f"source_type: {meta.get('source_type', '(không truyền)')}")
    print(f"source_id: {meta.get('source_id', '(không truyền)')}")
    print(f"meeting_id/job_id: {meta.get('meeting_id') or meta.get('job_id') or '(không truyền)'}")
    print(f"số lô: {len(lots)} | BATCH_SIZE={BATCH_SIZE}")
    print()
    print(_cat("\n\n".join(as_numbered_transcript(lot, use_cleaned=False) for lot in lots)))

    for lot, (_, variants) in zip(lots, results, strict=True):
        if len(variants) < 2:
            continue
        for v in variants:
            print(_GACH)
            print(f"[CURATOR {v.backend.upper()} OUTPUT]  lô {lot[0].id}..{lot[-1].id}")
            print()
            print(f"model: {v.model}")
            print(f"latency_ms: {v.latency_ms}")
            if v.meta:
                print(f"meta: {v.meta}")
            if not v.ok:
                print(f"LỖI: {v.error}")
            print()
            print(_cat(_ban_ra(v.cleaned, lot)))
        print(_GACH)
        print("[CURATOR SO SÁNH CẤU TRÚC]")
        print()
        print(_so_sanh(lot, variants[0], variants[1]))

    chon = next((v for _, vs in results for v in vs if v.used), None)
    print(_GACH)
    print("[CURATOR SELECTED BACKEND]")
    print()
    print(chon.backend if chon else "(không có)")
    print(_GACH)
    print("[CURATOR SELECTED OUTPUT]")
    print()
    for lot, (cleaned, _) in zip(lots, results, strict=True):
        print(_cat(_ban_ra(cleaned, lot)))
    print(_VACH)


async def curate_segments(
    segments: list[Segment],
    blocks: list[Block] | None = None,
    *,
    nguon: dict | None = None,
) -> list[Segment]:
    """Làm sạch toàn bộ transcript, ghi vào `text_cleaned` tại chỗ.

    Truyền `blocks` để lô KHÔNG vắt qua ranh giới block — một lô trộn hai block là trộn hai
    mạch hội thoại cách nhau nhiều phút, LLM sẽ hiểu sai ngữ cảnh khi sửa từ.

    `nguon` chỉ để in header lúc đối chiếu (`{"source_type", "source_id", ...}`) — không
    ảnh hưởng kết quả.

    Đoạn nào LLM xử lý hỏng sẽ nhận `text_cleaned = text_raw` — pipeline phía sau vẫn chạy
    được, chỉ là đoạn đó chưa được làm sạch.
    """
    if not segments:
        return segments

    if blocks is None:  # không biết block -> coi toàn bộ là một block
        blocks = [Block(id="B1", header="", start_ms=0, end_ms=0, segments=segments)]
    lots = batched_by_block(blocks, BATCH_SIZE)
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    router = load_router_config()
    allowed = _allowed_terms()

    # ROUTER SẢN XUẤT — Risk Assessor V2.3, ngưỡng 0.29 đọc từ artifact đã đóng băng.
    # Chấm MỘT LƯỢT trên toàn transcript (không theo lô) vì đầu vào lúc train có ngữ cảnh
    # đoạn liền trước/liền sau, mà ranh giới lô là chuyện của Curator chứ không phải của
    # router. Router tắt / lỗi suy luận -> `risk_probs` rỗng -> rơi về ĐÚNG hành vi cũ.
    risk = load_risk_router_config()
    risk_probs = await score_segments(segments) if risk.enabled else {}
    for s in segments:
        s.need_curator_probability = risk_probs.get(s.id)

    # BẢN SỬA CỦA NGƯỜI THẮNG MỌI THỨ — và bản đã chốt thì không làm lại.
    #
    # `text_cleaned` đã có giá trị nghĩa là đoạn này đã được chốt: hoặc người dùng tự sửa tay
    # (`text_cleaned_by="human"`, ghi ở `voice_service.update_transcript`), hoặc Curator chạy
    # lần trước, hoặc dòng lịch sử không rõ tác giả. Cả ba đều KHÔNG được gọi DeepSeek đè lên:
    #   - "human" — đè lên là XOÁ bản sửa tay của người dùng, và còn trả tiền LLM để làm thế;
    #   - "curator"/None — làm lại chỉ tốn tiền cho cùng một đầu vào, không tạo dữ liệu mới.
    #
    # Tách riêng `nguoi_sua` để log/kiểm tra được: đây là bất biến quan trọng nhất của bước
    # này, và nó phải hỏng THÀNH TIẾNG chứ không im lặng.
    nguoi_sua = {s.id for s in segments if s.text_cleaned_by == "human"}
    da_chot = {s.id for s in segments if (s.text_cleaned or "").strip()}
    if nguoi_sua:
        logger.info("Curator bỏ qua %d đoạn người dùng đã sửa tay", len(nguoi_sua))

    def _targets(lot: list[Segment]) -> set[str]:
        # Router cũ (theo confidence) TẮT = hành vi gốc: mọi đoạn đều được thử. Đoạn không
        # được chọn vẫn nằm trong prompt để làm ngữ cảnh nhưng KHÔNG bao giờ được ghi đè
        # (guard nhận `target_ids`).
        goc = route_targets(lot, router) if router.enabled else {s.id for s in lot}
        cu = goc - da_chot
        if not risk.enabled or not risk_probs:
            return cu
        # Đoạn nào Risk Assessor không chấm được thì dùng quyết định cũ cho ĐÚNG đoạn đó —
        # không im lặng bỏ nó về RAW chỉ vì thiếu một xác suất.
        return {
            s.id
            for s in lot
            if s.id not in da_chot
            and (risk.routes(risk_probs[s.id]) if s.id in risk_probs else s.id in cu)
        }

    async def run(lot: list[Segment]) -> tuple[CuratorVariant | None, list[CuratorVariant], set[str]]:
        targets = _targets(lot)
        if not targets:
            return None, [], targets  # cả lô dưới ngưỡng -> khỏi tốn một lượt gọi model
        async with sem:
            chon, variants = await _curate_batch(lot)
        return chon, variants, targets

    results = await asyncio.gather(*(run(lot) for lot in lots))

    committed: dict[str, str] = {}
    guard_log: list[str] = []
    routed_total = 0
    routed_ids: set[str] = set()
    backend_loi = 0
    for lot, (chon, variants, targets) in zip(lots, results, strict=True):
        routed_total += len(targets)
        routed_ids |= targets
        if chon is None:
            continue
        if not chon.ok:
            backend_loi += len(targets)
        raw_by_id = {s.id: s.text_raw for s in lot}
        verdict = guard_batch(
            raw_by_id, [s.id for s in lot], list(chon.ordered), allowed, target_ids=targets
        )
        if not verdict.structure_ok:
            logger.warning(
                "Curator lô %s vi phạm cấu trúc (%s) -> cả lô giữ text_raw",
                lot[0].id, "; ".join(verdict.reasons),
            )
        for sv in verdict.segments:
            if sv.reasons and sv.reasons != ("not_routed",):
                guard_log.append(f"{sv.segment_id}: {'; '.join(sv.reasons)}")
            if sv.reverted_terms:
                logger.warning("Curator bịa từ ở %s: %s -> hoàn nguyên cụm đó",
                               sv.segment_id, list(sv.reverted_terms))
            if sv.accepted:
                committed[sv.segment_id] = sv.text

    _ghi_log_doi_chieu(
        lots,
        [((chon.cleaned if chon else {}), variants) for chon, variants, _ in results],
        nguon,
    )

    provider = get_settings().curator_backend
    for s in segments:
        if s.id in da_chot:
            # Giữ nguyên bản đã chốt (người dùng sửa tay, hoặc Curator lần trước).
            s.curator_called = False
            s.curator_provider = None
            s.curator_status = "preserved"
            continue
        s.text_cleaned = committed.get(s.id, s.text_raw)  # fallback: giữ nguyên bản thô
        s.curator_called = s.id in routed_ids
        s.curator_provider = provider if s.curator_called else None
        if not s.curator_called:
            s.curator_status = "not_routed"
        else:
            s.curator_status = "cleaned" if s.id in committed else "raw_fallback"
        # Chỉ nhận tác giả khi THẬT SỰ đổi được chữ. Đoạn rơi về text_raw không có chỉnh sửa
        # nào của AI trong đó — gắn nhãn "curator" vào là dựng ra một sửa đổi không tồn tại.
        if s.id in committed and (s.text_cleaned or "").strip() != (s.text_raw or "").strip():
            s.text_cleaned_by = "curator"

    n_raw = sum(1 for s in segments if s.id not in committed)
    if n_raw:
        logger.warning(
            "Curator: %d/%d đoạn giữ nguyên text_raw (router routed=%d, guard từ chối %d)",
            n_raw, len(segments), routed_total, len(guard_log),
        )
    if guard_log:
        logger.info("Curator guard từ chối: %s", guard_log[:20])

    _ghi_log_dinh_tuyen(segments, risk, risk_probs, routed_ids, backend_loi, nguon)
    return segments


def _ghi_log_dinh_tuyen(
    segments: list[Segment],
    risk,
    risk_probs: dict[str, float],
    routed_ids: set[str],
    backend_loi: int,
    nguon: dict | None,
) -> None:
    """Một dòng số liệu gộp cho mỗi job — KHÔNG in transcript.

    Đủ để tính tỷ lệ gọi DeepSeek và mức giảm gọi so với "gọi hết"; không cần hệ thống
    telemetry ngoài.
    """
    doi = sum(
        1
        for s in segments
        if s.curator_called and (s.text_cleaned or "").strip() != (s.text_raw or "").strip()
    )
    goi = len(routed_ids)
    logger.info(
        "curator_routing source=%s/%s segments_total=%d router_scored=%d router_enabled=%s "
        "threshold=%s deepseek_called=%d deepseek_skipped=%d deepseek_failed=%d "
        "segments_changed=%d segments_unchanged=%d call_rate=%.3f call_reduction=%.3f",
        (nguon or {}).get("source_type", "?"),
        (nguon or {}).get("source_id", "?"),
        len(segments),
        len(risk_probs),
        risk.enabled,
        risk.threshold,
        goi,
        len(segments) - goi,
        backend_loi,
        doi,
        goi - doi,
        (goi / len(segments)) if segments else 0.0,
        (1 - goi / len(segments)) if segments else 0.0,
    )


def curate_segments_sync(
    segments: list[Segment],
    blocks: list[Block] | None = None,
    *,
    nguon: dict | None = None,
) -> list[Segment]:
    """Bản đồng bộ cho script CLI và RQ worker."""
    return asyncio.run(curate_segments(segments, blocks, nguon=nguon))
