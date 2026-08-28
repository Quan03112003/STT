import assert from "node:assert/strict";
import test from "node:test";

import {
  getLiveTranscriptDisplayState,
  mergeLiveTranscriptItems,
  resolveMeetingClockAnchor,
  type LiveTranscriptItem,
} from "../lib/liveTranscript.ts";

function item(text: string, isFinal: boolean): LiveTranscriptItem {
  return {
    id: "utterance-1",
    meeting_id: "meeting-1",
    speaker_user_id: "user-1",
    speaker_name: "An",
    start_ms: 0,
    end_ms: 1000,
    text,
    is_final: isFinal,
    utterance_id: "utterance-1",
  };
}

function orderedItem(id: string, startedAt: number, sequence: number): LiveTranscriptItem {
  return {
    ...item(id, true),
    id,
    // Phải ghi đè cả `utterance_id`: `item()` gắn cứng "utterance-1", mà danh tính hàng bây
    // giờ lấy theo `utterance_id` trước. Thiếu dòng này thì mọi utterance trong test gộp làm
    // một — test tưởng đang kiểm thứ tự nhưng thực chất chỉ còn một hàng.
    utterance_id: id,
    text: id,
    stream_session_id: "session-1",
    utterance_sequence: sequence,
    utterance_started_at_ms: startedAt,
  };
}

test("partial and final updates replace one bubble", () => {
  const partial = mergeLiveTranscriptItems([], [item("xin", false)]);
  const final = mergeLiveTranscriptItems(partial, [item("xin chào", true)]);

  assert.equal(final.length, 1);
  assert.equal(final[0].text, "xin chào");
  assert.equal(final[0].is_final, true);
});

test("recognizing, stable partial, and final reuse one utterance", () => {
  const recognizing = item("", false);
  recognizing.display_state = "recognizing";
  const stable = item("Hôm nay chúng ta", false);
  stable.display_state = "stable_partial";
  const finalItem = item("Hôm nay chúng ta kiểm tra dự án.", true);
  finalItem.display_state = "final";

  const state1 = mergeLiveTranscriptItems([], [recognizing]);
  const state2 = mergeLiveTranscriptItems(state1, [stable]);
  const state3 = mergeLiveTranscriptItems(state2, [finalItem]);

  assert.equal(state1.length, 1);
  assert.equal(getLiveTranscriptDisplayState(state1[0]), "recognizing");
  assert.equal(state2.length, 1);
  assert.equal(state2[0].text, "Hôm nay chúng ta");
  assert.equal(state3.length, 1);
  assert.equal(getLiveTranscriptDisplayState(state3[0]), "final");
});

test("idle terminal event removes an unrecognized bubble for websocket and polling merge", () => {
  const recognizing = item("", false);
  recognizing.display_state = "recognizing";
  const idle = item("", false);
  idle.display_state = "idle";

  const merged = mergeLiveTranscriptItems([recognizing], [idle]);
  assert.deepEqual(merged, []);
});

test("late ASR completion is displayed in speech-start order", () => {
  const spokenFirst = orderedItem("spoken-first", 1_000, 3);
  const completedFirst = orderedItem("completed-first", 2_000, 4);

  const merged = mergeLiveTranscriptItems([], [completedFirst, spokenFirst]);

  assert.deepEqual(merged.map((entry) => entry.id), ["spoken-first", "completed-first"]);
});

test("same utterance keeps its speech position when partial becomes final", () => {
  const earlier = orderedItem("earlier", 1_000, 3);
  const partial = { ...orderedItem("same", 2_000, 4), text: "xin", is_final: false };
  const later = orderedItem("later", 3_000, 5);
  const current = mergeLiveTranscriptItems([], [later, partial, earlier]);
  const finalItem = { ...partial, text: "xin chào", is_final: true };

  const merged = mergeLiveTranscriptItems(current, [finalItem]);

  assert.deepEqual(merged.map((entry) => entry.id), ["earlier", "same", "later"]);
  assert.equal(merged[1].text, "xin chào");
});

test("simultaneous participants use stable participant tie-breaker", () => {
  const quan = { ...orderedItem("quan", 20_000, 7), speaker_user_id: "user-b" };
  const hung = { ...orderedItem("hung", 20_000, 7), speaker_user_id: "user-a" };

  const merged = mergeLiveTranscriptItems([], [quan, hung]);

  assert.deepEqual(merged.map((entry) => entry.id), ["hung", "quan"]);
});

test("five partials still render exactly one speaker utterance", () => {
  let current: LiveTranscriptItem[] = [];
  for (const text of ["Hôm", "Hôm nay", "Hôm nay chúng ta", "Hôm nay chúng ta kiểm", "Hôm nay chúng ta kiểm tra"]) {
    current = mergeLiveTranscriptItems(current, [{ ...item(text, false), display_state: "stable_partial" }]);
  }

  assert.equal(current.length, 1);
  assert.equal(current[0].text, "Hôm nay chúng ta kiểm tra");
});


test("an older revision cannot overwrite a newer partial", () => {
  const newer = { ...item("Hôm nay chúng ta", false), revision: 3 };
  const older = { ...item("Hôm nay", false), revision: 2 };
  const merged = mergeLiveTranscriptItems([newer], [older]);
  assert.equal(merged.length, 1);
  assert.equal(merged[0].text, "Hôm nay chúng ta");
});


test("a late partial cannot overwrite a final utterance", () => {
  const finalItem = { ...item("Câu hoàn chỉnh", true), revision: 4 };
  const latePartial = { ...item("Câu", false), revision: 5 };
  const merged = mergeLiveTranscriptItems([finalItem], [latePartial]);
  assert.equal(merged.length, 1);
  assert.equal(merged[0].text, "Câu hoàn chỉnh");
  assert.equal(merged[0].is_final, true);
});


test("history and websocket ids collapse by utterance identity", () => {
  // Cùng một utterance đến từ hai đường (history + WebSocket) phải là MỘT hàng.
  const tuHistory = { ...item("Xin chào", true), id: "history-row", revision: 2 };
  const tuWebsocket = { ...item("Xin chào", true), id: "ws-row", revision: 2 };
  const merged = mergeLiveTranscriptItems([tuHistory], [tuWebsocket]);
  assert.equal(merged.length, 1);
});


test("identical text from different utterance ids is preserved", () => {
  // §18 — KHÔNG BAO GIỜ khử trùng theo chữ: hai lần nói "Đồng ý." là hai lượt thật.
  const mot = { ...orderedItem("dong-y-1", 1_000, 1), text: "Đồng ý." };
  const hai = { ...orderedItem("dong-y-2", 9_000, 2), text: "Đồng ý." };
  const merged = mergeLiveTranscriptItems([], [mot, hai]);
  assert.equal(merged.length, 2);
});


test("resolving speaker identity updates the same row instead of adding one", () => {
  const chuaBiet = { ...item("Xin chào", false), speaker_name: "Participant", revision: 1 };
  const daBiet = { ...item("Xin chào cả nhà", true), speaker_name: "Nguyễn Xuân Hùng", revision: 2 };
  const merged = mergeLiveTranscriptItems([chuaBiet], [daBiet]);
  assert.equal(merged.length, 1);
  assert.equal(merged[0].speaker_name, "Nguyễn Xuân Hùng");
});


test("meeting clock stays anchored to started_at across capture restarts", () => {
  // Mute/unmute tạo capture session mới; đồng hồ transcript KHÔNG được về 0.
  const startedAt = "2026-08-29T10:00:00.000Z";
  const mocHop = Date.parse(startedAt);
  const lanDau = resolveMeetingClockAnchor(null, startedAt, mocHop + 3_000);
  const sauKhiUnmute = resolveMeetingClockAnchor(lanDau, startedAt, mocHop + 20_000);
  assert.equal(lanDau.startedAtMs, mocHop);
  assert.equal(sauKhiUnmute.startedAtMs, mocHop, "capture restart đã đẩy mốc 00:00 về hiện tại");
  assert.equal(sauKhiUnmute.anchored, true);
});


test("a temporary clock anchor is re-anchored once started_at arrives", () => {
  const tam = resolveMeetingClockAnchor(null, null, 1_000);
  assert.equal(tam.anchored, false);
  const that = resolveMeetingClockAnchor(tam, "2026-08-29T10:00:00.000Z", 5_000);
  assert.equal(that.anchored, true);
  assert.equal(that.startedAtMs, Date.parse("2026-08-29T10:00:00.000Z"));
});


test("utterances from different capture sessions stay in meeting chronology", () => {
  const truocKhiMute = {
    ...orderedItem("truoc-mute", 3_000, 1),
    stream_session_id: "session-1",
    speech_started_at_ms: 3_000,
  };
  const sauKhiUnmute = {
    ...orderedItem("sau-unmute", 21_000, 1),
    stream_session_id: "session-2",
    speech_started_at_ms: 21_000,
  };
  const merged = mergeLiveTranscriptItems([], [sauKhiUnmute, truocKhiMute]);
  assert.deepEqual(merged.map((entry) => entry.id), ["truoc-mute", "sau-unmute"]);
});
