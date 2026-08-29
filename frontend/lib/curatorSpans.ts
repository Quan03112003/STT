/*
 * Ba màu của một chữ trong transcript — và ĐÚNG một chỗ quyết định màu.
 *
 *   normal — không có gì đáng ngờ, Curator cũng không đụng tới.
 *   yellow — Curator (DeepSeek) ĐÃ sửa chữ này từ bản PhoWhisper thô.
 *   red    — bản thô nghe không chắc, và Curator KHÔNG sửa.
 *
 * Vì sao vàng thắng đỏ: đỏ có nghĩa "máy nghe không chắc và chưa ai sửa". Một chữ vừa được
 * Curator sửa thì mệnh đề sau đã sai, dù xác suất thô của nó thấp cỡ nào.
 *
 * Bản ghi cũ (chưa qua Curator, hoặc trước khi có tính năng này) KHÔNG có `curator_spans` —
 * khi đó rơi về đúng đường cũ: tô đỏ theo `words`, không có vàng, không đổi hành vi.
 */

import { chamTungTu } from "./hitlUi.ts";

import type { CuratorSpan, TranscriptSegmentItem, TuTrongDoan } from "@/types/voice";

export type TrangThaiChu = "normal" | "red" | "yellow";

export type ChuHienThi = {
  key: string;
  text: string;
  /** Nguyên văn PhoWhisper khi khác bản hiển thị; null = không có gì để đối chiếu. */
  raw_text: string | null;
  status: TrangThaiChu;
  /** Mốc audio để bấm-nghe. null = không khôi phục được (nơi gọi lùi về mốc cả đoạn). */
  start_ms: number | null;
  end_ms: number | null;
  p: number | null;
};

function laDo(p: number | null, nguong: number): boolean {
  // p === null: không đo được → KHÔNG suy diễn là tệ (giống `chamTungTu`).
  return p !== null && p < nguong;
}

/** Dựng danh sách chữ để hiển thị từ `curator_spans` (ưu tiên) hoặc `words` (đường cũ). */
export function buildChuHienThi(
  segment: Pick<TranscriptSegmentItem, "curator_spans" | "words">,
  nguong: number,
): ChuHienThi[] {
  const spans = segment.curator_spans;
  if (spans && spans.length > 0) {
    return spans.map((span: CuratorSpan, i: number) => ({
      key: `${span.start_ms ?? "x"}-${i}`,
      text: span.text,
      raw_text: span.raw_text ?? null,
      status: (span.status === "curator_corrected"
        ? "yellow"
        : laDo(span.p ?? null, nguong)
          ? "red"
          : "normal") as TrangThaiChu,
      start_ms: span.start_ms ?? null,
      end_ms: span.end_ms ?? null,
      p: span.p ?? null,
    }));
  }

  const words: TuTrongDoan[] | null | undefined = segment.words;
  return chamTungTu(words, nguong).map((t, i) => ({
    key: `${t.start_ms}-${i}`,
    text: t.text,
    raw_text: null,
    status: (t.te ? "red" : "normal") as TrangThaiChu,
    start_ms: t.start_ms,
    end_ms: t.end_ms,
    p: t.p,
  }));
}

/**
 * Đoạn này có phải "đã qua DeepSeek mà vẫn không sửa được" không.
 *
 * VÌ SAO LÀ CỜ CẢ ĐOẠN, KHÔNG PHẢI TÔ ĐỎ TỪNG CHỮ: DeepSeek không sửa gì nghĩa là ta không
 * biết chữ NÀO sai — tô đỏ cả 40 chữ thì người duyệt lại phải dò bằng mắt đúng như khi
 * chưa có tính năng này. Chữ nào có xác suất âm học thấp vẫn đỏ theo luật cũ; cờ này thêm
 * một nhãn ở mức đoạn để trạng thái "rủi ro chưa ai xử lý" không bị vô hình — nhất là với
 * đoạn không có dữ liệu từng từ để mà tô.
 */
export function laDoanCuratorBoTay(
  segment: { curator_unresolved?: boolean | null },
): boolean {
  return segment.curator_unresolved === true;
}

export function demChuTheoMau(chu: ReadonlyArray<ChuHienThi>): { do: number; vang: number } {
  let so_do = 0;
  let so_vang = 0;
  for (const c of chu) {
    if (c.status === "red") so_do += 1;
    else if (c.status === "yellow") so_vang += 1;
  }
  return { do: so_do, vang: so_vang };
}

/** Tooltip tiếng Việt cho từng màu. */
export function chuThichChu(chu: ChuHienThi): string {
  if (chu.status === "yellow") {
    return chu.raw_text
      ? `Đã được Curator sửa từ: "${chu.raw_text}" — bấm để nghe`
      : "Đã được Curator sửa — bấm để nghe";
  }
  if (chu.status === "red") {
    const phanTram = Math.round((chu.p ?? 0) * 100);
    return `Chưa được Curator sửa — máy chỉ chắc ${phanTram}% về chữ này, bấm để nghe`;
  }
  return "";
}
