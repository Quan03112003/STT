"""ACL retrieval: lọc quyền trong SQL, không lộ fact của người khác."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.db.enums import (
    AudioJobStatus,
    ConversationType,
    FactSourceType,
    FactType,
    MessageSenderRole,
    MessageType,
    UserRole,
)
from src.db.models import AudioJob, Conversation, ConversationMember, Fact, Message, User
from src.services.retrieval import _tach_tu, _tsquery_hoac, dieu_kien_acl, retrieve_facts


def _user(db, email: str) -> User:
    u = User(email=email, full_name=email, role=UserRole.USER, is_active=True)
    db.add(u)
    db.flush()
    return u


def test_dieu_kien_acl_nam_trong_sql():
    stmt = select(Fact.id).where(dieu_kien_acl(uuid.uuid4()))
    sql = str(stmt.compile())
    assert "conversation_members" in sql
    assert "audio_jobs" in sql


def test_retrieve_khong_lo_fact_nguoi_khac(db_session):
    alice = _user(db_session, "alice@example.com")
    bob = _user(db_session, "bob@example.com")
    eve = _user(db_session, "eve@example.com")

    job = AudioJob(
        user_id=alice.id,
        title="job alice",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()

    conv = Conversation(type=ConversationType.GROUP, name="nhóm Bob", created_by=bob.id)
    db_session.add(conv)
    db_session.flush()
    db_session.add(
        ConversationMember(conversation_id=conv.id, user_id=bob.id, joined_at=datetime.now(UTC))
    )

    fact_alice = Fact(
        type=FactType.DECISION,
        content="Alice chốt dùng DeepSeek cho P-034",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        created_at=datetime.now(UTC),
    )
    fact_bob = Fact(
        type=FactType.INFO,
        content="Bob ghi nhận ngân sách Modal 50 USD",
        source_type=FactSourceType.MESSAGE.value,
        source_id=uuid.uuid4(),
        conversation_id=conv.id,
        created_at=datetime.now(UTC),
    )
    db_session.add_all([fact_alice, fact_bob])
    db_session.commit()

    cua_alice = retrieve_facts(db_session, alice.id, "DeepSeek")
    assert [h.content for h in cua_alice] == [fact_alice.content]

    cua_bob = retrieve_facts(db_session, bob.id, "Modal")
    assert [h.content for h in cua_bob] == [fact_bob.content]

    cua_eve = retrieve_facts(db_session, eve.id, "DeepSeek")
    assert cua_eve == []
    cua_eve_modal = retrieve_facts(db_session, eve.id, "Modal")
    assert cua_eve_modal == []

    # Lọc conversation_id: Alice không phải thành viên → không thấy fact nhóm Bob
    cua_alice_nhom = retrieve_facts(
        db_session, alice.id, "Modal", conversation_id=conv.id
    )
    assert cua_alice_nhom == []


def test_retrieve_trong_hoi_thoai_chi_thay_fact_da_gan_dung_scope(db_session):
    """Hồi quy cho lỗ hổng đã vá trong `dieu_kien_acl`: TRƯỚC ĐÂY truyền `conversation_id`
    chỉ SIẾT thêm ở nhánh job_id, còn nhánh hội thoại vẫn OR rộng — 1 fact audio_job không
    hề gắn `conversation_id` vẫn lọt vào RAG của MỌI hội thoại của cùng user. Giờ
    `conversation_id` (khi có) phải AND vào toàn bộ điều kiện, không chỉ OR."""
    alice = _user(db_session, "alice2@example.com")
    job = AudioJob(
        user_id=alice.id,
        title="job",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()
    conv = Conversation(type=ConversationType.DIRECT, created_by=alice.id)
    db_session.add(conv)
    db_session.flush()
    db_session.add(
        ConversationMember(conversation_id=conv.id, user_id=alice.id, joined_at=datetime.now(UTC))
    )
    fact_ngoai = Fact(
        type=FactType.DECISION,
        content="File ngoài chat chốt dùng Modal",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        created_at=datetime.now(UTC),
    )
    fact_trong = Fact(
        type=FactType.DECISION,
        content="Alice chốt dùng DeepSeek cho P-034",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        conversation_id=conv.id,
        created_at=datetime.now(UTC),
    )
    db_session.add_all([fact_ngoai, fact_trong])
    db_session.commit()

    hits = retrieve_facts(db_session, alice.id, "DeepSeek", conversation_id=conv.id)
    assert [h.content for h in hits] == ["Alice chốt dùng DeepSeek cho P-034"]
    assert retrieve_facts(db_session, alice.id, "Modal", conversation_id=conv.id) == []


def test_retrieve_theo_job_id_chi_thay_fact_cua_dung_file(db_session):
    """Chat theo file (FileJobChat.tsx): chỉ dùng sự kiện trích từ ĐÚNG file đang hỏi — kể
    cả 2 file cùng chủ, fact của file kia không được lọt vào."""
    alice = _user(db_session, "alice3@example.com")
    job1 = AudioJob(user_id=alice.id, title="job1", source_object_key="k1", status=AudioJobStatus.DONE)
    job2 = AudioJob(user_id=alice.id, title="job2", source_object_key="k2", status=AudioJobStatus.DONE)
    db_session.add_all([job1, job2])
    db_session.flush()

    fact_job1 = Fact(
        type=FactType.DECISION,
        content="Job1: chốt dùng DeepSeek",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job1.id,
        created_at=datetime.now(UTC),
    )
    fact_job2 = Fact(
        type=FactType.DECISION,
        content="Job2: chốt dùng DeepSeek luôn",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job2.id,
        created_at=datetime.now(UTC),
    )
    db_session.add_all([fact_job1, fact_job2])
    db_session.commit()

    cua_job1 = retrieve_facts(db_session, alice.id, "DeepSeek", job_id=job1.id)
    assert [h.content for h in cua_job1] == [fact_job1.content]

    cua_job2 = retrieve_facts(db_session, alice.id, "DeepSeek", job_id=job2.id)
    assert [h.content for h in cua_job2] == [fact_job2.content]


def test_retrieve_theo_job_id_khong_lo_file_nguoi_khac(db_session):
    alice = _user(db_session, "alice4@example.com")
    bob = _user(db_session, "bob2@example.com")
    job_bob = AudioJob(user_id=bob.id, title="job bob", source_object_key="k", status=AudioJobStatus.DONE)
    db_session.add(job_bob)
    db_session.flush()
    db_session.add(
        Fact(
            type=FactType.DECISION,
            content="Bob chốt dùng DeepSeek",
            source_type=FactSourceType.AUDIO_JOB.value,
            source_id=job_bob.id,
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    hits = retrieve_facts(db_session, alice.id, "DeepSeek", job_id=job_bob.id)
    assert hits == [], "alice không phải chủ job_bob — job_id bịa/không thuộc về mình cũng phải rỗng"


def test_retrieve_job_voice_cho_recipient_va_loai_fact_chua_duyet(db_session):
    sender = _user(db_session, "voice-sender@example.com")
    recipient = _user(db_session, "voice-member@example.com")
    conversation = Conversation(type=ConversationType.DIRECT, created_by=sender.id)
    db_session.add(conversation)
    db_session.flush()
    now = datetime.now(UTC)
    db_session.add_all(
        [
            ConversationMember(
                conversation_id=conversation.id,
                user_id=sender.id,
                joined_at=now,
            ),
            ConversationMember(
                conversation_id=conversation.id,
                user_id=recipient.id,
                joined_at=now,
            ),
        ]
    )
    job = AudioJob(
        user_id=sender.id,
        title="Voice trong chat",
        source_object_key="voice/member.webm",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            sender_id=sender.id,
            type=MessageType.VOICE,
            sender_role=MessageSenderRole.USER,
            audio_job_id=job.id,
        )
    )
    reviewed = Fact(
        type=FactType.DECISION,
        content="Nhóm chốt phát hành vào thứ sáu",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        needs_review=False,
        created_at=now,
    )
    unreviewed = Fact(
        type=FactType.RISK,
        content="Rủi ro phát hành chưa được duyệt",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        needs_review=True,
        created_at=now,
    )
    db_session.add_all([reviewed, unreviewed])
    db_session.commit()

    hits = retrieve_facts(db_session, recipient.id, "phát hành", job_id=job.id)

    assert [hit.id for hit in hits] == [reviewed.id]


# --------------------------------------------------------------- _tach_tu / _tsquery_hoac


def test_tach_tu_bo_dau_cau_giu_dau_tieng_viet():
    assert _tach_tu("Màn hình, lịch sử cảm biến!") == ["Màn", "hình", "lịch", "sử", "cảm", "biến"]


def test_tach_tu_rong_khi_chi_co_dau_cau():
    assert _tach_tu("???...") == []


def test_tsquery_hoac_noi_bang_or():
    assert _tsquery_hoac("màn hình lịch sử") == "màn | hình | lịch | sử"


def test_tsquery_hoac_rong_khi_khong_con_tu():
    assert _tsquery_hoac("!!!") == ""


# --------------------------------------------------------------- _fallback_like (SQLite)


def test_fallback_like_them_tu_khong_lien_quan_khong_mat_ket_qua(db_session):
    """Ca gốc đo thật trên Neon (job IOT-NQU): full-text kiểu AND/substring nguyên cụm mất
    sạch kết quả chỉ vì thêm 3 chữ không liên quan. Ghim lại đúng ca đó."""
    alice = _user(db_session, "alice5@example.com")
    job = AudioJob(user_id=alice.id, title="job", source_object_key="k", status=AudioJobStatus.DONE)
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Fact(
            type=FactType.INFO,
            content="Màn hình thứ hai là màn hình lịch sử cảm biến: tìm kiếm giá trị cảm biến",
            source_type=FactSourceType.AUDIO_JOB.value,
            source_id=job.id,
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    ngan = retrieve_facts(db_session, alice.id, "màn hình lịch sử cảm biến", job_id=job.id)
    dai = retrieve_facts(
        db_session, alice.id, "giải thích lại Màn hình lịch sử cảm biến", job_id=job.id
    )

    assert len(ngan) == 1
    assert len(dai) == 1, "thêm 'giải thích lại' (không liên quan nội dung) không được làm mất kết quả"


def test_fallback_like_xep_hang_theo_so_tu_khop(db_session):
    """Không truyền `job_id`: query này đi qua `_fallback_like` thật (word-matching), khác
    `_facts_cua_job` — nhánh đó cố ý trả TOÀN BỘ fact của 1 file, không xếp hạng theo câu hỏi
    (xem docstring `_facts_cua_job`), nên không phải chỗ đúng để kiểm thứ tự xếp hạng."""
    alice = _user(db_session, "alice6@example.com")
    job = AudioJob(user_id=alice.id, title="job", source_object_key="k", status=AudioJobStatus.DONE)
    db_session.add(job)
    db_session.flush()
    khop_nhieu = Fact(
        type=FactType.INFO,
        content="Lựa chọn công nghệ Java Stack cho dự án",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        created_at=datetime.now(UTC),
    )
    khop_it = Fact(
        type=FactType.INFO,
        content="Java được cài trên máy chủ nội bộ",
        source_type=FactSourceType.AUDIO_JOB.value,
        source_id=job.id,
        created_at=datetime.now(UTC),
    )
    db_session.add_all([khop_nhieu, khop_it])
    db_session.commit()

    hits = retrieve_facts(db_session, alice.id, "Lựa chọn công nghệ Java")

    assert [h.content for h in hits] == [khop_nhieu.content, khop_it.content]


def test_fallback_like_khong_co_tu_nao_thi_rong(db_session):
    """Không truyền `job_id` — lý do xem docstring test phía trên."""
    alice = _user(db_session, "alice7@example.com")
    job = AudioJob(user_id=alice.id, title="job", source_object_key="k", status=AudioJobStatus.DONE)
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Fact(
            type=FactType.INFO,
            content="Nội dung bất kỳ",
            source_type=FactSourceType.AUDIO_JOB.value,
            source_id=job.id,
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    hits = retrieve_facts(db_session, alice.id, "???")

    assert hits == []
