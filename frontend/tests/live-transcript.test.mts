import assert from "node:assert/strict";
import test from "node:test";

import {
  getLiveTranscriptDisplayState,
  mergeLiveTranscriptItems,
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
  };
}

function orderedItem(id: string, startedAt: number, sequence: number): LiveTranscriptItem {
  return {
    ...item(id, true),
    id,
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
