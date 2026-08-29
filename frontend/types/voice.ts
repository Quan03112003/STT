export type AudioJobStatus =
  | "pending"
  | "processing"
  | "done"
  | "error";

export type OperationState = {
  run_id: string;
  operation_type: "retranscribe" | "summary";
  source_type: "audio_job" | "meeting";
  source_id: string;
  status: "queued" | "running" | "cancel_requested" | "canceled" | "succeeded" | "failed";
  rq_job_id: string | null;
  modal_call_id: string | null;
  progress_stage: string | null;
  cancel_requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
};

export interface AudioJob {
  id: string;
  user_id: string;
  title: string;
  status: AudioJobStatus;
  source_object_key: string;
  file_size_bytes: number | null;
  duration_sec: number | null;
  summary_text: string | null;
  highlight_object_key: string | null;
  error_message: string | null;
  completed_at: string | null;
  created_at: string;

  /** Bước đang chạy, chỉ có khi status = "processing". */
  progress_stage: string | null;

  /**
   * `status` không phân biệt được "mới upload" với "đã có transcript, chưa tóm tắt"
   * — cả hai đều có thể là done/pending. Hai cờ này quyết định nút nào được bật.
   */
  has_transcript: boolean;
  has_summary: boolean;

  /**
   * Tiến độ 0-100 của hai việc chạy SONG SONG. Hai thanh riêng chứ không gộp:
   * STT chạy trên GPU nhanh hơn tách người nói (CPU) nhiều lần, gộp lại thì thanh
   * vọt lên gần đầy rồi đứng im rất lâu — người dùng tưởng treo.
   * null = bước đó chưa chạy, hoặc đã xong.
   */
  progress_stt: number | null;
  progress_diarize: number | null;

  /** Số người nói đã chọn khi nhận dạng; null = tự nhận dạng. */
  num_speakers: number | null;

  /**
   * Bật khi job này dùng để tự động điền hợp đồng/biên bản — chặn tóm tắt (409) tới
   * khi mọi đoạn transcript có độ tin cậy thấp được xác nhận (HITL #1). Đặt/đổi qua
   * `PATCH /api/v1/voice/jobs/{id}/for-contract`.
   */
  for_contract: boolean;

  /** Người dùng đã chủ động tiếp tục dù transcript không có metadata confidence. */
  stt_confidence_bypassed: boolean;

  /** Tên riêng, mã và thuật ngữ ưu tiên cho PhoWhisper. */
  stt_hotwords: string | null;

  /** Lượt AI hiện tại; run_id giúp UI không nhận lại trạng thái trễ của lượt cũ. */
  active_operation?: OperationState | null;
}


export type TuTrongDoan = {
  text: string;
  start_ms: number;
  end_ms: number;
  /** Xác suất 0..1; null = từ này không có tín hiệu. */
  p: number | null;
};

/** Một mảnh hiển thị kèm xuất xứ RAW ↔ CLEANED — nguồn của màu VÀNG. */
export type CuratorSpan = {
  /** Chữ hiển thị (bản đã làm sạch). */
  text: string;
  /** Nguyên văn PhoWhisper; null = bề mặt không đổi. */
  raw_text: string | null;
  status: "unchanged" | "curator_corrected";
  /** Hợp mốc của các TỪ THÔ mà mảnh này thay thế; null = lùi về mốc cả đoạn. */
  start_ms: number | null;
  end_ms: number | null;
  /** Xác suất thấp nhất trong các từ thô — giữ nguyên logic tô ĐỎ. */
  p: number | null;
};


export interface TranscriptSegmentItem {
  id: string;
  start_ms: number;
  end_ms: number;
  text: string;
  speaker_label: string | null;
  /** Voiceprint candidate only; this is not a human-confirmed identity. */
  suggested_person_id?: string | null;
  suggested_name?: string | null;
  speaker_match_confidence?: number | null;
  speaker_match_status?: "high_confidence" | "review" | null;

  /**
   * Độ tin cậy STT 0..1. null = pipeline không cung cấp word probability (có thể là
   * transcript cũ hoặc đường fallback) — khi đó không có badge confidence.
   */
  confidence: number | null;

  /** True = dưới ngưỡng, cần người xác nhận/sửa trước khi tóm tắt (HITL #1). */
  needs_review: boolean;
  /** Từng từ kèm xác suất; thiếu = job cũ → lùi về tô cả đoạn. */
  words?: TuTrongDoan[] | null;

  /** Nguyên văn PhoWhisper (chưa qua Curator). */
  text_raw?: string | null;
  /** True = Curator đã đổi nội dung đoạn này. */
  curator_called?: boolean;
  /**
   * Xuất xứ từng chữ khi đã có bản sạch. Thiếu/null = job cũ hoặc chưa qua Curator →
   * FE giữ nguyên đường hiển thị cũ (tô đỏ theo `words`).
   */
  curator_spans?: CuratorSpan[] | null;
  /**
   * True = router đã gửi đoạn này sang DeepSeek nhưng nó KHÔNG sửa được gì.
   * Rủi ro còn nguyên -> tô ĐỎ. Khác với "chưa bao giờ được xét" (không có provenance).
   */
  curator_unresolved?: boolean;
}


export interface JobTranscript {
  job_id: string;
  title: string;
  duration_sec: number | null;
  segments: TranscriptSegmentItem[];
  /** Tỷ lệ đoạn có confidence; 0 nghĩa là worker STT không trả được tín hiệu này. */
  confidence_coverage: number;
  /** Ngưỡng backend đang áp dụng. Thiếu (backend cũ) thì FE lùi về NGUONG_TIN_CAY_MAC_DINH. */
  confidence_threshold?: number;
  full_text: string;
}


export interface SegmentTextEdit {
  id: string;
  text: string;
}


/** Body của PUT .../transcript — chỉ gửi phần thực sự đổi. */
export interface TranscriptEditRequest {
  segments: SegmentTextEdit[];
  /** Nhãn thô ("SPEAKER_01") -> tên thật người dùng gán. */
  speaker_names: Record<string, string>;
}


export interface AudioPlaybackUrl {
  url: string;
  expires_in: number;
}


export interface CitationItem {
  quote: string;
  /** Lời nói GỐC (PhoWhisper, chưa qua LLM) — null nếu nguồn không phải transcript_segment. */
  text_raw?: string | null;
  start_ms: number;
  end_ms: number;
  source_type?: string | null;
  /** DANH TÍNH ỔN ĐỊNH của bằng chứng (vd id đoạn transcript). Nhiều fact cùng trích một
   *  đoạn sẽ dùng chung giá trị này — đây là khoá để gom thẻ nguồn, KHÔNG dùng nội dung
   *  hay mốc MM:SS. Null với bản ghi cũ. */
  source_id?: string | null;
}


export interface SummaryItem {
  order_index: number;
  topic: string | null;
  content: string;
  /** Critic hạ điểm khi bằng chứng yếu; < 1 thì hiển thị nhãn "AI suy luận". */
  confidence: number;
  citations: CitationItem[];
}


export interface HighlightItem {
  order_index: number;
  start_ms: number;
  end_ms: number;
  label: string | null;
}


export interface JobSummary {
  job_id: string;
  summary_text: string | null;
  items: SummaryItem[];
  highlights: HighlightItem[];
}


/**
 * Giữ lại để module AI của thành viên khác
 * có thể dùng sau này.
 */
export interface TranscriptionResult {
  id?: string;
  title: string;
  summary: string;
  keyPoints: string[];
  transcript: string;
  duration: string;
  wordCount: number;
  audioUrl?: string;
}


export interface UploadHistoryItem {
  id: string;
  fileName: string;
  type: "audio" | "video";
  size: string;
  duration: string;
  createdAt: string;
  status:
    | "success"
    | "processing"
    | "failed";
}
