import assert from "node:assert/strict";
import test from "node:test";

import { mergeSpeakerNameDefaults } from "../lib/speakerIdentityUi.ts";

test("high-confidence voice match prefills the speaker editor", () => {
  assert.deepEqual(
    mergeSpeakerNameDefaults({}, [{
      canonical: "SPEAKER_01",
      suggestedName: "Nguyễn Đức Hải",
      matchStatus: "high_confidence",
    }]),
    { SPEAKER_01: "Nguyễn Đức Hải" },
  );
});

test("review match stays anonymous until a human confirms it", () => {
  assert.deepEqual(
    mergeSpeakerNameDefaults({}, [{
      canonical: "SPEAKER_01",
      suggestedName: "Nguyễn Đức Hải",
      matchStatus: "review",
    }]),
    { SPEAKER_01: "" },
  );
});

test("background refetch cannot overwrite a manual correction", () => {
  assert.deepEqual(
    mergeSpeakerNameDefaults(
      { SPEAKER_01: "Nguyễn Công Hoàng" },
      [{
        canonical: "SPEAKER_01",
        suggestedName: "Nguyễn Đức Hải",
        matchStatus: "high_confidence",
      }],
    ),
    { SPEAKER_01: "Nguyễn Công Hoàng" },
  );
});

test("same file-local label without a voice suggestion is never treated as identity", () => {
  assert.deepEqual(
    mergeSpeakerNameDefaults({}, [{
      canonical: "SPEAKER_00",
      suggestedName: null,
      matchStatus: null,
    }]),
    { SPEAKER_00: "" },
  );
});
