import { cx } from "@/lib/utils";

export function StatusBadge({ status, label }: { status: "success" | "processing" | "failed" | "neutral"; label: string }) {
  return <span className={cx("status-badge", `status-${status}`)}><span className="status-dot" />{label}</span>;
}
