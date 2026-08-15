# Traces — output thật của 7 test case (2026-08-14)

Request/response JSON thật, chưa chỉnh sửa (trừ [`tc6_audio_url.json`](tc6_audio_url.json) —
đã redact R2 access key/chữ ký trước khi commit, xem ghi chú `_note` trong file đó). Đối chiếu
với nhận định trong [`../report.md`](../report.md) §2.

| File | Test case | Nội dung |
|---|---|---|
| `gen_meeting_audio.py` | — | Script sinh audio test bằng edge-tts (2 giọng, nội dung hư cấu) |
| `tc1_transcript.json` | TC1 | Transcript thật từ Modal STT + diarization, 12 đoạn, 2 người nói |
| `tc2_summary_full.json` | TC2 | Tóm tắt + 5 summary_items + citations + highlights (`GET .../summary`) |
| `tc3_chat_direct.json` | TC3 | Chat theo file, câu hỏi trực tiếp — trả lời đúng, 1 citation |
| `tc4_chat_noisy.json` | TC4 | Chat theo file, câu hỏi nhiều từ đệm — regression test Giai đoạn A |
| `tc5_duyet_fact.json` | TC5 | `PATCH /facts/{id}` — duyệt fact `needs_review=true` |
| `tc5_chat_after_duyet.json` | TC5 | Hỏi lại sau khi duyệt — giờ trả lời đúng, trích đúng fact vừa duyệt |
| `tc6_audio_url.json` | TC6 | Presigned R2 URL (đã redact) — xác nhận thật bằng `curl -H "Range:..."` |
| `tc7a_label_speaker.json` | TC7 | Gán tên "Anh Quang" ở File 1 — tạo `Person` mới |
| `tc7b_cross_file_match.json` | TC7 | File 2 độc lập, gán tên KHÁC ("Anh Q.") — vẫn khớp đúng `Person` qua vân giọng (similarity 0.976) |

Fact `type`/`confidence`/`needs_review` đầy đủ của TC2 (không có endpoint GET riêng, đọc thẳng
từ DB lúc chạy test) được liệt kê dạng bảng trong `report.md` §2 (TC2) thay vì file JSON riêng.
