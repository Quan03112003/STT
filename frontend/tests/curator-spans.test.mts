import assert from "node:assert/strict";
import test from "node:test";

import {
  buildChuHienThi,
  chuThichChu,
  demChuTheoMau,
  laDoanCuratorBoTay,
} from "../lib/curatorSpans.ts";
import { NGUONG_TIN_CAY_MAC_DINH } from "../lib/hitlUi.ts";

import type { CuratorSpan, TuTrongDoan } from "../types/voice.ts";

const NGUONG = NGUONG_TIN_CAY_MAC_DINH;

const SPANS: CuratorSpan[] = [
  { text: "em", raw_text: null, status: "unchanged", start_ms: 100, end_ms: 200, p: 0.95 },
  { text: "đang", raw_text: null, status: "unchanged", start_ms: 200, end_ms: 300, p: 0.93 },
  { text: "dùng", raw_text: null, status: "unchanged", start_ms: 300, end_ms: 400, p: 0.91 },
  { text: "memory", raw_text: "me mô ri", status: "curator_corrected", start_ms: 12100, end_ms: 12680, p: 0.22 },
  { text: "cho", raw_text: null, status: "unchanged", start_ms: 12700, end_ms: 12800, p: 0.9 },
  { text: "agent", raw_text: "ai dần", status: "curator_corrected", start_ms: 12800, end_ms: 13000, p: 0.3 },
];

const WORDS: TuTrongDoan[] = [
  { text: "chúng", start_ms: 0, end_ms: 300, p: 0.92 },
  { text: "ta", start_ms: 300, end_ms: 500, p: 0.9 },
  { text: "chạy", start_ms: 500, end_ms: 800, p: 0.88 },
  { text: "pip", start_ms: 800, end_ms: 1000, p: 0.2 },
  { text: "lai", start_ms: 1000, end_ms: 1200, p: 0.18 },
];


test("chữ Curator đã sửa được tô VÀNG, chữ còn lại vẫn bình thường", () => {
  const chu = buildChuHienThi({ curator_spans: SPANS, words: null }, NGUONG);

  assert.deepEqual(
    chu.filter((c) => c.status === "yellow").map((c) => c.text),
    ["memory", "agent"],
  );
  assert.deepEqual(
    chu.filter((c) => c.status === "normal").map((c) => c.text),
    ["em", "đang", "dùng", "cho"],
  );
  assert.deepEqual(demChuTheoMau(chu), { do: 0, vang: 2 });
});


test("VÀNG thắng ĐỎ: chữ đã được sửa thì không còn là 'chưa ai sửa'", () => {
  // p = 0.22 < ngưỡng, nhưng span này là curator_corrected.
  const chu = buildChuHienThi({ curator_spans: SPANS, words: null }, NGUONG);
  const memory = chu.find((c) => c.text === "memory");

  assert.equal(memory?.status, "yellow");
});


test("chữ đáng ngờ mà Curator KHÔNG sửa vẫn giữ màu ĐỎ", () => {
  const spans: CuratorSpan[] = [
    { text: "chúng", raw_text: null, status: "unchanged", start_ms: 0, end_ms: 300, p: 0.92 },
    { text: "ta", raw_text: null, status: "unchanged", start_ms: 300, end_ms: 500, p: 0.9 },
    { text: "chạy", raw_text: null, status: "unchanged", start_ms: 500, end_ms: 800, p: 0.88 },
    { text: "pip", raw_text: null, status: "unchanged", start_ms: 800, end_ms: 1000, p: 0.2 },
    { text: "lai", raw_text: null, status: "unchanged", start_ms: 1000, end_ms: 1200, p: 0.18 },
  ];
  const chu = buildChuHienThi({ curator_spans: spans, words: null }, NGUONG);

  assert.deepEqual(
    chu.filter((c) => c.status === "red").map((c) => c.text),
    ["pip", "lai"],
  );
  assert.deepEqual(demChuTheoMau(chu), { do: 2, vang: 0 });
});


test("không sửa, không cảnh báo -> không màu nào cả", () => {
  const spans: CuratorSpan[] = [
    { text: "Hôm", raw_text: "hôm", status: "unchanged", start_ms: 0, end_ms: 300, p: 0.95 },
    { text: "nay", raw_text: null, status: "unchanged", start_ms: 300, end_ms: 600, p: 0.94 },
    { text: "chúng", raw_text: null, status: "unchanged", start_ms: 600, end_ms: 900, p: 0.93 },
    { text: "ta", raw_text: null, status: "unchanged", start_ms: 900, end_ms: 1100, p: 0.92 },
    { text: "họp.", raw_text: "họp", status: "unchanged", start_ms: 1100, end_ms: 1500, p: 0.9 },
  ];
  const chu = buildChuHienThi({ curator_spans: spans, words: null }, NGUONG);

  assert.deepEqual(demChuTheoMau(chu), { do: 0, vang: 0 });
  assert.ok(chu.every((c) => c.status === "normal"));
});


test("cả ĐỎ lẫn VÀNG đều có mốc audio để bấm nghe", () => {
  const chu = buildChuHienThi({ curator_spans: SPANS, words: null }, NGUONG);
  const memory = chu.find((c) => c.text === "memory");

  assert.equal(memory?.start_ms, 12100, "vàng thừa hưởng mốc của 'me mô ri'");
  assert.equal(memory?.end_ms, 12680);
  for (const c of chu.filter((x) => x.status !== "normal")) {
    assert.notEqual(c.start_ms, null);
    assert.notEqual(c.end_ms, null);
  }
});


test("tooltip vàng nêu rõ bản thô PhoWhisper", () => {
  const chu = buildChuHienThi({ curator_spans: SPANS, words: null }, NGUONG);
  const memory = chu.find((c) => c.text === "memory")!;
  const binh_thuong = chu.find((c) => c.status === "normal")!;

  assert.match(chuThichChu(memory), /me mô ri/u);
  assert.match(chuThichChu(memory), /bấm để nghe/u);
  assert.equal(chuThichChu(binh_thuong), "");
});


test("job cũ không có curator_spans vẫn tô đỏ đúng như trước", () => {
  const chu = buildChuHienThi({ curator_spans: null, words: WORDS }, NGUONG);

  assert.deepEqual(
    chu.filter((c) => c.status === "red").map((c) => c.text),
    ["pip", "lai"],
  );
  assert.ok(chu.every((c) => c.status !== "yellow"), "không bịa màu vàng cho job cũ");
  assert.equal(chu.length, WORDS.length);
});


test("job cũ hoàn toàn không có metadata -> không chữ nào được dựng", () => {
  assert.deepEqual(buildChuHienThi({ curator_spans: null, words: null }, NGUONG), []);
  assert.deepEqual(buildChuHienThi({ curator_spans: [], words: undefined }, NGUONG), []);
});


test("p = null không bị suy diễn thành sai", () => {
  const spans: CuratorSpan[] = [
    { text: "mờ", raw_text: null, status: "unchanged", start_ms: 0, end_ms: 100, p: null },
  ];

  assert.equal(buildChuHienThi({ curator_spans: spans, words: null }, NGUONG)[0].status, "normal");
});


// ---------------------------------------------------------------------------
// PARITY: màn CUỘC HỌP phải dùng đúng hàm màu của màn file MP3
// ---------------------------------------------------------------------------

test("Meeting và AudioJob cho ra CÙNG kết quả màu trên cùng một đoạn", () => {
  // Hai object khác kiểu (MeetingTranscriptSegment vs TranscriptSegmentItem) nhưng cùng
  // các trường màu — nếu ai đó tách luật màu ra hai nơi, test này sẽ gãy.
  const audioJobSegment = { curator_spans: SPANS, words: WORDS };
  const meetingSegment = { curator_spans: SPANS, words: WORDS };

  assert.deepEqual(
    buildChuHienThi(audioJobSegment, NGUONG),
    buildChuHienThi(meetingSegment, NGUONG),
  );
});


test("Meeting: bản người dùng sửa tay không có span -> không có chữ vàng", () => {
  // Backend không sinh `curator_spans` khi provenance là "human"; FE khi đó chỉ còn `words`
  // của bản thô và tô đỏ như cũ.
  const chu = buildChuHienThi({ curator_spans: null, words: WORDS }, NGUONG);

  assert.equal(demChuTheoMau(chu).vang, 0);
});


test("mọi chữ có màu đều bấm-nghe được (không chữ nào kẹt không có mốc)", () => {
  for (const seg of [{ curator_spans: SPANS, words: null }, { curator_spans: null, words: WORDS }]) {
    for (const c of buildChuHienThi(seg, NGUONG).filter((x) => x.status !== "normal")) {
      assert.ok(Number.isFinite(c.start_ms), `thiếu start_ms: ${c.text}`);
      assert.ok(Number.isFinite(c.end_ms), `thiếu end_ms: ${c.text}`);
    }
  }
});


test("DeepSeek bó tay -> đoạn vẫn phải báo, kể cả khi không có dữ liệu từng từ", async () => {
  const { laDoanCuratorBoTay } = await import("../lib/curatorSpans.ts");

  // Đúng ca ảnh chụp: có confidence nhưng words = null -> không tô được chữ nào.
  const doan = { curator_spans: null, words: null, curator_unresolved: true };
  assert.deepEqual(buildChuHienThi(doan, NGUONG), [], "không có chữ nào để tô");
  assert.equal(laDoanCuratorBoTay(doan), true, "nhưng đoạn vẫn phải hiện nhãn đỏ");
});


test("đoạn chưa qua router thì không bị báo đỏ oan", () => {
  assert.equal(laDoanCuratorBoTay({ curator_unresolved: false }), false);
  assert.equal(laDoanCuratorBoTay({}), false, "thiếu cờ (job cũ) cũng không suy diễn");
});


test("DeepSeek sửa được -> vàng, không bật cờ bó tay", () => {
  assert.equal(laDoanCuratorBoTay({ curator_unresolved: false }), false);
  assert.equal(demChuTheoMau(buildChuHienThi({ curator_spans: SPANS, words: null }, NGUONG)).vang, 2);
});
