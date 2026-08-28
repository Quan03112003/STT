"""Nhận lại người nói XUYÊN FILE bằng vân giọng — vá lỗ hổng update_transcript() chỉ đổi

chuỗi hiển thị (`speaker_label`) mà không nhớ danh tính, khiến mỗi lần đặt tên "Anh Tiến"
sinh một `Person` mới. Xem docs thảo luận trong phiên làm việc (không có file doc riêng).

KIẾN TRÚC:
- `VoiceprintMatcher.gan_nhan()` — điểm vào chính, gọi mỗi khi thư ký đặt tên một
  `SPEAKER_0x`: tìm tối đa `settings.voiceprint_top_k` ứng viên PHẠM VI RIÊNG user (chỉ
  person từng xuất hiện trong chính audio_job của user đó — KHÔNG so toàn cục, tránh lộ
  vân giọng giữa các user). similarity ứng viên #1 >= `settings.voiceprint_high_threshold`
  → tự gán (cập nhật trung bình chạy embedding); thấp hơn → tạo person mới. LUÔN trả đủ
  danh sách ứng viên kèm % để người gọi (voice_service) đưa cho FE — Human-in-the-loop:
  AI tự gán KHÔNG có nghĩa là chốt cứng, người dùng vẫn đổi được qua danh sách này.
- `PersonMergeService.gop()` — lưới an toàn thủ công cho phần voiceprint không bắt được
  (giọng qua mic kém, đoạn quá ngắn) — gộp 2 person làm 1, cộng dồn embedding có trọng số.

Cả hai class CHỈ thao tác trên person thuộc phạm vi của một user cụ thể — xác định bằng join
`transcript_segments.speaker_person_id -> transcript_segments.job_id -> audio_jobs.user_id`,
KHÔNG dùng `persons.user_id` (cột đó nghĩa khác: person ứng với TÀI KHOẢN đăng nhập, 1-1,
không phải "ai đã gán nhãn person này").
"""

from __future__ import annotations

import math
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.exceptions import BadRequestError, NotFoundError
from src.core.logging import get_logger
from src.db.models import AudioJob, Person, TranscriptSegment

logger = get_logger(__name__)


class PersonCandidate:
    """Một ứng viên khớp giọng — value object trả cho tầng API để FE hiển thị + cho chọn lại."""

    __slots__ = ("person_id", "full_name", "similarity")

    def __init__(self, *, person_id: uuid.UUID, full_name: str, similarity: float) -> None:
        self.person_id = person_id
        self.full_name = full_name
        self.similarity = similarity


class GanNhanKetQua:
    """Kết quả của `VoiceprintMatcher.gan_nhan()` — person đã gán/tạo + toàn bộ ứng viên đã xét."""

    __slots__ = ("person", "auto_assigned", "candidates")

    def __init__(
        self, *, person: Person, auto_assigned: bool, candidates: list[PersonCandidate]
    ) -> None:
        self.person = person
        self.auto_assigned = auto_assigned
        self.candidates = candidates


def _nguon_person_thuoc_ve_user(db: Session, user_id: uuid.UUID) -> select:
    """Truy vấn `persons` từng được gán làm `speaker_person_id` trong CHÍNH audio_job của
    `user_id` — phạm vi tenant-isolation dùng chung cho cả matcher lẫn merge."""
    return (
        select(Person)
        .join(
            TranscriptSegment,
            or_(
                TranscriptSegment.speaker_person_id == Person.id,
                TranscriptSegment.speaker_suggested_person_id == Person.id,
            ),
        )
        .join(AudioJob, AudioJob.id == TranscriptSegment.job_id)
        .where(AudioJob.user_id == user_id)
        .distinct()
    )


class VoiceprintMatcher:
    """So khớp vân giọng + tự gán/tạo person, phạm vi RIÊNG một user."""

    def __init__(self, db: Session, user_id: uuid.UUID) -> None:
        self._db = db
        self._user_id = user_id
        self._settings = get_settings()

    def tim_ung_vien(self, embedding: list[float], *, top_k: int) -> list[PersonCandidate]:
        """Top-K person (phạm vi user) gần `embedding` nhất theo cosine similarity, giảm dần.

        Tính cosine trong Python (không phải SQL `<=>` của pgvector) — số person mỗi user
        thường chỉ vài chục, không đáng để dựng nhánh SQL riêng cho Postgres/SQLite như
        `retrieval.py` phải làm cho `facts` (bảng lớn hơn nhiều bậc).
        """
        ung_vien: list[PersonCandidate] = []
        for person in self._db.scalars(_nguon_person_thuoc_ve_user(self._db, self._user_id)):
            if person.embedding is None:
                continue
            do_tuong_dong = self._cosine(embedding, person.embedding)
            ung_vien.append(
                PersonCandidate(
                    person_id=person.id, full_name=person.full_name, similarity=do_tuong_dong
                )
            )

        ung_vien.sort(key=self._diem_ung_vien, reverse=True)
        return ung_vien[:top_k]

    def gan_nhan(self, *, embedding: list[float], ten_nguoi_dung_go: str) -> GanNhanKetQua:
        """Điểm vào chính — gọi mỗi khi thư ký gõ tên cho một `SPEAKER_0x`."""
        ung_vien = self.tim_ung_vien(embedding, top_k=self._settings.voiceprint_top_k)

        # Voice similarity alone must never defeat an explicit human correction. A profile is
        # reused only when the typed name confirms that candidate; otherwise create a new Person.
        best = ung_vien[0] if ung_vien else None
        ten_xac_nhan = self._chuan_hoa_ten(ten_nguoi_dung_go)
        ten_ung_vien = self._chuan_hoa_ten(best.full_name) if best else ""
        if (
            best
            and best.similarity >= self._settings.voiceprint_review_threshold
            and ten_xac_nhan == ten_ung_vien
        ):
            person = self._db.get(Person, best.person_id)
            self._cap_nhat_trung_binh_dong(person, embedding)
            logger.info(
                "Voiceprint được xác nhận person_id=%s (similarity=%.3f)",
                person.id,
                best.similarity,
            )
            return GanNhanKetQua(
                person=person,
                auto_assigned=best.similarity >= self._settings.voiceprint_high_threshold,
                candidates=ung_vien,
            )

        person = self._tao_person_moi(ten_nguoi_dung_go, embedding)
        logger.info("Voiceprint không đủ ngưỡng — tạo person mới id=%s", person.id)
        return GanNhanKetQua(person=person, auto_assigned=False, candidates=ung_vien)

    def _cap_nhat_trung_binh_dong(self, person: Person, embedding_moi: list[float]) -> None:
        """Trung bình chạy (running average), có trọng số theo số lần đã cộng dồn.

        `voiceprint_sample_count` là trọng số — KHÔNG cộng đơn giản rồi chia đôi, vì person
        đã có 10 lần enroll phải "cứng" hơn một lần enroll đơn lẻ mới thêm vào.
        """
        n = person.voiceprint_sample_count
        if person.embedding is None or n == 0:
            person.embedding = embedding_moi
        else:
            person.embedding = [
                (cu * n + moi) / (n + 1) for cu, moi in zip(person.embedding, embedding_moi)
            ]
        person.voiceprint_sample_count = n + 1
        self._db.flush()

    def _tao_person_moi(self, ten: str, embedding: list[float]) -> Person:
        person = Person(full_name=ten, embedding=embedding, voiceprint_sample_count=1)
        self._db.add(person)
        self._db.flush()
        return person

    @staticmethod
    def _diem_ung_vien(ung_vien: PersonCandidate) -> float:
        return ung_vien.similarity

    @staticmethod
    def _chuan_hoa_ten(ten: str) -> str:
        return " ".join(ten.split()).casefold()

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        tich_vo_huong = sum(x * y for x, y in zip(a, b))
        do_dai_a = math.sqrt(sum(x * x for x in a))
        do_dai_b = math.sqrt(sum(y * y for y in b))
        if do_dai_a == 0.0 or do_dai_b == 0.0:
            return 0.0
        return tich_vo_huong / (do_dai_a * do_dai_b)


class PersonMergeService:
    """Lưới an toàn thủ công — gộp 2 person mà voiceprint không tự nhận ra là cùng một người.

    CHỈ xử lý `transcript_segments.speaker_person_id` (đúng phạm vi hiện tại của
    `VoiceprintMatcher`) và `persons.embedding`/`voiceprint_sample_count`. KHÔNG đụng
    `meeting_participants` — person xuất hiện ở đó luôn có `user_id` (tài khoản đăng nhập,
    `persons.user_id` UNIQUE), nên không có đường nào tạo ra 2 person trùng cho cùng một
    user qua voiceprint để cần gộp; mở rộng phạm vi này khi thực sự có ca đó phát sinh.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def gop(
        self, user_id: uuid.UUID, primary_id: uuid.UUID, duplicate_id: uuid.UUID
    ) -> Person:
        if primary_id == duplicate_id:
            raise BadRequestError("Không thể gộp một person với chính nó")

        primary = self._lay_person_cua_toi(user_id, primary_id)
        duplicate = self._lay_person_cua_toi(user_id, duplicate_id)

        self._db.execute(
            TranscriptSegment.__table__.update()
            .where(TranscriptSegment.speaker_person_id == duplicate.id)
            .values(speaker_person_id=primary.id)
        )

        primary.embedding = self._gop_embedding(primary, duplicate)
        primary.voiceprint_sample_count = (
            primary.voiceprint_sample_count + duplicate.voiceprint_sample_count
        )

        self._db.delete(duplicate)
        self._db.commit()
        self._db.refresh(primary)
        return primary

    def _lay_person_cua_toi(self, user_id: uuid.UUID, person_id: uuid.UUID) -> Person:
        """404 (không phải 403) nếu person không thuộc phạm vi user — cùng lý do đã dùng ở
        `fact_service.FactReviewService.lay_fact_cua_toi`."""
        thuoc_ve = self._db.execute(
            _nguon_person_thuoc_ve_user(self._db, user_id).where(Person.id == person_id)
        ).scalar_one_or_none()
        if thuoc_ve is None:
            raise NotFoundError("Không tìm thấy person")
        return thuoc_ve

    @staticmethod
    def _gop_embedding(primary: Person, duplicate: Person) -> list[float] | None:
        """Trung bình có trọng số theo `voiceprint_sample_count` — person enroll nhiều lần
        hơn kéo embedding gộp về phía mình nhiều hơn."""
        n1, n2 = primary.voiceprint_sample_count, duplicate.voiceprint_sample_count
        if primary.embedding is None and duplicate.embedding is None:
            return None
        if primary.embedding is None:
            return duplicate.embedding
        if duplicate.embedding is None:
            return primary.embedding
        tong_trong_so = n1 + n2
        if tong_trong_so == 0:
            return primary.embedding
        return [
            (e1 * n1 + e2 * n2) / tong_trong_so for e1, e2 in zip(primary.embedding, duplicate.embedding)
        ]
