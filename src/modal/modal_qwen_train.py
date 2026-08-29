"""LoRA fine-tune Qwen2.5-3B-Instruct trên nhãn DeepSeek (distillation) — GPU Modal A100.

    modal profile activate concainit452005
    modal deploy src/modal/modal_qwen_train.py

Hai hàm tách biệt trên cùng Volume (`p034-qwen-lora`), để so sánh 3B-gốc và 3B-đã-tune trên
CÙNG một base model đã nạp sẵn, không phải nạp lại giữa hai lần gọi:
  * `train`            — LoRA fine-tune, lưu adapter vào Volume
  * `sinh_voi_adapter`  — chạy task "chia", có thể bật/tắt adapter bằng cờ

VÌ SAO 3B CHỨ KHÔNG PHẢI 7B: nếu 3B sau fine-tune đạt gần bằng 7B chạy prompt thuần, đó là
thắng kép — chi phí Modal giảm ~một nửa, cold start nhanh hơn. Train 7B chỉ tốt hơn chính nó
một chút, không đổi được bài toán chi phí đã đo (~$0,07/cuộc họp).

VÌ SAO CHECKPOINT LORA, KHÔNG FULL FINE-TUNE: 147 mẫu train là rất nhỏ. Full fine-tune trên
tập nhỏ như vậy sẽ overfit ngay và phá vỡ năng lực gốc của model. LoRA (rank thấp) giữ nguyên
trọng số gốc, chỉ học một delta nhỏ — ít rủi ro hơn nhiều với dữ liệu ít.
"""

from __future__ import annotations

import modal

MODEL = "Qwen/Qwen2.5-3B-Instruct"
GPU = "A100"
ADAPTER_DIR = "/adapters/chia-v1"

# Copy nguyên văn từ `modal_qwen_chia.py` — KHÔNG import: container Modal không có `src/`,
# đúng lý do file đó đã ghi trong comment của chính nó.
MUC: dict[str, str] = {
    "quyet_dinh": "điều đã được CHỐT, thống nhất, quyết nghị",
    "viec_can_lam": "việc ai đó phải làm sau cuộc họp",
    "van_de_ton_dong": "câu hỏi chưa được trả lời, việc chưa chốt, rủi ro",
    "noi_dung_thao_luan": "vấn đề được đưa ra bàn bạc, có trao đổi qua lại giữa nhiều người",
    "bo": "chào hỏi, kiểm tra micro, nói chuyện ngoài lề, không có nội dung",
}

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

XỬ LÝ CÂU HỎI:
- Câu hỏi ĐÃ được trả lời trong đoạn -> viết thành NỘI DUNG ĐƯỢC GIẢI ĐÁP, đặt vào
  noi_dung_thao_luan. Ví dụ khuôn: "<điều được giải đáp>" chứ KHÔNG phải "<ai> hỏi về <gì>".
- Câu hỏi CHƯA được trả lời trong đoạn -> van_de_ton_dong.
- Tuyệt đối không tạo ý chỉ để ghi lại rằng có người đặt câu hỏi.

SỬA LỖI NHẬN DẠNG:
Transcript do máy chuyển từ giọng nói nên có từ sai. Gặp từ vô nghĩa mà đoán chắc chắn được
là thuật ngữ tiếng Anh phiên âm thì viết lại cho đúng. KHÔNG đoán bừa: không chắc thì giữ
nguyên từ trong transcript.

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

volume = modal.Volume.from_name("p034-qwen-lora", create_if_missing=True)


def _tai_model() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(MODEL, allow_patterns=["*.json", "*.safetensors", "*.txt"])


image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch==2.5.1", index_url="https://download.pytorch.org/whl/cu121")
    .pip_install(
        "transformers>=4.46.0", "accelerate>=1.0.0", "peft>=0.13.0",
        "huggingface_hub>=0.26.0", "bitsandbytes>=0.44.0",
    )
    .run_function(_tai_model)
)

app = modal.App("p034-qwen-train", image=image)


@app.function(gpu=GPU, memory=32768, timeout=3600, volumes={"/adapters": volume})
def train(mau_train: list[dict], so_epoch: int = 4, lr: float = 2e-4, ten_adapter: str = "chia-v1") -> dict:
    """`mau_train`: [{"prompt": str, "completion": str}, ...] — xem `xay_du_lieu_train.py`.

    Loss chỉ tính trên phần COMPLETION, che (-100) phần prompt — cách chuẩn của instruction
    tuning: model không cần học lại cách "đọc" prompt, chỉ cần học cách trả lời đúng hơn.
    """
    import time

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    thu_muc = f"/adapters/{ten_adapter}"
    tok = AutoTokenizer.from_pretrained(MODEL)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    model = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16, device_map="cuda")
    lora_cfg = LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    # OOM trên A100 40GB đã đo được khi tăng 147->227 mẫu: HF `ForCausalLMLoss` ép logits lên
    # fp32 trước khi tính loss (seq_len x vocab_size x 4 byte — với vocab Qwen ~152k và mẫu
    # dài, một ví dụ có thể chiếm cả GB), cộng dồn qua nhiều bước không giải phóng gây phân
    # mảnh bộ nhớ. Gradient checkpointing đổi thời gian lấy bộ nhớ — không lưu activation
    # trung gian, tính lại lúc backward — giảm mạnh đỉnh bộ nhớ. `enable_input_require_grads`
    # là yêu cầu bắt buộc của PEFT khi dùng gradient checkpointing (nếu không, gradient không
    # chảy được qua các layer gốc đã đóng băng vào tham số LoRA).
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model.train()

    # Dựng (input_ids, labels) cho từng mẫu — labels che phần prompt bằng -100.
    # transformers 5.x: apply_chat_template(..., return_tensors="pt") KHÔNG return_dict trả về
    # BatchEncoding, và [0] trên đó trả `tokenizers.Encoding` (metadata) chứ không phải tensor
    # — cùng lỗi đã vá ở `qwen_local.py`. Phải `return_dict=True` rồi lấy "input_ids".
    du_lieu = []
    for m in mau_train:
        prompt_ids = tok.apply_chat_template(
            [{"role": "user", "content": m["prompt"]}],
            add_generation_prompt=True, return_tensors="pt", return_dict=True,
        )["input_ids"][0]
        day_du = tok.apply_chat_template(
            [{"role": "user", "content": m["prompt"]}, {"role": "assistant", "content": m["completion"]}],
            return_tensors="pt", return_dict=True,
        )["input_ids"][0]
        nhan = day_du.clone()
        nhan[: len(prompt_ids)] = -100
        du_lieu.append((day_du, nhan))

    opt = torch.optim.AdamW(model.parameters(), lr=lr)
    tich_luy = 4  # gradient accumulation — batch=1 vì độ dài mẫu khác nhau, không pad cho đơn giản
    t0 = time.time()
    lich_su_loss: list[float] = []

    for epoch in range(so_epoch):
        tong_loss, buoc = 0.0, 0
        import random

        thu_tu = list(range(len(du_lieu)))
        random.Random(epoch).shuffle(thu_tu)  # trộn thứ tự mỗi epoch, seed theo epoch để lặp lại được
        for i, idx in enumerate(thu_tu):
            ids, nhan = du_lieu[idx]
            ids, nhan = ids.unsqueeze(0).to("cuda"), nhan.unsqueeze(0).to("cuda")
            ra = model(input_ids=ids, labels=nhan)
            (ra.loss / tich_luy).backward()
            tong_loss += ra.loss.item(); buoc += 1
            del ra, ids, nhan  # giải phóng logits fp32 ngay, không đợi vòng lặp ghi đè biến
            if (i + 1) % tich_luy == 0 or i == len(thu_tu) - 1:
                opt.step(); opt.zero_grad()
            if (i + 1) % 20 == 0:
                torch.cuda.empty_cache()  # chống phân mảnh tích luỹ qua nhiều bước
        loss_tb = tong_loss / buoc
        lich_su_loss.append(loss_tb)
        print(f"epoch {epoch + 1}/{so_epoch}: loss trung bình {loss_tb:.4f}", flush=True)

    model.save_pretrained(thu_muc)
    volume.commit()
    return {"so_mau": len(mau_train), "lich_su_loss": lich_su_loss, "giay": time.time() - t0, "thu_muc": thu_muc}


@app.cls(gpu=GPU, memory=16384, scaledown_window=300, timeout=1800, volumes={"/adapters": volume})
class QwenChiaLora:
    """Chạy task "chia" bằng base model 3B, có thể bật/tắt adapter — dùng để so sánh
    trước/sau fine-tune trên CÙNG một lần nạp base model.
    """

    @modal.enter()
    def nap(self) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.tok = AutoTokenizer.from_pretrained(MODEL)
        self.base = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16, device_map="cuda")
        self._cache_adapter: dict = {}  # ten_adapter -> model đã nạp, để so nhiều adapter/container

    def _lay_model(self, dung_adapter: bool, ten_adapter: str):
        if not dung_adapter:
            return self.base
        # BUG ĐÃ VÁ (lần 1): `PeftModel.from_pretrained(self.base, ...)` SỬA `self.base` TẠI
        # CHỖ — không tạo bản sao. Nạp base RIÊNG cho mỗi adapter để không đụng self.base.
        # BUG ĐÃ VÁ (lần 2, mới phát hiện): cache trước đây chỉ có 1 Ô DUY NHẤT bất kể tên
        # adapter — gọi "chia-v1" rồi "chia-v2" trong cùng container sẽ trả nhầm "chia-v1" đã
        # cache. Cần so 2 adapter cạnh nhau (bắt hồi quy chữ Hán lẫn vào) nên phải cache theo
        # TÊN, không phải theo "đã nạp hay chưa".
        if ten_adapter not in self._cache_adapter:
            import torch
            from peft import PeftModel
            from transformers import AutoModelForCausalLM

            base_rieng = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16, device_map="cuda")
            volume.reload()
            self._cache_adapter[ten_adapter] = PeftModel.from_pretrained(base_rieng, f"/adapters/{ten_adapter}")
        return self._cache_adapter[ten_adapter]

    @modal.method()
    def chia(self, hoi_thoai_list: list[str], dung_adapter: bool = False,
             ten_adapter: str = "chia-v1", max_token: int = 700) -> list[list[dict]]:
        import json
        import re

        import torch

        model = self._lay_model(dung_adapter, ten_adapter)
        model.eval()
        danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in MUC.items())

        ket_qua: list[list[dict]] = []
        for hoi_thoai in hoi_thoai_list:
            prompt = PROMPT.format(hoi_thoai=hoi_thoai, danh_sach_muc=danh_sach, luat_viet=LUAT_VIET)
            vao = self.tok.apply_chat_template(
                [{"role": "user", "content": prompt}],
                add_generation_prompt=True, return_tensors="pt", return_dict=True,
            ).to("cuda")
            so_vao = vao["input_ids"].shape[1]
            with torch.no_grad():
                ra = model.generate(**vao, max_new_tokens=max_token, do_sample=False,
                                     pad_token_id=self.tok.eos_token_id)
            tho = self.tok.decode(ra[0][so_vao:], skip_special_tokens=True)

            khop = re.search(r"\{.*\}", tho, re.DOTALL)
            if khop is None:
                ket_qua.append([]); continue
            try:
                data = json.loads(khop.group(0))
            except json.JSONDecodeError:
                ket_qua.append([]); continue
            ys = [
                {"muc": str(it.get("muc", "")).strip().lower(),
                 "chu_de": str(it.get("chu_de", "")).strip(),
                 "noi_dung": str(it.get("noi_dung", "")).strip()}
                for it in data.get("y", []) or []
                if isinstance(it, dict) and str(it.get("muc", "")).lower() in MUC
                and str(it.get("muc", "")).lower() != "bo" and str(it.get("noi_dung", "")).strip()
            ]
            ket_qua.append(ys)
        return ket_qua


@app.local_entrypoint()
def main(so_epoch: int = 4, lr: float = 2e-4, ten_adapter: str = "chia-v1") -> None:
    import json

    du_lieu = [json.loads(l) for l in open("D:/provin/train_data/train.jsonl", encoding="utf-8")]
    mau = [{"prompt": d["prompt"], "completion": d["completion"]} for d in du_lieu]
    ket_qua = train.remote(mau, so_epoch=so_epoch, lr=lr, ten_adapter=ten_adapter)
    print(json.dumps(ket_qua, ensure_ascii=False, indent=2))
