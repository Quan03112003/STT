"""Duyệt Fact ở trạng thái Human-in-the-loop (`needs_review=True`) — xem docs/architecture/18 §1.6.

Theo quy ước tầng service (xem `src/services/auth_service.py`): không import `fastapi`,
raise `AppError` cho lỗi nghiệp vụ, nhận `Session` từ ngoài truyền vào.
"""

import uuid

from sqlalchemy.orm import Session

from src.core.exceptions import NotFoundError
from src.core.logging import get_logger
from src.db.enums import FactSourceType
from src.db.models import AudioJob, Fact
from src.services.embedding import gan_embedding_facts

logger = get_logger(__name__)


class FactReviewService:
    """Đóng gói toàn bộ luồng duyệt: tra quyền, cập nhật, quyết định có re-embed hay không.

    Một instance ứng với một `Session` — tạo mới cho mỗi request, giống pattern
    `Session`-per-request của tầng API (`DbSession` trong `src/api/deps.py`).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def lay_fact_cua_toi(self, user_id: uuid.UUID, fact_id: uuid.UUID) -> Fact:
        """Lấy fact và chặn user đọc/sửa fact của người khác.

        Trả 404 (không phải 403) khi fact thuộc người khác hoặc ID bịa — cùng lý do đã ghi ở
        `voice_service._lay_job_cua_toi`: 403 lộ việc ID đó CÓ TỒN TẠI, 404 thì không.

        CHỈ hỗ trợ fact nguồn `audio_job` — đúng phạm vi thật của Fact Extractor hiện tại
        (`fact_extractor_node` tự bỏ qua nguồn khác). Không đoán quyền sở hữu cho nguồn chưa
        tồn tại; mở rộng nguồn nào thì thêm nhánh kiểm quyền tương ứng ở đây.
        """
        fact = self._db.get(Fact, fact_id)
        if fact is None or fact.source_type != FactSourceType.AUDIO_JOB.value:
            raise NotFoundError("Không tìm thấy fact")

        job = self._db.get(AudioJob, fact.source_id)
        if job is None or job.user_id != user_id:
            raise NotFoundError("Không tìm thấy fact")

        return fact

    def duyet(self, fact: Fact, *, content: str, due_date, needs_review: bool) -> Fact:
        """Áp giá trị người dùng đã xác nhận, hạ cờ `needs_review`, re-embed nếu cần.

        `needs_review` luôn nhận `False` từ `FactUpdateRequest` (ép ở tầng schema) — tham số
        này giữ lại tường minh thay vì hard-code, để service không âm thầm giả định điều mà
        đáng lẽ tầng API phải đảm bảo.
        """
        noi_dung_da_doi = self._noi_dung_thay_doi(fact, content)

        fact.content = content
        fact.due_date = due_date
        fact.needs_review = needs_review
        fact.review_fields = []
        # Người dùng xác nhận là tín hiệu mạnh nhất hệ thống có — ghi đè MỌI confidence Tier
        # 1/Tier 2 trước đó (0.5/0.2 do FactValidator chấm khi còn `needs_review=True`).
        fact.confidence = 1.0

        self._db.flush()

        if noi_dung_da_doi:
            # `gan_embedding_facts` chỉ embed `content` (xem embedding.py) — due_date đổi mà
            # content giữ nguyên thì vector không đổi, gọi lại Modal là tốn tiền vô ích.
            logger.info("Fact id=%s đổi content lúc duyệt — re-embed", fact.id)
            gan_embedding_facts(self._db, [fact])
        else:
            logger.info("Fact id=%s duyệt không đổi content — giữ vector cũ", fact.id)

        self._db.commit()
        self._db.refresh(fact)
        return fact

    @staticmethod
    def _noi_dung_thay_doi(fact: Fact, content_moi: str) -> bool:
        return fact.content != content_moi
