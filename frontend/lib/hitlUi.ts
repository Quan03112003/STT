export const STT_CONFIDENCE_BYPASS_LABEL = "Bỏ qua kiểm tra và tiếp tục";

type SttConfidenceState = {
  forContract: boolean;
  hasTranscript: boolean;
  confidenceCoverage: number | null;
  reviewSegmentCount: number;
  bypassed: boolean;
  errorCode: string | null;
};


export function shouldShowSttConfidenceBypass(state: SttConfidenceState): boolean {
  if (!state.forContract || !state.hasTranscript || state.bypassed) return false;
  if (state.reviewSegmentCount > 0) return false;
  return (
    state.confidenceCoverage === 0
    || state.errorCode === "stt_confidence_unavailable"
  );
}


export function countFieldsNeedingReview(
  fields: ReadonlyArray<{ needs_review: boolean }>,
): number {
  return fields.filter((field) => field.needs_review).length;
}

/**
 * Có nên tự dừng audio ở cuối đoạn không, và dừng ở mốc nào.
 *
 * Tách khỏi component để test được: logic nằm trong `<audio>` callback thì phải dựng cả
 * DOM + phần tử media mới chạm tới được.
 *
 * Trả `null` = phát tiếp không giới hạn (giữ hành vi cũ). Xảy ra khi đoạn thiếu `end_ms`,
 * hoặc `end_ms` không lớn hơn `start_ms` — dữ liệu hỏng thì thà phát dài còn hơn dừng ngay
 * lập tức làm người dùng tưởng nút hỏng.
 */
export function mocDungPhat(
  batDauMs: number,
  ketThucMs: number | null | undefined,
): number | null {
  if (ketThucMs === null || ketThucMs === undefined) return null;
  if (!Number.isFinite(ketThucMs) || !Number.isFinite(batDauMs)) return null;
  if (ketThucMs <= batDauMs) return null;
  return ketThucMs;
}


/** Danh sách đoạn hiển thị sau bộ lọc "chỉ hiện đoạn cần nghe lại".
 *  Lọc theo `doanNgheKhongRo` chứ không theo cờ `needs_review` — xem lý do ở hàm đó. */
export function locDoanHienThi<T extends { confidence: number | null; needs_review: boolean }>(
  doan: ReadonlyArray<T>,
  chiHienCanXemLai: boolean,
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): ReadonlyArray<T> {
  if (!chiHienCanXemLai) return doan;
  return doan.filter((d) => doanNgheKhongRo(d, nguong));
}

/** Ngưỡng dự phòng khi API chưa trả `confidence_threshold` (job cũ, hoặc backend cũ hơn FE).
 *  Khớp `stt_confidence_threshold` mặc định ở `src/config.py`. */
export const NGUONG_TIN_CAY_MAC_DINH = 0.55;


/**
 * Đoạn này có phải đoạn máy nghe không rõ không.
 *
 * QUAN TRỌNG: xét theo CHÍNH điểm tin cậy, không chỉ dựa vào cờ `needs_review`.
 *
 * Vì sao: `needs_review` được worker STT ghi lúc transcribe. Bản ghi tạo TRƯỚC khi có tính
 * năng này (hoặc chạy qua đường fallback) có `confidence` đầy đủ nhưng cờ vẫn `false` —
 * thực tế đo trên máy: một job 98 đoạn có 71 đoạn dưới ngưỡng mà không đoạn nào được gắn cờ.
 * Khi đó màn HITL tô đoạn 0% thành màu "máy nghe rõ", đúng ngược với sự thật.
 *
 * Lấy hợp của hai tín hiệu: cờ bật thì tin cờ (worker biết thêm thứ FE không thấy), còn
 * điểm dưới ngưỡng thì cảnh báo dù cờ chưa kịp bật.
 */
export function doanNgheKhongRo(
  segment: { confidence: number | null; needs_review: boolean },
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): boolean {
  if (segment.needs_review) return true;
  if (segment.confidence === null) return false;   // không đo được thì không suy diễn
  return segment.confidence < nguong;
}


/** Mức cảnh báo, để tô đậm dần theo độ tệ thay vì chỉ có một màu vàng. */
export type MucCanhBao = "nang" | "vua" | "khong";

/**
 * `nang`  — dưới nửa ngưỡng: gần như chắc chắn sai, phải nghe lại.
 * `vua`   — dưới ngưỡng nhưng chưa quá tệ.
 * `khong` — trên ngưỡng.
 */
export function mucCanhBao(
  segment: { confidence: number | null; needs_review: boolean },
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): MucCanhBao {
  if (!doanNgheKhongRo(segment, nguong)) return "khong";
  if (segment.confidence !== null && segment.confidence < nguong / 2) return "nang";
  return "vua";
}
