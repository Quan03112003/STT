import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  adjacentUnresolvedWarning,
  applyTranscriptWarningCorrection,
  buildTranscriptWarnings,
  buildTranscriptWordTokens,
  buildTranscriptReviewPayload,
  formatTranscriptTimestamp,
  getSpeakerColorIndex,
  getSpeakerInitials,
  prepareTranscriptReviewRows,
  resolveTranscriptWarning,
  transcriptWordsMatchText,
  updateTranscriptReviewRow,
  warningContextText,
} from "../lib/transcriptReview.ts";
import { reviewAudioWindow } from "../lib/hitlUi.ts";
import type { MeetingTranscript } from "../types/meeting.ts";

function transcript(): MeetingTranscript {
  return {
    meeting_id: "meeting-1",
    title: "Họp dự án",
    total_duration_sec: 62,
    status: "done",
    progress_stage: "transcript_ready",
    progress_pct: 100,
    recording_url: "/api/v1/meetings/meeting-1/recording",
    confidence_threshold: 0.55,
    speakers: [
      {
        speaker_user_id: "hung",
        speaker_label: "Host - Nguyễn Xuân Hùng",
        display_name: "Nguyễn Xuân Hùng",
        avatar_url: null,
        is_host: true,
      },
      {
        speaker_user_id: "quan",
        speaker_label: "Member - Hoàng Minh Quân",
        display_name: "Hoàng Minh Quân",
        avatar_url: null,
        is_host: false,
      },
    ],
    blocks: [{
      block_id: "B1",
      header: "B1",
      start_ms: 0,
      end_ms: 40_000,
      segments: [
        {
          id: "S3", start_ms: 33_120, end_ms: 38_000, text_raw: "Ba", text_cleaned: "", speaker_label: null, speaker_user_id: null,
          confidence: 0.3, needs_review: true, words: [{ text: "Ba", start_ms: 33_120, end_ms: 33_500, p: 0.3 }],
        },
        {
          id: "S1", start_ms: 2_120, end_ms: 8_000, text_raw: "Một", text_cleaned: "", speaker_label: "Host", speaker_user_id: "hung",
          confidence: 0.9, needs_review: false, words: [{ text: "Một", start_ms: 2_120, end_ms: 2_500, p: 0.9 }],
        },
        {
          id: "S2", start_ms: 14_330, end_ms: 20_000, text_raw: "Hai", text_cleaned: "", speaker_label: "SPEAKER_01", speaker_user_id: null,
          confidence: 0.2, needs_review: true, words: [{ text: "Hai", start_ms: 14_330, end_ms: 14_700, p: 0.2 }],
        },
      ],
    }],
  };
}

test("speaker display name, initials and safe fallback are deterministic", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  assert.equal(rows[0].speaker_name, "Nguyễn Xuân Hùng");
  assert.equal(getSpeakerInitials(rows[0].speaker_name), "NH");
  assert.equal(getSpeakerColorIndex(rows[0].speaker_name), getSpeakerColorIndex("Nguyễn Xuân Hùng"));
  assert.equal(rows[1].speaker_name, "SPEAKER_01");
  assert.equal(rows[2].speaker_name, "Người nói 1");
});

test("a single known participant deterministically owns otherwise unresolved segments", () => {
  const input = transcript();
  input.speakers = [input.speakers[0]];
  const rows = prepareTranscriptReviewRows(input);
  assert.equal(rows[1].speaker_name, "Nguyễn Xuân Hùng");
  assert.equal(rows[2].speaker_name, "Nguyễn Xuân Hùng");
});

test("meeting-relative millisecond timestamps render as readable clocks", () => {
  assert.equal(formatTranscriptTimestamp(2_120), "00:02");
  assert.equal(formatTranscriptTimestamp(14_330), "00:14");
  assert.equal(formatTranscriptTimestamp(3_661_000), "01:01:01");
});

test("segments are sorted by speech start and stable id tie-breaker", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  assert.deepEqual(rows.map((row) => row.start_ms), [2_120, 14_330, 33_120]);
});

test("editing one row preserves other segments and approve payload uses edits", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  const edited = updateTranscriptReviewRow(rows, rows[1].key, "Hai đã sửa");
  assert.equal(edited[0].text_raw, "Một");
  assert.equal(edited[1].text_raw, "Hai đã sửa");
  assert.equal(edited[2].text_raw, "Ba");
  assert.equal(buildTranscriptReviewPayload(edited).segments[1].text_raw, "Hai đã sửa");
  assert.equal(transcriptWordsMatchText(edited[1]), false);
});

/*
 * Soát transcript là bước TỰ CHỌN: không có hàm nào quyết định "được phép tóm tắt chưa".
 * Khoá lại việc đã xoá `canStartMeetingSummary` để không ai lặng lẽ dựng lại cổng chặn.
 */
test("no approval gate stands between transcript review and summary", async () => {
  const module_ = await import("../lib/transcriptReview.ts");
  assert.equal(
    "canStartMeetingSummary" in module_,
    false,
    "canStartMeetingSummary vẫn còn — cổng chặn tóm tắt theo trạng thái duyệt đã quay lại",
  );
});

test("low-confidence words are warnings while high-confidence words stay normal", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  assert.equal(buildTranscriptWordTokens(rows[0], 0.55)[0].is_warning, false);
  assert.equal(buildTranscriptWordTokens(rows[1], 0.55)[0].is_warning, true);
});

test("selecting a warning resolves the correct word and keeps the card speaker", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  const warnings = buildTranscriptWarnings(rows, 0.55);
  const selected = warnings.find((warning) => warning.key === `${rows[1].key}:word:0`);
  assert.equal(selected?.text, "Hai");
  assert.equal(selected?.speaker_name, rows[1].speaker_name);
  assert.equal(warningContextText(rows[1], 0), "Hai");
});

test("audio review includes 1.5 second context and clamps at both boundaries", () => {
  assert.deepEqual(reviewAudioWindow(4_000, 4_500, 10_000), { start_ms: 2_500, end_ms: 6_000 });
  assert.deepEqual(reviewAudioWindow(200, 500, 10_000), { start_ms: 0, end_ms: 2_000 });
  assert.deepEqual(reviewAudioWindow(9_400, 9_800, 10_000), { start_ms: 7_900, end_ms: 10_000 });
});

test("applying a correction updates only the selected word and clears its red state", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  const selected = buildTranscriptWarnings(rows, 0.55)[0];
  const edited = applyTranscriptWarningCorrection(rows, selected, "Hai đúng");
  const resolved = resolveTranscriptWarning(new Set(), selected.key);
  assert.equal(edited[selected.row_index].text_raw, "Hai đúng");
  assert.equal(edited[0].text_raw, "Một");
  assert.equal(buildTranscriptWordTokens(edited[selected.row_index], 0.55, resolved)[0].is_warning, false);
});

test("skip marks one warning reviewed and moves to the next unresolved card", () => {
  const rows = prepareTranscriptReviewRows(transcript());
  const warnings = buildTranscriptWarnings(rows, 0.55);
  const resolved = resolveTranscriptWarning(new Set(), warnings[0].key);
  const next = adjacentUnresolvedWarning(warnings, resolved, warnings[0].key, 1);
  assert.equal(resolved.has(warnings[0].key), true);
  assert.equal(next?.row_key, rows[2].key);
});

test("previous and next navigation wrap across transcript cards", () => {
  const warnings = buildTranscriptWarnings(prepareTranscriptReviewRows(transcript()), 0.55);
  assert.equal(adjacentUnresolvedWarning(warnings, new Set(), warnings[0].key, 1)?.key, warnings[1].key);
  assert.equal(adjacentUnresolvedWarning(warnings, new Set(), warnings[0].key, -1)?.key, warnings[1].key);
});

test("no confidence metadata renders without warnings or crashes", () => {
  const input = transcript();
  for (const segment of input.blocks[0].segments) {
    segment.confidence = null;
    segment.needs_review = false;
    segment.words = null;
  }
  const rows = prepareTranscriptReviewRows(input);
  assert.deepEqual(buildTranscriptWarnings(rows, input.confidence_threshold), []);
  assert.equal(buildTranscriptReviewPayload(rows).segments.length, 3);
});

test("review CSS protects long Vietnamese text and mobile width", () => {
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(css, /\.transcript-review-textarea[\s\S]*overflow-y:hidden/);
  assert.match(css, /\.transcript-review-textarea[\s\S]*overflow-wrap:anywhere/);
  assert.match(css, /@media\(max-width:640px\)[\s\S]*\.transcript-review-card/);
});
