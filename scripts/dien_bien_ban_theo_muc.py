"""Điền biên bản THEO MỤC bằng Python thuần — không LLM, không Jinja, không dấu `……`.

=== KHÁC GÌ LUỒNG CŨ ===

Luồng cũ hỏi "chỗ nào trong file có dấu chấm để điền": `PlaceholderScanner` tìm `……` ->
`TemplateFieldParser` (LLM) đặt tên biến -> `chuyen_sang_jinja` thay thành `{{key}}` ->
`docxtpl` render. Bốn bước, một lần gọi LLM, và đo được ba lớp lỗi: tên biến đổi giữa hai lần
parse (mất dữ liệu HITL), `is_placeholder` loại nhầm mục 3.400 ký tự, `vai_goi_y` gán "biểu
quyết" cho nội dung thảo luận.

Luồng này hỏi câu đúng hơn: "mẫu này có những MỤC gì". Nhãn mục trong biên bản tiếng Việt
("Nội dung thảo luận", "Các quyết định", "Việc cần làm") vốn đã là bộ từ khoá mà
`_VAI_THEO_KEY` liệt kê sẵn — nên khớp được TẤT ĐỊNH, không cần ai đoán. Dấu `……` trở thành
không bắt buộc: mục để trống hoàn toàn vẫn nhận ra được vì nhãn vẫn còn đó.

=== NEO VỊ TRÍ ===

Bỏ được dấu chấm nhưng KHÔNG bỏ được việc neo vị trí — không biết ghi vào paragraph nào thì
giá trị điền xong bị vứt im lặng (đúng lỗ hổng mà `template_jinja_converter` sinh ra để vá).
Ở đây vị trí là `para_index`, tất định vì đọc thẳng từ file.

Hai kiểu ghi, phân biệt bằng chính hình dạng của mẫu:
  * `inline`  — "Ngày họp: ……"     -> thay phần sau dấu hai chấm, giữ nguyên nhãn in đậm
  * `duoi`    — nhãn/heading một dòng, chỗ điền ở dòng kế -> ghi vào paragraph kế tiếp
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.shared import Pt  # noqa: E402

from src.db.enums import FactType  # noqa: E402
from src.services.minutes_field_resolver import (  # noqa: E402
    FieldRole,
    MinutesFieldResolver,
    chuan_hoa_field_key,
    vai_cua_field_key,
)

# Vai -> một `field_key` đại diện để gọi `MinutesFieldResolver`. Resolver nhận `TemplateField`
# chứ không nhận vai trực tiếp, nên cần khoá trung gian; chọn đúng khoá chính tắc của mỗi vai.
_KHOA_DAI_DIEN: dict[FieldRole, str] = {
    FieldRole.TIEU_DE: "tieu_de_cuoc_hop",
    FieldRole.NGAY_HOP: "ngay_hop",
    FieldRole.THOI_LUONG: "thoi_luong",
    FieldRole.NGUOI_THAM_DU: "ds_nguoi_tham_du",
    FieldRole.QUYET_DINH: "ds_quyet_dinh",
    FieldRole.VIEC_CAN_LAM: "ds_viec_can_lam",
    FieldRole.VAN_DE_TON_DONG: "ds_van_de_ton_dong",
    FieldRole.NOI_DUNG_THAO_LUAN: "noi_dung_thao_luan",
    FieldRole.MUC_DICH: "muc_dich",
}

# Hai mục biên bản hành chính VN mà `_VAI_THEO_KEY` chưa có vai — dựng riêng ở đây, đã đo
# được giá trị ở `demo_bien_ban_offline.py` (mục ý kiến 3.100 ký tự, mục ghi nhận 4.500).
_VAI_Y_KIEN = "y_kien_phat_bieu"
_VAI_GHI_NHAN = "noi_dung_ghi_nhan"

_BI_DANH_THEM: dict[str, str] = {
    "y_kien_phat_bieu": _VAI_Y_KIEN,
    "y_kien_phat_bieu_cua_tung_thanh_vien": _VAI_Y_KIEN,
    "y_kien_phat_bieu_cua_tung_thanh_vien_du_hop": _VAI_Y_KIEN,
    "y_kien_cac_thanh_vien": _VAI_Y_KIEN,
    "cac_y_kien_phat_bieu": _VAI_Y_KIEN,
    "cac_noi_dung_duoc_ghi_nhan": _VAI_GHI_NHAN,
    "noi_dung_ghi_nhan": _VAI_GHI_NHAN,
    "cac_noi_dung_ghi_nhan": _VAI_GHI_NHAN,
    "thong_tin_ghi_nhan": _VAI_GHI_NHAN,
}

_KHOA_DAI_DIEN_TEN = {v.value for v in FieldRole}

_CHI_DAU_CHAM = re.compile(r"^[\s.…_·]*$")
_SO_MUC = re.compile(r"^\s*(?:[IVXivx]+|\d+)\s*[.)]\s*")


def _khoa_para(m: "MucTimDuoc") -> int:
    """Key sắp xếp tách hàm (ràng buộc OOP của dự án: không dùng `lambda`)."""
    return m.para_ghi


@dataclass(frozen=True, slots=True)
class MucTimDuoc:
    """Một mục của mẫu đã nhận ra, kèm chỗ ghi giá trị vào."""

    vai: str
    nhan: str
    para_nhan: int
    para_ghi: int
    kieu: str  # "inline" | "duoi"


def _vai_tu_nhan(nhan: str) -> str | None:
    """Nhãn mục -> tên vai. Alias tất định trước, bí danh bổ sung sau. Không đoán mò."""
    key = chuan_hoa_field_key(_SO_MUC.sub("", nhan).strip())
    if not key:
        return None
    vai = vai_cua_field_key(key)
    if vai is not None:
        return vai.value
    return _BI_DANH_THEM.get(key)


def quet_muc(document: Document, gan_fallback=None) -> list[MucTimDuoc]:
    """Duyệt paragraph, nhận ra mục bằng NHÃN chứ không bằng dấu chấm.

    Ba hình dạng gặp trong mẫu thật:
      1. "Ngày họp: ……"          -> nhãn và chỗ ghi cùng paragraph  (inline)
      2. "Thành phần tham dự:" + dòng dưới là chỗ điền  -> ghi xuống dòng dưới (duoi)
      3. heading "5. Các quyết định" + dòng dưới        -> ghi xuống dòng dưới (duoi)

    Hình dạng 2 và 3 chỉ khác nhau ở style, xử lý chung một nhánh.
    """
    doan = document.paragraphs
    ket_qua: list[MucTimDuoc] = []
    da_dung_para: set[int] = set()
    # Nhãn alias không nhận ra -> để dành, hỏi fallback (Qwen) MỘT LƯỢT ở cuối thay vì hỏi
    # từng cái: nạp model 3GB một lần rồi chạy 15 nhãn rẻ hơn nhiều lần nạp.
    cho_hoi: list[tuple[str, int, int, str]] = []

    for i, p in enumerate(doan):
        text = p.text.strip()
        if not text or _CHI_DAU_CHAM.match(text):
            continue

        # -- hình dạng 1: "Nhãn: <toàn dấu chấm hoặc rỗng>"
        if ":" in text:
            nhan, sau = text.split(":", 1)
            if _CHI_DAU_CHAM.match(sau):
                vai = _vai_tu_nhan(nhan)
                if vai is None and gan_fallback is not None and i not in da_dung_para:
                    ke_tam = i + 1
                    if ke_tam < len(doan) and _CHI_DAU_CHAM.match(doan[ke_tam].text.strip()) and doan[ke_tam].text.strip():
                        cho_hoi.append((nhan.strip(), i, ke_tam, "duoi"))
                        da_dung_para.update({i, ke_tam})
                    else:
                        cho_hoi.append((nhan.strip(), i, i, "inline"))
                        da_dung_para.add(i)
                    continue
                if vai and i not in da_dung_para:
                    # Nhãn đứng một mình mà dòng KẾ TIẾP là chỗ điền -> ưu tiên ghi xuống dưới,
                    # vì giá trị nhiều dòng đặt ngay sau "Nhãn: " sẽ dính dòng đầu vào nhãn.
                    ke = i + 1
                    if ke < len(doan) and _CHI_DAU_CHAM.match(doan[ke].text.strip()) and doan[ke].text.strip():
                        ket_qua.append(MucTimDuoc(vai, nhan.strip(), i, ke, "duoi"))
                        da_dung_para.update({i, ke})
                    else:
                        ket_qua.append(MucTimDuoc(vai, nhan.strip(), i, i, "inline"))
                        da_dung_para.add(i)
                continue

        # -- hình dạng 2 & 3: nhãn/heading một dòng, chỗ điền ở dòng kế
        ke = i + 1
        if ke >= len(doan) or i in da_dung_para:
            continue
        if not _CHI_DAU_CHAM.match(doan[ke].text.strip()):
            continue
        vai = _vai_tu_nhan(text)
        if vai:
            ket_qua.append(MucTimDuoc(vai, text, i, ke, "duoi"))
            da_dung_para.update({i, ke})
        elif gan_fallback is not None:
            cho_hoi.append((text, i, ke, "duoi"))
            da_dung_para.update({i, ke})

    if cho_hoi and gan_fallback is not None:
        print(f"   alias không nhận ra {len(cho_hoi)} nhãn -> hỏi Qwen3B", flush=True)
        for (nhan, pn, pg, kieu), vai_qwen in zip(cho_hoi, gan_fallback([c[0] for c in cho_hoi]), strict=True):
            # Vai Qwen bịa hoặc "không có nguồn" đều bị bỏ — mục để trống cho thư ký, đúng
            # nguyên tắc `vai_goi_y_hop_le`: chỉ nhận thứ nằm trong tập đóng.
            if vai_qwen in _KHOA_DAI_DIEN_TEN or vai_qwen in (_VAI_Y_KIEN, _VAI_GHI_NHAN):
                ket_qua.append(MucTimDuoc(vai_qwen, nhan, pn, pg, kieu))
                print(f"      + {nhan[:44]:<46} -> {vai_qwen}")
            else:
                print(f"      - {nhan[:44]:<46} -> (bỏ: {vai_qwen})")

    return ket_qua


def ghi_gia_tri(document: Document, muc: MucTimDuoc, gia_tri: str) -> None:
    """Ghi giá trị vào đúng paragraph, giữ định dạng nhãn.

    Nhiều dòng thì dùng `add_break()` (ra `<w:br/>` trong Word) chứ KHÔNG chèn paragraph mới:
    chèn paragraph làm lệch mọi `para_index` đã quét, biến vị trí tất định thành vị trí phải
    tính lại — đúng thứ mà cả module này sinh ra để tránh. Ký tự xuống dòng thô thì Word nuốt
    mất, nên cũng không dùng được.
    """
    dong = [d.rstrip() for d in gia_tri.splitlines() if d.strip()]
    if not dong:
        return

    p = document.paragraphs[muc.para_ghi]

    if muc.kieu == "inline":
        # Giữ nhãn ("Ngày họp: "), xoá phần dấu chấm sau dấu hai chấm.
        da_cat = False
        for run in p.runs:
            if not da_cat and ":" in run.text:
                run.text = run.text[: run.text.index(":") + 1] + " "
                da_cat = True
            elif da_cat:
                run.text = ""
    else:
        for run in p.runs:
            run.text = ""

    dau = p.add_run(dong[0])
    for them in dong[1:]:
        dau.add_break()
        dau = p.add_run(them)


# --------------------------------------------------------------------- dữ liệu
@dataclass
class FactStub:
    type: str
    content: str
    topic: str = ""
    owner_user_id: None = None
    due_date: date | None = None


@dataclass
class SegmentStub:
    start_ms: int
    speaker_label: str | None = None
    speaker_person_id: None = None
    speaker_user_id: None = None


@dataclass
class SummaryItemStub:
    content: str
    topic: str | None = None
    order_index: int = 0


@dataclass
class JobStub:
    title: str
    created_at: datetime | None
    duration_sec: int | None
    overview: str | None


@dataclass
class TruongStub:
    field_key: str
    vai_goi_y: None = None


def nap_du_lieu(duong_dan: Path, tieu_de: str) -> tuple[MinutesFieldResolver, dict[str, str]]:
    """Nạp lại kết quả pipeline đã chạy (`bien-ban-du-lieu.json`) — KHÔNG gọi lại LLM.

    Bước sinh dữ liệu (Analyst/FactExtractor) và bước điền vào mẫu là hai việc tách rời: cùng
    một cuộc họp có thể xuất ra nhiều mẫu biên bản khác nhau mà không phải trích lại lần nào.
    """
    d = json.loads(duong_dan.read_text(encoding="utf-8"))
    facts = [
        FactStub(
            type=f["type"],
            content=(f"[CẦN XÁC MINH] {f['content']}" if f.get("needs_review") else f["content"]),
            topic=f.get("topic") or "",
            due_date=date.fromisoformat(f["due_date"]) if f.get("due_date") else None,
        )
        for f in d["facts"]
    ]
    items = [
        SummaryItemStub(content=it["content"], topic=it.get("topic"), order_index=i)
        for i, it in enumerate(d["summary_items"])
    ]
    # Người nói lấy từ evidence của summary_items (JSON không lưu lại transcript).
    nhan_theo_doan: dict[str, str] = {}
    for it in d["summary_items"]:
        for ev in it.get("evidence", []):
            nhan_theo_doan.setdefault(ev["segment_id"], "")

    resolver = MinutesFieldResolver(
        job=JobStub(
            title=tieu_de,
            created_at=datetime.now(),
            duration_sec=d.get("duration_sec") or 1800,
            overview=d.get("overview"),
        ),
        facts=facts,
        segments=[],
        summary_items=items,
        ten_nguoi={},
    )

    # Hai vai ngoài resolver, tính thẳng ở đây.
    rieng: dict[str, str] = {}
    theo_chu_de: dict[str, list[str]] = {}
    for f in facts:
        if f.type == FactType.INFO.value:
            theo_chu_de.setdefault(f.topic or "Nội dung khác", []).append(f.content)
    if theo_chu_de:
        dong: list[str] = []
        for chu_de, nd in theo_chu_de.items():
            dong.append(f"{chu_de}:")
            dong.extend(f"   - {x}" for x in nd)
        rieng[_VAI_GHI_NHAN] = "\n".join(dong)

    theo_nguoi = d.get("y_kien_theo_nguoi") or {}
    if theo_nguoi:
        dong = []
        for ten, ys in theo_nguoi.items():
            dong.append(f"{ten}:")
            dong.extend(f"   - {y}" for y in ys)
        rieng[_VAI_Y_KIEN] = "\n".join(dong)
    elif d["gia_tri_dien"].get("y_kien_phat_bieu"):
        rieng[_VAI_Y_KIEN] = d["gia_tri_dien"]["y_kien_phat_bieu"]

    return resolver, rieng


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--mau", type=Path, required=True)
    p.add_argument("--du-lieu", type=Path, required=True)
    p.add_argument("--ra", type=Path, required=True)
    p.add_argument("--qwen", action="store_true",
                   help="Hỏi Qwen2.5-3B cho nhãn mục mà alias không nhận ra")
    p.add_argument("--tieu-de", default="Buổi giải đáp thắc mắc chương trình đào tạo thực chiến")
    a = p.parse_args()

    fallback = None
    if a.qwen:
        from scripts.so_sanh_gan_vai_qwen import gan_bang_qwen

        def fallback(nhan_list: list[str]) -> list[str]:
            return gan_bang_qwen(nhan_list, "Qwen/Qwen2.5-3B-Instruct", bit4=True)

    document = Document(str(a.mau))
    muc = quet_muc(document, gan_fallback=fallback)
    print(f"Quét mẫu: nhận ra {len(muc)} mục (0 lần gọi LLM)\n")

    resolver, rieng = nap_du_lieu(a.du_lieu, a.tieu_de)

    print(f"{'nhãn trong mẫu':<40}{'vai':<22}{'kiểu':<8}{'para':<7}kết quả")
    print("-" * 96)
    dien, trong = 0, 0
    for m in sorted(muc, key=_khoa_para):
        if m.vai in rieng:
            gia_tri = rieng[m.vai]
        else:
            vai = FieldRole(m.vai)
            kq, _ = resolver.giai_quyet([TruongStub(field_key=_KHOA_DAI_DIEN[vai])])
            gia_tri = kq[0].value or "" if kq else ""
        if gia_tri:
            ghi_gia_tri(document, m, gia_tri)
            dien += 1
            trang_thai = f"{len(gia_tri):,} ký tự"
        else:
            trong += 1
            trang_thai = "TRỐNG (thư ký điền)"
        print(f"{m.nhan[:39]:<40}{m.vai:<22}{m.kieu:<8}P{m.para_ghi:<6}{trang_thai}")

    a.ra.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(a.ra))
    print(f"\nĐiền {dien} mục, {trong} mục trống.\n-> {a.ra}")


if __name__ == "__main__":
    main()
