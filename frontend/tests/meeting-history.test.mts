import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const meetingWorkspace = readFileSync(
  new URL("../components/meetings/MeetingWorkspace.tsx", import.meta.url),
  "utf8",
);

test("meeting history polling refreshes silently without replacing the populated list", () => {
  assert.match(
    meetingWorkspace,
    /setInterval\(\s*\(\) => void reloadHistory\(undefined, \{ background: true \}\),\s*3000,/,
  );
});

test("a failed background refresh preserves the last successful meeting history", () => {
  assert.match(meetingWorkspace, /if \(!options\.background\) setHistory\(\[\]\);/);
});
