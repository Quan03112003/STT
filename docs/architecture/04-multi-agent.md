# 04 — Multi-agent

> Năm node, thứ tự thật, node nào hỏng thì mất gì.
>
> ⬅️ [03](03-trich-dan-nguon.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [05](05-rag-va-truy-hoi.md)

Nguồn sự thật: `src/agents/meeting_graph.py`. Chi tiết từng node: `src/agents/PIPELINE.md`.

---

## 1. Đồ thị thật

```
                    curator
                       │  lỗi → END (dừng hết)
          ┌────────────┴────────────┐
          ▼                         ▼
       analyst                fact_extractor
          │                         │
          ▼                         ▼
       critic                      END
          │
          ▼
    highlighter
          │
          ▼
         END
```

`_sau_curator` trả về `["analyst", "fact_extractor"]` — **hai nhánh chạy song song**.

## 2. Vì sao Curator là điểm vào và lỗi ở đó thì dừng hết

Curator sửa lỗi ASR. Mọi node sau đều đọc transcript đã sửa. Curator hỏng nghĩa là đầu vào
không tin được — chạy tiếp chỉ tạo ra tóm tắt và fact dựa trên văn bản sai, mà lại trông
bình thường.

Ở luồng file MP3, Curator **đã chạy từ bước chuyển văn bản** nên graph nhận
`skip_curator=True` — xem [02](02-luong-ghi.md) §1.

## 3. Vì sao hai nhánh cuối dùng `add_edge` thường

`fact_extractor` và nhánh tóm tắt nối vào `END` bằng `add_edge` thường, **không** conditional
theo `error`. Cố ý: extractor hỏng thì vẫn còn tóm tắt, và ngược lại. Hai nhánh không đọc lỗi
của nhau.

## 4. Vai trò từng node

| Node | Việc | Hỏng thì mất gì |
|---|---|---|
| **Curator** | Sửa lỗi ASR theo từng đoạn | Dừng toàn bộ |
| **Analyst** | Sinh các ý tóm tắt | Mất tóm tắt, còn fact |
| **Critic** | Chấm lại ý — đánh `needs_review` | Ý yếu lọt vào RAG |
| **Highlighter** | Chọn đoạn audio đáng nghe lại | Mất highlight |
| **Fact Extractor** | Trích `decision`/`commitment`/`open_question`/`risk`/`info` | Mất fact, còn tóm tắt |

Highlighter là bước **reduce 100% Python**, không gọi LLM — chỗ nào tất định thì giữ tất định.

## 5. Critic quyết định cái gì được vào RAG

Critic đặt `facts.needs_review = True` cho fact yếu. Cờ đó là **ACL ở tầng truy hồi**, không
phải điểm xếp hạng: fact bị đánh dấu **không bao giờ** xuất hiện trong kết quả RAG, dù nhánh
vector hay full-text. Xem [05](05-rag-va-truy-hoi.md) §3.

## 6. Nhật ký chạy

`agent_invocations` lưu mỗi lượt gọi node. Dùng để truy khi kết quả lạ — biết node nào chạy,
mất bao lâu, lỗi gì.
