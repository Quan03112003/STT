import assert from "node:assert/strict";
import test from "node:test";

import { buocTienDo, soHienThi } from "../lib/tienDoMuot.ts";
import { moTaLoiMic } from "../lib/loiMic.ts";
import { timChu, doDaiChuTaiViTri } from "../lib/timChu.ts";

import { apiErrorFromResponse, errorMessageFromUnknown } from "../lib/apiError.ts";
import {
  NGUONG_TIN_CAY_MAC_DINH,
  chamTungTu,
  demTuTe,
  countFieldsNeedingReview,
  doanNgheKhongRo,
  locDoanHienThi,
  mocDungPhat,
  mucCanhBao,
} from "../lib/hitlUi.ts";


test("ApiError preserves the backend error code", async () => {
  const response = new Response(
    JSON.stringify({
      error: {
        code: "stt_confidence_unavailable",
        message: "Không có dữ liệu độ tin cậy STT",
      },
    }),
    {
      status: 409,
      headers: { "Content-Type": "application/json" },
    },
  );

  const error = await apiErrorFromResponse(response);

  assert.equal(error.status, 409);
  assert.equal(error.code, "stt_confidence_unavailable");
});


test("FastAPI validation arrays become readable messages, never [object Object]", async () => {
  const response = new Response(
    JSON.stringify({
      detail: [
        {
          type: "string_too_long",
          loc: ["body", "segments", 0, "text"],
          msg: "String should have at most 5000 characters",
          input: "very long transcript",
        },
      ],
    }),
    {
      status: 422,
      headers: { "Content-Type": "application/json" },
    },
  );

  const error = await apiErrorFromResponse(response);

  assert.equal(error.message, "segments.0.text: String should have at most 5000 characters");
  assert.doesNotMatch(error.message, /\[object Object\]/u);
});


test("shared error formatting handles strings, message objects, Error, and unknown values", () => {
  assert.equal(errorMessageFromUnknown("Lỗi văn bản"), "Lỗi văn bản");
  assert.equal(errorMessageFromUnknown({ message: "Không thể lưu" }), "Không thể lưu");
  assert.equal(errorMessageFromUnknown(new Error("Mất kết nối")), "Mất kết nối");
  assert.equal(errorMessageFromUnknown({ reason: { nested: true } }), "Đã xảy ra lỗi không xác định");
});


/*
 * Cảnh báo độ tin cậy thấp là TƯ VẤN, không phải cổng chặn.
 *
 * `hitlUi` không còn export hàm quyết định "có chặn/có cần bỏ qua không" — đó chính là
 * bằng chứng của quy tắc mới. Test dưới đây khoá lại: module chỉ còn các hàm ĐO ĐẾM và
 * HIỂN THỊ, không có hàm nào sinh ra trạng thái chặn.
 */
test("hitlUi exposes no gating helper — warnings are advisory only", async () => {
  const hitlUi = await import("../lib/hitlUi.ts");
  for (const ten of ["shouldShowSttConfidenceBypass", "STT_CONFIDENCE_BYPASS_LABEL"]) {
    assert.equal(
      ten in hitlUi,
      false,
      `${ten} vẫn còn — cổng chặn tóm tắt theo độ tin cậy đã bị dựng lại`,
    );
  }
});


test("counting low-confidence segments never implies blocking", () => {
  const segments = [
    { confidence: 0.1, needs_review: true },
    { confidence: 0.2, needs_review: true },
    { confidence: 0.9, needs_review: false },
  ];
  assert.equal(countFieldsNeedingReview(segments), 2);
  assert.equal(locDoanHienThi(segments, true).length, 2);
});


test("review count decreases immediately after one field is confirmed", () => {
  const before = [
    { needs_review: true },
    { needs_review: true },
  ];
  const after = before.map((field, index) => (
    index === 0 ? { ...field, needs_review: false } : field
  ));

  assert.equal(countFieldsNeedingReview(before), 2);
  assert.equal(countFieldsNeedingReview(after), 1);
});

test("nghe lai mot doan thi dung o cuoi doan, khong chay tiep het file", () => {
  // Truoc khi sua: bam nghe mot doan nghe khong ro thi audio tua toi start_ms roi chay
  // tiep den het ban ghi. Day la thao tac lap lai nhieu nhat o man HITL nay.
  assert.equal(mocDungPhat(12_000, 15_500), 15_500);
});


test("thieu end_ms thi phat tiep khong gioi han, khong dung ngay", () => {
  // Du lieu hong thi tha phat dai con hon dung tuc thi — dung ngay lam nguoi dung tuong
  // nut hong.
  assert.equal(mocDungPhat(12_000, null), null);
  assert.equal(mocDungPhat(12_000, undefined), null);
});


test("end_ms khong lon hon start_ms thi bo qua moc dung", () => {
  assert.equal(mocDungPhat(12_000, 12_000), null);
  assert.equal(mocDungPhat(12_000, 9_000), null);
  assert.equal(mocDungPhat(12_000, Number.NaN), null);
});


test("bo loc chi hien doan can nghe lai", () => {
  const doan = [
    { id: "a", confidence: 0.9, needs_review: false },
    { id: "b", confidence: 0.9, needs_review: true },
    { id: "c", confidence: 0.9, needs_review: false },
    { id: "d", confidence: 0.9, needs_review: true },
  ];

  assert.deepEqual(
    locDoanHienThi(doan, true).map((d) => d.id),
    ["b", "d"],
  );
  // Tat loc: giu NGUYEN thu tu va day du, khong sap xep lai.
  assert.deepEqual(
    locDoanHienThi(doan, false).map((d) => d.id),
    ["a", "b", "c", "d"],
  );
});

test("doan 0% van bi canh bao du co needs_review chua bat", () => {
  // DAY LA LOI THAT da thay tren may: job 98 doan co 71 doan duoi nguong ma KHONG doan nao
  // duoc gan co (transcribe truoc khi co tinh nang). Man HITL to doan 0% thanh mau
  // "may nghe ro" — dung nguoc voi su that.
  const doan0 = { confidence: 0.0, needs_review: false };
  assert.equal(doanNgheKhongRo(doan0), true);
  assert.equal(mucCanhBao(doan0), "nang");

  const doan4 = { confidence: 0.04, needs_review: false };
  assert.equal(doanNgheKhongRo(doan4), true);
  assert.equal(mucCanhBao(doan4), "nang");
});


test("doan tren nguong khong bi canh bao", () => {
  const doan80 = { confidence: 0.8, needs_review: false };
  assert.equal(doanNgheKhongRo(doan80), false);
  assert.equal(mucCanhBao(doan80), "khong");
});


test("co needs_review bat thi tin co, du diem cao", () => {
  // Worker co the biet them thu FE khong thay -> lay HOP hai tin hieu, khong thay the.
  const s = { confidence: 0.95, needs_review: true };
  assert.equal(doanNgheKhongRo(s), true);
  assert.equal(mucCanhBao(s), "vua");
});


test("phan muc nang/vua theo nua nguong", () => {
  const ng = NGUONG_TIN_CAY_MAC_DINH;          // 0,55 -> nua nguong 0,275
  assert.equal(mucCanhBao({ confidence: 0.20, needs_review: false }, ng), "nang");
  assert.equal(mucCanhBao({ confidence: 0.40, needs_review: false }, ng), "vua");
  assert.equal(mucCanhBao({ confidence: 0.60, needs_review: false }, ng), "khong");
});


test("khong do duoc do tin cay thi KHONG suy dien la te", () => {
  // Cung triet ly `facts.embedding IS NULL` khong chan RAG: thieu tin hieu thi bo qua.
  assert.equal(doanNgheKhongRo({ confidence: null, needs_review: false }), false);
  assert.equal(mucCanhBao({ confidence: null, needs_review: false }), "khong");
});


test("bo loc bat theo diem, khong chi theo co", () => {
  const doan = [
    { id: "a", confidence: 0.90, needs_review: false },
    { id: "b", confidence: 0.00, needs_review: false },   // co chua bat, van phai lot luoi
    { id: "c", confidence: 0.70, needs_review: false },
    { id: "d", confidence: 0.30, needs_review: false },
  ];
  assert.deepEqual(locDoanHienThi(doan, true).map((d) => d.id), ["b", "d"]);
});


test("nguong tuy bien duoc ton trong", () => {
  const s = { confidence: 0.70, needs_review: false };
  assert.equal(doanNgheKhongRo(s, 0.55), false);
  assert.equal(doanNgheKhongRo(s, 0.80), true);   // backend nang nguong -> FE phai theo
});

test("to do dung tu duoi nguong, khong to ca cau", () => {
  const words = [
    { text: "xin",  start_ms: 0,   end_ms: 200, p: 0.98 },
    { text: "chao", start_ms: 200, end_ms: 400, p: 0.03 },   // thu pham
    { text: "cac",  start_ms: 400, end_ms: 600, p: 0.91 },
    { text: "ban",  start_ms: 600, end_ms: 800, p: 0.88 },
  ];
  const cham = chamTungTu(words);
  assert.deepEqual(cham.map((t) => t.te), [false, true, false, false]);
  assert.equal(demTuTe(cham), 1);
});


test("job cu khong co du lieu tu -> mang rong, khong vo", () => {
  // Khong backfill duoc: xac suat tung tu da bi vut o worker truoc khi co cot `words`.
  assert.deepEqual(chamTungTu(null), []);
  assert.deepEqual(chamTungTu(undefined), []);
  assert.deepEqual(chamTungTu([]), []);
});


test("tu khong do duoc xac suat thi KHONG to do", () => {
  // p === null: cung triet ly `confidence === null` — thieu tin hieu thi bo qua.
  const cham = chamTungTu([{ text: "a", start_ms: 0, end_ms: 100, p: null }]);
  assert.equal(cham[0].te, false);
  assert.equal(demTuTe(cham), 0);
});


test("chamTungTu ton trong nguong tuy bien", () => {
  const w = [{ text: "x", start_ms: 0, end_ms: 100, p: 0.7 }];
  assert.equal(chamTungTu(w, 0.55)[0].te, false);
  assert.equal(chamTungTu(w, 0.80)[0].te, true);
});


test("giu nguyen moc thoi gian de nghe lai dung tu do", () => {
  const cham = chamTungTu([{ text: "chao", start_ms: 1200, end_ms: 1450, p: 0.02 }]);
  assert.equal(cham[0].start_ms, 1200);
  assert.equal(cham[0].end_ms, 1450);
  // Nut nghe dung chinh hai moc nay -> phai song sot qua chamTungTu.
  assert.equal(mocDungPhat(cham[0].start_ms, cham[0].end_ms), 1450);
});


/*
 * Toggle "Xuất biên bản/hợp đồng từ mẫu" phải biến mất khỏi UX.
 *
 * Dự án chưa có bộ render DOM cho component, nên khoá ở mức MÃ NGUỒN: kiểm tra chính file
 * component không còn dựng ô bật/tắt lẫn câu chữ chặn tóm tắt. Kém hơn test render thật,
 * nhưng vẫn bắt được lỗi "gỡ chữ mà quên gỡ logic" và ngược lại.
 */
test("contract-mode toggle and blocking copy are gone from the audio panel", async () => {
  const { readFile } = await import("node:fs/promises");
  const nguon = await readFile(
    new URL("../components/voice/VoiceAiPanel.tsx", import.meta.url),
    "utf8",
  );

  for (const dauHieu of [
    "voice-for-contract",
    "voice-contract-switch",
    "bật kiểm tra độ tin cậy AI",
    "xác nhận trước khi tóm tắt",
    "chặn bước tóm tắt",
  ]) {
    assert.equal(
      nguon.includes(dauHieu),
      false,
      `"${dauHieu}" vẫn còn trong VoiceAiPanel — toggle chế độ hợp đồng đã quay lại`,
    );
  }

  assert.equal(
    /job\.for_contract/.test(nguon),
    false,
    "VoiceAiPanel còn rẽ nhánh theo job.for_contract — tài liệu từ mẫu lại bị khoá sau một chế độ",
  );
});


test("cửa sổ nghe lại nới hai đầu và kẹp trong file", async () => {
  const { reviewAudioWindow } = await import("../lib/hitlUi.ts");
  // Một từ dài ~400ms, phát đúng chừng đó thì nghe như tiếng click.
  assert.deepEqual(reviewAudioWindow(4_000, 4_500, 10_000), { start_ms: 2_500, end_ms: 6_000 });
  assert.deepEqual(reviewAudioWindow(200, 500, 10_000), { start_ms: 0, end_ms: 2_000 });
  assert.deepEqual(reviewAudioWindow(9_400, 9_800, 10_000), { start_ms: 7_900, end_ms: 10_000 });
});


// ---------------------------------------------------------------------------
// Nền cả đoạn tô theo TỈ LỆ từ đáng ngờ, không theo min(p)
// ---------------------------------------------------------------------------

/** Dựng đoạn có `n` từ, trong đó `xau` từ nằm dưới ngưỡng. */
function doanCoTyLe(n: number, xau: number) {
  const words = Array.from({ length: n }, (_, i) => ({
    text: `t${i}`, start_ms: i * 10, end_ms: i * 10 + 10,
    p: i < xau ? 0.2 : 1.0,
  }));
  return {
    confidence: words.reduce((m, w) => Math.min(m, w.p), 1),
    needs_review: true,
    words,
  };
}


test("số liệu thật job 15-30: 6/1639 từ xấu -> KHÔNG nhuộm nền cả đoạn", async () => {
  const { tyLeTuDangNgo } = await import("../lib/hitlUi.ts");
  // confidence = min = 0.2734 -> luật cũ xếp "nang" (0.2734 < 0.55/2) và nhuộm đỏ 1639 từ.
  const doan = doanCoTyLe(1639, 6);
  assert.ok(doan.confidence < 0.275, "vẫn dưới nửa ngưỡng như dữ liệu thật");
  assert.ok((tyLeTuDangNgo(doan) as number) < 0.05);
  assert.equal(mucCanhBao(doan), "khong", "6/1639 = 0,37% thì không nhuộm cả khối");
});


test("số liệu thật job 15-30: đoạn 12/1587 cũng hết nhuộm", () => {
  assert.equal(mucCanhBao(doanCoTyLe(1587, 12)), "khong");
});


test("đoạn thật sự tệ vẫn được tô", () => {
  assert.equal(mucCanhBao(doanCoTyLe(100, 6)), "vua", "6% -> vượt 5%, tô mức vừa");
  assert.equal(mucCanhBao(doanCoTyLe(100, 25)), "nang", "25% -> mức nặng");
  assert.equal(mucCanhBao(doanCoTyLe(10, 5)), "nang", "đoạn ngắn nửa số từ xấu -> nặng");
});


test("bỏ nền KHÔNG làm mất chữ đỏ, cũng không làm mất đoạn khỏi bộ lọc", () => {
  const doan = doanCoTyLe(1639, 6);
  // Chữ đỏ vẫn do `chamTungTu` quyết định, độc lập với mức nền.
  assert.equal(chamTungTu(doan.words).filter((t) => t.te).length, 6);
  // Cổng HITL vẫn thấy đoạn này (còn chứa từ dưới ngưỡng) -> lọc vẫn tìm ra.
  assert.equal(doanNgheKhongRo(doan), true);
  assert.equal(locDoanHienThi([doan], true).length, 1);
});


test("job cũ không có words -> giữ nguyên luật min() cũ", () => {
  assert.equal(mucCanhBao({ confidence: 0.20, needs_review: false }), "nang");
  assert.equal(mucCanhBao({ confidence: 0.40, needs_review: false }), "vua");
  assert.equal(mucCanhBao({ confidence: 0.60, needs_review: false }), "khong");
  assert.equal(mucCanhBao({ confidence: 0.20, needs_review: false, words: null }), "nang");
  assert.equal(mucCanhBao({ confidence: 0.20, needs_review: false, words: [] }), "nang");
});


test("mọi từ đều p=null -> không có tỉ lệ, lùi về luật cũ", async () => {
  const { tyLeTuDangNgo } = await import("../lib/hitlUi.ts");
  const doan = {
    confidence: null, needs_review: false,
    words: [{ text: "a", start_ms: 0, end_ms: 10, p: null }],
  };
  assert.equal(tyLeTuDangNgo(doan), null);
  assert.equal(mucCanhBao(doan), "khong");
});

test("thanh tien do bo dan qua so trung gian, khong nhay mot phat", () => {
  // Do that tren production: file 73 giay chi doi so DUNG 2 LAN (diar: 1 -> 100).
  // Nguoi dung thay thanh dung im roi nhay coc, tuong he thong treo.
  let n = 1;
  const buoc: number[] = [];
  for (let i = 0; i < 200 && n < 78; i++) {
    n = buocTienDo(n, 78);
    buoc.push(soHienThi(n));
  }
  assert.equal(n, 78, "phai toi duoc dich");
  const soKhacNhau = new Set(buoc).size;
  assert.ok(soKhacNhau > 10, `phai di qua nhieu so trung gian, chi co ${soKhacNhau}`);
  // Khong doi DUNG mot con so: ham tiem can nhay nhanh luc dau (7,12,18,22...) nen co
  // the bo qua bat ky so cu the nao. Kiem tinh chat that: co di qua vung giua khong.
  assert.ok(buoc.some((x) => x > 15 && x < 40), "phai di qua vung giua");
});


test("khong bao gio hien qua so that cua server", () => {
  // Hien 79% trong khi server moi bao 78% la noi doi, du chi mot don vi.
  let n = 0;
  for (let i = 0; i < 300; i++) n = buocTienDo(n, 78);
  assert.ok(soHienThi(n) <= 78);
});


test("tien do tut xuong thi nhay ve ngay, khong bo nguoc", () => {
  // Tut chi xay ra khi job chay lai tu dau -> phai ve ngay chu khong bo nguoc cho muot.
  assert.equal(buocTienDo(78, 0), 0);
  assert.equal(buocTienDo(50, 50), 50);
});


test("gan dich thi cham han, khong bo mai khong toi", () => {
  assert.equal(buocTienDo(99.7, 100), 100);
});


test("soHienThi kep trong 0..100 va lam tron XUONG", () => {
  assert.equal(soHienThi(77.9), 77);
  assert.equal(soHienThi(-5), 0);
  assert.equal(soHienThi(120), 100);
});

test("loi mic noi ro nguyen nhan, khong nuot thanh cau chung chung", () => {
  // Ban truoc: moi loi getUserMedia deu thanh "Khong the bat dau hop offline" — nguoi
  // dung thay mic khong nhan ma khong biet la do chua cap quyen, bi chiem, hay khong co mic.
  const chan = moTaLoiMic({ name: "NotAllowedError" });
  assert.match(chan, /ổ khoá|cho phép/i);

  const khongCo = moTaLoiMic({ name: "NotFoundError" });
  assert.match(khongCo, /không tìm thấy/i);

  const biChiem = moTaLoiMic({ name: "NotReadableError" });
  assert.match(biChiem, /ứng dụng khác/i);

  // Ba nguyen nhan -> ba cau khac nhau, moi cau chi mot hanh dong khac nhau.
  assert.notEqual(chan, khongCo);
  assert.notEqual(khongCo, biChiem);
});


test("thiet bi da chon khong dung duoc -> bao chon lai", () => {
  assert.match(moTaLoiMic({ name: "OverconstrainedError" }), /chọn lại/i);
});


test("loi la van giu thong diep goc, khong nuot", () => {
  // Nguoi doc log can thong diep goc de lan ra nguyen nhan.
  assert.equal(moTaLoiMic(new Error("mat ket noi may chu")), "mat ket noi may chu");
  assert.equal(moTaLoiMic(null), "Không thể bắt đầu họp offline.");
});

test("mot chu lech dau cau KHONG duoc lam ca doan mat to mau", () => {
  // Do that tren production: doan 0% co 70 chu, DUNG 1 chu khong khop (`"chức."` vs
  // `"chức"`) va toan bo 5 chu dang canh bao bien mat khoi giao dien.
  const cau = "Mai là cuộc họp quan trọng và tổ chức";
  const chu = ["mai", "là", "cuộc", "họp", "quan", "trọng", "và", "tổ", "chức."];
  let con = 0;
  for (const t of chu) {
    const v = timChu(cau, t, con);
    assert.ok(v >= con, `khong khop duoc chu "${t}"`);
    con = v + doDaiChuTaiViTri(cau, t, v);
  }
});


test("bo qua hoa/thuong va dau cau, KHONG bo qua dau thanh", () => {
  const cau = "Mai là cuộc họp";
  assert.equal(timChu(cau, "mai", 0), 0);        // viet hoa dau cau
  assert.equal(timChu(cau, "họp.", 0), cau.indexOf("họp"));  // dau cau dinh o duoi
  // To nham cho con te hon khong to: nguoi soat se tin vao dau hieu sai.
  assert.equal(timChu(cau, "hop", 0), -1);       // thieu dau thanh -> KHONG khop
});


test("do dai tra ve theo cau HIEN THI, khong theo chu STT", () => {
  // Lech mot ky tu la cac chu sau do to sai cho.
  const cau = "tổ chức";
  const v = timChu(cau, "chức.", 0);
  assert.equal(doDaiChuTaiViTri(cau, "chức.", v), 4);  // "chức" trong cau, khong co dau cham
});
