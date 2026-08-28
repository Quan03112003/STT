import assert from "node:assert/strict";
import test from "node:test";

import { apiErrorFromResponse } from "../lib/apiError.ts";
import {
  STT_CONFIDENCE_BYPASS_LABEL,
  countFieldsNeedingReview,
  locDoanHienThi,
  mocDungPhat,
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

test("nghe lai mot doan thi dung o cuoi doan, khong chay tiep het file", () => {
  // Truoc khi sua: bam nghe mot doan nghe khong ro thi audio tua toi start_ms roi chay
  // tiep den het ban ghi. Day la thao tac lap lai nhieu nhat o man HITL nay.
  assert.equal(mocDungPhat(12_000, 15_500), 15_500);
});


test("thieu end_ms thi phat tiep khong gioi han, khong dung ngay", () => {
  // Du lieu hong thi tha phat dai con hon dung tuc thi — dung ngay lam nguoi dung tuong
  // nut hong.
  assert.equal(mocDungPhat(12_000, null), null);
  assert.equal(mocDungPhat(12_000, undefined), null);
});


test("end_ms khong lon hon start_ms thi bo qua moc dung", () => {
  assert.equal(mocDungPhat(12_000, 12_000), null);
  assert.equal(mocDungPhat(12_000, 9_000), null);
  assert.equal(mocDungPhat(12_000, Number.NaN), null);
});


test("bo loc chi hien doan can nghe lai", () => {
  const doan = [
    { id: "a", needs_review: false },
    { id: "b", needs_review: true },
    { id: "c", needs_review: false },
    { id: "d", needs_review: true },
  ];

  assert.deepEqual(
    locDoanHienThi(doan, true).map((d) => d.id),
    ["b", "d"],
  );
  // Tat loc: giu NGUYEN thu tu va day du, khong sap xep lai.
  assert.deepEqual(
    locDoanHienThi(doan, false).map((d) => d.id),
    ["a", "b", "c", "d"],
  );
});
