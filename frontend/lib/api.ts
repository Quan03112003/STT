import { authStore } from "@/lib/authStore";
import { ApiError, apiErrorFromResponse } from "@/lib/apiError";
import type { AuthResponse, AuthUser, LoginRequest, RegisterRequest } from "@/types/auth";
import type {
  ChatMessage,
  ChatResponse,
  ChatTurn,
  ConversationMembers,
  ConversationSummary,
  VoiceMessageInsight,
} from "@/types/chat";
import type {
  AdminDashboardData,
  AdminUser,
  AdminUserActivity,
  ManagedFile,
  ProcessingJob,
} from "@/types/admin";
import type {
  AudioJob,
  AudioPlaybackUrl,
  JobSummary,
  JobTranscript,
  TranscriptEditRequest,
  TranscriptionResult,
} from "@/types/voice";
import type { DashboardOverview } from "@/types/dashboard";
import type {
  ContractTemplate,
  FilledDocumentPreview,
  CreateFillRequest,
  DocumentType,
  ExportFilledDocumentRequest,
  FilledDocument,
  FilledDocumentDownload,
  UpdateFilledFieldRequest,
} from "@/types/contract";
import type {
  LiveKitToken,
  LiveMeetingSummary,
  MeetingDetail,
  MeetingMessage,
  MeetingInvite,
  MeetingSpeakerRecording,
  MeetingSummary,
  MeetingTranscript,
} from "@/types/meeting";

/** Tên host loopback — khác tên nhau nhưng cùng trỏ về máy này. */
const _HOST_NOI_BO = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/**
 * Ép host của API trùng với host của trang đang mở, KHI CẢ HAI đều là loopback.
 *
 * Với cookie, `localhost` và `127.0.0.1` là HAI SITE KHÁC NHAU (port không tính, tên host thì
 * có). Mở trang ở `localhost:3000` mà gọi API ở `127.0.0.1:8000` là cross-site, nên
 * `SameSite=Lax` chặn cookie `refresh_token` -> `/auth/refresh` trả 401 "Thiếu refresh token"
 * -> F5 phát nào là đá về màn đăng nhập phát đó. Đo được 2026-08-26; triệu chứng không hề trỏ
 * về nguyên nhân vì đăng nhập vẫn chạy bình thường, chỉ khôi phục phiên là hỏng.
 *
 * Chỉ đụng vào khi CẢ HAI đầu đều là loopback — địa chỉ production không bao giờ bị viết lại.
 */
function _dongBoHostLoopback(base: string): string {
  if (typeof window === "undefined") return base;
  try {
    const dich = new URL(base);
    const hienTai = window.location.hostname;
    if (
      _HOST_NOI_BO.has(dich.hostname)
      && _HOST_NOI_BO.has(hienTai)
      && dich.hostname !== hienTai
    ) {
      dich.hostname = hienTai;
      return dich.toString().replace(/\/$/, "");
    }
  } catch {
    // URL không hợp lệ -> để nguyên, lỗi sẽ lộ ra ở lần fetch đầu tiên chứ không nuốt ở đây.
  }
  return base;
}

export const API_BASE_URL = _dongBoHostLoopback(
  (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, ""),
);

/**
 * Cờ mock dùng cho các màn đang chưa có backend thật.
 * Mặc định để false để frontend ưu tiên gọi API thật.
 * Chỉ bật khi cần test UI offline bằng biến `NEXT_PUBLIC_USE_MOCK=true`.
 */
export const USE_MOCK = process.env.NEXT_PUBLIC_USE_MOCK === "true";
export const USE_MOCK_AUTH = process.env.NEXT_PUBLIC_USE_MOCK_AUTH === "true";

export { ApiError } from "@/lib/apiError";

/** `credentials: "include"` là bắt buộc — nếu thiếu, cookie refresh_token không bao giờ được gửi/nhận. */
async function rawFetch(path: string, init?: RequestInit): Promise<Response> {
  const isForm = init?.body instanceof FormData;
  const token = authStore.getToken();
  return fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init?.headers,
    },
  });
}

async function toError(response: Response): Promise<ApiError> {
  return apiErrorFromResponse(response);
}

/**
 * Gọi API kèm cơ chế tự làm mới token.
 *
 * Access token sống 60 phút. Khi nó hết hạn backend trả 401 → thử `refresh`
 * đúng MỘT lần rồi gọi lại request cũ. Refresh cũng hỏng thì coi như hết phiên.
 */
async function apiFetch<T>(path: string, init?: RequestInit, allowRetry = true): Promise<T> {
  let response = await rawFetch(path, init);

  // KHÔNG kiểm tra `authStore.getToken()` ở đây nữa. Trước kia có, và hậu quả là: chỉ cần
  // một lần `authStore.clear()` chạy (do refresh hỏng tạm thời) là token trong memory mất,
  // rồi MỌI 401 sau đó không thèm thử refresh nữa — phiên chết hẳn dù cookie vẫn còn hạn.
  // Gọi refresh khi không có cookie cũng vô hại: server trả 401 và ta xử lý y như cũ.
  if (response.status === 401 && allowRetry) {
    const renewed = await refreshSession();
    if (!renewed) throw await toError(response);
    response = await rawFetch(path, init);
  }

  if (!response.ok) throw await toError(response);
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

/**
 * Như `apiFetch` nhưng trả về `Blob` — cho endpoint sinh file (.docx).
 *
 * Phải đi qua đúng đường 401 -> refresh -> thử lại của `apiFetch`: bản xem trước Word được
 * tải lại mỗi lần người dùng sửa một trường, tức rất dễ rơi trúng lúc access token vừa hết
 * hạn. Gọi `rawFetch` thẳng (như `downloadStarterMinutesTemplate` làm) sẽ ném lỗi ngay ở lần
 * đầu thay vì tự làm mới phiên.
 */
async function apiFetchBlob(path: string, init?: RequestInit, allowRetry = true): Promise<Blob> {
  let response = await rawFetch(path, init);
  if (response.status === 401 && allowRetry) {
    const renewed = await refreshSession();
    if (!renewed) throw await toError(response);
    response = await rawFetch(path, init);
  }
  if (!response.ok) throw await toError(response);
  return response.blob();
}

/**
 * Lần refresh đang chạy dở, để mọi request cùng chờ chung một kết quả.
 *
 * BẮT BUỘC PHẢI GỘP, vì backend xoay vòng refresh token: mỗi lần đổi là thu hồi token cũ
 * (`rotate_refresh_token`). Giao diện lại poll trạng thái job mỗi 2 giây, nên lúc access
 * token hết hạn sẽ có nhiều request cùng nhận 401 một lúc. Nếu ai cũng tự gọi refresh:
 *
 *     A: refresh (cookie C0) -> server thu hồi C0, cấp C1
 *     B: refresh (vẫn cầm C0, gửi trước khi C1 kịp về) -> "C0 đã thu hồi" -> 401
 *        -> authStore.clear() -> AppShell thấy user=null -> đá về /login
 *
 * Tức là người dùng bị bắt đăng nhập lại dù refresh token còn hạn — đúng lỗi đang gặp.
 */
let dangLamMoiPhien: Promise<boolean> | null = null;

/**
 * Đổi refresh cookie lấy access token mới và nạp vào `authStore`.
 * Trả `false` khi chưa đăng nhập / phiên đã hết — người gọi tự quyết định đá về `/login`.
 */
export async function refreshSession(): Promise<boolean> {
  if (USE_MOCK_AUTH) return false;
  // Đã có người đang làm mới thì chờ ké, không gửi thêm request nào nữa.
  if (dangLamMoiPhien) return dangLamMoiPhien;

  dangLamMoiPhien = (async () => {
  try {
    const response = await rawFetch("/api/v1/auth/refresh", { method: "POST" });
    if (!response.ok) {
      authStore.clear();
      return false;
    }
    const data = (await response.json()) as AuthResponse;
    authStore.set(data.access_token, data.user);
    return true;
  } catch {
    authStore.clear();
    return false;
    }
  })();

  try {
    return await dangLamMoiPhien;
  } finally {
    dangLamMoiPhien = null;
  }
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const mockAuth = (email: string): AuthResponse => ({
  access_token: "mock-jwt-token",
  token_type: "bearer",
  expires_in: 900,
  user: {
    id: "mock-user",
    full_name: email.startsWith("admin") ? "Quản trị viên" : "Nguyễn Mạnh Thắng",
    email,
    avatar_url: null,
    role: email.startsWith("admin") ? "admin" : "user",
    is_active: true,
    created_at: new Date().toISOString(),
  },
});

const mockUsers: AdminUser[] = [
  { id: "USR-1024", fullName: "Nguyễn Mạnh Thắng", email: "thang@p034.vn", role: "USER", status: "ACTIVE", fileCount: 42, createdAt: "01/08/2026" },
  { id: "USR-1023", fullName: "Vũ Sơn Quý", email: "quy@p034.vn", role: "ADMIN", status: "ACTIVE", fileCount: 67, createdAt: "28/07/2026" },
  { id: "USR-1022", fullName: "Trần Minh Anh", email: "minhanh@example.com", role: "USER", status: "BLOCKED", fileCount: 12, createdAt: "24/07/2026" },
  { id: "USR-1021", fullName: "Lê Hoàng Nam", email: "nam@example.com", role: "USER", status: "ACTIVE", fileCount: 31, createdAt: "20/07/2026" },
];

const mockFiles: ManagedFile[] = [
  { id: "FIL-8421", name: "meeting_q3.mp3", owner: "Nguyễn An", ownerEmail: "an@example.com", type: "Audio", size: "18.4 MB", duration: "12:34", uploadedAt: "01/08/2026 21:42", status: "success", summary: "Cuộc họp thống nhất ưu tiên hoàn thiện UI và luồng voice-to-text.", transcript: "Nhóm bắt đầu cuộc họp bằng việc rà soát tiến độ..." },
  { id: "FIL-8420", name: "interview_customer.mp4", owner: "Trần Minh", ownerEmail: "minh@example.com", type: "Video", size: "84.1 MB", duration: "28:05", uploadedAt: "01/08/2026 20:18", status: "processing" },
  { id: "FIL-8419", name: "voice_note_07.wav", owner: "Vũ Sơn Quý", ownerEmail: "quy@p034.vn", type: "Audio", size: "7.2 MB", duration: "05:48", uploadedAt: "01/08/2026 19:03", status: "failed", error: "Audio stream không hợp lệ" },
  { id: "FIL-8418", name: "lecture_fintech.mp3", owner: "Lê Mai", ownerEmail: "mai@example.com", type: "Audio", size: "42.7 MB", duration: "46:20", uploadedAt: "31/07/2026 16:55", status: "success", summary: "Bài giảng giới thiệu ứng dụng AI trong tài chính.", transcript: "Trong bài hôm nay chúng ta sẽ tìm hiểu..." },
];

const mockJobs: ProcessingJob[] = [
  { id: "JOB-8421", fileName: "interview_customer.mp4", step: "Speech-to-Text", progress: 68, elapsed: "04:18", status: "processing" },
  { id: "JOB-8420", fileName: "voice_note_07.wav", step: "AI Summary", progress: 100, elapsed: "00:42", status: "failed", error: "Audio stream không hợp lệ" },
  { id: "JOB-8419", fileName: "meeting_q3.mp3", step: "Hoàn tất", progress: 100, elapsed: "02:36", status: "success" },
  { id: "JOB-8418", fileName: "lecture_fintech.mp3", step: "AI Summary", progress: 91, elapsed: "07:12", status: "processing" },
];

export const api = {
  login: async (payload: LoginRequest) => USE_MOCK_AUTH ? (await wait(500), mockAuth(payload.email)) : apiFetch<AuthResponse>("/api/v1/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  register: async (payload: RegisterRequest) => USE_MOCK_AUTH ? (await wait(600), mockAuth(payload.email)) : apiFetch<AuthResponse>("/api/v1/auth/register", { method: "POST", body: JSON.stringify(payload) }),
  me: async () => USE_MOCK_AUTH ? mockAuth("user@p034.vn").user : apiFetch<AuthResponse["user"]>("/api/v1/auth/me"),
  logout: async () => USE_MOCK_AUTH ? (await wait(150), undefined) : apiFetch<void>("/api/v1/auth/logout", { method: "POST" }),
  getContacts: async (search?: string) => USE_MOCK
    ? (await wait(250), [
        { id: "contact-1", full_name: "Nguyễn Mạnh Thắng", email: "thang@p034.vn", avatar_url: null, role: "user", is_active: true, created_at: new Date().toISOString() },
        { id: "contact-2", full_name: "Vũ Sơn Quý", email: "quy@p034.vn", avatar_url: null, role: "admin", is_active: true, created_at: new Date().toISOString() },
      ] satisfies AuthUser[])
    : apiFetch<AuthUser[]>(search ? `/api/v1/auth/contacts?search=${encodeURIComponent(search)}` : "/api/v1/auth/contacts"),
  getConversations: async () => apiFetch<ConversationSummary[]>("/api/v1/chat/conversations"),
  createConversation: async (payload: { participant_id?: string; member_ids?: string[]; name?: string }) => apiFetch<ConversationSummary>("/api/v1/chat/conversations", { method: "POST", body: JSON.stringify(payload) }),
  getConversationMembers: async (conversationId: string) => apiFetch<ConversationMembers>(`/api/v1/chat/conversations/${conversationId}/members`),
  addConversationMember: async (conversationId: string, userId: string) => apiFetch<ConversationMembers>(`/api/v1/chat/conversations/${conversationId}/members`, { method: "POST", body: JSON.stringify({ user_id: userId }) }),
  removeConversationMember: async (conversationId: string, userId: string) => apiFetch<void>(`/api/v1/chat/conversations/${conversationId}/members/${userId}`, { method: "DELETE" }),
  getDashboardOverview:
  async (): Promise<DashboardOverview> => {
    return apiFetch<DashboardOverview>(
      "/api/v1/dashboard/overview",
    );
  },
  uploadVoiceJob: async (
  file: File,
  title?: string,
): Promise<AudioJob> => {
  const formData = new FormData();

  formData.append(
    "file",
    file,
  );

  if (title?.trim()) {
    formData.append(
      "title",
      title.trim(),
    );
  }

  return apiFetch<AudioJob>(
    "/api/v1/voice/jobs",
    {
      method: "POST",
      body: formData,
    },
  );
},

  listVoiceJobs: async () =>
    apiFetch<AudioJob[]>("/api/v1/voice/jobs"),

  deleteVoiceJob: async (jobId: string) =>
    apiFetch<void>(`/api/v1/voice/jobs/${jobId}`, { method: "DELETE" }),

  /** Poll khi status = "processing" để lấy `progress_stage` mới nhất. */
  getVoiceJob: async (jobId: string) =>
    apiFetch<AudioJob>(`/api/v1/voice/jobs/${jobId}`),

  /**
   * Hai hàm `start*` chỉ ĐẶT LỆNH — backend trả 202 ngay rồi chạy nền,
   * không chờ STT/LLM xong. Phải poll `getVoiceJob` để biết lúc nào xong.
   */
  startTranscribe: async (
    jobId: string,
    numSpeakers?: number | null,
    hotwords?: string | null,
  ) => {
    const params = new URLSearchParams();
    if (numSpeakers != null && Number.isFinite(numSpeakers)) {
      params.set("num_speakers", String(Math.trunc(numSpeakers)));
    }
    if (hotwords?.trim()) {
      params.set("hotwords", hotwords.trim());
    }
    const query = params.size ? `?${params.toString()}` : "";
    return apiFetch<AudioJob>(
      `/api/v1/voice/jobs/${jobId}/transcribe${query}`,
      { method: "POST" },
    );
  },

  /** Lối thoát HITL #1: xác nhận hàng loạt mọi đoạn còn cờ cần-xem-lại.
   * KHÔNG sửa nội dung — chỉ ghi nhận "tôi đã đọc và chấp nhận nguyên văn". */
  confirmTranscriptReviews: async function confirmTranscriptReviews(jobId: string) {
    return apiFetch<{ confirmed: number; remaining: number }>(
      `/api/v1/voice/jobs/${jobId}/transcript/confirm-reviews`,
      { method: "POST" },
    );
  },

  bypassSttConfidence: async function bypassSttConfidence(jobId: string) {
    return apiFetch<AudioJob>(
      `/api/v1/voice/jobs/${jobId}/stt-confidence/bypass`,
      { method: "POST" },
    );
  },

  /** Bật/tắt tính năng hợp đồng cho job (chặn HITL #1 khi bật) — có thể gọi trước khi
   * bắt đầu STT, hoặc bất kỳ lúc nào sau đó. */
  updateForContract: async function updateForContract(
    jobId: string,
    forContract: boolean,
  ) {
    return apiFetch<AudioJob>(`/api/v1/voice/jobs/${jobId}/for-contract`, {
      method: "PATCH",
      body: JSON.stringify({ for_contract: forContract }),
    });
  },

  getVoiceTranscript: async (jobId: string) =>
    apiFetch<JobTranscript>(`/api/v1/voice/jobs/${jobId}/transcript`),

  refreshVoiceSpeakerSuggestions: async (jobId: string) =>
    apiFetch<JobTranscript>(`/api/v1/voice/jobs/${jobId}/speaker-suggestions`, {
      method: "POST",
    }),

  updateVoiceTranscript: async (jobId: string, payload: TranscriptEditRequest) =>
    apiFetch<JobTranscript>(`/api/v1/voice/jobs/${jobId}/transcript`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  /** URL tạm để nghe file gốc — dùng khi cần xác định SPEAKER_0x là ai. */
  getVoiceAudioUrl: async (jobId: string) =>
    apiFetch<AudioPlaybackUrl>(`/api/v1/voice/jobs/${jobId}/audio-url`),

  startSummarize: async (jobId: string) =>
    apiFetch<AudioJob>(`/api/v1/voice/jobs/${jobId}/summarize`, { method: "POST" }),

  cancelVoiceOperation: async (jobId: string, runId: string) =>
    apiFetch<import("@/types/voice").OperationState>(
      `/api/v1/voice/jobs/${jobId}/operations/${runId}/cancel`,
      { method: "POST" },
    ),

  getVoiceSummary: async (jobId: string) =>
    apiFetch<JobSummary>(`/api/v1/voice/jobs/${jobId}/summary`),

  // ---- Hợp đồng/biên bản: mẫu .docx (PR2 + biên bản) ----

  /** `documentType` mặc định "minutes" — trọng tâm hiện tại. Truyền "contract" cho luồng cũ. */
  uploadContractTemplate: async function uploadContractTemplate(
    file: File,
    title?: string,
    documentType: DocumentType = "minutes",
  ): Promise<ContractTemplate> {
    const formData = new FormData();
    formData.append("file", file);
    if (title?.trim()) formData.append("title", title.trim());
    formData.append("document_type", documentType);
    return apiFetch<ContractTemplate>("/api/v1/contracts/templates", {
      method: "POST",
      body: formData,
    });
  },

  listContractTemplates: async function listContractTemplates(documentType?: DocumentType) {
    const query = documentType ? `?document_type=${documentType}` : "";
    return apiFetch<ContractTemplate[]>(`/api/v1/contracts/templates${query}`);
  },

  getContractTemplate: async (templateId: string) =>
    apiFetch<ContractTemplate>(`/api/v1/contracts/templates/${templateId}`),

  deleteContractTemplate: async (templateId: string) =>
    apiFetch<void>(`/api/v1/contracts/templates/${templateId}`, { method: "DELETE" }),

  /** Dùng THẲNG mẫu biên bản dựng sẵn của hệ thống — không bắt người dùng tải về rồi tải
   * lên lại. Trả về đúng `ContractTemplate` như khi họ tự tải mẫu lên, nên phía gọi xử lý
   * y hệt (chờ `status` chuyển từ `uploaded` sang `parsed`). */
  useStarterMinutesTemplate: async function useStarterMinutesTemplate(title?: string) {
    const body = new FormData();
    if (title) body.append("title", title);
    return apiFetch<ContractTemplate>("/api/v1/contracts/templates/use-starter", {
      method: "POST",
      body,
    });
  },

  /** Tải mẫu biên bản .docx CHUẨN — đã cắm sẵn đúng bộ từ khoá MinutesFieldResolver nhận ra.
   * Trả `Blob` (không phải JSON) — endpoint trả file thẳng, không qua `apiFetch`. */
  downloadStarterMinutesTemplate: async function downloadStarterMinutesTemplate(): Promise<Blob> {
    const res = await rawFetch("/api/v1/contracts/templates/starter?document_type=minutes");
    if (!res.ok) {
      throw new ApiError(res.status, "Không tải được mẫu biên bản chuẩn");
    }
    return res.blob();
  },

  // ---- Hợp đồng: điền tự động + HITL #2 + xuất file (PR3) ----

  createContractFill: async (payload: CreateFillRequest) =>
    apiFetch<FilledDocument>("/api/v1/contracts/fill", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** Poll khi status = "processing" để biết lúc nào FieldMapper xong. */
  getContractFill: async (filledDocumentId: string) =>
    apiFetch<FilledDocument>(`/api/v1/contracts/fill/${filledDocumentId}`),

  updateContractFillField: async (
    filledDocumentId: string,
    fieldId: string,
    payload: UpdateFilledFieldRequest,
  ) =>
    apiFetch<FilledDocument["fields"][number]>(
      `/api/v1/contracts/fill/${filledDocumentId}/fields/${fieldId}`,
      { method: "PATCH", body: JSON.stringify(payload) },
    ),

  /** Blob `.docx` render tại chỗ — dùng cho `WordPreview`. Không phải link tải file:
   *  endpoint này KHÔNG upload R2 và không đánh dấu tài liệu đã xuất. */
  getContractFillPreviewDocx: async function getContractFillPreviewDocx(
    filledDocumentId: string,
  ): Promise<Blob> {
    return apiFetchBlob(
      `/api/v1/contracts/fill/${filledDocumentId}/preview.docx`,
    );
  },

  /** Blob PDF dàn trang thật. Ném ApiError khi máy chủ chưa có bộ chuyển — giao diện
   *  hiện lý do rồi mời dùng tab 'Bản Word'. */
  getContractFillPreviewPdf: async function getContractFillPreviewPdf(
    filledDocumentId: string,
  ): Promise<Blob> {
    return apiFetchBlob(`/api/v1/contracts/fill/${filledDocumentId}/preview.pdf`);
  },

  getContractFillPreview: async (filledDocumentId: string) =>
    apiFetch<FilledDocumentPreview>(
      `/api/v1/contracts/fill/${filledDocumentId}/preview`,
    ),

  exportContractFill: async (filledDocumentId: string, payload: ExportFilledDocumentRequest) =>
    apiFetch<FilledDocumentDownload>(`/api/v1/contracts/fill/${filledDocumentId}/export`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getContractFillDownloadUrl: async (filledDocumentId: string) =>
    apiFetch<FilledDocumentDownload>(`/api/v1/contracts/fill/${filledDocumentId}/download`),
  getConversationMessages: async (
  conversationId: string,
) =>
  apiFetch<ChatMessage[]>(
    `/api/v1/chat/conversations/${conversationId}/messages`,
  ),

  getVoiceInsight: async (messageId: string) =>
    apiFetch<VoiceMessageInsight>(
      `/api/v1/chat/messages/${messageId}/voice-insight`,
    ),

  requestVoiceInsight: async (
    messageId: string,
    force = false,
  ) =>
    apiFetch<VoiceMessageInsight>(
      `/api/v1/chat/messages/${messageId}/voice-insight`,
      {
        method: "POST",
        body: JSON.stringify({ force }),
      },
    ),

sendConversationMessage: async (
  conversationId: string,
  content: string,
) =>
  apiFetch<ChatMessage>(
    `/api/v1/chat/conversations/${conversationId}/messages`,
    {
      method: "POST",
      body: JSON.stringify({
        content,
        type: "text",
      }),
    },
  ),

sendVoiceMessage: async (
  conversationId: string,
  audioBlob: Blob,
  durationSec: number,
): Promise<ChatMessage> => {
  const mimeType = audioBlob.type || "audio/webm";

  let extension = "webm";

  if (mimeType.includes("mp4")) {
    extension = "m4a";
  } else if (mimeType.includes("mpeg")) {
    extension = "mp3";
  } else if (mimeType.includes("ogg")) {
    extension = "ogg";
  }

  const audioFile = new File(
    [audioBlob],
    `voice-${Date.now()}.${extension}`,
    {
      type: mimeType,
    },
  );

  const formData = new FormData();

  formData.append("audio", audioFile);
  formData.append(
    "duration_sec",
    String(Math.max(1, Math.round(durationSec))),
  );

  return apiFetch<ChatMessage>(
    `/api/v1/chat/conversations/${conversationId}/voice-messages`,
    {
      method: "POST",
      body: formData,
    },
  );
},

  /**
   * Google dùng flow authorization code (claude.md §3) nên KHÔNG gọi bằng fetch:
   * phải điều hướng cả trình duyệt sang backend → Google → backend callback,
   * backend set refresh cookie rồi đưa về `/auth/callback` của frontend.
   */
  googleLoginUrl: () => `${API_BASE_URL}/api/v1/auth/google/login`,

  // KHÔNG gate theo USE_MOCK: /api/v1/chat là endpoint thật, hỗ trợ cả chat chung lẫn
  // chat theo file (job_id) — không giống getContacts/admin/* vẫn thật sự chưa có backend.
  sendChat: async (
    message: string,
    opts?: { jobId?: string; meetingId?: string; conversationId?: string; history?: ChatTurn[] },
  ): Promise<ChatResponse> =>
    apiFetch<ChatResponse>("/api/v1/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        ...(opts?.jobId ? { job_id: opts.jobId } : {}),
        ...(opts?.meetingId ? { meeting_id: opts.meetingId } : {}),
        ...(opts?.conversationId ? { conversation_id: opts.conversationId } : {}),
        ...(opts?.history?.length ? { history: opts.history } : {}),
      }),
    }),

  transcribeFile: async (file: File) => {
    if (USE_MOCK) {
      await wait(2400);
      return {
        id: `TR-${Date.now()}`,
        title: file.name.replace(/\.[^.]+$/, "").replaceAll("_", " "),
        summary: "Nhóm thống nhất ưu tiên hoàn thiện giao diện đăng nhập, dashboard người dùng và luồng tải file trước khi kết nối đầy đủ với backend. Các thành viên cần giữ đúng quy ước cấu trúc frontend và chuẩn bị bản demo voice-to-text.",
        keyPoints: ["Hoàn thiện đăng nhập và dashboard", "Ưu tiên kiểm thử voice-to-text", "Tách API layer để dễ nối FastAPI", "Chuẩn bị demo cuối tuần"],
        transcript: "Nội dung transcript mẫu được tạo để kiểm thử giao diện. Khi bật backend thật, trường transcript sẽ nhận dữ liệu Speech-to-Text từ API.",
        duration: "12 phút 34 giây",
        wordCount: 842,
      } satisfies TranscriptionResult;
    }
    const form = new FormData();
    form.append("file", file);
    return apiFetch<TranscriptionResult>("/api/v1/voice/transcribe", { method: "POST", body: form });
  },

  getAdminDashboard: async (): Promise<AdminDashboardData> => {
    const row = await apiFetch<{
      total_users: number;
      total_files: number;
      processing_jobs: number;
      total_storage_bytes: number;
      success_jobs: number;
      failed_jobs: number;
      pending_jobs: number;
      average_processing_sec: number;
      uploads_7d: Array<{ date: string; count: number }>;
      user_activity_14d: Array<{
        date: string;
        new_users: number;
        active_users: number;
      }>;
      feature_usage: Array<{
        key: string;
        label: string;
        count: number;
      }>;
      active_users_7d: number;
      total_agents: number;
      total_agent_calls: number;
      agent_usage: Array<{
        key: string;
        label: string;
        count: number;
        failed_count: number;
      }>;
      recent_activity: Array<{
        id: string;
        file_name: string;
        owner_email: string;
        status: "success" | "processing" | "failed" | "cancelled";
        created_at: string;
      }>;
    }>("/api/v1/admin/dashboard");

    return {
      totalUsers: row.total_users,
      totalFiles: row.total_files,
      processingJobs: row.processing_jobs,
      totalStorageBytes: row.total_storage_bytes,
      successJobs: row.success_jobs,
      failedJobs: row.failed_jobs,
      pendingJobs: row.pending_jobs,
      averageProcessingSec: row.average_processing_sec,
      uploads7d: row.uploads_7d,
      userActivity14d: row.user_activity_14d.map((item) => ({
        date: item.date,
        newUsers: item.new_users,
        activeUsers: item.active_users,
      })),
      featureUsage: row.feature_usage,
      activeUsers7d: row.active_users_7d,
      totalAgents: row.total_agents,
      totalAgentCalls: row.total_agent_calls,
      agentUsage: row.agent_usage.map((item) => ({
        key: item.key,
        label: item.label,
        count: item.count,
        failedCount: item.failed_count,
      })),
      recentActivity: row.recent_activity.map((item) => ({
        id: item.id,
        fileName: item.file_name,
        ownerEmail: item.owner_email,
        status: item.status,
        createdAt: item.created_at,
      })),
    };
  },

  getUsers: async (): Promise<AdminUser[]> => {
    const rows = await apiFetch<Array<{
      id: string;
      full_name: string;
      email: string;
      role: "admin" | "user";
      is_active: boolean;
      file_count: number;
      created_at: string;
    }>>("/api/v1/admin/users");

    return rows.map((row) => ({
      id: row.id,
      fullName: row.full_name,
      email: row.email,
      role: row.role === "admin" ? "ADMIN" : "USER",
      status: row.is_active ? "ACTIVE" : "BLOCKED",
      fileCount: row.file_count,
      createdAt: new Date(row.created_at).toLocaleDateString("vi-VN"),
    }));
  },

  getUserActivity: async (id: string): Promise<AdminUserActivity> => {
    const row = await apiFetch<{
      user_id: string;
      full_name: string;
      email: string;
      total_files: number;
      total_storage_bytes: number;
      meetings_hosted: number;
      meetings_joined: number;
      total_meetings: number;
      total_agent_calls: number;
      total_input_tokens: number;
      total_output_tokens: number;
      total_tokens: number;
      last_active_at: string | null;
      agent_usage: Array<{
        key: string;
        label: string;
        call_count: number;
        failed_count: number;
        input_tokens: number;
        output_tokens: number;
        total_tokens: number;
        last_used_at: string | null;
      }>;
    }>(`/api/v1/admin/users/${id}/activity`);

    return {
      userId: row.user_id,
      fullName: row.full_name,
      email: row.email,
      totalFiles: row.total_files,
      totalStorageBytes: row.total_storage_bytes,
      meetingsHosted: row.meetings_hosted,
      meetingsJoined: row.meetings_joined,
      totalMeetings: row.total_meetings,
      totalAgentCalls: row.total_agent_calls,
      totalInputTokens: row.total_input_tokens,
      totalOutputTokens: row.total_output_tokens,
      totalTokens: row.total_tokens,
      lastActiveAt: row.last_active_at,
      agentUsage: row.agent_usage.map((agent) => ({
        key: agent.key,
        label: agent.label,
        callCount: agent.call_count,
        failedCount: agent.failed_count,
        inputTokens: agent.input_tokens,
        outputTokens: agent.output_tokens,
        totalTokens: agent.total_tokens,
        lastUsedAt: agent.last_used_at,
      })),
    };
  },

  createUser: async (
    payload: Pick<AdminUser, "fullName" | "email" | "role"> & {
      password: string;
    },
  ): Promise<AdminUser> => {
    const row = await apiFetch<{
      id: string;
      full_name: string;
      email: string;
      role: "admin" | "user";
      is_active: boolean;
      file_count: number;
      created_at: string;
    }>("/api/v1/admin/users", {
      method: "POST",
      body: JSON.stringify({
        full_name: payload.fullName,
        email: payload.email,
        password: payload.password,
        role: payload.role.toLowerCase(),
      }),
    });

    return {
      id: row.id,
      fullName: row.full_name,
      email: row.email,
      role: row.role === "admin" ? "ADMIN" : "USER",
      status: row.is_active ? "ACTIVE" : "BLOCKED",
      fileCount: row.file_count,
      createdAt: new Date(row.created_at).toLocaleDateString("vi-VN"),
    };
  },

  updateUserStatus: async (
    id: string,
    status: AdminUser["status"],
  ): Promise<void> => {
    await apiFetch(`/api/v1/admin/users/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({
        is_active: status === "ACTIVE",
      }),
    });
  },

  deleteUser: async (id: string): Promise<void> =>
    apiFetch<void>(`/api/v1/admin/users/${id}`, {
      method: "DELETE",
    }),

  getFiles: async (): Promise<ManagedFile[]> => {
    const rows = await apiFetch<Array<{
      id: string;
      name: string;
      owner: string;
      owner_email: string;
      file_type: "Audio" | "Video";
      file_size_bytes: number | null;
      duration_sec: number | null;
      created_at: string;
      status: "success" | "processing" | "failed" | "cancelled";
      summary?: string | null;
      transcript?: string | null;
      error?: string | null;
    }>>("/api/v1/admin/files");

    const bytes = (value: number | null) => {
      if (!value) return "—";
      const units = ["B", "KB", "MB", "GB"];
      let current = value;
      let index = 0;
      while (current >= 1024 && index < units.length - 1) {
        current /= 1024;
        index += 1;
      }
      return `${current >= 10 ? current.toFixed(0) : current.toFixed(1)} ${units[index]}`;
    };

    const duration = (seconds: number | null) => {
      if (seconds === null || seconds === undefined) return "—";
      const h = Math.floor(seconds / 3600);
      const m = Math.floor((seconds % 3600) / 60);
      const s = seconds % 60;
      return h
        ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
        : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    };

    return rows.map((row) => ({
      id: row.id,
      name: row.name,
      owner: row.owner,
      ownerEmail: row.owner_email,
      type: row.file_type,
      size: bytes(row.file_size_bytes),
      duration: duration(row.duration_sec),
      uploadedAt: new Date(row.created_at).toLocaleString("vi-VN"),
      status: row.status,
      summary: row.summary ?? undefined,
      transcript: row.transcript ?? undefined,
      error: row.error ?? undefined,
    }));
  },

  deleteFile: async (id: string): Promise<void> =>
    apiFetch<void>(`/api/v1/admin/files/${id}`, {
      method: "DELETE",
    }),

  getJobs: async (): Promise<ProcessingJob[]> => {
    const rows = await apiFetch<Array<{
      id: string;
      file_name: string;
      step: string;
      progress: number;
      elapsed_sec: number;
      status: "success" | "processing" | "failed" | "cancelled";
      error?: string | null;
      progress_stt?: number | null;
      progress_diarize?: number | null;
      rq_job_id?: string | null;
    }>>("/api/v1/admin/jobs");

    const elapsed = (seconds: number) => {
      const h = Math.floor(seconds / 3600);
      const m = Math.floor((seconds % 3600) / 60);
      const s = seconds % 60;
      return h
        ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
        : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    };

    return rows.map((row) => ({
      id: row.id,
      fileName: row.file_name,
      step: row.step,
      progress: row.progress,
      elapsed: elapsed(row.elapsed_sec),
      status: row.status,
      error: row.error ?? undefined,
      progressStt: row.progress_stt,
      progressDiarize: row.progress_diarize,
      rqJobId: row.rq_job_id,
    }));
  },

  retryJob: async (id: string): Promise<void> =>
    apiFetch<void>(`/api/v1/admin/jobs/${id}/retry`, {
      method: "POST",
    }),

  cancelJob: async (id: string): Promise<void> =>
    apiFetch<void>(`/api/v1/admin/jobs/${id}/cancel`, {
      method: "POST",
    }),

  listMeetings: async (params?: { q?: string; recordings_only?: boolean; signal?: AbortSignal }) => {
    const query = new URLSearchParams();
    if (params?.q?.trim()) query.set("q", params.q.trim());
    if (params?.recordings_only) query.set("recordings_only", "true");
    const qs = query.toString();
    return apiFetch<MeetingSummary[]>(qs ? `/api/v1/meetings?${qs}` : "/api/v1/meetings", {
      signal: params?.signal,
    });
  },
  createMeeting: async (payload: { title?: string; password?: string }) =>
    apiFetch<MeetingDetail>("/api/v1/meetings", { method: "POST", body: JSON.stringify(payload) }),
  createOfflineMeeting: async (payload: { title?: string }) =>
    apiFetch<MeetingDetail>("/api/v1/meetings/offline", { method: "POST", body: JSON.stringify(payload) }),
  prewarmOfflineStt: async () =>
    apiFetch<{ call_id: string }>("/api/v1/meetings/offline/prewarm", { method: "POST" }),
  uploadOfflineRecordingChunk: async (id: string, sequence: number, audio: Blob) => {
    const form = new FormData();
    form.append("audio", audio, `archive-${sequence}.webm`);
    return apiFetch<void>(`/api/v1/meetings/${id}/offline/recording-chunk?sequence=${sequence}`, {
      method: "POST",
      body: form,
    });
  },
  uploadOfflinePcmChunk: async (
    id: string,
    params: { sequence: number; startMs: number; endMs: number; sampleRate: number },
    pcm: ArrayBuffer,
  ) => {
    const form = new FormData();
    form.append("audio", new Blob([pcm], { type: "application/octet-stream" }), `pcm-${params.sequence}.f32`);
    const query = new URLSearchParams({
      sequence: String(params.sequence), start_ms: String(params.startMs), end_ms: String(params.endMs), sample_rate: String(params.sampleRate),
    });
    return apiFetch<{ stream_id: string }>(`/api/v1/meetings/${id}/offline/pcm?${query}`, { method: "POST", body: form });
  },
  endOfflineMeeting: async (id: string, finalSequence: number) =>
    apiFetch<MeetingDetail>(`/api/v1/meetings/${id}/offline/end?final_sequence=${finalSequence}`, {
      method: "POST",
    }),
  getOfflineLiveTranscript: async (id: string) =>
    apiFetch<import("@/types/meeting").OfflineLiveTranscript>(
      `/api/v1/meetings/${id}/offline/live-transcript`,
    ),
  joinMeeting: async (payload: { room_name: string; password?: string }) =>
    apiFetch<MeetingDetail>("/api/v1/meetings/join", { method: "POST", body: JSON.stringify(payload) }),
  sendMeetingInvite: async (id: string, email: string) =>
    apiFetch<void>(`/api/v1/meetings/${id}/invite`, { method: "POST", body: JSON.stringify({ email }) }),
  getMeetingInvites: async () => apiFetch<MeetingInvite[]>("/api/v1/meetings/invites"),
  acceptMeetingInvite: async (inviteId: string) =>
    apiFetch<MeetingDetail>(`/api/v1/meetings/invites/${inviteId}/accept`, { method: "POST" }),
  declineMeetingInvite: async (inviteId: string) =>
    apiFetch<void>(`/api/v1/meetings/invites/${inviteId}/decline`, { method: "POST" }),
  getMeeting: async (id: string) => apiFetch<MeetingDetail>(`/api/v1/meetings/${id}`),
  sendMeetingMessage: async (id: string, content: string) =>
    apiFetch<MeetingMessage>(`/api/v1/meetings/${id}/messages`, { method: "POST", body: JSON.stringify({ content }) }),
  updateMeetingMedia: async (id: string, payload: { is_muted?: boolean; is_camera_off?: boolean }) =>
    apiFetch<MeetingDetail>(`/api/v1/meetings/${id}/media`, { method: "PATCH", body: JSON.stringify(payload) }),
  leaveMeeting: async (id: string) => apiFetch<MeetingDetail>(`/api/v1/meetings/${id}/leave`, { method: "POST" }),
  endMeeting: async (id: string, recording?: Blob | null, finalSegmentCount?: number) => {
    const form = new FormData();
    if (recording && recording.size > 0) form.append("recording", recording, `meeting-${id}.webm`);
    const query = finalSegmentCount === undefined ? "" : `?final_segment_count=${finalSegmentCount}`;
    return apiFetch<MeetingDetail>(`/api/v1/meetings/${id}/end${query}`, { method: "POST", body: form });
  },
  deleteMeetingRecording: async (id: string) =>
    apiFetch<MeetingSummary>(`/api/v1/meetings/${id}/recording`, { method: "DELETE" }),
  meetingRecordingUrl: (id: string) => `${API_BASE_URL}/api/v1/meetings/${id}/recording`,
  getLiveKitToken: async (id: string) =>
    apiFetch<LiveKitToken>(`/api/v1/meetings/${id}/livekit-token`),
  getMeetingTranscript: async (id: string) =>
    apiFetch<MeetingTranscript>(`/api/v1/meetings/${id}/transcript`),
  getMeetingRecordingBlob: async (id: string) =>
    apiFetchBlob(`/api/v1/meetings/${id}/recording`),
  /** Gửi PCM mix theo cửa sổ ngắn để transcript xuất hiện ngay khi đang họp. */
  uploadLiveMeetingPcm: async (
    id: string,
    audio: Blob,
    params: { sequence: number; startMs: number; sampleRate: number },
  ) => {
    const form = new FormData();
    form.append("audio", audio, `live-${params.sequence}.f32`);
    const query = new URLSearchParams({
      sequence: String(params.sequence),
      start_ms: String(params.startMs),
      sample_rate: String(params.sampleRate),
    });
    return apiFetch<MeetingTranscript>(`/api/v1/meetings/${id}/transcript/live-pcm?${query}`, {
      method: "POST",
      body: form,
    });
  },
  /** Chạy lại STT theo từng track mic — giữ nguyên `speaker_user_id`. Chỉ host gọi được. */
  retranscribeMeeting: async (id: string) =>
    apiFetch<MeetingTranscript>(`/api/v1/meetings/${id}/transcript/retranscribe`, {
      method: "POST",
    }),
  cancelMeetingOperation: async (id: string, runId: string) =>
    apiFetch<import("@/types/voice").OperationState>(
      `/api/v1/meetings/${id}/operations/${runId}/cancel`,
      { method: "POST" },
    ),
  createMeetingRecordingAnchor: async (id: string) =>
    apiFetch<{ anchor_ms: number }>(`/api/v1/meetings/${id}/recording-anchor`, {
      method: "POST",
    }),
  uploadMeetingSpeakerAudio: async (id: string, audio: Blob, offsetMs = 0) => {
    const form = new FormData();
    form.append("audio", audio, `speaker-${id}.webm`);
    const qs = offsetMs > 0 ? `?offset_ms=${offsetMs}` : "";
    return apiFetch<MeetingTranscript>(`/api/v1/meetings/${id}/transcript/audio${qs}`, {
      method: "POST",
      body: form,
    });
  },
  /** Lưu MP3 mic riêng (1 người = 1 file) + STT start_ms/end_ms. */
  uploadSpeakerMp3: async (id: string, audio: Blob) => {
    const form = new FormData();
    form.append("audio", audio, `speaker-${id}.webm`);
    return apiFetch<MeetingSpeakerRecording>(`/api/v1/meetings/${id}/speakers/audio`, {
      method: "POST",
      body: form,
    });
  },
  listSpeakerRecordings: async (id: string) =>
    apiFetch<MeetingSpeakerRecording[]>(`/api/v1/meetings/${id}/speakers`),
  /** Stage 7: Upload 1 segment ghi âm nhỏ trong lúc họp (chỉ host) — không giữ blob trong RAM. */
  uploadRecordingSegment: async (id: string, blob: Blob, index: number) => {
    const form = new FormData();
    form.append("file", blob, `segment-${index}.webm`);
    return apiFetch<{ status: string; index: number; total_segments: number }>(
      `/api/v1/meetings/${id}/stream/recording-segment?index=${index}`,
      { method: "POST", body: form },
    );
  },
  /** Stage 7: Ghép các segment ghi âm thành MP3 cuối cùng (chỉ host, lúc End Meeting). */
  finalizeRecordingSegments: async (id: string) =>
    apiFetch<{ meeting_id: string; merged: boolean; segments: number; reason?: string }>(
      `/api/v1/meetings/${id}/stream/recording-finalize`,
      { method: "POST" },
    ),
  /** Hâm nóng container QueryRewriter trên Modal khi người dùng MỞ khung chat AI.
   *  Cố ý nuốt lỗi: đây là tối ưu độ trễ, hỏng thì chat vẫn chạy như cũ. */
  prewarmRewriter: async () => {
    try {
      await apiFetch<{ status: string }>("/api/v1/chat/prewarm", { method: "POST" });
    } catch {
      /* im lặng */
    }
  },
  getMeetingSummary: async (id: string) =>
    apiFetch<LiveMeetingSummary>(`/api/v1/meetings/${id}/summary`),
  runMeetingSummary: async (id: string) =>
    apiFetch<LiveMeetingSummary>(`/api/v1/meetings/${id}/summary`, { method: "POST" }),
};
