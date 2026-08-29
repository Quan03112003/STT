"""POST /contracts/templates/use-starter — dùng thẳng mẫu biên bản đóng gói sẵn.

Trước đây người dùng phải bấm "tải mẫu về", tìm file trong Downloads, rồi tải ngược lên.
Ba thao tác cho một việc máy tự làm được. Bộ test này giữ hai điều: file mẫu PHẢI có mặt
trong repo, và nó phải đi qua ĐÚNG đường của bản tải lên (cùng `tao_moi`), chứ không phải
một nhánh riêng dễ trôi khác hành vi.
"""

import pytest

from src.api.endpoints.contracts import _STARTER_MINUTES_DOCX
from src.db.enums import ContractTemplateStatus


class _Queue:
    """RQ giả — test không được đụng Redis thật."""

    def __init__(self) -> None:
        self.da_enqueue: list[tuple] = []

    def enqueue(self, *args, **kwargs):
        self.da_enqueue.append((args, kwargs))
        return type("Job", (), {"id": "rq-starter"})()


async def _dang_ky(api, email: str) -> dict[str, str]:
    r = await api.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "matkhau-rat-manh", "full_name": "Người Dùng"},
    )
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_file_mau_co_san_ton_tai_trong_repo():
    """Mẫu đi theo MÃ NGUỒN, không nằm ở R2 — thiếu nó là tính năng chết, phải thấy ngay."""
    assert _STARTER_MINUTES_DOCX.is_file(), f"thiếu {_STARTER_MINUTES_DOCX}"
    assert _STARTER_MINUTES_DOCX.stat().st_size > 4096


def test_mau_co_san_nhan_ra_duoc_cac_muc_bien_ban():
    """Mẫu chỉ hữu ích nếu bộ quét nhận ra mục. Không có LLM nào tham gia bước này."""
    from src.services.minutes_section_scanner import MinutesSectionScanner

    muc = MinutesSectionScanner().quet(_STARTER_MINUTES_DOCX.read_bytes())
    assert len(muc) >= 8, f"chỉ nhận ra {len(muc)} mục"
    vai = {m.vai.value for m in muc if m.vai is not None}
    # Bốn vai này là xương sống của một biên bản họp; thiếu là mẫu sai.
    assert {"nguoi_tham_du", "noi_dung_thao_luan", "ket_luan"} <= vai, vai


@pytest.mark.asyncio
async def test_use_starter_tao_template_khong_can_tai_len(api, monkeypatch):
    hang_doi = _Queue()
    monkeypatch.setattr(
        "src.services.contract_template_service.get_queue", lambda: hang_doi
    )
    class _Storage:
        def upload_file(self, **kwargs):
            return True

    monkeypatch.setattr(
        "src.services.contract_template_service.get_storage_service", lambda: _Storage()
    )
    headers = await _dang_ky(api, "starter-tpl@example.com")

    r = await api.post("/api/v1/contracts/templates/use-starter", headers=headers)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["title"] == "Biên bản họp (mẫu có sẵn)"
    assert body["status"] == ContractTemplateStatus.UPLOADED.value
    assert body["original_filename"].endswith(".docx")
    # Đi đúng đường của bản tải lên thì phải có job phân tích được xếp hàng.
    assert hang_doi.da_enqueue, "không enqueue parse_template_job"


@pytest.mark.asyncio
async def test_use_starter_doi_hoi_dang_nhap(api):
    r = await api.post("/api/v1/contracts/templates/use-starter")
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_use_starter_khong_bi_nuot_boi_route_template_id(api):
    """`use-starter` phải khai TRƯỚC `/templates/{template_id}`.

    Để sau thì FastAPI khớp chuỗi "use-starter" vào path param UUID và trả 422 — lỗi
    im lặng đúng kiểu chỉ lộ ra lúc chạy thật.
    """
    r = await api.post("/api/v1/contracts/templates/use-starter")
    assert r.status_code != 422, "route bị {template_id} nuốt mất"
