"""Qwen2.5-7B-Instruct trên GPU Modal — chia nội dung cuộc họp vào các MỤC của biên bản.

    modal profile activate concainit452005
    modal deploy src/modal/modal_qwen_chia.py
    modal run src/modal/modal_qwen_chia.py          # chạy thử 1 chunk

Workspace `concainit452005` / environment `main` — cùng chỗ với mọi app P-034 khác. Trước đây
mỗi app nằm một workspace riêng (thangg05 / chirio2tien / hung-ai-labs); đã gom về một mối
2026-08-29 để deploy và CI/CD chỉ cần đúng một token.

=== VÌ SAO PHẢI LÊN MODAL ===
Đo được trên máy dev (RTX 2050 4.3GB VRAM, 17GB RAM):
  * Qwen2.5-3B ở 4-bit chạy được nhưng chép nguyên lời thoại vào biên bản, chép cả dòng định
    nghĩa mục từ prompt, và viết sai số tiền 10 lần (800.000 thay vì 8.000.000).
  * Qwen2.5-7B ở 4-bit KHÔNG chạy nổi: 4-bit ~4.7GB đã vượt VRAM, bật CPU offload thì
    segfault vì RAM chỉ còn 3GB.
Nghi vấn còn treo: 3B tệ vì MODEL nhỏ, hay vì LƯỢNG TỬ HOÁ 4-bit? Chỉ FP16 mới trả lời được,
và FP16 7B cần ~15GB VRAM — đó là lý do phải thuê GPU chứ không phải vì tiện.

=== GPU: L4 CHỨ KHÔNG PHẢI T4 ===
7B FP16 chiếm ~15.2GB. T4 có 16GB — vừa khít weights nhưng không còn chỗ cho KV cache của
prompt dài, sẽ OOM giữa chừng. L4 24GB rẻ hơn A10G và dư chỗ.
(Lưu ý: kết luận "L4 tệ hơn T4" từng đo được là cho PhoWhisper/STT, không áp cho LLM.)

=== BAKE MODEL VÀO IMAGE ===
`run_function(_tai_model)` tải 15GB lúc BUILD, không phải lúc chạy. Không làm vậy thì mỗi lần
container lạnh khởi động lại tải lại từ HuggingFace — chậm và tính tiền GPU cho thời gian tải.
"""

from __future__ import annotations

import modal

MODEL = "Qwen/Qwen2.5-7B-Instruct"
GPU = "L4"

# Tập mục ĐÓNG — phải khớp `scripts/chia_noi_dung_qwen.py::_MUC`. Giữ hai nơi cùng một danh
# sách là chấp nhận được vì file này chạy trong container Modal, không import được `src/`.
MUC: dict[str, str] = {
    "quyet_dinh": "điều đã được CHỐT, thống nhất, quyết nghị",
    "viec_can_lam": "việc ai đó phải làm sau cuộc họp",
    "van_de_ton_dong": "câu hỏi chưa được trả lời, việc chưa chốt, rủi ro",
    "noi_dung_thao_luan": "vấn đề được đưa ra bàn bạc, có trao đổi qua lại giữa nhiều người",
    "bo": "chào hỏi, kiểm tra micro, nói chuyện ngoài lề, không có nội dung",
}

# Luật viết cho TỪNG mục + ví dụ, theo khuôn `src/agents/nodes/fact_extractor.py`.
#
# Vì sao phải chi tiết đến mức này: bản prompt đầu (chỉ nói "viết một câu văn phong biên bản")
# cho ra "SPEAKER_02 giải thích rằng chất lượng đầu ra quan trọng hơn số lượng thành viên" —
# tường thuật GIÁN TIẾP, nội dung thật bị nuốt vào cụm "X giải thích rằng". DeepSeek với prompt
# đầy đủ cho ra "Quy định chung là 4 thành viên/nhóm do khóa đông, nhưng nhóm đăng ký có thể
# 3 người" — nêu SỰ VIỆC. Khác biệt nằm ở prompt, không ở model.
#
# ⚠️ KHÔNG ĐƯỢC đặt ví dụ có nội dung thật vào đây. Bản trước dùng ví dụ chủ đề kỹ thuật
# ("Chưa chốt dùng nhà cung cấp CDN nào cho ảnh sản phẩm") và Qwen 7B CHÉP NGUYÊN câu đó vào
# biên bản của một buổi họp tuyển sinh — cùng lớp lỗi đã đo ở 3B, tức 7B cũng không miễn nhiễm.
# Vì vậy chỉ để lại KHUÔN DẠNG với chỗ trống <...>: không có nội dung nào để chép.
LUAT_VIET = """- quyet_dinh: chỉ dùng khi hội nghị THỰC SỰ chốt. Viết: <điều đã chốt> (vì <lý do>).
  KHÔNG thêm chữ "Chốt" vào đầu câu cho những việc chỉ đang được nói tới.
- viec_can_lam: <tên người> sẽ <việc cụ thể>; hạn <ngày> nếu có.
- van_de_ton_dong: <điều chưa giải quyết được>. Không nêu ai hỏi.
- noi_dung_thao_luan: <nội dung đã trao đổi>. KHÔNG mở đầu bằng "Bàn về".
"""

PROMPT = """Dưới đây là một đoạn hội thoại trong cuộc họp tiếng Việt (transcript tự động,
có thể sai chính tả).

{hoi_thoai}

Nhiệm vụ: chia nội dung đoạn hội thoại trên vào các mục của biên bản cuộc họp.

Các mục:
{danh_sach_muc}

CÁCH VIẾT TỪNG MỤC:
{luat_viet}

XỬ LÝ CÂU HỎI (transcript này chủ yếu là hỏi - đáp):
- Câu hỏi ĐÃ được trả lời trong đoạn -> viết thành NỘI DUNG ĐƯỢC GIẢI ĐÁP, đặt vào
  noi_dung_thao_luan. Ví dụ khuôn: "<điều được giải đáp>" chứ KHÔNG phải "<ai> hỏi về <gì>".
- Câu hỏi CHƯA được trả lời trong đoạn -> van_de_ton_dong.
- Tuyệt đối không tạo ý chỉ để ghi lại rằng có người đặt câu hỏi.

SỬA LỖI NHẬN DẠNG:
Transcript do máy chuyển từ giọng nói nên có từ sai. Gặp từ vô nghĩa mà đoán chắc chắn được
là thuật ngữ tiếng Anh phiên âm thì viết lại cho đúng (vd "pờ rô rích"/"pờ rô chếch" ->
project, "đề mô" -> demo, "cát tê ri" -> category, "sờ kiu" -> skill). KHÔNG đoán bừa: không
chắc thì giữ nguyên từ trong transcript.

QUY TẮC BẮT BUỘC:
1. Viết SỰ VIỆC, không viết ai nói. CẤM mở đầu bằng "SPEAKER_01 nói rằng", "Thầy giải thích
   rằng", "Bạn X hỏi về" — hãy nêu thẳng nội dung.
2. Mỗi ý 1 câu (tối đa 2), tự đứng được khi đọc riêng, đủ tên riêng.
   Cấm đại từ mơ hồ: "anh ấy", "cái đó", "vấn đề kia".
3. CHỈ viết những gì thực sự có trong đoạn hội thoại trên. Cấm suy diễn, cấm thêm thông tin.
4. Giữ nguyên con số như trong hội thoại, không làm tròn, không đổi đơn vị.
5. `chu_de`: 2-4 từ đặt tên cho ý, để gom các ý cùng loại lại khi trình bày.
6. Lời chào hỏi, kiểm tra micro, mời phát biểu, điều phối cuộc họp -> KHÔNG tạo ý nào.
7. Không lặp lại cùng một ý hai lần.
8. Phần "CÁCH VIẾT" ở trên chỉ mô tả KHUÔN CÂU. Tuyệt đối không đưa từ ngữ trong đó vào kết
   quả nếu đoạn hội thoại không hề nhắc tới.

Trả về JSON:
{{"y": [{{"muc": "<mã mục>", "chu_de": "<2-4 từ>", "noi_dung": "<một câu nêu sự việc>"}}]}}
Chỉ trả JSON, không giải thích."""


def _tai_model() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(MODEL, allow_patterns=["*.json", "*.safetensors", "*.txt"])


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch==2.5.1", index_url="https://download.pytorch.org/whl/cu121")
    .pip_install("transformers>=4.46.0", "accelerate>=1.0.0", "huggingface_hub>=0.26.0")
    .run_function(_tai_model)
)

app = modal.App("p034-qwen-chia", image=image)


PROMPT_KIEM = """Dưới đây là một đoạn hội thoại trong cuộc họp và các ý đã được rút ra từ nó.

=== HỘI THOẠI ===
{hoi_thoai}

=== CÁC Ý ĐÃ RÚT ===
{danh_sach_y}

Các mục hợp lệ:
{danh_sach_muc}

Nhiệm vụ: rà lại từng ý. Với mỗi ý, trả về:
- "giu": ý đúng nội dung hội thoại VÀ đúng mục -> giữ nguyên.
- "doi": nội dung đúng nhưng SAI MỤC -> nêu mục đúng.
- "bo":  ý không có trong hội thoại, hoặc chỉ ghi lại việc có người đặt câu hỏi, hoặc là lời
         chào hỏi / điều phối cuộc họp.

Trả về JSON: {{"kiem": [{{"i": <số thứ tự ý>, "quyet": "giu|doi|bo", "muc_moi": "<mã mục nếu doi>"}}]}}
Chỉ trả JSON, không giải thích."""


PROMPT_MUC_DICH = """Dưới đây là toàn bộ các ý đã rút ra từ một cuộc họp tiếng Việt.

{danh_sach_y}

Viết mục "Mục đích cuộc họp" cho biên bản: 3-5 câu, nêu cuộc họp này họp để làm gì và bàn
những nhóm vấn đề nào. Văn phong hành chính, khách quan.

CẤM: liệt kê lại từng ý; nêu tên người phát biểu; suy diễn thêm điều không có ở trên.
Chỉ trả về đoạn văn, không tiêu đề, không giải thích."""


PROMPT_Y_KIEN = """Dưới đây là một đoạn hội thoại trong cuộc họp tiếng Việt.

{hoi_thoai}

Nhiệm vụ: ghi lại Ý KIẾN PHÁT BIỂU của từng người, phục vụ mục "Ý kiến phát biểu của từng
thành viên dự họp" trong biên bản.

QUY TẮC:
1. TUYỆT ĐỐI KHÔNG chép nguyên lời nói. Phải VIẾT LẠI thành câu tường thuật hoàn chỉnh, văn
   phong biên bản. Khuôn: "<nêu ý kiến / đề nghị / giải thích> <nội dung>".
   Sai: "Hello Quỳnh." · "Cái email của. Đúng không?" · "Dạ vâng ạ, em có hỏi ok xong nhá."
   Đúng: "Đề nghị gửi thông tin xin nghỉ học qua email của chương trình."
2. BỎ HẲN: lời chào, hỏi thăm sức khoẻ, xác nhận nghe rõ micro, mời người khác phát biểu,
   câu nói dở dang không đủ nghĩa.
3. Mỗi ý kiến 1 câu, tự đứng được khi đọc riêng, không dùng "cái đó", "anh ấy".
4. Dùng đúng nhãn người nói như trong hội thoại (vd SPEAKER_02).
5. Người nào không có ý kiến gì có nội dung thì KHÔNG đưa vào. Đoạn không ai nêu ý kiến gì
   thì trả về danh sách rỗng.

Trả về JSON: {{"y_kien": [{{"nguoi": "<nhãn người nói>", "y_kien": "<một câu>"}}]}}
Chỉ trả JSON, không giải thích."""


@app.cls(gpu=GPU, memory=16384, scaledown_window=300, timeout=1800)
class QwenChia:
    @modal.enter()
    def nap(self) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.tok = AutoTokenizer.from_pretrained(MODEL)
        self.model = AutoModelForCausalLM.from_pretrained(
            MODEL, dtype=torch.float16, device_map="cuda"
        )
        self.model.eval()
        self.danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in MUC.items())

    @modal.method()
    def chia(self, hoi_thoai_list: list[str], max_token: int = 700) -> list[list[dict]]:
        """Nhận N đoạn hội thoại (đã dựng sẵn ở client), trả N danh sách ý.

        Nhận cả lô trong MỘT lời gọi thay vì gọi từng chunk: mỗi lần gọi `.remote()` phải qua
        mạng, và container có thể ngủ giữa chừng rồi phải nạp lại 15GB. Gửi cả cuộc họp một
        lượt thì chỉ trả tiền cho một lần khởi động.
        """
        import json
        import re

        import torch

        ket_qua: list[list[dict]] = []
        for hoi_thoai in hoi_thoai_list:
            prompt = PROMPT.format(
                hoi_thoai=hoi_thoai, danh_sach_muc=self.danh_sach, luat_viet=LUAT_VIET
            )
            vao = self.tok.apply_chat_template(
                [{"role": "user", "content": prompt}],
                add_generation_prompt=True,
                return_tensors="pt",
                return_dict=True,
            ).to(self.model.device)
            so_vao = vao["input_ids"].shape[1]
            with torch.no_grad():
                ra = self.model.generate(
                    **vao,
                    max_new_tokens=max_token,
                    do_sample=False,  # greedy -> cùng input cho cùng output, đo lại được
                    pad_token_id=self.tok.eos_token_id,
                )
            tho = self.tok.decode(ra[0][so_vao:], skip_special_tokens=True)

            khop = re.search(r"\{.*\}", tho, re.DOTALL)
            if khop is None:
                ket_qua.append([])
                continue
            try:
                data = json.loads(khop.group(0))
            except json.JSONDecodeError:
                # Hỏng JSON thì bỏ chunk, KHÔNG đoán — nội dung sai vào biên bản tệ hơn thiếu.
                ket_qua.append([])
                continue

            ys: list[dict] = []
            for item in data.get("y", []) or []:
                if not isinstance(item, dict):
                    continue
                ma = str(item.get("muc", "")).strip().lower()
                noi_dung = str(item.get("noi_dung", "")).strip()
                if ma in MUC and ma != "bo" and noi_dung:
                    ys.append({
                        "muc": ma,
                        "chu_de": str(item.get("chu_de", "")).strip(),
                        "noi_dung": noi_dung,
                    })
            ket_qua.append(ys)
        return ket_qua

    def _sinh(self, prompt: str, max_token: int) -> str:
        """Một lượt sinh greedy. Gom vào đây để 4 method không lặp lại cùng 10 dòng."""
        import torch

        vao = self.tok.apply_chat_template(
            [{"role": "user", "content": prompt}],
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
        ).to(self.model.device)
        so_vao = vao["input_ids"].shape[1]
        with torch.no_grad():
            ra = self.model.generate(
                **vao, max_new_tokens=max_token, do_sample=False, pad_token_id=self.tok.eos_token_id
            )
        return self.tok.decode(ra[0][so_vao:], skip_special_tokens=True)

    @modal.method()
    def muc_dich(self, cac_y: list[str]) -> str:
        """Mục "Mục đích cuộc họp" — MỘT lần gọi trên toàn bộ ý đã chia.

        Không đọc lại transcript: các ý đã chia vốn là bản cô đọng của cả cuộc họp, và cho
        model đọc lại 24.000 ký tự chỉ để viết 4 câu là phí. Đây cũng là lý do phải chạy SAU
        bước chia chứ không song song.
        """
        danh_sach = "\n".join(f"- {y}" for y in cac_y)
        return self._sinh(PROMPT_MUC_DICH.format(danh_sach_y=danh_sach), 400).strip()

    @modal.method()
    def y_kien(self, hoi_thoai_list: list[str]) -> list[list[dict]]:
        """Mục "Ý kiến phát biểu của từng thành viên" — lượt gọi RIÊNG, prompt ngược lại.

        Prompt chia nội dung CẤM nêu ai nói (đó là thứ sửa được văn phong), nên đầu ra của nó
        không mang thông tin người phát biểu. Tách tên từ đó là tách bừa — đã đo được: ra
        "Chương:" (từ "Chương trình kéo dài..."), "Hồ:" (từ "Hồ sơ phải nộp...").
        Muốn có mục này thì phải hỏi lại bằng một prompt hỏi đúng điều đó.
        """
        import json
        import re

        ket_qua: list[list[dict]] = []
        for hoi_thoai in hoi_thoai_list:
            tho = self._sinh(PROMPT_Y_KIEN.format(hoi_thoai=hoi_thoai), 600)
            khop = re.search(r"\{.*\}", tho, re.DOTALL)
            if khop is None:
                ket_qua.append([])
                continue
            try:
                data = json.loads(khop.group(0))
            except json.JSONDecodeError:
                ket_qua.append([])
                continue
            ys = [
                {"nguoi": str(it.get("nguoi", "")).strip(), "y_kien": str(it.get("y_kien", "")).strip()}
                for it in data.get("y_kien", []) or []
                if isinstance(it, dict) and str(it.get("y_kien", "")).strip()
            ]
            ket_qua.append(ys)
        return ket_qua

    @modal.method()
    def chia_va_kiem(self, hoi_thoai_list: list[str], max_token: int = 700) -> list[list[dict]]:
        """Chia rồi RÀ LẠI bằng một lượt gọi thứ hai trên cùng container.

        Tách việc tạo ra khỏi việc kiểm — đúng cách `Critic` tầng 3 của dự án làm với DeepSeek.
        Model đang tạo thì bị cuốn theo mạch sinh văn bản; hỏi lại nó bằng một prompt khác,
        với dữ liệu đã sinh bày ra trước mặt, thì nó nhìn được lỗi mà lúc viết không thấy.

        Chạy trên CÙNG container nên không tốn thêm lần nạp 15GB — chỉ tốn thời gian suy luận.
        """
        import json
        import re

        import torch

        tho_ban_dau = self.chia.local(hoi_thoai_list, max_token)
        ket_qua: list[list[dict]] = []

        for hoi_thoai, ys in zip(hoi_thoai_list, tho_ban_dau, strict=True):
            if not ys:
                ket_qua.append([])
                continue

            danh_sach_y = "\n".join(
                f"{i}. [{y['muc']}] {y['noi_dung']}" for i, y in enumerate(ys)
            )
            prompt = PROMPT_KIEM.format(
                hoi_thoai=hoi_thoai, danh_sach_y=danh_sach_y, danh_sach_muc=self.danh_sach
            )
            vao = self.tok.apply_chat_template(
                [{"role": "user", "content": prompt}],
                add_generation_prompt=True,
                return_tensors="pt",
                return_dict=True,
            ).to(self.model.device)
            so_vao = vao["input_ids"].shape[1]
            with torch.no_grad():
                ra = self.model.generate(
                    **vao, max_new_tokens=400, do_sample=False, pad_token_id=self.tok.eos_token_id
                )
            tho = self.tok.decode(ra[0][so_vao:], skip_special_tokens=True)

            khop = re.search(r"\{.*\}", tho, re.DOTALL)
            if khop is None:
                # Không rà được thì GIỮ NGUYÊN bản đầu, không vứt — lỗi kỹ thuật của bước kiểm
                # không được biến thành mất nội dung.
                ket_qua.append(ys)
                continue
            try:
                phan_quyet = json.loads(khop.group(0)).get("kiem", [])
            except json.JSONDecodeError:
                ket_qua.append(ys)
                continue

            theo_i = {}
            for pq in phan_quyet:
                if isinstance(pq, dict) and isinstance(pq.get("i"), int):
                    theo_i[pq["i"]] = pq

            giu: list[dict] = []
            for i, y in enumerate(ys):
                pq = theo_i.get(i)
                if pq is None:  # không có phán quyết -> giữ, không tự suy diễn
                    giu.append(y)
                    continue
                quyet = str(pq.get("quyet", "giu")).lower()
                if quyet == "bo":
                    continue
                if quyet == "doi":
                    moi = str(pq.get("muc_moi", "")).strip().lower()
                    if moi in MUC and moi != "bo":
                        y = {**y, "muc": moi}
                giu.append(y)
            ket_qua.append(giu)
        return ket_qua


@app.local_entrypoint()
def main() -> None:
    mau = (
        "SPEAKER_01: Em muốn hỏi là nhóm mình tối thiểu bao nhiêu thành viên ạ?\n"
        "SPEAKER_02: Quy định chung ban tổ chức chia bốn thành viên một nhóm vì khóa này đông, "
        "nhưng tụi em đăng ký ba cũng được.\n"
        "SPEAKER_01: Dạ vâng em cảm ơn thầy ạ."
    )
    for ys in QwenChia().chia.remote([mau]):
        for y in ys:
            print(f"[{y['muc']}] {y['noi_dung']}")
