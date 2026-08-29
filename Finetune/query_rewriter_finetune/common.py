"""Shared format contract for the P-034 QueryRewriter fine-tune.

Every module imports the prompt/history rendering from here so that
prepare_data / train / evaluate / inference can never drift apart.

The rendering mirrors P-034 production exactly:
  src/services/chat_service.py:223  _lich_su_ngan(db, conversation_id, so_tin=6)
    -> 6 messages == 3 (user, ai) turns
    -> lines "user: <content>" / "ai: <content>" joined by "\n"
  src/agents/nodes/query_rewriter.py  REWRITE_PROMPT
    -> empty history renders as "(không có)"
"""

from __future__ import annotations

import re
import unicodedata

# --- locked format constants (PLAN.md section 3 & 5) -------------------------

_WS = re.compile(r"\s+")

MAX_HISTORY_TURNS = 3
MAX_SEQ_LENGTH = 1024

USER_LABEL = "user"          # production _lich_su_ngan uses "user", not "Người dùng"
AI_LABEL = "ai"              # production _lich_su_ngan uses "ai", not "Trợ lý"
EMPTY_HISTORY = "(không có)"  # production REWRITE_PROMPT fallback

HISTORY_HEADER = "LỊCH SỬ:"
QUESTION_HEADER = "CÂU HỎI:"

SYSTEM_PROMPT = (
    "Bạn là QueryRewriter. Viết lại câu hỏi phụ thuộc ngữ cảnh thành một câu hỏi độc lập.\n"
    "Giữ nguyên thực thể, số, ngày tháng và ý nghĩa. Không trả lời câu hỏi.\n"
    "Nếu câu hỏi đã độc lập, giữ nguyên ý và không thêm thông tin."
)

BASE_MODEL = "Qwen/Qwen2.5-7B-Instruct"
RESPONSE_TEMPLATE = "<|im_start|>assistant\n"

# --- rendering ---------------------------------------------------------------


def collapse_ws(text: str) -> str:
    """One message == one line.

    0.44% of ViWiki answers contain embedded newlines (bulleted lists). Rendered
    raw they would break the `user:` / `ai:` line contract and make the history
    block ambiguous to parse. Collapsing here -- in the one function shared by
    prepare_data, evaluate and inference -- means training and serving normalise
    identically, so production's raw `_lich_su_ngan` output is folded the same way
    before it ever reaches the model.
    """
    return _WS.sub(" ", (text or "").strip())


def render_history(history_turns) -> str:
    """`history_turns` is an ordered list of dicts with 'question' and 'answer'.

    Only *previous* turns may be passed. Enforcement lives in prepare_data.py;
    this function is deliberately dumb so the invariant has exactly one owner.
    """
    lines = []
    for turn in history_turns:
        lines.append(f"{USER_LABEL}: {collapse_ws(turn['question'])}")
        lines.append(f"{AI_LABEL}: {collapse_ws(turn['answer'])}")
    return "\n".join(lines) if lines else EMPTY_HISTORY


def build_user_content(history_text: str, question: str) -> str:
    return f"{HISTORY_HEADER}\n{history_text}\n\n{QUESTION_HEADER}\n{collapse_ws(question)}"


def build_messages(history_turns, question: str, rewrite: str | None = None):
    """Returns the Qwen chat-template message list. `rewrite=None` -> inference shape."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_content(render_history(history_turns), question)},
    ]
    if rewrite is not None:
        messages.append({"role": "assistant", "content": collapse_ws(rewrite)})
    return messages


# --- normalisation -----------------------------------------------------------

_TRAILING_PUNCT = re.compile(r"[?!.,;:\"'()\[\]…]+$")


def normalize_text(s: str) -> str:
    """NFC -> lowercase -> strip terminal punctuation -> collapse whitespace."""
    s = unicodedata.normalize("NFC", s or "").strip().lower()
    s = _WS.sub(" ", s)
    return _TRAILING_PUNCT.sub("", s).strip()


def is_standalone_row(question: str, rewrite: str) -> bool:
    return normalize_text(question) == normalize_text(rewrite)
