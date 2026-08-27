"""Query Rewriter — bắt buộc trước khi search.

Trong chat, câu hỏi thật gần như luôn là follow-up ("vậy còn cái đó?"). Không viết lại
thành truy vấn độc lập thì retrieval vô dụng.

HAI BACKEND, MỘT HỢP ĐỒNG:

    deepseek — `get_structured_llm(..., method="function_calling")`, đang chạy production
    modal    — Qwen2.5-7B + LoRA Stage-1 tự host (xem `services/modal_query_rewriter.py`)

HAI CHẾ ĐỘ, ĐỪNG TRỘN:

    production (mặc định) — chạy `QUERY_REWRITER_BACKEND`; nó LỖI thì mới chạy
        `QUERY_REWRITER_FALLBACK`. Tuần tự, không song song: đường bình thường vẫn đúng một
        lượt gọi model, chỉ trả thêm độ trễ khi đã hỏng.
    compare (`QUERY_REWRITER_COMPARE=true`) — chạy CẢ HAI song song để đối chiếu. Ở đây
        **không có dự phòng**: câu đem đi retrieval luôn của backend chính, kể cả khi nó lỗi.
        Cho phép rơi sang backend kia là làm hỏng biến kiểm soát — mỗi lượt hỏi lại truy hồi
        bằng câu của một model khác nhau thì con số so sánh không còn nghĩa gì.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from pydantic import BaseModel, Field

from src.config import get_settings
from src.services.llm import ainvoke_ket_qua, get_structured_llm

logger = logging.getLogger(__name__)

REWRITE_PROMPT = """Bạn viết lại câu hỏi của người dùng thành một truy vấn tìm kiếm ĐỘC LẬP
trên bộ nhớ sự kiện cuộc họp (tiếng Việt).

Yêu cầu:
- Đủ danh từ riêng (tên người, dự án, công nghệ, ngày) — cấm đại từ "cái đó / anh ấy / việc kia"
  trừ khi lịch sử không cho biết đó là gì (khi đó giữ nguyên câu gốc).
- Một câu, không giải thích, không dấu hỏi bắt buộc.
- Nếu câu đã độc lập thì giữ nguyên ý, chỉ làm rõ.

Lịch sử gần đây (có thể trống):
{history}

Câu hiện tại:
{message}
"""

BACKEND_DEEPSEEK = "deepseek"
BACKEND_MODAL = "modal"


class RewrittenQuery(BaseModel):
    query: str = Field(description="Truy vấn tìm kiếm độc lập, tiếng Việt, đủ danh từ riêng")


@dataclass(frozen=True)
class RewriteVariant:
    """Kết quả của MỘT backend rewriter, để đối chiếu DeepSeek vs Qwen trên cùng câu hỏi.

    `query` LUÔN có giá trị dùng được: backend hỏng thì đây là câu gốc, đúng bằng thứ mà
    `rewrite_query()` sẽ trả về. Nhờ vậy UI hiện thẳng field này được, không phải tự đoán
    "hỏng thì hiện gì". Phân biệt hỏng hay không đọc ở `ok`/`error`.

    Đúng MỘT variant có `used=True` — câu thật sự đem đi retrieval.
    """

    backend: str
    model: str
    query: str
    latency_ms: int
    ok: bool
    error: str | None = None
    used: bool = False


async def _rewrite_deepseek(text: str, history: str) -> str:
    llm = get_structured_llm(RewrittenQuery, temperature=0.0)
    prompt = REWRITE_PROMPT.format(history=history.strip() or "(không có)", message=text)
    kq: RewrittenQuery = await ainvoke_ket_qua(llm, prompt, ten="QueryRewriter")
    return (kq.query or "").strip()


def _nhan_model(backend: str) -> str:
    if backend == BACKEND_MODAL:
        from src.services.modal_query_rewriter import MODEL_LABEL

        return MODEL_LABEL
    return get_settings().model_name


async def _chay_backend(backend: str, text: str, history: str) -> RewriteVariant:
    """Chạy một backend, đo thời gian, và KHÔNG cho lỗi thoát ra ngoài.

    Nuốt lỗi ở đây (chứ không ở tầng dưới) vì đây là chỗ duy nhất biết "hỏng thì rơi về câu
    gốc" — cùng cam kết mà `rewrite_query()` vẫn giữ từ trước: rewriter chết thì chat vẫn
    chạy, chỉ mất chất lượng truy hồi.
    """
    t0 = time.perf_counter()
    try:
        if backend == BACKEND_MODAL:
            from src.services.modal_query_rewriter import rewrite_query_modal

            out = await rewrite_query_modal(text, history)
        else:
            out = await _rewrite_deepseek(text, history)
    except Exception as exc:
        logger.warning("Query Rewriter (%s) bỏ qua, dùng câu gốc: %s", backend, exc)
        return RewriteVariant(
            backend=backend,
            model=_nhan_model(backend),
            query=text,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            ok=False,
            error=str(exc)[:500],
        )

    return RewriteVariant(
        backend=backend,
        model=_nhan_model(backend),
        query=out or text,
        latency_ms=int((time.perf_counter() - t0) * 1000),
        ok=True,
    )


async def rewrite_query_compare(
    message: str, history: str = ""
) -> tuple[str, list[RewriteVariant]]:
    """Trả `(câu_dùng_thật, các_variant)`. Đúng một variant có `used=True`.

    Xem hai chế độ ở docstring đầu module. Tên hàm giữ nguyên `_compare` vì mọi call site
    đang gọi nó, nhưng giờ nó phục vụ cả đường production có dự phòng.
    """
    text = message.strip()
    if not text:
        return "", []

    settings = get_settings()

    # Không có lịch sử thì KHÔNG gọi model — trả thẳng câu gốc.
    #
    # Việc của rewriter là giải đại từ dựa vào lượt trước ("vậy còn cái đó?"). Lịch sử rỗng
    # nghĩa là không có gì để giải, và chính prompt cũng dặn "lịch sử không cho biết đó là gì
    # thì giữ nguyên câu gốc" — tức lượt gọi đó gần như luôn trả lại đúng câu đã gửi đi.
    #
    # Đo trên production 2026-08-27, câu tiếng Việt CÓ DẤU, lịch sử rỗng: 5/6 câu được trả về
    # y nguyên. Cái giá của lượt gọi đó:
    #
    #     DeepSeek        0,67-1,01 s
    #     Qwen @ Modal    1,31-1,75 s   (nguội: 37 s)
    #
    # Trên tổng ~2,9 s một câu chat, bỏ được lượt này là cắt gần một nửa. Câu hỏi thứ hai trở
    # đi vẫn chạy rewriter bình thường — đó mới là lúc nó có việc thật để làm.
    #
    # Đánh đổi đã biết: câu nào cần chuẩn hoá lại cách diễn đạt ("Có quyết định gì về ảnh sản
    # phẩm?" -> "Quyết định về ảnh sản phẩm") sẽ không được chuẩn hoá ở lượt đầu. Đo được 1/6.
    # Muốn tắt tối ưu này: đặt QUERY_REWRITER_BO_QUA_KHI_RONG=false.
    if settings.query_rewriter_bo_qua_khi_rong and not history.strip():
        return text, [
            RewriteVariant(
                backend=settings.query_rewriter_backend,
                model="(bỏ qua — không có lịch sử)",
                query=text,
                latency_ms=0,
                ok=True,
                used=True,
            )
        ]
    chinh = settings.query_rewriter_backend

    if settings.query_rewriter_compare:
        phu = BACKEND_MODAL if chinh == BACKEND_DEEPSEEK else BACKEND_DEEPSEEK
        ket_qua = await asyncio.gather(
            *(_chay_backend(b, text, history) for b in (chinh, phu))
        )
        variants = [_danh_dau(v, dung=v.backend == chinh) for v in ket_qua]
        _ghi_log_doi_chieu(text, history, variants)
        return next(v.query for v in variants if v.used) or text, variants

    dau = await _chay_backend(chinh, text, history)
    if dau.ok:
        return dau.query or text, [_danh_dau(dau, dung=True)]

    du_phong = settings.query_rewriter_fallback
    if du_phong == "none" or du_phong == chinh:
        return dau.query or text, [_danh_dau(dau, dung=True)]

    logger.warning(
        "QueryRewriter | %s lỗi (%s) → thử dự phòng %s", chinh, dau.error, du_phong
    )
    sau = await _chay_backend(du_phong, text, history)

    # Dự phòng cũng chết thì `sau.query` đã là câu gốc — vẫn đánh dấu nó `used` để đúng bất
    # biến "có đúng một variant used", và câu trả về vẫn là câu gốc như cam kết cũ.
    variants = [_danh_dau(dau, dung=False), _danh_dau(sau, dung=True)]
    return sau.query or text, variants


def _danh_dau(v: RewriteVariant, *, dung: bool) -> RewriteVariant:
    return RewriteVariant(
        backend=v.backend,
        model=v.model,
        query=v.query,
        latency_ms=v.latency_ms,
        ok=v.ok,
        error=v.error,
        used=dung,
    )


def _ghi_log_doi_chieu(goc: str, history: str, variants: list[RewriteVariant]) -> None:
    """In bảng đối chiếu ra terminal khi chạy nhiều hơn 1 backend.

    Chế độ so sánh sinh ra để NGƯỜI đọc và quyết định giữ model nào, nên kết quả phải nhìn
    được ở log server chứ không chỉ nằm trong JSON trả về cho UI — lúc soi hai model lệch
    nhau ở đâu thì mở terminal nhanh hơn mở DevTools nhiều.

    Chạy một backend (mặc định production) thì im lặng: không thêm dòng log nào vào đường
    chat bình thường.
    """
    if len(variants) < 2:
        return

    logger.info("QueryRewriter | đối chiếu %d backend | gốc=%r", len(variants), goc)

    # In lịch sử ra trước các variant. Không có lịch sử thì rewriter KHÔNG THỂ giải đại từ —
    # prompt nói rõ "lịch sử không cho biết đó là gì thì giữ nguyên câu gốc". Thiếu dòng này
    # thì nhìn log chỉ thấy "cả hai model đều không viết lại" và dễ đổ oan cho model.
    if not history.strip():
        logger.info("QueryRewriter |   lịch sử: (TRỐNG — không có gì để giải đại từ)")
    else:
        for dong in history.strip().splitlines():
            logger.info("QueryRewriter |   lịch sử: %s", dong[:200])

    for v in variants:
        logger.info(
            "QueryRewriter |   [%-8s] %-4s %6d ms %s %r",
            v.backend,
            "ok" if v.ok else "LỖI",
            v.latency_ms,
            "<-- DÙNG" if v.used else "        ",
            v.query,
        )
        if v.error:
            logger.info("QueryRewriter |   [%-8s] lỗi: %s", v.backend, v.error)

    khac = len({v.query.strip() for v in variants}) > 1
    logger.info("QueryRewriter | hai model %s", "KHÁC nhau" if khac else "TRÙNG nhau")


async def rewrite_query(message: str, history: str = "") -> str:
    """Lỗi LLM → trả về câu gốc, không chặn chat.

    Chữ ký và cam kết giữ nguyên như trước khi có backend Modal — mọi call site cũ
    (`rag_answer.rewrite_node`, `chat_service`) không phải đổi gì. Cần thấy cả hai backend
    thì gọi `rewrite_query_compare()`.
    """
    dung, _ = await rewrite_query_compare(message, history)
    return dung
