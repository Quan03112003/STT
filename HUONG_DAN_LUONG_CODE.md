# Hướng dẫn luồng chạy của template (AI20K Agent Template)

> 📌 File này giải thích **luồng chạy**. Quy ước **đặt tên & vị trí file** nằm ở
> [HUONG_DAN_CAU_TRUC_DU_AN.md](HUONG_DAN_CAU_TRUC_DU_AN.md) — đọc file đó trước khi tạo file mới.

Template này không đi theo mô hình 3 tầng cổ điển kiểu Spring Boot (`Controller → Service → Repository`) một cách thuần tuý, mà là **FastAPI (tầng API) + LangGraph (tầng Agent — một đồ thị các bước xử lý)**. Bảng dưới đây map nhanh sang khái niệm Spring Boot để dễ hình dung, sau đó đi vào chi tiết từng file theo đúng thứ tự nó được gọi khi có 1 request tới.

## 1. Map nhanh sang Spring Boot

| Spring Boot | Trong template này | File |
|---|---|---|
| `@RestController` | API route (mỗi domain 1 file) | `src/api/endpoints/chat.py` |
| Nơi khai báo `@RequestMapping` gốc | Router tổng, gom các router con | `src/api/routes.py` |
| DTO (Request/Response body) | Pydantic schema | `src/models/chat.py` |
| `@Service` (logic nghiệp vụ) | Service — không biết gì về HTTP | `src/services/chat_service.py` |
| `@Service` (1 class, gọi tuần tự) | **Không phải 1 class — mà là 1 đồ thị (graph)** gồm nhiều "node" nối với nhau | `src/agents/graph.py` |
| Object truyền giữa các tầng | State (dict) truyền giữa các node trong graph | `src/agents/state.py` |
| Logic nghiệp vụ bên trong service | Logic bên trong từng node | `src/agents/nodes/` |
| Client gọi hệ thống ngoài (email, payment...) | Tool mà agent có thể gọi (function calling) | `src/agents/tools/` |
| `@Repository` / client wrapper cho DB, API ngoài | Wrapper gọi LLM (OpenAI) | `src/services/llm.py` |
| `application.properties` / `@ConfigurationProperties` | Settings đọc từ `.env` | `src/config.py` |
| `main()` / `Application.java` | Khởi tạo FastAPI app | `src/main.py` |

Khác biệt quan trọng nhất so với Spring Boot: **Service ở đây không phải một hàm chạy tuần tự từ trên xuống, mà là một "đồ thị trạng thái" (state graph)** — bạn định nghĩa các bước (node) và đường đi giữa chúng (edge, có thể rẽ nhánh theo điều kiện), LangGraph sẽ tự chạy qua đồ thị đó.

## 2. Luồng 1 request `/chat` đi qua những đâu (theo đúng thứ tự gọi)

```mermaid
graph TD
    A[Client gửi POST /api/v1/chat] --> B["main.py<br/>FastAPI app, include_router"]
    B --> B2["api/routes.py<br/>router tổng"]
    B2 --> C["api/endpoints/chat.py<br/>create_chat()"]
    C -->|"validate bằng"| D["models/chat.py<br/>ChatRequest"]
    C --> S["services/chat_service.py<br/>handle_chat()"]
    S -->|"agent.ainvoke(...)"| E["agents/graph.py<br/>agent (StateGraph đã compile)"]
    E --> F["agents/state.py<br/>AgentState (dict truyền xuyên suốt graph)"]
    E --> G["agents/nodes/example_node.py<br/>analyze_node"]
    G -->|"should_continue()"| H{"Có lỗi?"}
    H -->|Không| I["agents/nodes/example_node.py<br/>respond_node"]
    H -->|Có| J[END - trả lỗi]
    I --> K[END - trả response]
    K --> S
    S -->|"đóng gói bằng"| L["models/chat.py<br/>ChatResponse"]
    L --> M[Trả JSON về Client]

    G -.->|"đáng lẽ nên gọi<br/>(hiện chưa nối dây)"| N["services/llm.py<br/>get_llm()"]
    G -.->|"đáng lẽ nên gọi<br/>(hiện chưa nối dây)"| O["agents/tools/example_tool.py<br/>search_knowledge, calculate"]
```

Từng bước bằng lời:

1. **`src/main.py`** — điểm khởi động app. Tạo `FastAPI()`, đọc settings từ `config.py`, gắn CORS, và `include_router(router, prefix="/api/v1")` — tức là "cắm" toàn bộ route trong `routes.py` vào app.
2. **`src/api/routes.py`** — router tổng, không chứa endpoint nào; nó chỉ `include_router` các file trong `src/api/endpoints/`.
3. **`src/api/endpoints/chat.py`** — tầng "Controller". Endpoint `POST /chat` nhận `ChatRequest` rồi gọi `chat_service.handle_chat(...)`. Endpoint **không** chứa logic.
4. **`src/services/chat_service.py`** — tầng "Service". Gọi `agent.ainvoke({"query": message})`, bắt lỗi và raise `ExternalServiceError` (định nghĩa ở `src/core/exceptions.py`), trả về `ChatResponse`.
5. **`src/models/chat.py`** — định nghĩa `ChatRequest`/`ChatResponse` (giống DTO), Pydantic tự validate input (ví dụ `message` phải có 1–5000 ký tự).
4. **`src/agents/graph.py`** — đây là "bộ não" của agent. Nó **không phải 1 service**, mà build ra một `StateGraph`:
   - `set_entry_point("analyze")` → điểm vào là node `analyze`.
   - `add_conditional_edges("analyze", should_continue)` → sau khi `analyze` chạy xong, hàm `should_continue` quyết định đi tiếp tới `respond` hay dừng luôn (`END`) nếu có lỗi.
   - `add_edge("respond", END)` → sau `respond` thì kết thúc.
   - `graph.compile()` → biến đồ thị thành object `agent` có thể gọi `.ainvoke()`.
5. **`src/agents/state.py`** — định nghĩa `AgentState` (một `TypedDict`): `query, context, analysis, response, error, metadata`. Đây là "cục dữ liệu" được truyền xuyên suốt qua từng node — node nào cũng nhận state hiện tại, xử lý, rồi trả về một `dict` để **cập nhật** (merge) vào state.
6. **`src/agents/nodes/example_node.py`** — nơi chứa logic nghiệp vụ thật sự (tương đương method trong Service):
   - `analyze_node(state)` — đọc `state["query"]`, sinh ra `analysis` (hiện đang là code mẫu/placeholder, có `TODO` để bạn thay bằng logic thật, ví dụ gọi LLM).
   - `respond_node(state)` — đọc `analysis`, sinh ra `response` cuối cùng.
7. **`src/agents/tools/example_tool.py`** — các "tool" agent có thể gọi (dùng decorator `@tool` của LangChain): `search_knowledge`, `calculate`. Đây là nơi bạn định nghĩa các hành động cụ thể (tra cứu, tính toán, gọi API ngoài...).
8. **`src/services/llm.py`** — `get_llm()` trả về 1 instance `ChatOpenAI` đã cấu hình sẵn model/API key/temperature từ `config.py`. Đây là nơi tập trung việc khởi tạo client LLM để không phải lặp code ở nhiều nơi.
9. **`src/config.py`** — `Settings` (pydantic-settings) đọc biến môi trường từ `.env` (API key, tên model, DB URL, CORS origin...), expose qua `get_settings()` (có cache bằng `@lru_cache`).

## 3. Điểm quan trọng nhất bạn cần biết: template hiện là "khung xương", CHƯA nối dây thật

Tôi đã kiểm tra chéo (grep) và phát hiện: **`get_llm()` trong `services/llm.py` và 2 tool trong `agents/tools/example_tool.py` hiện KHÔNG được gọi ở bất kỳ đâu khác trong `src/`.** Nghĩa là:

- `analyze_node` / `respond_node` hiện chỉ nối chuỗi string (`f"Phân tích: {query}"`), **chưa thực sự gọi LLM**.
- Tool `search_knowledge`, `calculate` đã viết sẵn nhưng **chưa được `bind_tools()` hay add vào graph** — agent chưa biết dùng chúng.

→ Đây chính là phần việc nhóm bạn cần làm: trong `analyze_node`, gọi `get_llm()` rồi `llm.ainvoke(...)` hoặc `llm.bind_tools([search_knowledge, calculate])`, cập nhật `graph.py` nếu cần thêm node gọi tool.

## 4. Các thư mục KHÔNG nằm trong luồng runtime của app (hỗ trợ dev/nộp bài)

| Thư mục | Vai trò |
|---|---|
| `tests/` | pytest, mirror cấu trúc `src/` (`test_agents/`, `test_api/`) — không chạy khi app chạy, chỉ chạy khi test. |
| `scripts/` | Hook tự động log việc dùng AI (Claude/Cursor/Codex/Gemini...) khi code — yêu cầu bắt buộc của chương trình AI20K, không liên quan logic app. |
| `docs/guide/` | 10 chương hướng dẫn kỹ thuật (giáo trình), không phải code chạy. |
| `ARCHITECTURE.md`, `docs/architecture/diagrams/` | Tài liệu kiến trúc as-built — đã điền, cập nhật khi kiến trúc đổi thật (không phải template rỗng nữa). |
| `eval/` | Nơi để bằng chứng đánh giá (evaluation) cho Demo Day. |
| `presentation/` | Slide + video demo. |
| `.claude/ .cursor/ .codex/ .gemini/ .agents/` | Config hook cho các AI coding tool — phục vụ auto-logging, không phải logic app. |

## 5. Áp dụng vào tính năng thực tế của nhóm bạn (ví dụ CHAT-03 STT)

Nếu build tính năng "voice-to-text kèm timestamp" theo đúng khung này:

- Thêm route mới trong `api/routes.py` (ví dụ `POST /voice-message`).
- Thêm field vào `AgentState` trong `state.py` nếu cần (ví dụ `audio_url`, `transcript`).
- Viết node mới trong `agents/nodes/` (ví dụ `stt_node.py`: gọi Whisper/PhoWhisper), rồi nối vào `graph.py` bằng `add_node` + `add_edge`.
- Nếu cần gọi ngoài (STT API, object storage), có thể viết thêm 1 file trong `services/` giống `llm.py`, hoặc định nghĩa `@tool` trong `agents/tools/` nếu muốn agent tự quyết định khi nào gọi.
