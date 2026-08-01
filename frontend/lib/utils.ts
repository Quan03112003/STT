/** Hàm tiện ích dùng chung, không phụ thuộc React (format, validate, ...). */

/** Gộp class name, bỏ qua giá trị falsy: cx("btn", isActive && "btn-active") */
export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}

/** 125.4 giây → "02:05" (dùng cho timestamp của voice message). */
export function formatDuration(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function formatTime(timestamp: number): string {
  return new Date(timestamp).toLocaleTimeString("vi-VN", {
    hour: "2-digit",
    minute: "2-digit",
  });
}
