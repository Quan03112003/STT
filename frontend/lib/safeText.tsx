/** Render text RAG/transcript — không dùng innerHTML (chống XSS từ LLM). */

export function SafeText({ text, className }: { text: string; className?: string }) {
  return <span className={className}>{text}</span>;
}
