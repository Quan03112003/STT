"""Gắn guard bằng cách bọc hàm sẵn có — không sửa chat_service / meeting_service / routes.

Gọi một lần từ meeting_summary endpoint (file chỉ có trên quanhm).
"""

from __future__ import annotations

from pathlib import Path

from src.core.logging import get_logger
from src.db.models import meeting_security as _meeting_security  # noqa: F401 — nạp bảng vào metadata
from src.security.acl_404 import wrap_member_check
from src.security.paths import assert_under_recordings, parse_meeting_id
from src.security.prompt_guard import assert_safe_prompt
from src.security.recording_store import after_mix_saved, after_speaker_saved, download_to_local, r2_key_mix
from src.security.transcript_review import is_reviewed, require_reviewed_or_400

logger = get_logger(__name__)

_installed = False
_routes_bound = False


def install_security_hooks(summary_router=None) -> None:
    global _installed, _routes_bound
    if not _installed:
        _patch_chat()
        _patch_summary()
        _patch_acl()
        _patch_storage()
        _installed = True
        logger.info("PLO6 security hooks installed")
    if summary_router is not None and not _routes_bound:
        from src.security.review_routes import bind_review_routes

        bind_review_routes(summary_router)
        _routes_bound = True


def _patch_chat() -> None:
    from src.security.prompt_guard import sanitize_llm_output
    from src.services import chat_service

    original = chat_service.handle_chat
    orig_answer = chat_service.generate_rag_answer

    async def guarded(message: str, **kwargs):
        assert_safe_prompt(message)
        # `history` do CLIENT gửi lên và đi thẳng vào prompt của QueryRewriter, nên phải qua
        # đúng cổng như `message`. Bỏ sót chỗ này là mở lại lỗ injection vừa bịt: chỉ cần
        # nhét payload vào một lượt lịch sử thay vì vào câu hỏi.
        for turn in kwargs.get("history") or []:
            assert_safe_prompt(getattr(turn, "content", "") or "")
        return await original(message, **kwargs)

    async def guarded_answer(*args, **kwargs):
        return sanitize_llm_output(await orig_answer(*args, **kwargs))

    chat_service.handle_chat = guarded
    chat_service.generate_rag_answer = guarded_answer


def _patch_summary() -> None:
    from src.services import meeting_summary_service

    orig_get = meeting_summary_service.get_meeting_summary
    orig_start = meeting_summary_service.start_meeting_summary
    orig_run = meeting_summary_service.summarize_meeting

    def guarded_get(db, user, meeting_id):
        out = orig_get(db, user, meeting_id)
        if out.status == "ready" and not is_reviewed(db, meeting_id):
            return out.model_copy(
                update={
                    "status": "waiting_review",
                    "progress_stage": "Chờ host duyệt transcript",
                    "progress_pct": 0,
                }
            )
        return out

    def guarded_start(db, user, meeting_id):
        current = guarded_get(db, user, meeting_id)
        if current.status == "waiting_review":
            return current
        return orig_start(db, user, meeting_id)

    def guarded_run(db, user, meeting_id):
        require_reviewed_or_400(db, meeting_id)
        return orig_run(db, user, meeting_id)

    meeting_summary_service.get_meeting_summary = guarded_get
    meeting_summary_service.start_meeting_summary = guarded_start
    meeting_summary_service.summarize_meeting = guarded_run


def _patch_acl() -> None:
    from src.services import meeting_service, meeting_speaker_service, meeting_transcript_service

    meeting_speaker_service._require_member = wrap_member_check(meeting_speaker_service._require_member)
    meeting_transcript_service._require_meeting_member = wrap_member_check(
        meeting_transcript_service._require_meeting_member
    )

    orig_get = meeting_service.get_meeting

    def guarded_get_meeting(db, user, meeting_id):
        from src.core.exceptions import ForbiddenError
        from src.security.acl_404 import raise_not_found_if_outsider

        try:
            return orig_get(db, user, meeting_id)
        except ForbiddenError as exc:
            raise_not_found_if_outsider(exc)

    meeting_service.get_meeting = guarded_get_meeting


def _patch_storage() -> None:
    from src.services import meeting_service, meeting_speaker_service

    orig_save_mix = meeting_service._save_recording_as_mp3
    orig_get_path = meeting_service.get_recording_path
    orig_save_speaker = meeting_speaker_service.save_speaker_mp3
    orig_speaker_path = meeting_speaker_service.speaker_mp3_path

    def guarded_save_mix(meeting_id, recording_bytes):
        parse_meeting_id(meeting_id)
        local = orig_save_mix(meeting_id, recording_bytes)
        after_mix_saved(meeting_id, local)
        return local

    def guarded_get_path(db, user, meeting_id):
        from src.core.exceptions import ForbiddenError, NotFoundError
        from src.security.acl_404 import raise_not_found_if_outsider

        parse_meeting_id(meeting_id)
        try:
            path = orig_get_path(db, user, meeting_id)
        except ForbiddenError as exc:
            raise_not_found_if_outsider(exc)
        except NotFoundError:
            dest = Path("data/meeting_recordings") / f"{meeting_id}.mp3"
            if download_to_local(r2_key_mix(parse_meeting_id(meeting_id)), dest):
                return dest
            raise
        return assert_under_recordings(path)

    def guarded_speaker_path(meeting_id, user_id):
        parse_meeting_id(meeting_id)
        parse_meeting_id(user_id)
        return orig_speaker_path(meeting_id, user_id)

    def guarded_save_speaker(db, user, meeting_id, audio_bytes, **kwargs):
        parse_meeting_id(meeting_id)
        item = orig_save_speaker(db, user, meeting_id, audio_bytes, **kwargs)
        after_speaker_saved(meeting_id, user.id, orig_speaker_path(meeting_id, user.id))
        return item

    meeting_service._save_recording_as_mp3 = guarded_save_mix
    meeting_service.get_recording_path = guarded_get_path
    meeting_speaker_service.speaker_mp3_path = guarded_speaker_path
    meeting_speaker_service.save_speaker_mp3 = guarded_save_speaker
