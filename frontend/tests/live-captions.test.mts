import assert from "node:assert/strict";
import test from "node:test";

import { getLiveCaptionMediaPolicy } from "../lib/liveCaptions.ts";

test("Live Captions ON streams PCM, prewarms STT, and keeps durable recording", () => {
  assert.deepEqual(getLiveCaptionMediaPolicy(true), {
    streamPcm: true,
    prewarmStreamingStt: true,
    showLiveTranscript: true,
    recordDurably: true,
  });
});

test("Live Captions OFF skips streaming while durable recording remains enabled", () => {
  assert.deepEqual(getLiveCaptionMediaPolicy(false), {
    streamPcm: false,
    prewarmStreamingStt: false,
    showLiveTranscript: false,
    recordDurably: true,
  });
});
