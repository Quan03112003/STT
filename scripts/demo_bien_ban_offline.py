"""Chạy thử luồng BIÊN BẢN end-to-end mà KHÔNG cần DB/R2/RQ — dùng file thật trên đĩa.

Mục đích: kiểm chứng trên dữ liệu thật rằng chuỗi
    transcript .md -> Analyst + FactExtractor (LLM) -> MinutesFieldResolver (Python thuần)
    -> TemplateFieldParser -> chuyen_sang_jinja -> DocumentExporter -> .docx
chạy được với mẫu Word CÓ SẴN của người dùng (mẫu dùng dấu `……`, không có `{{biến}}`).

KHÁC production ở đúng ba chỗ, đều là chỗ thay hạ tầng chứ không thay logic:
  * Không chạy Curator — transcript đầu vào đã là text, và glossary trong `data/` là từ điển
    riêng của dự án P-034; ép nó lên một cuộc họp khác chủ đề sẽ SỬA SAI tên riêng chứ không
    sửa đúng. Đặt `text_cleaned = text_raw`, đúng như đường dự phòng của Curator khi lô hỏng.
  * ORM (`Fact`, `TranscriptSegment`, `SummaryItem`, `TemplateField`) thay bằng dataclass dựng
    tay — `MinutesFieldResolver` vốn thuần tính toán, không giữ `Session` (xem docstring của
    nó), nên đây là cách dùng đã được thiết kế sẵn, không phải lách.
  * Không có HITL #2: mọi trường `needs_review=True` đi thẳng ra file, nên file xuất ra LUÔN
    mang watermark "BẢN NHÁP" — đúng hành vi production khi chưa ai duyệt.

Chạy:
    python scripts/demo_bien_ban_offline.py \
        --transcript D:/provin/text.md \
        --mau        D:/provin/mau-bien-ban-cuoc-hop-hoi-dong-co-dong_1501235454.docx \
        --ra-thu-muc D:/provin
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import uuid
from dataclasses import dataclass, field as dc_field
from difflib import SequenceMatcher
from io import BytesIO
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agents.formatting import Block, Segment, Transcript  # noqa: E402
from src.agents.nodes.analyst import analyze  # noqa: E402
from src.agents.nodes.fact_extractor import extract_facts  # noqa: E402
from src.agents.nodes.placeholder_scanner import PlaceholderScanner  # noqa: E402
from src.db.enums import FactType, TemplateFieldType  # noqa: E402
from src.services.document_exporter import DocumentExporter  # noqa: E402
from src.services.minutes_field_resolver import (  # noqa: E402
    MinutesFieldResolver,
    chuan_hoa_field_key,
    la_truong_danh_sach,
    vai_cua_template_field,
)
from src.services.template_jinja_converter import chuyen_sang_jinja  # noqa: E402

_DONG = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?(SPEAKER_\d+):\s*(.*)$")
_BLOCK_MS = 8 * 60 * 1000
# Dòng trích dẫn trong bản tóm tắt của hệ thống: "02:32<nguyên văn>" (không có SPEAKER_).
_DONG_TRICH = re.compile(r"^(\d{1,2}):(\d{2})(.+)$")
# Nhãn mục ("Chủ trì", "5. Các quyết định") ngắn; dài hơn ngưỡng này là câu văn của thể thức.
_TU_TOI_DA_CUA_NHAN = 8
# Hai fact cùng loại giống nhau từ mức này trở lên thì coi là MỘT ý (so khớp mờ, xem
# `hop_nhat_fact`). 0.72 chọn theo quan sát: đủ chặt để không gộp hai ý khác nhau, đủ lỏng
# để bắt được cùng một ý diễn đạt lệch từ.
_NGUONG_TRUNG_Y = 0.72


DEM_LLM: dict[str, int] = {}


def dem_lời_gọi_llm() -> None:
    """Đếm mọi lời gọi LLM theo tên bước, để so chi phí trước/sau tối ưu bằng SỐ chứ không
    bằng cảm giác. Phải vá TỪNG MODULE: các node dùng `from ... import ainvoke_ket_qua` nên
    đã giữ tham chiếu riêng, vá mỗi `src.services.llm` sẽ không có tác dụng.
    """
    import src.agents.nodes.analyst as m_analyst
    import src.agents.nodes.conclusion_consolidator as m_concl
    import src.agents.nodes.fact_extractor as m_fact
    import src.agents.nodes.template_parser as m_parser

    for module in (m_analyst, m_fact, m_concl, m_parser):
        goc = module.ainvoke_ket_qua

        def bao(*a, goc=goc, **kw):
            ten = str(kw.get("ten", "?")).split("/")[0]
            DEM_LLM[ten] = DEM_LLM.get(ten, 0) + 1
            return goc(*a, **kw)

        module.ainvoke_ket_qua = bao


# --------------------------------------------------------------------------- stub ORM
# Chỉ mang đúng những thuộc tính `MinutesFieldResolver` thật sự đọc. Cố ý KHÔNG kế thừa
# ORM thật: nếu resolver lỡ đụng tới một cột ngoài danh sách này, ta muốn nó nổ ngay ở đây
# chứ không âm thầm đọc giá trị mặc định của SQLAlchemy.
@dataclass
class FactStub:
    type: str
    content: str
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    topic: str = ""


@dataclass
class SegmentStub:
    start_ms: int
    speaker_label: str | None = None
    speaker_person_id: uuid.UUID | None = None
    speaker_user_id: uuid.UUID | None = None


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
class TemplateFieldStub:
    field_key: str
    vai_goi_y: str | None = None
    label: str = ""
    field_type: str = TemplateFieldType.TEXT.value
    hit_index: int | None = None


@dataclass
class KetQuaDemo:
    transcript: Transcript
    fields: list[TemplateFieldStub] = dc_field(default_factory=list)


# --------------------------------------------------------------------------- đọc transcript
def doc_transcript(duong_dan: Path) -> Transcript:
    """`mm:ssSPEAKER_xx: nội dung` -> `Transcript` chia block ~8 phút.

    `end_ms` của mỗi đoạn lấy theo mốc bắt đầu của đoạn KẾ TIẾP: file .md không mang độ dài
    từng câu, và đoán bằng số ký tự sẽ tạo ra mốc thời gian giả trông như thật — thứ nguy
    hiểm hơn là để trống, vì Highlighter sẽ cắt audio theo nó.
    """
    tho: list[tuple[int, str, str]] = []
    for dong in duong_dan.read_text(encoding="utf-8").splitlines():
        khop = _DONG.match(dong.strip())
        if khop is None:
            continue
        gio_hoac_phut, phut_hoac_giay, giay, nhan, noi_dung = khop.groups()
        if giay is None:
            ms = (int(gio_hoac_phut) * 60 + int(phut_hoac_giay)) * 1000
        else:
            ms = (int(gio_hoac_phut) * 3600 + int(phut_hoac_giay) * 60 + int(giay)) * 1000
        if noi_dung.strip():
            tho.append((ms, nhan, noi_dung.strip()))

    if not tho:
        raise SystemExit(f"Không đọc được đoạn nào từ {duong_dan}")

    tong_ms = tho[-1][0] + 30_000
    segments: list[Segment] = []
    for i, (ms, nhan, noi_dung) in enumerate(tho):
        ket = tho[i + 1][0] if i + 1 < len(tho) else tong_ms
        segments.append(
            Segment(
                id=f"S{i + 1}",
                start_ms=ms,
                end_ms=ket,
                text_raw=noi_dung,
                text_cleaned=noi_dung,  # bỏ Curator — xem docstring module
                speaker_label=nhan,
                block_id=f"B{ms // _BLOCK_MS + 1}",
            )
        )

    blocks: list[Block] = []
    for seg in segments:
        if not blocks or blocks[-1].id != seg.block_id:
            so = len(blocks) + 1
            blocks.append(
                Block(
                    id=seg.block_id or f"B{so}",
                    header=f"Phần {so} (từ {seg.start_ms // 60000:02d}:{seg.start_ms // 1000 % 60:02d})",
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )
        blocks[-1].segments.append(seg)
        blocks[-1].end_ms = seg.end_ms

    return Transcript(
        source_type="audio_job",
        source_id=str(uuid.uuid4()),
        title=duong_dan.stem,
        total_duration_sec=tong_ms // 1000,
        blocks=blocks,
    )


def hop_nhat_fact(cac_lan: list[list]) -> tuple[list, list[str]]:
    """Gộp nhiều lần chạy FactExtractor trên CÙNG transcript, lấy hợp (union), khử trùng.

    Vì sao cần: DeepSeek không tất định kể cả `temperature=0`. Đo được trên chính transcript
    này — ba lần chạy cho 1, 2, rồi 0 fact `open_question`, khiến mục "Vấn đề tồn đọng" lúc
    có lúc không. Đó không phải lỗi bộ lọc mà là phương sai của bước trích.

    Lấy HỢP chứ không lấy giao: bỏ sót một vấn đề tồn đọng có thật tệ hơn nhiều so với đưa
    thừa một mục để thư ký gạch đi — cùng lý do `Critic` không xoá item `unsupported` mà chỉ
    hạ điểm tin cậy. Fact chỉ xuất hiện ở MỘT lần chạy thì bị coi là chưa chắc
    (`needs_review=True`) dù lần đó có chấm điểm cao, vì chính sự không lặp lại đã là tín
    hiệu nghi ngờ.

    Khử trùng theo (type, content đã chuẩn hoá) — cùng một ý diễn đạt lệch vài ký tự vẫn lọt,
    hạn chế đã biết; giải pháp đủ tốt vì `_khur_trung_trong_lan` của FactExtractor đã dọn
    phần lớn trùng lặp trong từng lần.
    """
    if len(cac_lan) == 1:
        return cac_lan[0], []

    # Khử trùng bằng SO KHỚP MỜ, không bằng chuỗi chính xác: hai lần trích diễn đạt cùng một ý
    # lệch vài từ ("nhóm 4 thành viên" / "mỗi nhóm tối đa 4 thành viên") là chuyện thường, và
    # so khớp chính xác sẽ đếm chúng thành hai mục khác nhau — đo được: `info` phình từ 24 lên
    # 47 và 42/50 mục bị gắn cần-xác-minh, tức tín hiệu mất sạch ý nghĩa.
    gop: list = []
    lan_xuat_hien: list[int] = []
    for lan in cac_lan:
        for f in lan:
            chuan = " ".join(f.content.lower().split())
            trung = None
            for vi_tri, da_co in enumerate(gop):
                if da_co.type != f.type:
                    continue
                if (
                    SequenceMatcher(None, chuan, " ".join(da_co.content.lower().split())).ratio()
                    >= _NGUONG_TRUNG_Y
                ):
                    trung = vi_tri
                    break
            if trung is None:
                gop.append(f)
                lan_xuat_hien.append(1)
            else:
                lan_xuat_hien[trung] += 1

    chi_mot_lan = 0
    for fact, so_lan in zip(gop, lan_xuat_hien, strict=True):
        if so_lan < len(cac_lan):
            fact.needs_review = True
            chi_mot_lan += 1

    canh_bao = [
        f"hợp nhất {len(cac_lan)} lần trích: {len(gop)} fact, "
        f"{chi_mot_lan} fact không lặp lại ở mọi lần -> đánh dấu cần xác minh"
    ]
    return gop, canh_bao


def phan_tich_mau_khong_llm(docx_bytes: bytes) -> list[TemplateFieldStub]:
    """Đặt tên biến cho từng chỗ điền bằng Python thuần — thay `TemplateFieldParser` (1 lần
    gọi LLM/mẫu).

    Đo được trên mẫu biên bản này: cách này cho ĐÚNG 9/19 trường khớp bộ từ khoá tất định,
    bằng với bản dùng LLM. Hợp lý, vì việc LLM đang làm ở đây thực chất chỉ là bỏ dấu tiếng
    Việt rồi nối bằng `_` — đúng việc `chuan_hoa_field_key` đã làm sẵn.

    Thắng thêm một thứ quan trọng hơn tiền: hàm thuần thì CÙNG mẫu luôn ra CÙNG `field_key`.
    Bản LLM không đảm bảo điều đó — đo được hai lần parse cùng một file cho `trich_yeu` rồi
    `van_de`, `so` rồi `so_van_ban`. Vì `template_fields.field_key` là khoá mà giá trị người
    dùng sửa tay ở HITL #2 bám vào, đổi tên = mất trắng phần đã sửa.
    """
    hits = PlaceholderScanner().quet(docx_bytes)
    ket_qua: list[TemplateFieldStub] = []
    da_dung: dict[str, int] = {}

    for chi_so, hit in enumerate(hits):
        # Nhãn nằm ngay trước chỗ điền trên cùng dòng ("Ngày họp: ……"); dòng chỉ có mỗi dấu
        # chấm thì nhãn là tiêu đề mục ở dòng trên ("5. Các quyết định").
        tho = (hit.context_truoc or "").strip() or (hit.context_dong_truoc or "").strip()
        tho = tho.rstrip(":. ").split(":")[-1].lstrip("0123456789. ")
        key = chuan_hoa_field_key(tho)[:40] or f"truong_{chi_so + 1}"

        so_lan = da_dung.get(key, 0) + 1
        da_dung[key] = so_lan
        if so_lan > 1:  # cùng một nhãn xuất hiện nhiều chỗ trong mẫu
            key = f"{key}_{so_lan}"

        ket_qua.append(
            TemplateFieldStub(
                field_key=key,
                vai_goi_y=None,  # không có LLM thì không có kênh đoán vai -> hết cả lớp lỗi đó
                label=tho[:60],
                field_type=(
                    TemplateFieldType.LIST.value
                    if la_truong_danh_sach(key)
                    or any(t in key for t in ("y_kien", "phat_bieu", "ghi_nhan", "tham_du"))
                    else TemplateFieldType.TEXT.value
                ),
                hit_index=chi_so,
            )
        )
    return ket_qua


def block_can_trich_lai(blocks: list[Block], facts_lan_dau: list) -> list[Block]:
    """Chọn block đáng trích lại, thay vì chạy lại TOÀN BỘ transcript nhiều lần.

    Quan sát dẫn tới cách này: chạy lại 3 lần chỉ để cứu mục "Vấn đề tồn đọng" là trả tiền
    cho cả 4 block trong khi vấn đề nằm ở vài block. Block nào lời thoại có dấu hiệu câu hỏi
    bỏ ngỏ / rủi ro mà lần trích đầu KHÔNG ra `open_question`/`risk` nào thì mới đáng chạy lại
    — đó chính là chỗ FactExtractor hay bỏ sót.

    Heuristic thuần Python, không gọi LLM. Sai sót có thể có: block chỉ chứa câu hỏi tu từ
    ("đúng không?") vẫn bị chọn. Chấp nhận được — chọn thừa thì tốn thêm một lần gọi, chọn
    thiếu thì mất nội dung.
    """
    co_dau_hieu = ("chưa rõ", "chưa biết", "chưa chốt", "hỏi lại", "chưa có", "không biết",
                   "lo ngại", "rủi ro", "vấn đề", "thắc mắc")
    block_da_co: set[str] = set()
    for f in facts_lan_dau:
        if f.type in (FactType.OPEN_QUESTION.value, FactType.RISK.value):
            for ev in f.evidence:
                block_da_co.add(ev.segment_id)

    can: list[Block] = []
    for block in blocks:
        if any(s.id in block_da_co for s in block.segments):
            continue  # đã bắt được vấn đề ở block này rồi
        loi = " ".join(s.text.lower() for s in block.segments)
        if "?" in loi or any(d in loi for d in co_dau_hieu):
            can.append(block)
    return can


# ------------------------------------------------------- ý kiến phát biểu theo người nói
def y_kien_theo_nguoi_noi(
    summary_items: list, segments: list[Segment], ten_nguoi: dict[str, str]
) -> str | None:
    """Mục "Ý kiến phát biểu của từng thành viên" — bắt buộc trong biên bản hành chính VN,
    hiện `MinutesFieldResolver` chưa có vai nào sinh ra nó.

    KHÔNG gọi LLM và KHÔNG đọc lại transcript: mỗi `SummaryItem` đã bắt buộc mang `evidence`
    trỏ tới `segment_id`, mà mỗi segment đã biết ai nói. Vậy "ai nêu ý gì" là một phép JOIN
    có sẵn đáp án — quy ý về NGƯỜI NÓI CỦA ĐOẠN BẰNG CHỨNG ĐẦU TIÊN.

    Giới hạn đã biết, cố ý không che: một đoạn dài chứa cả câu hỏi của học viên lẫn câu trả
    lời của thầy sẽ bị quy hết về một người — diarization cắt theo đoạn, không theo lượt nói.
    Đây là lý do mục này vẫn phải `needs_review=True` chứ không được tự động duyệt.
    """
    nguoi_cua_doan = {s.id: (s.speaker_label or "") for s in segments}
    theo_nguoi: dict[str, list[str]] = {}
    for item in summary_items:
        if not item.evidence:
            continue
        nhan = nguoi_cua_doan.get(item.evidence[0].segment_id, "")
        if not nhan:
            continue
        theo_nguoi.setdefault(nhan, []).append(item.content.strip())

    if not theo_nguoi:
        return None

    thu_tu = [s.speaker_label for s in segments if s.speaker_label]
    dong: list[str] = []
    for nhan in dict.fromkeys(thu_tu):
        y = theo_nguoi.get(nhan or "")
        if not y:
            continue
        dong.append(f"- {ten_nguoi.get(nhan or '', nhan)}:")
        dong.extend(f"  + {noi_dung}" for noi_dung in y)
    return "\n".join(dong) if dong else None


# Trường chỉ nhận ĐÚNG MỘT người/giá trị. Gán cho chúng một vai sinh danh sách là sai bản số,
# không phải sai nội dung — và sai bản số thì nội dung có đúng đến mấy vẫn ra văn bản vô nghĩa
# ("Chủ trì: 6 người"). Đo được ở lần chạy thứ ba.
_TRUONG_DON_TRI = frozenset(
    {"chu_tri", "chu_toa", "thu_ky", "nguoi_ky", "nguoi_lap_bien_ban", "nguoi_chu_tri"}
)
# Vai nào sinh ra nhiều dòng — giữ đồng bộ với `_VAI_DANG_DANH_SACH` của resolver.
_VAI_SINH_DANH_SACH = frozenset(
    {"nguoi_tham_du", "quyet_dinh", "viec_can_lam", "van_de_ton_dong", "noi_dung_thao_luan"}
)


def chan_vai_sai_ban_so(fields: list[TemplateFieldStub]) -> list[str]:
    """Xoá `vai_goi_y` khi LLM gán một vai đa trị cho trường đơn trị. Trả danh sách đã chặn.

    Chỉ đụng tới `vai_goi_y` (kênh LLM đoán), KHÔNG đụng alias tất định — alias là do người
    soạn mẫu chủ động dùng đúng từ khoá nên phải được tôn trọng. Trường bị chặn rơi xuống
    FieldMapper/để trống, tức người dùng thấy ô rỗng và tự điền: đúng nguyên tắc "trống phải
    thấy được", tốt hơn nhiều so với một ô điền sai trông như đúng.
    """
    da_chan: list[str] = []
    for f in fields:
        key = chuan_hoa_field_key(f.field_key)
        if key in _TRUONG_DON_TRI and (f.vai_goi_y or "") in _VAI_SINH_DANH_SACH:
            da_chan.append(f"{f.field_key} (LLM gợi ý vai '{f.vai_goi_y}')")
            f.vai_goi_y = None
    return da_chan


def bo_muc_trong(docx_jinja: bytes, gia_tri: dict[str, str]) -> tuple[bytes, list[str]]:
    """Xoá khỏi MẪU những mục không có dữ liệu, trước khi render. Trả (mẫu đã gọt, mục đã bỏ).

    Nghiệp vụ thư ký: mục nào không có nội dung thì KHÔNG đưa vào biên bản, chứ không để một
    hàng dấu chấm trống. Biên bản là văn bản có hiệu lực — một mục "Các quyết định" bỏ trống
    đọc như "cuộc họp có mục quyết định nhưng chưa ai điền", khác hẳn "cuộc họp này không ra
    quyết định nào".

    KHÔNG mâu thuẫn với nguyên tắc "trống phải thấy được" (doc 18 §2.4): nguyên tắc đó áp cho
    màn HITL #2 — nơi người dùng cần thấy đủ mọi ô để biết cái gì còn thiếu. Đây là bước SAU
    đó, lúc xuất bản đã duyệt. Hai giai đoạn, hai yêu cầu khác nhau; vì vậy hàm này trả về
    danh sách mục đã bỏ để giao diện vẫn báo cáo được, không im lặng.

    Xoá cả tiêu đề mục ngay phía trên (heading) khi tiêu đề đó không chứa biến nào khác —
    để lại "5. Các quyết định" rồi không có gì bên dưới còn khó hiểu hơn là bỏ hẳn.
    """
    from docx import Document

    document = Document(BytesIO(docx_jinja))
    rong = {k for k, v in gia_tri.items() if not (v or "").strip()}
    da_bo: list[str] = []

    doan_list = list(document.paragraphs)
    for vi_tri, doan in enumerate(doan_list):
        bien = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", doan.text))
        if not bien or not bien <= rong:
            continue

        nhan = re.sub(r"\{\{.*?\}\}", "", doan.text).strip(" :.…")
        # Chỗ điền nằm GIỮA một câu văn cố định của thể thức ("Biên bản được lập xong hồi
        # …… cùng ngày, đã đọc lại...") thì chỉ để trống chỗ đó, TUYỆT ĐỐI không xoá cả câu —
        # xoá đi là làm mất một thành phần bắt buộc của biên bản. Chỉ nhãn mục mới được xoá,
        # và nhãn mục thì ngắn.
        if len(nhan.split()) > _TU_TOI_DA_CUA_NHAN:
            continue
        truoc = doan_list[vi_tri - 1] if vi_tri > 0 else None
        if (
            not nhan
            and truoc is not None
            and truoc.style.name.startswith(("Heading", "Đầu đề"))
            and "{{" not in truoc.text
        ):
            nhan = truoc.text.strip()
            truoc._element.getparent().remove(truoc._element)
        elif not nhan and truoc is not None and truoc.runs and truoc.runs[0].bold:
            # khối "Nhãn:" + dòng điền riêng (xem `_khoi_danh_sach` trong mẫu)
            nhan = truoc.text.strip(" :")
            truoc._element.getparent().remove(truoc._element)

        doan._element.getparent().remove(doan._element)
        da_bo.append(nhan or ", ".join(sorted(bien)))

    _danh_so_lai(document)

    out = BytesIO()
    document.save(out)
    return out.getvalue(), da_bo


def _danh_so_lai(document) -> None:
    """Đánh số lại các mục cấp 3 cho liên tục sau khi đã bỏ mục rỗng.

    Bỏ mục 5 và 6 mà giữ nguyên nhãn thì biên bản chạy "1, 2, 3, 4, 7" — không thư ký nào nộp
    một văn bản như vậy. Ghi vào run ĐẦU TIÊN thay vì gán `paragraph.text` (gán cả đoạn sẽ
    xoá sạch định dạng heading của Word).
    """
    so = 0
    for doan in document.paragraphs:
        if not doan.style.name.startswith(("Heading 3", "Đầu đề 3")):
            continue
        khop = re.match(r"^\s*\d+\.\s*(.+)$", doan.text)
        if khop is None or not doan.runs:
            continue
        so += 1
        doan.runs[0].text = f"{so}. {khop.group(1)}"
        for run in doan.runs[1:]:
            run.text = ""


def noi_dung_ghi_nhan(facts: list) -> str | None:
    """Mục "Các nội dung được ghi nhận" — gom `FactType.INFO`.

    Lý do tồn tại: đo được ở lần chạy đầu, 24/25 fact của buổi này là `info`, mà
    `_VAI_THEO_KEY` không có vai nào đọc `info` ⇒ toàn bộ bị bỏ phí. Với họp ra nghị quyết thì
    hợp lý (biên bản chỉ cần quyết định/việc/tồn đọng), nhưng với buổi giải đáp, hội thảo,
    họp thông tin thì `info` CHÍNH LÀ nội dung — không có nó, biên bản rỗng dù cuộc họp có
    thực chất.

    Gom theo `topic` để mục này đọc được như biên bản chứ không phải một danh sách phẳng
    30 gạch đầu dòng.
    """
    theo_chu_de: dict[str, list[str]] = {}
    for f in facts:
        if f.type != FactType.INFO.value:
            continue
        theo_chu_de.setdefault((getattr(f, "topic", "") or "Nội dung khác").strip(), []).append(
            f.content.strip()
        )
    if not theo_chu_de:
        return None
    dong: list[str] = []
    for chu_de, noi_dung in theo_chu_de.items():
        dong.append(f"- {chu_de}:")
        dong.extend(f"  + {nd}" for nd in noi_dung)
    return "\n".join(dong)


def doc_tom_tat_he_thong(duong_dan: Path, segments: list[Segment]) -> tuple[str, list]:
    """Đọc bản tóm tắt CHÍNH THỨC do hệ thống sinh (`tomtat.md`) thay vì gọi lại Analyst.

    Trích dẫn trong file đó neo bằng MỐC THỜI GIAN (`02:32`) chứ không phải mã đoạn, nên phải
    ánh xạ ngược về `segment_id` — nếu không, `y_kien_theo_nguoi_noi` mất đường JOIN. Mốc nào
    không khớp đoạn nào thì BỎ ý đó khỏi mục ý kiến (vẫn giữ trong nội dung thảo luận), đúng
    luật `_validate_evidence` của Analyst: bằng chứng không tra được thì không được tính.
    """
    from src.agents.nodes.analyst import Evidence, SummaryItem as ItemAnalyst

    dau_doan = {s.start_ms // 1000: s.id for s in segments}

    def ma_doan(giay: int) -> str | None:
        for lech in range(0, 90):  # mốc trong tóm tắt là đầu đoạn chứa câu, có thể lệch
            if giay - lech in dau_doan:
                return dau_doan[giay - lech]
        return None

    dong = [d.rstrip() for d in duong_dan.read_text(encoding="utf-8").splitlines()]
    overview = ""
    for d in dong[1:]:
        if d.strip():
            overview = d.strip()
            break

    items: list[ItemAnalyst] = []
    i, chu_de_hien_tai = 0, ""
    while i < len(dong):
        d = dong[i].strip()
        if not d or d.startswith("Tóm tắt của AI") or d == overview:
            i += 1
            continue
        if d == "Đoạn audio nổi bật":
            break
        khop = _DONG_TRICH.match(d)
        if khop is None:  # dòng không có mốc giờ: chủ đề, hoặc nội dung ý
            if not chu_de_hien_tai or d == "AI suy luận":
                chu_de_hien_tai = d if d != "AI suy luận" else chu_de_hien_tai
                i += 1
                continue
            noi_dung, bang_chung = d, []
            j = i + 1
            while j < len(dong) and (k := _DONG_TRICH.match(dong[j].strip())):
                giay = int(k.group(1)) * 60 + int(k.group(2))
                ma = ma_doan(giay)
                if ma:
                    bang_chung.append(Evidence(segment_id=ma, quote=k.group(3).strip()[:400]))
                j += 1
            if bang_chung:
                items.append(
                    ItemAnalyst(topic=chu_de_hien_tai, content=noi_dung, evidence=bang_chung)
                )
            chu_de_hien_tai = ""
            i = j
            continue
        i += 1
    return overview, items


def gop_truong_trung_lap(fields: list[TemplateFieldStub]) -> dict[str, str]:
    """`ten_cong_ty`, `ten_cong_ty_2`... `_5` là CÙNG một giá trị bị `TemplateFieldParser` tách
    thành 5 biến vì chúng xuất hiện 5 chỗ trong mẫu. Trả map biến-phụ -> biến-gốc để chỉ phải
    nhập/điền một lần. Thuần chuỗi, không LLM: hậu tố `_<số>` là do chính parser sinh ra.
    """
    goc_cua: dict[str, str] = {}
    co_san = {f.field_key for f in fields}
    for f in fields:
        khop = re.match(r"^(.*)_(\d+)$", f.field_key)
        if khop and khop.group(1) in co_san:
            goc_cua[f.field_key] = khop.group(1)
    return goc_cua


# --------------------------------------------------------------------------- chạy
async def chay(transcript_path: Path, mau_path: Path, ra_thu_muc: Path, tieu_de: str,
               tom_tat_path: Path | None = None, go_muc_trong: bool = False,
               so_lan_trich: int = 2, dung_qwen: bool = False) -> None:
    transcript = doc_transcript(transcript_path)
    segments, blocks = transcript.segments, transcript.blocks
    print(f"[1/5] Transcript: {len(segments)} đoạn · {len(blocks)} block · "
          f"{transcript.total_duration_sec // 60} phút")

    # Analyst và FactExtractor đọc CÙNG transcript, song song — không ai đọc đầu ra của ai.
    if dung_qwen:
        # Qwen local chỉ thay FactExtractor: Analyst đã có bản tóm tắt đã duyệt (`--tom-tat`),
        # và map-reduce trên context dài là chỗ model 3B yếu nhất — không đáng đo ở bước này.
        from scripts import qwen_local
        import src.agents.nodes.fact_extractor as m_fact
        import src.agents.nodes.conclusion_consolidator as m_concl

        qwen_local.vá_module(m_fact, max_token=2048)
        qwen_local.vá_module(m_concl, max_token=1024)
        print("[2/5] FactExtractor chạy QWEN2.5-3B LOCAL (4-bit, greedy)...")
    else:
        print("[2/5] Analyst + FactExtractor (DeepSeek, song song)...")
    ket_qua = await asyncio.gather(
        analyze(segments, blocks),
        *(extract_facts(segments, blocks) for _ in range(so_lan_trich)),
    )
    (summary, cb_analyst) = ket_qua[0]
    facts, cb_fact = hop_nhat_fact([r[0] for r in ket_qua[1:]])
    for r in ket_qua[1:]:
        cb_fact.extend(r[1])
    if tom_tat_path is not None and tom_tat_path.exists():
        # Bản tóm tắt CHÍNH THỨC của hệ thống thắng bản vừa sinh: nó là thứ người dùng đã
        # đọc và duyệt ở màn tóm tắt. Biên bản mâu thuẫn với màn trước là lỗi nghiệp vụ nặng
        # hơn nhiều so với việc bỏ phí một lần gọi Analyst.
        ov, items = doc_tom_tat_he_thong(tom_tat_path, segments)
        if items:
            print(f"      Dùng bản tóm tắt hệ thống ({tom_tat_path.name}): {len(items)} ý "
                  f"(thay {len(summary.items)} ý vừa sinh)")
            summary.overview = ov or summary.overview
            summary.items = items
    print(f"      Analyst : {len(summary.items)} ý · {len(cb_analyst)} cảnh báo")
    print(f"      Facts   : {len(facts)} mục · {len(cb_fact)} cảnh báo "
          f"({so_lan_trich} lần trích, hợp nhất)")
    for loai in FactType:
        n = sum(1 for f in facts if f.type == loai.value)
        if n:
            duyet = sum(1 for f in facts if f.type == loai.value and not f.needs_review)
            print(f"        - {loai.value:<14} {n:>2}  (qua Critic, không cần review: {duyet})")

    print("[3/5] TemplateFieldParser đọc mẫu Word...")
    mau_bytes = mau_path.read_bytes()
    parsed: list[ParsedField] = await TemplateFieldParser().phan_tich(mau_bytes)
    print(f"      {len(parsed)} chỗ điền nhận ra được")

    fields = [
        TemplateFieldStub(
            field_key=p.field_key,
            vai_goi_y=p.vai_goi_y,
            label=p.label,
            field_type=(
                TemplateFieldType.LIST.value
                if la_truong_danh_sach(p.field_key)
                or any(t in p.field_key for t in ("y_kien", "phat_bieu", "ghi_nhan"))
                else p.field_type
            ),
            hit_index=p.hit_index,
        )
        for p in parsed
    ]

    bi_chan = chan_vai_sai_ban_so(fields)
    for mo_ta in bi_chan:
        print(f"      ! chặn vai sai bản số: {mo_ta} -> để trống cho người dùng điền")

    print("[4/5] MinutesFieldResolver điền (Python thuần, không LLM)...")
    # ĐIỀN HẾT, kể cả fact Critic còn nghi ngờ — khác `fill_document_job` production (lọc
    # `needs_review=False` ở tầng SQL). Lý do đổi: bộ lọc đó làm mục "Việc cần làm"/"Vấn đề
    # tồn đọng" rỗng trong khi dữ liệu CÓ THẬT, và một mục rỗng thì thư ký không biết là
    # "không có gì" hay "có nhưng bị giấu". Thà đưa ra kèm dấu hiệu để người kiểm tra, còn
    # hơn im lặng bỏ. Dấu `[CẦN XÁC MINH]` giữ nguyên trong file để thư ký lọc bằng Ctrl+F
    # và xoá sau khi đã đối chiếu.
    resolver = MinutesFieldResolver(
        job=JobStub(
            title=tieu_de,
            created_at=datetime.now(),
            duration_sec=transcript.total_duration_sec,
            overview=summary.overview,
        ),
        facts=[
            FactStub(
                type=f.type,
                content=(f"[CẦN XÁC MINH] {f.content}" if f.needs_review else f.content),
                topic=f.topic,
                due_date=date.fromisoformat(f.due_date) if f.due_date else None,
            )
            for f in facts
        ],
        segments=[SegmentStub(start_ms=s.start_ms, speaker_label=s.speaker_label) for s in segments],
        summary_items=[
            SummaryItemStub(content=it.content, topic=it.topic, order_index=i)
            for i, it in enumerate(summary.items)
        ],
        ten_nguoi={},
    )
    da_dien, con_lai = resolver.giai_quyet(fields)

    gia_tri = {r.field_key: (r.value or "") for r in da_dien}
    for f in con_lai:  # trường ngoài bộ vai: để TRỐNG có chủ đích, không bịa
        gia_tri.setdefault(f.field_key, "")

    # Vai "ý kiến phát biểu" chưa có trong `_VAI_THEO_KEY` — dựng ở đây để đo xem có đáng đưa
    # vào production không (xem `y_kien_theo_nguoi_noi`).
    ten_nguoi_noi: dict[str, str] = {}
    y_kien = y_kien_theo_nguoi_noi(summary.items, segments, ten_nguoi_noi)
    khoa_y_kien = next(
        (f.field_key for f in fields if "y_kien" in f.field_key or "phat_bieu" in f.field_key),
        None,
    )
    if khoa_y_kien and y_kien:
        gia_tri[khoa_y_kien] = y_kien
        print(f"      + '{khoa_y_kien}' dựng từ evidence->người nói ({y_kien.count(chr(10) + '- ') + 1} người)")

    ghi_nhan = noi_dung_ghi_nhan(
        [
            FactStub(
                type=f.type,
                content=(f"[CẦN XÁC MINH] {f.content}" if f.needs_review else f.content),
                topic=f.topic,
            )
            for f in facts
        ]
    )
    khoa_ghi_nhan = next(
        (f.field_key for f in fields if "ghi_nhan" in f.field_key), None
    )
    if khoa_ghi_nhan and ghi_nhan:
        gia_tri[khoa_ghi_nhan] = ghi_nhan
        print(f"      + '{khoa_ghi_nhan}' gom {sum(1 for f in facts if f.type == FactType.INFO.value)} fact type=info")

    # Một giá trị xuất hiện nhiều chỗ trong mẫu -> parser tách thành nhiều biến; điền một lần.
    for phu, goc in gop_truong_trung_lap(fields).items():
        if gia_tri.get(goc):
            gia_tri[phu] = gia_tri[goc]

    can_xac_minh = sum(1 for f in facts if f.needs_review)
    if can_xac_minh:
        print(f"      {can_xac_minh} mục Critic còn nghi ngờ -> vẫn điền, gắn [CẦN XÁC MINH]")
    print(f"      Điền được {sum(1 for v in gia_tri.values() if v)}/{len(fields)} chỗ")
    vai_theo_khoa = {f.field_key: vai_cua_template_field(f) for f in fields}
    for r in sorted(da_dien, key=lambda x: x.field_key):
        vai = vai_theo_khoa.get(r.field_key)
        trang_thai = "TRỐNG" if not r.value else ("cần soát" if r.needs_review else "tự động")
        from src.services.minutes_field_resolver import vai_cua_field_key
        nguon = "alias" if vai_cua_field_key(r.field_key) else "LLM gợi ý vai"
        print(f"        · {r.field_key:<30} vai={vai.value if vai else '-':<18} "
              f"[{trang_thai}] ({nguon})")
    if con_lai:
        print(f"      {len(con_lai)} trường ngoài bộ vai biên bản (production đẩy sang FieldMapper):")
        for f in con_lai:
            danh_dau = " <- điền bằng vai mới" if f.field_key == khoa_y_kien else ""
            print(f"        · {f.field_key:<30} ({f.label}){danh_dau}")

    print("[5/5] Chuyển mẫu sang Jinja2 rồi xuất .docx...")
    key_theo_hit = {f.hit_index: f.field_key for f in fields if f.hit_index is not None}
    ban_jinja = chuyen_sang_jinja(mau_bytes, key_theo_hit)
    if ban_jinja is None:
        raise SystemExit("Không chuyển được mẫu sang Jinja2 — dừng, KHÔNG xuất file rỗng.")

    # Mặc định GIỮ mục rỗng: biên bản đi kèm HITL #2, thư ký phải nhìn thấy ô trống mới biết
    # còn gì phải điền (doc 18 §2.4). Chỉ gọt khi người dùng chủ động yêu cầu bản đã sạch.
    if go_muc_trong:
        ban_jinja, muc_da_bo = bo_muc_trong(ban_jinja, gia_tri)
        if muc_da_bo:
            print(f"      Bỏ {len(muc_da_bo)} mục không có dữ liệu khỏi biên bản:")
            for m in muc_da_bo:
                print(f"        - {m}")
    else:
        trong = [f.label or f.field_key for f in fields if not gia_tri.get(f.field_key, "").strip()]
        print(f"      Giữ nguyên {len(trong)} chỗ trống để thư ký điền ở HITL #2:")
        for m in trong:
            print(f"        - {m}")

    # Còn trường cần soát -> đóng dấu BẢN NHÁP. Ở demo này luôn đúng vì không có HITL #2.
    con_can_soat = any(r.needs_review for r in da_dien) or bool(con_lai)
    docx = DocumentExporter().xuat_docx(
        ban_jinja,
        gia_tri,
        field_types={f.field_key: f.field_type for f in fields},
        la_ban_nhap=con_can_soat,
    )

    ra_thu_muc.mkdir(parents=True, exist_ok=True)
    dich = ra_thu_muc / "bien-ban-ket-qua.docx"
    try:
        dich.write_bytes(docx)
    except PermissionError:
        # File đang mở trong Word -> ghi bản mới cạnh nó thay vì vứt bỏ cả lần chạy.
        dich = ra_thu_muc / f"bien-ban-ket-qua-{datetime.now():%H%M%S}.docx"
        dich.write_bytes(docx)
        print(f"      (file cũ đang mở trong Word — ghi ra {dich.name})")
    (ra_thu_muc / "bien-ban-mau-jinja.docx").write_bytes(ban_jinja)
    (ra_thu_muc / "bien-ban-du-lieu.json").write_text(
        json.dumps(
            {
                "overview": summary.overview,
                "summary_items": [
                    {"topic": it.topic, "content": it.content,
                     "evidence": [e.model_dump() for e in it.evidence]}
                    for it in summary.items
                ],
                "facts": [f.model_dump() for f in facts],
                "gia_tri_dien": gia_tri,
                "canh_bao": {"analyst": cb_analyst, "fact_extractor": cb_fact},
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"\nXong. {dich}  ({len(docx):,} bytes, watermark BẢN NHÁP: {con_can_soat})")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--transcript", type=Path, required=True)
    p.add_argument("--mau", type=Path, required=True)
    p.add_argument("--ra-thu-muc", type=Path, required=True)
    p.add_argument("--tieu-de", default="Buổi giải đáp thắc mắc chương trình đào tạo")
    p.add_argument("--tom-tat", type=Path, default=None,
                   help="Bản tóm tắt chính thức của hệ thống (.md) — ưu tiên hơn Analyst")
    p.add_argument("--so-lan-trich", type=int, default=2,
                   help="Số lần chạy FactExtractor rồi hợp nhất, giảm phương sai (mặc định 2)")
    p.add_argument("--qwen", action="store_true",
                   help="Chạy FactExtractor bằng Qwen2.5-3B tự host thay DeepSeek")
    p.add_argument("--go-muc-trong", action="store_true",
                   help="Xoá khỏi biên bản các mục không có dữ liệu (mặc định GIỮ cho HITL #2)")
    a = p.parse_args()
    asyncio.run(chay(a.transcript, a.mau, a.ra_thu_muc, a.tieu_de, a.tom_tat, a.go_muc_trong,
                     a.so_lan_trich, a.qwen))


if __name__ == "__main__":
    main()
