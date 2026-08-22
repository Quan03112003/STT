/** Logo HTQT — bốn giọng họp thành một.
 * Hùng (tím, dũng) · Tiến (cyan, tiến) · Quân (vàng, đoàn) · Thắng (xanh, thắng).
 * Bàn họp nhìn từ trên + tâm là một sản phẩm.
 */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
    >
      <title>HTQT — Hùng Tiến Quân Thắng</title>
      <path d="M16 12.2v-3" stroke="#7C5CFF" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M19.8 16h3" stroke="#22D3EE" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M16 19.8v3" stroke="#F5C16C" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M12.2 16h-3" stroke="#7EE787" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="16" cy="6.2" r="3.15" fill="#7C5CFF" />
      <circle cx="25.8" cy="16" r="3.15" fill="#22D3EE" />
      <circle cx="16" cy="25.8" r="3.15" fill="#F5C16C" />
      <circle cx="6.2" cy="16" r="3.15" fill="#7EE787" />
      <circle cx="16" cy="16" r="4.15" fill="#fff" />
      <circle cx="16" cy="16" r="2.05" fill="#7C5CFF" />
    </svg>
  );
}

export function BrandNames({ className = "" }: { className?: string }) {
  return (
    <p className={`brand-htqt ${className}`.trim()}>
      
    </p>
  );
}
