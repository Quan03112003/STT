import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const voicePanel = readFileSync(
  new URL("../components/voice/VoiceAiPanel.tsx", import.meta.url),
  "utf8",
);
const meetingPanel = readFileSync(
  new URL("../components/voice/MeetingSourcePanel.tsx", import.meta.url),
  "utf8",
);
const api = readFileSync(new URL("../lib/api.ts", import.meta.url), "utf8");

test("both AI surfaces require styled confirmation before cancellation", () => {
  for (const source of [voicePanel, meetingPanel]) {
    assert.match(source, /title="Huỷ tiến trình\?"/);
    assert.match(source, /Tiếp tục xử lý/);
    assert.match(source, /Xác nhận huỷ/);
  }
});

test("cancel requests target the exact operation run id", () => {
  assert.match(api, /operations\/\$\{runId\}\/cancel/);
  assert.match(voicePanel, /cancelActiveOperation/);
  assert.match(meetingPanel, /activeOperation\.run_id/);
});

test("cancel-requested state cannot leave an active repeated cancel button", () => {
  assert.match(voicePanel, /status === "cancel_requested"/);
  assert.match(meetingPanel, /status === "cancel_requested"/);
  assert.match(voicePanel, /Đang huỷ\.\.\./);
  assert.match(meetingPanel, /Đang huỷ\.\.\./);
});
