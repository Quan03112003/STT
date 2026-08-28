import assert from "node:assert/strict";
import test from "node:test";

import { SourceSelectionState } from "../lib/sourceSelection.ts";

const sources = { audioJobIds: ["A", "B"], meetingIds: ["M"] };

test("initial refresh may select the requested default", () => {
  const state = new SourceSelectionState();
  assert.deepEqual(state.applyRefresh(state.beginRefresh(), sources, "A"), {
    kind: "audio_job",
    id: "A",
  });
});

test("explicit B survives polling and background object refresh", () => {
  const state = new SourceSelectionState();
  state.applyRefresh(state.beginRefresh(), sources, "A");
  state.select({ kind: "audio_job", id: "B" });
  assert.deepEqual(state.applyRefresh(state.beginRefresh(), sources, "A"), {
    kind: "audio_job",
    id: "B",
  });
});

test("stale A list response cannot overwrite B", () => {
  const state = new SourceSelectionState();
  const oldRequest = state.beginRefresh();
  state.select({ kind: "audio_job", id: "B" });
  const currentRequest = state.beginRefresh();
  assert.equal(state.applyRefresh(oldRequest, { audioJobIds: ["A"], meetingIds: [] }, "A"), null);
  assert.deepEqual(state.applyRefresh(currentRequest, sources, "A"), {
    kind: "audio_job",
    id: "B",
  });
});

test("a click during the first default request wins permanently", () => {
  const state = new SourceSelectionState();
  const request = state.beginRefresh();
  state.select({ kind: "audio_job", id: "B" });
  assert.deepEqual(state.applyRefresh(request, sources, "A"), {
    kind: "audio_job",
    id: "B",
  });
  assert.deepEqual(state.applyRefresh(state.beginRefresh(), sources, "A"), {
    kind: "audio_job",
    id: "B",
  });
});

test("clicking A again intentionally works", () => {
  const state = new SourceSelectionState();
  state.select({ kind: "audio_job", id: "B" });
  assert.deepEqual(state.select({ kind: "audio_job", id: "A" }), {
    kind: "audio_job",
    id: "A",
  });
});

test("selection can move between AudioJob and Meeting without corruption", () => {
  const state = new SourceSelectionState();
  state.select({ kind: "audio_job", id: "A" });
  state.select({ kind: "meeting", id: "M" });
  assert.deepEqual(state.applyRefresh(state.beginRefresh(), sources), {
    kind: "meeting",
    id: "M",
  });
  assert.deepEqual(state.select({ kind: "audio_job", id: "A" }), {
    kind: "audio_job",
    id: "A",
  });
});

test("failed refresh does not erase a selected source or its edit state owner", () => {
  const state = new SourceSelectionState();
  state.select({ kind: "audio_job", id: "B" });
  assert.deepEqual(
    state.applyRefresh(state.beginRefresh(), { audioJobIds: null, meetingIds: null }),
    { kind: "audio_job", id: "B" },
  );
});

test("deleting selected B chooses a valid fallback", () => {
  const state = new SourceSelectionState();
  state.select({ kind: "audio_job", id: "B" });
  assert.deepEqual(state.delete({ kind: "audio_job", id: "B" }, ["A"], ["M"]), {
    kind: "audio_job",
    id: "A",
  });
});
