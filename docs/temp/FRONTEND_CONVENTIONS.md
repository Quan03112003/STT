## 6. Frontend — Next.js App Router

### Thư mục nào để làm gì

| Thư mục | Nội dung | Quy tắc đặt tên |
|---|---|---|
| `app/` | **Chỉ chứa route.** Tên thư mục = URL | thư mục `kebab-case`; file bắt buộc là `page.tsx` / `layout.tsx` |
| `components/` | Component tái sử dụng, chia theo domain: `ui/`, `chat/`, `voice/` | file `PascalCase.tsx` trùng tên component |
| `hooks/` | State + logic UI | `use<Việc>.ts` — `useChat.ts`, `useRecorder.ts` |
| `lib/` | Gọi API (`api.ts`), hàm tiện ích (`utils.ts`) | `camelCase.ts` |
| `types/` | Interface khớp với Pydantic backend | `<domain>.ts` |

### File đặc biệt trong `app/`

| File | Ý nghĩa | Ví dụ URL |
|---|---|---|
| `app/page.tsx` | Trang chủ | `/` |
| `app/login/page.tsx` | Trang đăng nhập | `/login` |
| `app/dashboard/layout.tsx` | Khung bao mọi trang trong `/dashboard` | — |
| `app/dashboard/[id]/page.tsx` | Route động, đọc `params.id` | `/dashboard/123` |
| `app/loading.tsx` / `error.tsx` | UI khi đang tải / khi lỗi | — |

### 3 quy tắc phải nhớ

1. **`"use client"` ở dòng đầu file** nếu component có `useState`, `useEffect`, `onClick`, `onChange`.
   Thiếu dòng này → lỗi *"You're importing a component that needs useState..."*.
2. **Không `fetch()` trực tiếp trong component.** Mọi lời gọi backend đi qua `lib/api.ts`.
3. **Page chỉ lắp ghép component**, logic để trong `hooks/`.

### Thêm 1 trang mới

```
Muốn có URL /dashboard/history
→ tạo frontend/app/dashboard/history/page.tsx   (export default function HistoryPage)
→ component riêng của trang: frontend/components/history/HistoryList.tsx
→ logic gọi API: thêm hàm vào frontend/lib/api.ts
```
