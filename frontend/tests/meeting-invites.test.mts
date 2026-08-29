import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const appShell = readFileSync(
  new URL("../components/layout/AppShell.tsx", import.meta.url),
  "utf8",
);
const meetingWorkspace = readFileSync(
  new URL("../components/meetings/MeetingWorkspace.tsx", import.meta.url),
  "utf8",
);
const api = readFileSync(new URL("../lib/api.ts", import.meta.url), "utf8");

test("meeting notification names inviter and meeting with accept and decline actions", () => {
  assert.match(appShell, /mời bạn vào cuộc họp/);
  assert.match(appShell, /"Đồng ý"/);
  assert.match(appShell, />Từ chối<\/button>/);
  assert.match(appShell, /}, 3_000\);/);
});

test("declining an invitation calls its dedicated backend endpoint", () => {
  assert.match(api, /declineMeetingInvite/);
  assert.match(appShell, /api\.declineMeetingInvite\(invite\.id\)/);
});

test("an already-existing invite is rendered as a green success toast", () => {
  assert.match(meetingWorkspace, /error\.status === 409/);
  assert.match(meetingWorkspace, /error\.message\.includes\("đã nhận lời mời"\)/);
  assert.match(meetingWorkspace, /thongBaoOk\(`Đã gửi email mời tới \$\{recipient\}`\)/);
});

test("accepting uses a unique invite token and auto-join reacts on same-page navigation", () => {
  assert.match(appShell, /invite=\$\{encodeURIComponent\(invite\.id\)\}/);
  assert.match(meetingWorkspace, /handledInviteIdRef/);
  assert.match(meetingWorkspace, /searchParams\.get\("invite"\)/);
  assert.match(meetingWorkspace, /handleJoin\(invitedRoomName, \{ autoEnter: true \}\)/);
});
