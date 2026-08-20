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
