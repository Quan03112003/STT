"""Bộ từ vựng hotword theo ngữ cảnh cuộc họp.

# ⚠️ TRẠNG THÁI: KHÔNG dùng tự động trong production

Module này ĐÃ ĐƯỢC THỬ nối vào `resolve_meeting_hotwords` để tự lấp phần ngân sách token
còn thừa, và **kết quả tệ hơn**: WER 7,00% → 7,29% (đo qua `.tmp/verify_production.py`,
tệ đi ở 6/9 file).

Nguyên nhân — kiểm chứng bằng cách đối chiếu hotword được bơm với ground truth:
**11/12 từ vựng nền không hề xuất hiện trong nội dung cuộc họp.** Hotword là *gợi ý có
trọng số*, không phải từ điển tra cứu; bơm từ không liên quan chỉ làm loãng tín hiệu của
vài hotword thật sự đúng. Nhiều hơn ≠ tốt hơn.

Giữ lại module vì hai phần vẫn có giá trị:

1. **Trần token thật của hotword** (mục "Ràng buộc kỹ thuật" bên dưới) — đo từ mã nguồn
   faster-whisper, dùng được cho mọi hướng liên quan tới hotword.
2. **Bộ từ vựng theo ngữ cảnh** — dùng cho luồng NGƯỜI DÙNG TỰ CHỌN trước cuộc họp
   (chọn mảng "kỹ thuật"/"kinh doanh"..., hoặc gõ thêm tên dự án nội bộ). Ở đó từ vựng
   được chọn vì *thật sự liên quan tới cuộc họp sắp diễn ra*, khác hẳn bơm tự động.

# Vấn đề ban đầu định giải

Hotword hiện được suy từ `_probe_context`: giải mã 30 giây ĐẦU của file rồi dò lexicon.
Cách đó có hai lỗ hổng với cuộc họp thật:

1. **Chỉ thấy 30 giây đầu.** Cuộc họp thường mở đầu bằng chào hỏi, điểm danh, chỉnh
   micro — đúng đoạn KHÔNG chứa thuật ngữ chuyên môn. Thực thể quan trọng xuất hiện ở
   giữa thì không bao giờ được chọn.
2. **Corpus nghiêng về hành chính nhà nước** (`phát triển kinh tế`, `Ủy ban nhân dân`,
   `nông thôn mới`...). Họp doanh nghiệp/kỹ thuật/sản phẩm gần như không khớp gì.

# Cách tiếp cận

Bộ dưới đây là **từ vựng nền của tiếng Việt công sở** — thứ xuất hiện ở hầu hết cuộc họp
bất kể ngành, nên đưa vào luôn thay vì chờ dò được. Chúng bổ trợ (không thay thế) hotword
động từ probe.

# Ràng buộc kỹ thuật (đo thật, không ước lượng)

`WhisperModel.get_prompt` cắt hotwords ở `max_length // 2 - 1` = **223 token**
(`max_length` của Whisper là 448). Đo bằng tokenizer thật:

  - cấu hình cũ (~6 hotword, 89 ký tự) → **39 token** — mới dùng 17% ngân sách
  - ~20 hotword (226 ký tự)            → **80 token** — vẫn an toàn
  - 40 hotword (668 ký tự)             → **282 token** — VƯỢT TRẦN, bị cắt cụt

Vì vậy trần đặt ở mức thận trọng: hotword nền chiếm một phần, phần còn lại nhường cho
thực thể động (tên riêng của chính cuộc họp đó) vì chúng mới là thứ model không đoán được.

# Vì sao KHÔNG nhồi thật nhiều hotword

Hotword là "gợi ý", không phải "ép buộc". Nhồi quá nhiều làm loãng tín hiệu và có thể
khiến model chèn từ không được nói. Ưu tiên: thực thể riêng của cuộc họp > thuật ngữ
ngành > từ công sở chung.
"""

from __future__ import annotations

from functools import lru_cache

# Trần token cho TOÀN BỘ chuỗi hotwords (nền + động). Đặt dưới 223 khá nhiều để chừa
# chỗ cho tên riêng dài và tránh mọi rủi ro bị cắt giữa chừng.
HOTWORD_TOKEN_BUDGET = 150

# Token/ký tự — đo trên chính tokenizer Whisper với nhiều kiểu chuỗi hotword:
#   "deploy, server, database, API"        -> 0,312  (từ tiếng Anh, rẻ token nhất)
#   "biên bản cuộc họp, chủ trì, thư ký"   -> 0,519
#   "Thành phố Hồ Chí Minh, Ủy ban nhân dân" -> 0,541
#   "CEO, CFO, CTO, FDI, GDP, ROI, VAT"    -> 0,606  (viết tắt ĐẮT nhất)
# Lấy mức XẤU NHẤT làm hệ số: ước lượng phải luôn ĐOÁN THỪA, vì đoán thiếu nghĩa là
# hotword bị cắt cụt giữa chừng mà không có cảnh báo nào.
_TOKEN_PER_CHAR = 0.62


def uoc_luong_token(text: str) -> int:
    """Ước lượng số token của chuỗi hotwords (cố ý ĐOÁN THỪA cho an toàn)."""
    return int(len(text) * _TOKEN_PER_CHAR) + 1


# --- Từ vựng nền, nhóm theo ngữ cảnh -------------------------------------------------
# Nguyên tắc chọn: (1) xuất hiện ở nhiều ngành, (2) model hay nghe sai hoặc viết sai,
# (3) là danh từ/cụm danh từ cụ thể — KHÔNG lấy từ chung chung ("vấn đề", "thực hiện")
# vì chúng không giúp model phân biệt gì.

# Điều hành cuộc họp — gần như họp nào cũng có
DIEU_HANH = (
    "biên bản cuộc họp",
    "chủ trì",
    "thư ký",
    "thành phần tham dự",
    "nội dung cuộc họp",
    "kết luận cuộc họp",
    "ý kiến phát biểu",
    "biểu quyết",
    "thống nhất",
    "phân công nhiệm vụ",
    "tiến độ thực hiện",
    "báo cáo kết quả",
)

# Doanh nghiệp / tài chính
DOANH_NGHIEP = (
    "doanh thu",
    "lợi nhuận",
    "chi phí",
    "ngân sách",
    "hợp đồng",
    "nghiệm thu",
    "bàn giao",
    "thanh toán",
    "công nợ",
    "báo cáo tài chính",
    "kế hoạch kinh doanh",
    "khách hàng",
    "đối tác",
    "cổ đông",
    "hội đồng quản trị",
)

# Kỹ thuật / phần mềm — nhóm model hay nghe sai nhất vì là tiếng Anh chêm
KY_THUAT = (
    "deploy",
    "server",
    "database",
    "API",
    "backend",
    "frontend",
    "release",
    "bug",
    "test case",
    "source code",
    "hệ thống",
    "tính năng",
    "phiên bản",
    "môi trường production",
)

# Quản trị dự án — tiếng Anh chêm rất phổ biến trong họp Việt
DU_AN = (
    "KPI",
    "OKR",
    "deadline",
    "sprint",
    "milestone",
    "roadmap",
    "timeline",
    "checklist",
    "rủi ro",
    "phạm vi công việc",
    "đầu mục công việc",
    "người phụ trách",
)

# Hành chính nhà nước — giữ lại vì corpus ViMD nghiêng về mảng này
HANH_CHINH = (
    "nghị quyết",
    "quyết định",
    "công văn",
    "tờ trình",
    "Ủy ban nhân dân",
    "Hội đồng nhân dân",
    "Sở Kế hoạch và Đầu tư",
    "ngân sách nhà nước",
    "đầu tư công",
)

# Viết tắt kinh tế/kỹ thuật model hay đọc rời thành âm tiếng Việt
# ("FDI" -> "ép đi ai"). Đưa vào hotword để model giữ nguyên dạng viết tắt.
VIET_TAT = (
    "CEO",
    "CFO",
    "CTO",
    "FDI",
    "GDP",
    "ROI",
    "VAT",
    "TNHH",
    "HĐQT",
    "IT",
    "HR",
    "AI",
)

NGU_CANH: dict[str, tuple[str, ...]] = {
    "dieu_hanh": DIEU_HANH,
    "doanh_nghiep": DOANH_NGHIEP,
    "ky_thuat": KY_THUAT,
    "du_an": DU_AN,
    "hanh_chinh": HANH_CHINH,
    "viet_tat": VIET_TAT,
}

# Từ khoá dò ngữ cảnh từ probe text. Cố ý dùng từ RẤT đặc trưng cho từng mảng để
# không kích hoạt nhầm — thà không nhận ra ngữ cảnh còn hơn nhồi sai từ vựng.
_DAU_HIEU: dict[str, tuple[str, ...]] = {
    "doanh_nghiep": (
        "doanh thu", "lợi nhuận", "khách hàng", "hợp đồng", "kinh doanh",
        "bán hàng", "thị trường", "chi phí", "đầu tư", "cổ đông",
    ),
    "ky_thuat": (
        "hệ thống", "phần mềm", "server", "code", "deploy", "database",
        "lập trình", "kỹ thuật", "ứng dụng", "dữ liệu", "tính năng",
    ),
    "du_an": (
        "dự án", "tiến độ", "deadline", "sprint", "kế hoạch", "phân công",
        "triển khai", "nghiệm thu", "bàn giao",
    ),
    "hanh_chinh": (
        "nghị quyết", "ủy ban", "quyết định", "công văn", "nhà nước",
        "sở", "huyện", "tỉnh", "phường", "xã",
    ),
}


def _chuan_hoa(text: str) -> str:
    return " ".join((text or "").lower().split())


@lru_cache(maxsize=32)
def _dau_hieu_da_chuan_hoa() -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple(
        (nhom, tuple(_chuan_hoa(t) for t in tu_khoa))
        for nhom, tu_khoa in _DAU_HIEU.items()
    )


def nhan_dien_ngu_canh(context_text: str) -> list[str]:
    """Đoán cuộc họp thuộc mảng nào, dựa trên số từ khoá đặc trưng khớp được.

    Trả về danh sách nhóm, nhóm khớp nhiều nhất đứng trước. Luôn có `dieu_hanh` và
    `viet_tat` vì hai nhóm này đúng với mọi cuộc họp.
    """
    van_ban = _chuan_hoa(context_text)
    if not van_ban:
        return ["dieu_hanh", "viet_tat"]

    diem: list[tuple[int, str]] = []
    for nhom, tu_khoa in _dau_hieu_da_chuan_hoa():
        so_khop = sum(1 for t in tu_khoa if t and t in van_ban)
        if so_khop:
            diem.append((so_khop, nhom))
    diem.sort(reverse=True)

    ket_qua = ["dieu_hanh"]
    ket_qua.extend(nhom for _, nhom in diem)
    ket_qua.append("viet_tat")
    # Giữ thứ tự, bỏ trùng.
    return list(dict.fromkeys(ket_qua))


def hotword_nen(
    context_text: str = "",
    *,
    token_budget: int = HOTWORD_TOKEN_BUDGET,
) -> list[str]:
    """Sinh bộ hotword nền phù hợp ngữ cảnh, nằm trong ngân sách token.

    Lấy luân phiên từng nhóm (round-robin) thay vì đổ hết nhóm đầu: cuộc họp thật
    hiếm khi thuần một mảng, nên trải đều cho độ phủ tốt hơn.
    """
    nhom_chon = nhan_dien_ngu_canh(context_text)
    hang_doi = [list(NGU_CANH.get(n, ())) for n in nhom_chon]

    ket_qua: list[str] = []
    da_co: set[str] = set()
    do_dai = 0
    con_hang = True
    while con_hang:
        con_hang = False
        for hang in hang_doi:
            if not hang:
                continue
            con_hang = True
            tu = hang.pop(0)
            khoa = tu.lower()
            if khoa in da_co:
                continue
            them = len(tu) + (2 if ket_qua else 0)  # +2 cho dấu ", "
            if int((do_dai + them) * _TOKEN_PER_CHAR) + 1 > token_budget:
                return ket_qua
            ket_qua.append(tu)
            da_co.add(khoa)
            do_dai += them
    return ket_qua
