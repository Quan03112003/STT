"use client";

/**
 * Bảng đối chiếu QueryRewriter: DeepSeek vs Qwen (Modal) trên CÙNG một câu hỏi.
 *
 * Chỉ hiện khi backend bật `QUERY_REWRITER_COMPARE` — tắt thì `variants` rỗng và component
 * tự ẩn, không để lại khoảng trống trong khung chat.
 *
 * Có đúng một variant `used` — câu THẬT SỰ đem đi truy hồi fact. Phải hiện rõ điều đó, nếu
 * không người đọc sẽ tưởng câu trả lời được dựng từ cả hai câu viết lại.
 */

import type { RewriteVariant } from "@/types/chat";

type Props = {
  variants?: RewriteVariant[];
  /** Đúng chuỗi lịch sử server đã đưa vào rewriter. Trống = không có gì để giải đại từ. */
  history?: string;
};

const NHAN_BACKEND: Record<string, string> = {
  deepseek: "DeepSeek",
  modal: "Qwen (Modal)",
};

export function RewriteCompare({ variants, history }: Props) {
  if (!variants || variants.length === 0) {
    return null;
  }

  const khacNhau =
    variants.length > 1 &&
    new Set(variants.map((variant) => variant.query.trim())).size > 1;

  return (
    <div className="rewrite-compare">
      <div className="rewrite-compare-head">
        <span>Câu viết lại</span>
        {variants.length > 1 ? (
          <em>{khacNhau ? "hai model khác nhau" : "hai model trùng nhau"}</em>
        ) : null}
      </div>

      {/* Lịch sử phải đứng TRƯỚC hai kết quả: nó là đầu vào, và khi nó trống thì việc cả hai
          model trả về nguyên văn câu hỏi là ĐÚNG chứ không phải model kém. */}
      {history && history.trim() ? (
        <details className="rewrite-history">
          <summary>Lịch sử đưa vào rewriter ({history.trim().split("\n").length} lượt)</summary>
          <pre>{history.trim()}</pre>
        </details>
      ) : (
        <p className="rewrite-history-empty">
          Lịch sử TRỐNG — rewriter không có ngữ cảnh để giải đại từ, nên giữ nguyên câu gốc.
        </p>
      )}

      {variants.map((variant) => (
        <div
          key={variant.backend}
          className={`rewrite-variant ${variant.used ? "rewrite-variant-used" : ""} ${
            variant.ok ? "" : "rewrite-variant-failed"
          }`}
        >
          <div className="rewrite-variant-top">
            <strong>{NHAN_BACKEND[variant.backend] ?? variant.backend}</strong>
            {variant.used ? (
              <span className="rewrite-badge">đang dùng để truy hồi</span>
            ) : (
              <span className="rewrite-badge rewrite-badge-muted">chỉ để so sánh</span>
            )}
            <span className="rewrite-latency">{variant.latency_ms} ms</span>
          </div>

          <p className="rewrite-query">{variant.query}</p>

          <small className="rewrite-model">{variant.model}</small>

          {!variant.ok ? (
            <small className="rewrite-error">
              Lỗi, đang hiện câu gốc: {variant.error ?? "không rõ nguyên nhân"}
            </small>
          ) : null}
        </div>
      ))}
    </div>
  );
}
