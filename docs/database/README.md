# Phân tích chi tiết từng bảng Database

> Mỗi bảng một file: bảng đó để làm gì, từng cột có vai trò gì, vì sao thiết kế như vậy.
> Sơ đồ ER: [`docs/architecture/09-so-do-database.md`](../architecture/detail/09-so-do-database.md) ·
> Định nghĩa cột dạng bảng tra cứu: [`database.md`](database.md)

**22 bảng / 22 file.**

## 🔐 Auth
| Bảng | Vai trò |
|---|---|
| [`users`](users.md) | Danh tính gốc, mọi bảng khác trỏ về |
| [`oauth_accounts`](oauth_accounts.md) | Cầu nối tài khoản Google ↔ tài khoản nội bộ |
| [`refresh_tokens`](refresh_tokens.md) | Phiên đăng nhập — chỉ lưu hash, thu hồi được |

## 💬 Nhắn tin
| Bảng | Vai trò |
|---|---|
| [`conversations`](conversations.md) | Khung chứa tin nhắn; 3 loại hội thoại dùng chung |
| [`conversation_members`](conversation_members.md) | Bảng nối — **nguồn sự thật về quyền xem** |
| [`messages`](messages.md) | Tin nhắn text/voice, của người lẫn AI |
| [`message_summaries`](message_summaries.md) | Tóm tắt riêng 1 tin nhắn (quan hệ 1-1) |

## 🎙️ Tóm tắt MP3
| Bảng | Vai trò |
|---|---|
| [`audio_jobs`](audio_job.md) | Sổ theo dõi tiến trình xử lý file |
| [`transcript_segments`](transcript_segments.md) | ⭐ **Bảng quan trọng nhất** — timestamp, ranh giới bàn giao, **2 nguồn** (MP3 + họp) |
| [`summary_items`](summary_items.md) | Từng ý tóm tắt, để gắn trích dẫn riêng |
| [`audio_highlights`](audio_highlights.md) | Mốc thời gian cho ffmpeg cắt audio highlight |

## 🧠 Bộ nhớ AI
| Bảng | Vai trò |
|---|---|
| [`citations`](citations.md) | ⭐ Nối câu AI nói về đúng nguồn — tính năng khác biệt lớn nhất |
| [`facts`](facts.md) | ⭐ Bộ nhớ dạng sự kiện, nền của RAG |
| [`user_profiles`](user_profiles.md) | Hồ sơ cá nhân hoá (chưa dùng) |

## 🗂️ Lập kế hoạch
| Bảng | Vai trò |
|---|---|
| [`plans`](plans.md) | Vỏ kế hoạch — AI luôn tạo ở `draft`, người duyệt mới `approved` |
| [`plan_items`](plan_items.md) | Từng đầu việc |
| [`plan_sources`](plan_sources.md) | AI dựa vào đâu mà đề xuất |

## 📹 Meeting *(Quân đang làm)*
| Bảng | Vai trò |
|---|---|
| [`meetings`](meetings.md) | Phòng họp LiveKit; `started_at` là gốc trục thời gian |
| [`meeting_participants`](meeting_participants.md) | Ai dự; `left_at IS NULL` = đang online |
| [`meeting_notes`](meeting_notes.md) | Note AI realtime (bản nháp, chưa kiểm chứng) |
| [`meeting_messages`](meeting_messages.md) | Chat bằng chữ trong lúc họp |

## 🔎 Vận hành
| Bảng | Vai trò |
|---|---|
| [`usage_logs`](usage_logs.md) | Log chi phí STT/LLM — Phase 1 chỉ ghi, chưa cảnh báo |

---

## Bốn quyết định xuyên suốt

| Quyết định | Ở đâu | Vì sao |
|---|---|---|
| **Quan hệ đa hình, không FK cứng** | `citations`, `facts`, `plan_sources`, `usage_logs` | Thêm nguồn mới không cần migration |
| **`start_ms`/`end_ms` giữ xuyên suốt** | `transcript_segments`, `citations`, `audio_highlights` | Nền móng của trích dẫn |
| **Soft delete** | `conversations`, `messages` | Xoá nhầm còn khôi phục |
| **Lọc quyền trong SQL** | `facts.conversation_id` | Không lọc ở Python — rò rỉ giữa nhóm là lỗi bảo mật |
