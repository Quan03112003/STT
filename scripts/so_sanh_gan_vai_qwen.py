"""So 3 cách gán VAI cho nhãn mục của biên bản: alias Python · Qwen2.5-1.5B · Qwen2.5-3B.

Bài toán: mẫu `.docx` có mục tên "Các vấn đề được thảo luận và biểu quyết tại cuộc họp" —
mục đó lấy dữ liệu từ đâu? Đây là bước DUY NHẤT còn cần hiểu ngôn ngữ trong luồng điền biên
bản theo mục (`dien_bien_ban_theo_muc.py`); mọi bước còn lại đã tất định.

Vì sao đo bằng nhãn mục chứ không bằng cả biên bản: nhãn mục là đầu vào thật của bước này,
ngắn (2-10 từ), và tập đầu ra là ĐÓNG (11 vai + "không có nguồn"). Đo trên đúng đơn vị công
việc thì con số mới nói lên điều gì đó.

⚠️ Ground truth dưới đây do tôi (Claude) gán trong lúc làm việc với 2 mẫu thật, KHÔNG phải
gold chuẩn của dự án. Dùng để so 3 cách với nhau trên cùng thước đo, không dùng để công bố
độ chính xác tuyệt đối. Muốn có số công bố được thì cần người của dự án gán lại, và gán trên
nhiều mẫu hơn 2.
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.minutes_field_resolver import chuan_hoa_field_key, vai_cua_field_key  # noqa: E402

_KHONG_NGUON = "khong_co_nguon"

# Tập vai ĐÓNG + mô tả nguồn dữ liệu. Mô tả này đi thẳng vào prompt: model không cần đoán
# "quyet_dinh" nghĩa là gì, nó được cho biết vai đó lấy từ `facts.type='decision'`.
_MO_TA_VAI: dict[str, str] = {
    "tieu_de": "tiêu đề/tên cuộc họp",
    "ngay_hop": "ngày diễn ra cuộc họp",
    "thoi_luong": "cuộc họp kéo dài bao lâu",
    "nguoi_tham_du": "DANH SÁCH những người có mặt (nhiều người)",
    "muc_dich": "mục đích, lý do, chương trình của cuộc họp",
    "noi_dung_thao_luan": "các nội dung đã được bàn bạc, trao đổi trong cuộc họp",
    "y_kien_phat_bieu": "ý kiến phát biểu của TỪNG người dự họp",
    "noi_dung_ghi_nhan": "các thông tin, số liệu được ghi nhận lại",
    "quyet_dinh": "những điều đã được CHỐT, quyết nghị, thông qua",
    "viec_can_lam": "công việc được giao cho ai đó làm sau cuộc họp",
    "van_de_ton_dong": "vấn đề còn bỏ ngỏ, chưa giải quyết, rủi ro",
    _KHONG_NGUON: "hệ thống KHÔNG suy ra được từ bản ghi âm (tên đơn vị, số văn bản, "
    "chức vụ, số phiếu biểu quyết, người vắng mặt, chủ trì, thư ký, địa chỉ...)",
}

# (nhãn trong mẫu, vai đúng) — lấy từ 2 mẫu thật đã dùng suốt phiên làm việc.
_BO_THU: list[tuple[str, str]] = [
    # --- mẫu biên bản buổi giải đáp ---
    ("Tiêu đề cuộc họp", "tieu_de"),
    ("Ngày họp", "ngay_hop"),
    ("Thời lượng", "thoi_luong"),
    ("Hình thức tổ chức", _KHONG_NGUON),
    ("Chủ trì", _KHONG_NGUON),
    ("Thư ký", _KHONG_NGUON),
    ("Thành phần tham dự", "nguoi_tham_du"),
    ("Thành viên vắng mặt", _KHONG_NGUON),
    ("Mục đích cuộc họp", "muc_dich"),
    ("Nội dung thảo luận", "noi_dung_thao_luan"),
    ("Ý kiến phát biểu của từng thành viên", "y_kien_phat_bieu"),
    ("Các nội dung được ghi nhận", "noi_dung_ghi_nhan"),
    ("Các quyết định", "quyet_dinh"),
    ("Việc cần làm", "viec_can_lam"),
    ("Vấn đề tồn đọng", "van_de_ton_dong"),
    # --- mẫu biên bản họp hội đồng cổ đông (tải trên mạng) ---
    ("Các thành viên có mặt", "nguoi_tham_du"),
    ("Các thành viên vắng mặt", _KHONG_NGUON),
    ("Mục đích, chương trình và nội dung họp", "muc_dich"),
    ("Các vấn đề được thảo luận và biểu quyết tại cuộc họp", "noi_dung_thao_luan"),
    ("Ý kiến phát biểu của từng thành viên dự họp", "y_kien_phat_bieu"),
    ("Số phiếu tán thành", _KHONG_NGUON),
    ("Số phiếu không tán thành", _KHONG_NGUON),
    ("Các quyết định đã được thông qua", "quyet_dinh"),
    ("Giữ chức vụ", _KHONG_NGUON),
    ("Địa chỉ", _KHONG_NGUON),
    ("Số", _KHONG_NGUON),
    # --- biến thể cách viết thường gặp, không có trong 2 mẫu trên ---
    ("Kết luận cuộc họp", "quyet_dinh"),
    ("Phân công công việc", "viec_can_lam"),
    ("Diễn biến cuộc họp", "noi_dung_thao_luan"),
    ("Những việc chưa thống nhất", "van_de_ton_dong"),
]

_PROMPT = """Bạn phân loại MỤC trong biên bản cuộc họp tiếng Việt.

Cho tên một mục, hãy cho biết mục đó lấy dữ liệu từ nguồn nào trong danh sách sau:
{danh_sach}

QUY TẮC:
- Chỉ trả về ĐÚNG MỘT mã trong danh sách trên, không giải thích, không thêm chữ nào khác.
- Nếu mục cần thông tin mà bản ghi âm cuộc họp không thể có (tên công ty, số văn bản, chức
  vụ, số phiếu biểu quyết, ai vắng mặt, ai chủ trì, ai làm thư ký) thì trả về {khong_nguon}.
- "chủ trì" và "thư ký" là MỘT người cụ thể, KHÔNG phải danh sách người tham dự.

Tên mục: "{nhan}"
Mã nguồn:"""


def _bo_dau(s: str) -> str:
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").lower()


def gan_bang_alias(nhan: str) -> str:
    """Cách hiện tại: tra bộ từ khoá tất định `_VAI_THEO_KEY`, không khớp thì coi như không
    có nguồn (đúng hành vi `MinutesFieldResolver.giai_quyet` — trả trường về cho FieldMapper).
    """
    from scripts.dien_bien_ban_theo_muc import _vai_tu_nhan

    return _vai_tu_nhan(nhan) or _KHONG_NGUON


def gan_bang_qwen(nhan_list: list[str], model_id: str, bit4: bool) -> list[str]:
    """Sinh greedy (`do_sample=False`) để KẾT QUẢ TẤT ĐỊNH — chạy lại phải ra y hệt, nếu
    không thì không so sánh được với nhánh Python.

    Đầu ra bị ép về tập đóng bằng Python sau khi sinh, đúng cách `vai_goi_y_hop_le()` đang
    làm với DeepSeek: model nói gì cũng được, chỉ thứ nằm trong tập đóng mới được nhận.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(model_id)
    kwargs: dict = {"dtype": torch.float16, "device_map": "auto"}
    if bit4:
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4",
        )
    model = AutoModelForCausalLM.from_pretrained(model_id, **kwargs)
    model.eval()

    danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in _MO_TA_VAI.items())
    ket_qua: list[str] = []
    for nhan in nhan_list:
        tin_nhan = [
            {
                "role": "user",
                "content": _PROMPT.format(
                    danh_sach=danh_sach, khong_nguon=_KHONG_NGUON, nhan=nhan
                ),
            }
        ]
        # transformers 5.x trả `BatchEncoding` chứ không phải tensor -> phải `return_dict`
        # rồi bung ra, nếu không `generate()` nổ `AttributeError` ở `inputs_tensor.shape`.
        vao = tok.apply_chat_template(
            tin_nhan, add_generation_prompt=True, return_tensors="pt", return_dict=True
        ).to(model.device)
        so_token_vao = vao["input_ids"].shape[1]
        with torch.no_grad():
            ra = model.generate(
                **vao, max_new_tokens=16, do_sample=False, pad_token_id=tok.eos_token_id
            )
        tho = tok.decode(ra[0][so_token_vao:], skip_special_tokens=True).strip()
        ket_qua.append(_ep_ve_tap_dong(tho))

    del model
    torch.cuda.empty_cache()
    return ket_qua


def _ep_ve_tap_dong(tho: str) -> str:
    """Model trả gì cũng được; chỉ mã nằm trong tập đóng mới được nhận, còn lại là 'bịa'."""
    sach = _bo_dau(tho).strip().strip("\"'`. \n")
    for ma in _MO_TA_VAI:
        if sach == ma or sach.startswith(ma):
            return ma
    for ma in _MO_TA_VAI:  # model hay trả kèm chữ thừa: "vai: quyet_dinh"
        if ma in sach:
            return ma
    return f"(bịa: {tho[:24]})"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--bo-qwen", action="store_true", help="chỉ chạy nhánh alias Python")
    p.add_argument("--bit4", action="store_true", help="nạp 4-bit (GPU nhỏ)")
    a = p.parse_args()

    nhan = [n for n, _ in _BO_THU]
    dung = [v for _, v in _BO_THU]
    cot: dict[str, list[str]] = {"alias": [gan_bang_alias(n) for n in nhan]}

    if not a.bo_qwen:
        for ten, model_id in (
            ("qwen1.5b", "Qwen/Qwen2.5-1.5B-Instruct"),
            ("qwen3b", "Qwen/Qwen2.5-3B-Instruct"),
        ):
            print(f"Đang chạy {ten} ...", flush=True)
            cot[ten] = gan_bang_qwen(nhan, model_id, bit4=a.bit4)

    # Ghép: alias TẤT ĐỊNH thắng, Qwen chỉ được hỏi khi alias không nhận ra nhãn. Đúng thứ tự
    # ưu tiên `vai_cua_template_field` đã chốt sẵn ("alias tất định luôn thắng gợi ý LLM") —
    # ở đây chỉ là thay DeepSeek bằng Qwen tự host ở vế fallback.
    if "qwen3b" in cot:
        cot["alias+3b"] = [
            cot["qwen3b"][i] if cot["alias"][i] == _KHONG_NGUON else cot["alias"][i]
            for i in range(len(nhan))
        ]

    ten_cot = list(cot)
    print(f"\n{'nhãn mục':<46}{'ĐÚNG':<20}" + "".join(f"{t:<20}" for t in ten_cot))
    print("-" * (46 + 20 + 20 * len(ten_cot)))
    for i, n in enumerate(nhan):
        hang = f"{n[:45]:<46}{dung[i]:<20}"
        for t in ten_cot:
            gt = cot[t][i]
            hang += f"{('OK ' if gt == dung[i] else '   ') + gt[:16]:<20}"
        print(hang)

    print()
    for t in ten_cot:
        so_dung = sum(1 for i in range(len(nhan)) if cot[t][i] == dung[i])
        # Đo riêng nhóm "có nguồn": đây mới là nhóm quyết định biên bản có nội dung hay không.
        co_nguon = [i for i in range(len(nhan)) if dung[i] != _KHONG_NGUON]
        dung_cn = sum(1 for i in co_nguon if cot[t][i] == dung[i])
        bia = sum(1 for g in cot[t] if g.startswith("(bịa"))
        print(f"{t:<10} tổng {so_dung}/{len(nhan)} = {so_dung / len(nhan):.3f} | "
              f"nhóm có nguồn {dung_cn}/{len(co_nguon)} = {dung_cn / len(co_nguon):.3f} | "
              f"bịa {bia}")


if __name__ == "__main__":
    main()
