/**
 * Kiểu dữ liệu domain "hợp đồng" — mẫu .docx (PR2) + điền tự động/HITL #2/xuất file (PR3).
 *
 * QUY ƯỚC: các interface ở đây phải KHỚP với Pydantic schema bên backend
 * (`src/models/contract.py`). Backend đổi field → sửa file này ngay.
 */

import type { CitationItem } from "@/types/voice";

export type ContractTemplateStatus = "uploaded" | "parsed" | "failed";
/**
 * "list" là ngoại lệ trong nhóm này: KHÔNG do LLM đoán mà do backend gán tất định khi
 * field_key khớp bộ từ khoá dành riêng của biên bản (xem MinutesFieldResolver). FE render
 * trường này bằng <textarea>, không phải <input> một dòng.
 */
export type TemplateFieldType = "text" | "date" | "currency" | "number" | "list";
export type FieldDetectionSource = "jinja" | "heuristic";
/**
 * "minutes" (mặc định) → điền bằng dữ liệu có cấu trúc (facts/persons), không qua LLM.
 * "contract" → điền bằng FieldMapper (LLM) như trước, không đổi.
 */
export type DocumentType = "minutes" | "contract";

export interface TemplateField {
  id: string;
  field_key: string;
  label: string;
  field_type: TemplateFieldType;
  detected_by: FieldDetectionSource;
  vai_goi_y: string | null;
  order_index: number;
}

export interface ContractTemplate {
  id: string;
  title: string;
  original_filename: string;
  document_type: DocumentType;
  status: ContractTemplateStatus;
  error_message: string | null;
  created_at: string;
  /** Rỗng ở GET /templates (list nhẹ); có giá trị ở GET /templates/{id}. */
  fields: TemplateField[];
}

// ---------------------------------------------------------------------------
// PR3 — Điền tự động + HITL #2 + xuất file
// ---------------------------------------------------------------------------

export type FilledDocumentStatus = "processing" | "ready" | "exported" | "failed";

export interface FieldCandidate {
  id: string;
  candidate_value: string;
  /** Ước lượng chủ quan của LLM khi trích xuất — KHÔNG PHẢI cosine similarity. */
  plausibility: number;
  source_fact_id: string | null;
  rank: number;
}

export interface FilledDocumentField {
  id: string;
  template_field_id: string;
  field_key: string;
  label: string;
  field_type: TemplateFieldType;
  detected_by: FieldDetectionSource;
  vai_goi_y: string | null;
  co_vai: boolean;
  /** null = chưa tìm được giá trị nào có bằng chứng verbatim — bình thường, không phải lỗi. */
  value: string | null;
  confidence: number;
  needs_review: boolean;
  edited_by_user: boolean;
  source_fact_id: string | null;
  candidates: FieldCandidate[];
  /** Sao chép từ citation của source_fact_id — dùng cho nút "Nghe lại đoạn gốc". */
  citations: CitationItem[];
}

export interface FilledDocument {
  id: string;
  template_id: string;
  source_type: "audio_job" | "meeting";
  source_id: string;
  status: FilledDocumentStatus;
  error_message: string | null;
  exported_format: string | null;
  exported_at: string | null;
  created_at: string;
  fields: FilledDocumentField[];
}

export interface CreateFillRequest {
  template_id: string;
  source_type: "audio_job" | "meeting";
  source_id: string;
}

export interface UpdateFilledFieldRequest {
  value: string;
  needs_review: false;
}

export interface ExportFilledDocumentRequest {
  format: "docx";
  /**
   * false (mặc định) → 409 nếu còn trường needs_review=true.
   * true → vẫn xuất, đóng dấu "BẢN NHÁP — DRAFT", trường trống hiện "[CẦN ĐIỀN]".
   */
  allow_draft: boolean;
}

/**
 * Bản xem trước biên bản — dựng từ CHÍNH file .docx đã chuyển Jinja ở backend, nên bố cục
 * không bao giờ lệch với file xuất ra. FE chỉ render, không tự dựng lại bố cục.
 */
export interface PreviewPart {
  kind: "text" | "field";
  text: string;
  field_id: string | null;
  field_key: string;
  label: string;
  field_type: TemplateFieldType;
  value: string | null;
  needs_review: boolean;
}

export interface PreviewBlock {
  kind: "paragraph" | "table";
  align: "left" | "center" | "right" | "justify" | null;
  dam: boolean;
  parts: PreviewPart[];
  /** Chỉ có ở kind="table": rows[hàng][ô][mảnh]. */
  rows: PreviewPart[][][];
}

export interface FilledDocumentPreview {
  filled_document_id: string;
  blocks: PreviewBlock[];
  /** True khi mẫu dài hơn ngưỡng và phần cuối bị cắt khỏi bản xem trước. */
  bi_cat: boolean;
}

export interface FilledDocumentDownload {
  url: string;
  expires_in: number;
}
