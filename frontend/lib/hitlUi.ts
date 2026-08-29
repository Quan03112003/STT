/*
 * Không còn hàm "bỏ qua kiểm tra độ tin cậy" ở đây.
 *
 * Trước đây tóm tắt bị chặn khi transcript thiếu metadata độ tin cậy, nên cần một lối
 * thoát cho người dùng. Nay tóm tắt không bị chặn vì bất kỳ lý do độ tin cậy nào, nên
 * không còn gì để "bỏ qua". Các hàm dưới đây chỉ phục vụ HIỂN THỊ cảnh báo.
 */

export function countFieldsNeedingReview(
  fields: ReadonlyArray<{ needs_review: boolean }>,
): number {
  return fields.filter((field) => field.needs_review).length;
}

/**
 * Có nên tự dừng audio ở cuối đoạn không, và dừng ở mốc nào.
 *
 * Tách khỏi component để test được: logic nằm trong `<audio>` callback thì phải dựng cả
 * DOM + phần tử media mới chạm tới được.
 *
 * Trả `null` = phát tiếp không giới hạn (giữ hành vi cũ). Xảy ra khi đoạn thiếu `end_ms`,
 * hoặc `end_ms` không lớn hơn `start_ms` — dữ liệu hỏng thì thà phát dài còn hơn dừng ngay
 * lập tức làm người dùng tưởng nút hỏng.
 */
export function mocDungPhat(
  batDauMs: number,
  ketThucMs: number | null | undefined,
): number | null {
  if (ketThucMs === null || ketThucMs === undefined) return null;
  if (!Number.isFinite(ketThucMs) || !Number.isFinite(batDauMs)) return null;
  if (ketThucMs <= batDauMs) return null;
  return ketThucMs;
}


/** Danh sách đoạn hiển thị sau bộ lọc "chỉ hiện đoạn cần nghe lại".
 *  Lọc theo `doanNgheKhongRo` chứ không theo cờ `needs_review` — xem lý do ở hàm đó. */
export function locDoanHienThi<T extends { confidence: number | null; needs_review: boolean }>(
  doan: ReadonlyArray<T>,
  chiHienCanXemLai: boolean,
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): ReadonlyArray<T> {
  if (!chiHienCanXemLai) return doan;
  return doan.filter((d) => doanNgheKhongRo(d, nguong));
}

/** Ngưỡng dự phòng khi API chưa trả `confidence_threshold` (job cũ, hoặc backend cũ hơn FE).
 *  Khớp `stt_confidence_threshold` mặc định ở `src/config.py`. */
export const NGUONG_TIN_CAY_MAC_DINH = 0.55;


/**
 * Đoạn này có phải đoạn máy nghe không rõ không.
 *
 * QUAN TRỌNG: xét theo CHÍNH điểm tin cậy, không chỉ dựa vào cờ `needs_review`.
 *
 * Vì sao: `needs_review` được worker STT ghi lúc transcribe. Bản ghi tạo TRƯỚC khi có tính
 * năng này (hoặc chạy qua đường fallback) có `confidence` đầy đủ nhưng cờ vẫn `false` —
 * thực tế đo trên máy: một job 98 đoạn có 71 đoạn dưới ngưỡng mà không đoạn nào được gắn cờ.
 * Khi đó màn HITL tô đoạn 0% thành màu "máy nghe rõ", đúng ngược với sự thật.
 *
 * Lấy hợp của hai tín hiệu: cờ bật thì tin cờ (worker biết thêm thứ FE không thấy), còn
 * điểm dưới ngưỡng thì cảnh báo dù cờ chưa kịp bật.
 */
export function doanNgheKhongRo(
  segment: { confidence: number | null; needs_review: boolean },
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): boolean {
  if (segment.needs_review) return true;
  if (segment.confidence === null) return false;   // không đo được thì không suy diễn
  return segment.confidence < nguong;
}


/** Mức cảnh báo, để tô đậm dần theo độ tệ thay vì chỉ có một màu vàng. */
export type MucCanhBao = "nang" | "vua" | "khong";

/**
 * `nang`  — dưới nửa ngưỡng: gần như chắc chắn sai, phải nghe lại.
 * `vua`   — dưới ngưỡng nhưng chưa quá tệ.
 * `khong` — trên ngưỡng.
 */
export function mucCanhBao(
  segment: { confidence: number | null; needs_review: boolean },
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): MucCanhBao {
  if (!doanNgheKhongRo(segment, nguong)) return "khong";
  if (segment.confidence !== null && segment.confidence < nguong / 2) return "nang";
  return "vua";
}

/** Một từ đã kèm sẵn kết luận "có phải chỗ nghe sai không". */
export type TuDaCham = {
  text: string;
  start_ms: number;
  end_ms: number;
  p: number | null;
  /** true = xác suất dưới ngưỡng → tô đỏ. */
  te: boolean;
};

/**
 * Chấm từng từ để tô đỏ đúng chỗ nghe sai.
 *
 * Vì sao cần: `confidence` của đoạn là `min()` xác suất các từ, nên một đoạn 87 từ chỉ có
 * MỘT nhãn "0%" — người dùng vẫn phải dò cả đoạn bằng mắt. Có xác suất từng từ thì chỉ tô
 * đúng vài từ thủ phạm.
 *
 * Trả mảng rỗng khi không có dữ liệu từ (job cũ) — nơi gọi lùi về hiển thị cả đoạn.
 */
export function chamTungTu(
  words: ReadonlyArray<{ text: string; start_ms: number; end_ms: number; p: number | null }>
    | null
    | undefined,
  nguong: number = NGUONG_TIN_CAY_MAC_DINH,
): TuDaCham[] {
  if (!words || words.length === 0) return [];
  return words.map((w) => ({
    ...w,
    // p === null: không đo được từ này → KHÔNG suy diễn là tệ, giống `confidence === null`.
    te: w.p !== null && w.p < nguong,
  }));
}


/** Đếm số từ bị tô đỏ — để hiện "3 chữ cần kiểm" thay vì bắt người dùng tự đếm. */
export function demTuTe(daCham: ReadonlyArray<TuDaCham>): number {
  let n = 0;
  for (const t of daCham) if (t.te) n += 1;
  return n;
}


/**
 * Khoảng audio để nghe lại MỘT chữ.
 *
 * Một từ chỉ dài vài trăm ms — phát đúng chừng đó thì nghe như tiếng click, không đủ để
 * người duyệt phán đoán. Nới thêm `DEM_NGHE_LAI_MS` mỗi bên để có ngữ cảnh, rồi kẹp vào
 * [0, tổng thời lượng] để không tua ra ngoài file.
 */
export const DEM_NGHE_LAI_MS = 1_500;

export function reviewAudioWindow(
  wordStartMs: number,
  wordEndMs: number,
  durationMs: number,
): { start_ms: number; end_ms: number } {
  return {
    start_ms: Math.max(0, wordStartMs - DEM_NGHE_LAI_MS),
    end_ms: Math.min(durationMs, wordEndMs + DEM_NGHE_LAI_MS),
  };
}
