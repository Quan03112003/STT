"""Bộ lọc hậu kỳ cho output `chia-v3` — KHÔNG cần train lại, không tốn GPU.

Sửa đúng 2 lỗi đo được bằng đọc tay trên 10 mục nhãn hiếm/lỗi:
    (A) chữ Hán lẫn vào câu tiếng Việt (2/10 mục)
    (B) câu chào/cảm ơn kết thúc bị gán nhầm quyet_dinh/viec_can_lam (2/10 mục — mẫu lặp lại
        y hệt ở CẢ hai checkpoint chia-v1 và chia-v3, không phải nhiễu)
    (C) lời khuyên chung ("nên", "khuyến khích") bị gán quyet_dinh dù không có ai CHỐT gì
        (2/10 mục — lỗi khác (B), chưa từng được liệt kê thành pattern riêng trước đây)

NGUYÊN TẮC: lỗi kỹ thuật không được biến thành nội dung — mục bị (A) hoặc (B) bắt thì LOẠI
HẲN (đúng luật 6 của prompt: chào hỏi không tạo ý), mục bị (C) bắt thì HẠ xuống
`noi_dung_thao_luan` (nội dung có thể vẫn đúng, chỉ sai bản số/loại).
"""

from __future__ import annotations

import re

_CJK = re.compile(r"[一-鿿]")

_TU_CHAO_TAM_BIET = re.compile(
    r"chúc\s+(tất cả|các (đội|bạn)|mọi người)|"
    r"c[aá]m?\s*ơn\s+(anh|chị|mọi người|.*?tham gia)|"
    r"kết thúc\s+(buổi|cuộc)\s*họp",
    re.IGNORECASE,
)

# quyet_dinh THẬT phải có động từ CHỐT — thiếu các từ này mà chỉ có giọng khuyên thì hạ xuống
# noi_dung_thao_luan. Đo được: "được khuyến khích", "nên đổi đề tài" bị gán quyet_dinh sai.
_DONG_TU_CHOT = re.compile(
    r"đã\s*chốt|đã\s*quyết định|thống nhất|đồng ý|nhất trí|thông qua", re.IGNORECASE
)
_GIONG_KHUYEN = re.compile(r"\bnên\b|khuyến khích|\bcần\b(?!\s*(thiết\s*là))", re.IGNORECASE)


def loc(y: dict) -> dict | None:
    """Trả `None` nếu phải loại hẳn, hoặc dict đã sửa (có thể đổi `muc`)."""
    noi_dung = y.get("noi_dung", "")

    if _CJK.search(noi_dung):
        return None  # (A) — không sửa câu, loại hẳn: model đã lẫn ngôn ngữ thì không tin nội dung

    if y["muc"] in ("quyet_dinh", "viec_can_lam") and _TU_CHAO_TAM_BIET.search(noi_dung):
        return None  # (B)

    if y["muc"] == "quyet_dinh" and not _DONG_TU_CHOT.search(noi_dung) and _GIONG_KHUYEN.search(noi_dung):
        return {**y, "muc": "noi_dung_thao_luan"}  # (C)

    return y


def loc_danh_sach(ds: list[dict]) -> tuple[list[dict], list[dict]]:
    """Trả (giữ lại, đã loại/sửa) — tách riêng để in báo cáo minh bạch."""
    giu, doi = [], []
    for y in ds:
        ket = loc(y)
        if ket is None:
            doi.append({**y, "_hanh_dong": "LOẠI"})
        elif ket != y:
            giu.append(ket)
            doi.append({**y, "_hanh_dong": f"HẠ -> {ket['muc']}"})
        else:
            giu.append(y)
    return giu, doi


# --------------------------------------------------------------------- tự kiểm bằng dữ liệu đã đọc tay
_BO_THU_DA_DOC = [
    # (muc, noi_dung, verdict_dung_tay: "SAI" | "DUNG" | "NGHI")
    ("quyet_dinh", "Các đội được khuyến khích đi vào công khai, vừa làm vừa tương tác cộng đồng, "
     "tìm kiếm người dùng và thay đổi sản phẩm dựa trên đánh giá, phản hồi của người dùng.", "SAI"),
    ("noi_dung_thao_luan", "Đề tài quản lý khách vào chung cư hay khu nhà ở là bình thường, nhưng "
     "cần xác định vai trò của người đóng góp là giữ nhịp và cầu nối, không phải tất cả đều mạnh "
     "về phân析 người dùng.", "SAI"),
    ("quyet_dinh", "Việc xác định người dùng cuối là tiêu chí cực kỳ quan trọng để sản phẩm có ổn "
     "hay không; nếu không xác định được người dùng cuối và không tìm được người thực tế khớp thì "
     "nên đổi đề tài.", "SAI"),
    ("quyet_dinh", "Chúc tất cả các đội tham gia AI thực chiến thành công, chúc tất cả các bạn hoàn "
     "thành sản phẩm và đạt mục tiêu khi tham gia chương trình.", "SAI"),
    ("van_de_ton_dong", "Bạn Hoàng dạo này nằm chậm, có phải do ép quá không, chưa rõ nguyên nhân.", "DUNG"),
    ("noi_dung_thao_luan", "Mùa dịch không thể kéo dài quá dài vì thời gian làm xong theo mô hình vi "
     "mô sẽ hết khi dịch结束.", "SAI"),
    ("viec_can_lam", "Bên NPTX sẽ đẩy nhanh tiến độ dự án theo hướng chuyển hóa thành sát mô hình để "
     "kinh doanh theo kiểu đăng ký tài khoản ai cũng dùng được.", "NGHI"),
    ("van_de_ton_dong", "Chưa rõ cách thức cụ thể để thiết kế pipeline đọc dữ liệu và model routing "
     "hiệu quả cho hệ thống multi-agent.", "DUNG"),
    ("van_de_ton_dong", "Chưa rõ liệu có link đến bài viết của anh trên website goon.vn hay không.", "NGHI"),
    ("viec_can_lam", "SPEAKER_04 cảm ơn anh Duy đã tham gia buổi họp và cám ơn mọi người.", "SAI"),
]


def tu_kiem() -> bool:
    print(f"{'verdict tay':<10}{'lọc quyết định':<14}{'khớp?':<7}nội dung")
    print("-" * 100)
    dung, tong = 0, 0
    for muc, noi_dung, verdict in _BO_THU_DA_DOC:
        y = {"muc": muc, "noi_dung": noi_dung}
        ket = loc(y)
        if ket is None:
            hanh_dong = "LOẠI"
        elif ket["muc"] != muc:
            hanh_dong = f"HẠ->{ket['muc']}"
        else:
            hanh_dong = "GIỮ"

        # Kỳ vọng: SAI -> phải LOẠI hoặc HẠ (không được GIỮ nguyên nhãn hiếm sai);
        #          DUNG -> phải GIỮ; NGHI -> chấp nhận cả hai (không tính đúng/sai).
        if verdict == "SAI":
            khop = hanh_dong != "GIỮ"
        elif verdict == "DUNG":
            khop = hanh_dong == "GIỮ"
        else:
            khop = True  # NGHI không chấm

        if verdict != "NGHI":
            tong += 1
            dung += khop
        print(f"{verdict:<10}{hanh_dong:<14}{'✅' if khop else '❌':<7}{noi_dung[:70]}")

    print(f"\nĐẠT {dung}/{tong} trên tập đã biết SAI/ĐÚNG rõ ràng "
          f"(bỏ qua {sum(1 for *_, v in _BO_THU_DA_DOC if v == 'NGHI')} mục NGHI VẤN)")
    return dung == tong


if __name__ == "__main__":
    dat = tu_kiem()
    print("\n" + ("ĐẠT — áp dụng được." if dat else "CHƯA ĐẠT — cần sửa luật lọc."))
