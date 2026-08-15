"""ACL retrieval: lọc quyền trong SQL, không lộ fact của người khác."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.db.enums import AudioJobStatus, ConversationType, FactSourceType, FactType, UserRole
from src.db.models import AudioJob, Conversation, ConversationMember, Fact, User
from src.services.retrieval import dieu_kien_acl, retrieve_facts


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


def test_retrieve_chi_fact_cua_dung_file(db_session):
    alice = _user(db_session, "alice3@example.com")
    job_a = AudioJob(
        user_id=alice.id,
        title="hop A",
        source_object_key="a",
        status=AudioJobStatus.DONE,
    )
    job_b = AudioJob(
        user_id=alice.id,
        title="hop B",
        source_object_key="b",
        status=AudioJobStatus.DONE,
    )
    db_session.add_all([job_a, job_b])
    db_session.flush()
    db_session.add_all(
        [
            Fact(
                type=FactType.DECISION,
                content="File A chốt dùng DeepSeek",
                source_type=FactSourceType.AUDIO_JOB.value,
                source_id=job_a.id,
                created_at=datetime.now(UTC),
            ),
            Fact(
                type=FactType.INFO,
                content="File B ghi nhận ngân sách Modal 50 USD",
                source_type=FactSourceType.AUDIO_JOB.value,
                source_id=job_b.id,
                created_at=datetime.now(UTC),
            ),
        ]
    )
    db_session.commit()

    hits = retrieve_facts(db_session, alice.id, "chốt gì", job_id=job_a.id)
    assert [h.content for h in hits] == ["File A chốt dùng DeepSeek"]

    hits_b = retrieve_facts(db_session, alice.id, "Modal", job_id=job_b.id)
    assert [h.content for h in hits_b] == ["File B ghi nhận ngân sách Modal 50 USD"]


def test_retrieve_job_id_khong_lo_fact_nguoi_khac(db_session):
    alice = _user(db_session, "alice4@example.com")
    eve = _user(db_session, "eve4@example.com")
    job = AudioJob(
        user_id=alice.id,
        title="hop alice",
        source_object_key="k",
        status=AudioJobStatus.DONE,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        Fact(
            type=FactType.DECISION,
            content="Alice chốt dùng DeepSeek",
            source_type=FactSourceType.AUDIO_JOB.value,
            source_id=job.id,
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    assert retrieve_facts(db_session, eve.id, "DeepSeek", job_id=job.id) == []
