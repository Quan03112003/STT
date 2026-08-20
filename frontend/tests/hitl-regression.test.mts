import assert from "node:assert/strict";
import test from "node:test";

import { apiErrorFromResponse } from "../lib/apiError.ts";
import {
  STT_CONFIDENCE_BYPASS_LABEL,
  countFieldsNeedingReview,
  shouldShowSttConfidenceBypass,
} from "../lib/hitlUi.ts";


test("ApiError preserves the backend error code", async () => {
  const response = new Response(
    JSON.stringify({
      error: {
        code: "stt_confidence_unavailable",
        message: "Không có dữ liệu độ tin cậy STT",
      },
    }),
    {
      status: 409,
      headers: { "Content-Type": "application/json" },
    },
  );

  const error = await apiErrorFromResponse(response);

  assert.equal(error.status, 409);
  assert.equal(error.code, "stt_confidence_unavailable");
});


test("zero-confidence HITL exposes bypass even with zero review segments", () => {
  assert.equal(
    shouldShowSttConfidenceBypass({
      forContract: true,
      hasTranscript: true,
      confidenceCoverage: 0,
      reviewSegmentCount: 0,
      bypassed: false,
      errorCode: null,
    }),
    true,
  );
  assert.equal(STT_CONFIDENCE_BYPASS_LABEL, "Bỏ qua kiểm tra và tiếp tục");
});


test("measured low-confidence review takes precedence over bypass UI", () => {
  assert.equal(
    shouldShowSttConfidenceBypass({
      forContract: true,
      hasTranscript: true,
      confidenceCoverage: 0,
      reviewSegmentCount: 1,
      bypassed: false,
      errorCode: "stt_confidence_unavailable",
    }),
    false,
  );
});


test("review count decreases immediately after one field is confirmed", () => {
  const before = [
    { needs_review: true },
    { needs_review: true },
  ];
  const after = before.map((field, index) => (
    index === 0 ? { ...field, needs_review: false } : field
  ));

  assert.equal(countFieldsNeedingReview(before), 2);
  assert.equal(countFieldsNeedingReview(after), 1);
});
