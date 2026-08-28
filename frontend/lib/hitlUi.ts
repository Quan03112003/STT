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


/** Danh sách đoạn hiển thị sau bộ lọc "chỉ hiện đoạn cần nghe lại". */
export function locDoanHienThi<T extends { needs_review: boolean }>(
  doan: ReadonlyArray<T>,
  chiHienCanXemLai: boolean,
): ReadonlyArray<T> {
  if (!chiHienCanXemLai) return doan;
  return doan.filter((d) => d.needs_review);
}
