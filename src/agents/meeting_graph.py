"""LangGraph pipeline: Curator → (Analyst ∥ Fact Extractor) → Critic → Highlighter.

Các agent đã viết và test riêng ở `src/agents/nodes/` (xem `scripts/run_*.py`). File này chỉ
NỐI chúng lại — không có logic nghiệp vụ mới:

    transcript --curator--> text_cleaned
        |--analyst--> summary+evidence --critic--> confidence --highlighter--> highlights --> END
        `--fact_extractor--> facts --> END     # song song; KHÔNG bao giờ set state["error"]

Fact Extractor chạy `add_edge` thường (không conditional theo error của Analyst) nên lỗi trích
sự kiện không chặn tóm tắt. Ngược lại, Analyst/Critic hỏng vẫn không làm extractor mất kết quả
— hai nhánh độc lập sau Curator.

CHẠY CHUNG CHO CẢ 2 NGUỒN (upload MP3 / cuộc họp LiveKit): graph chỉ thấy `Transcript`, không
biết `source_type` — xem `src/agents/formatting.py` và `docs/architecture/01-tong-quan-he-thong.md`.

VÌ SAO NODE GỌI HÀM ASYNC GỐC, KHÔNG DÙNG BẢN `_sync`:
`curate_segments_sync()`/`analyze_sync()`/... đều là `asyncio.run(...)`. Graph chạy qua
`.ainvoke()` đã có sẵn một event loop — gọi `asyncio.run()` lồng bên trong sẽ ném
`RuntimeError: asyncio.run() cannot be called from a running event loop`. Nên ở đây phải gọi
thẳng `curate_segments`/`analyze`/`critique`/`pick_highlights`/`extract_facts` (không hậu tố `_sync`).

XỬ LÝ LỖI: mỗi agent con đã tự chống chịu phần lớn sự cố (Curator fallback về `text_raw`,
Critic/Highlighter tự bắt lỗi mạng ở tầng LLM). `try/except` ở node Analyst/Critic/Highlighter
là lưới an toàn cuối — bắt được thì dừng nhánh tóm tắt (route sang END). Riêng Fact Extractor
nuốt lỗi, trả `facts=[]`, không ghi `error`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

from langgraph.graph import END, StateGraph

from src.agents.formatting import Transcript, dump_transcript, load_transcript
from src.agents.meeting_state import MeetingState
from src.agents.nodes.analyst import analyze
from src.agents.nodes.critic import critique
from src.agents.nodes.curator import curate_segments
from src.agents.nodes.fact_extractor import extract_facts
from src.agents.nodes.highlighter import pick_highlights

logger = logging.getLogger(__name__)


async def curator_node(state: MeetingState) -> dict:
    tr = state["transcript"]
    if state.get("skip_curator"):
        # Curator NỀN đã chạy ở End Meeting và `text_cleaned` mỗi đoạn đã hợp lệ khi
        # `parse_transcript()` dựng transcript (xem meeting_finalization_service.py +
        # meeting_summary_service.py). Gọi lại LLM ở đây là tốn tiền vô ích cho CÙNG một
        # bản transcript — không phải tái tạo dữ liệu mới.
        logger.info("Curator bỏ qua: transcript đã có text_cleaned hợp lệ từ trước")
        return {}
    try:
        await curate_segments(tr.segments, tr.blocks)
    except Exception as exc:  # sự cố ngoài dự kiến — bản thân curate_segments đã tự fallback
        logger.error("Curator dừng pipeline: %s", exc)
        return {"error": f"Curator: {exc}"}
    return {}


async def analyst_node(state: MeetingState) -> dict:
    tr = state["transcript"]
    try:
        summary, warnings = await analyze(tr.segments, tr.blocks)
    except Exception as exc:
        logger.error("Analyst dừng pipeline: %s", exc)
        return {"error": f"Analyst: {exc}"}
    return {"summary": summary, "analyst_warnings": warnings}


async def critic_node(state: MeetingState) -> dict:
    tr = state["transcript"]
    try:
        summary, critiques = await critique(state["summary"], tr.segments)
    except Exception as exc:
        logger.error("Critic dừng pipeline: %s", exc)
        return {"error": f"Critic: {exc}"}
    return {"summary": summary, "critiques": critiques}


async def highlighter_node(state: MeetingState) -> dict:
    tr = state["transcript"]
    try:
        highlights, warnings = await pick_highlights(
            state["summary"], tr.segments, tr.blocks, tr.total_duration_sec
        )
    except Exception as exc:
        logger.error("Highlighter dừng pipeline: %s", exc)
        return {"error": f"Highlighter: {exc}"}
    return {"highlights": highlights, "highlight_warnings": warnings}


async def fact_extractor_node(state: MeetingState) -> dict:
    """Trích sự kiện song song với Analyst. Không bao giờ ghi `error` — Analyst không bị chặn."""
    tr = state["transcript"]
    if tr.source_type != "audio_job":
        return {"facts": [], "fact_warnings": ["bỏ qua: chỉ trích sự kiện từ audio_job"]}
    try:
        facts, warnings = await extract_facts(tr.segments, tr.blocks)
    except Exception as exc:
        logger.warning("Fact Extractor bỏ qua (không chặn Analyst): %s", exc)
        return {"facts": [], "fact_warnings": [str(exc)]}
    return {"facts": facts, "fact_warnings": warnings}


def _after(node_ok: str):
    """Router dùng chung: có `error` trong state thì dừng (END), không thì đi tiếp."""

    def route(state: MeetingState) -> str:
        return END if state.get("error") else node_ok

    return route


def _sau_curator(state: MeetingState) -> str | list[str]:
    """Curator xong → Analyst và Fact Extractor chạy song song. Curator lỗi thì dừng hết."""
    if state.get("error"):
        return END
    return ["analyst", "fact_extractor"]


def build_meeting_graph() -> StateGraph:
    graph = StateGraph(MeetingState)

    graph.add_node("curator", curator_node)
    graph.add_node("analyst", analyst_node)
    graph.add_node("critic", critic_node)
    graph.add_node("highlighter", highlighter_node)
    graph.add_node("fact_extractor", fact_extractor_node)

    graph.set_entry_point("curator")
    graph.add_conditional_edges("curator", _sau_curator)
    graph.add_conditional_edges("analyst", _after("critic"))
    graph.add_conditional_edges("critic", _after("highlighter"))
    graph.add_edge("highlighter", END)
    # add_edge thường: extractor hỏng không đọc error của nhánh tóm tắt, và ngược lại.
    graph.add_edge("fact_extractor", END)

    return graph.compile()


meeting_agent = build_meeting_graph()


def snapshot(tr: Transcript, state: MeetingState) -> dict:
    """Ảnh chụp trạng thái hiện tại, đúng hình dạng các file `output_*.json` chạy tách rời.

    Trường nào agent tương ứng chưa chạy thì vắng mặt — nhìn file là biết pipeline đã đi tới đâu.
    """
    payload = dump_transcript(tr)
    if (summary := state.get("summary")) is not None:
        payload["summary"] = summary.model_dump()
        payload["analyst_warnings"] = state.get("analyst_warnings", [])
    if (critiques := state.get("critiques")) is not None:
        payload["critique"] = [c.model_dump() for c in critiques]
    if (highlights := state.get("highlights")) is not None:
        payload["highlights"] = [h.model_dump() for h in highlights]
        payload["highlight_warnings"] = state.get("highlight_warnings", [])
    if (facts := state.get("facts")) is not None:
        payload["facts"] = [f.model_dump() for f in facts]
        payload["fact_warnings"] = state.get("fact_warnings", [])
    if state.get("error"):
        payload["pipeline_error"] = state["error"]
    return payload


# Thứ tự node, dùng để đặt tên file trace. Analyst và Fact Extractor cùng bậc (song song).
THU_TU_NODE = {"curator": 1, "analyst": 2, "fact_extractor": 2, "critic": 3, "highlighter": 4}


async def run_meeting_pipeline(
    source: str | Transcript,
    trace_dir: str | Path | None = None,
    on_step: Callable[[str, dict], None] | None = None,
    skip_curator: bool = False,
) -> dict:
    """Chạy đủ pipeline trên một nguồn (đường dẫn file, hoặc `Transcript` đã nạp sẵn).

    `trace_dir` — ghi ảnh chụp SAU MỖI AGENT ra `01_curator.json`, `02_analyst.json`, ...
    để soi kết quả từng con. Không truyền thì chỉ trả về kết quả cuối, không đụng đĩa.

    Ghi file nằm ở ĐÂY chứ không nằm trong node: node phải thuần logic để production (RQ
    worker ghi thẳng DB) dùng lại được y nguyên mà không sinh ra file rác.

    Dùng `astream(stream_mode="updates")` để biết node nào vừa xong. Vì Curator sửa segment
    tại chỗ, `tr` luôn phản ánh trạng thái mới nhất — chỉ cần gộp thêm phần delta của state.
    """
    tr = source if isinstance(source, Transcript) else load_transcript(source)
    thu_muc = Path(trace_dir) if trace_dir else None
    if thu_muc:
        thu_muc.mkdir(parents=True, exist_ok=True)

    state: MeetingState = {"transcript": tr, "skip_curator": skip_curator}
    async for buoc in meeting_agent.astream(state, stream_mode="updates"):
        for ten_node, delta in buoc.items():
            # Node trả về `{}` (Curator lúc thành công) thì LangGraph phát ra `None`
            state.update(delta or {})
            anh = snapshot(tr, state)
            if thu_muc:
                stt = THU_TU_NODE.get(ten_node, 0)
                (thu_muc / f"{stt:02d}_{ten_node}.json").write_text(
                    json.dumps(anh, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            if on_step:
                on_step(ten_node, anh)

    payload = snapshot(tr, state)
    # Các trường này luôn có mặt ở kết quả CUỐI, kể cả khi agent tương ứng chưa chạy
    payload.setdefault("summary", None)
    payload.setdefault("critique", [])
    payload.setdefault("highlights", [])
    payload.setdefault("facts", [])
    payload.setdefault("fact_warnings", [])
    payload.setdefault("pipeline_error", state.get("error"))
    return payload
