import type { MeetingSummary } from "./meeting";
import type { AudioJob } from "./voice";

/** MỘT DÒNG trong sidebar, không phải mô hình dùng chung cho panel chi tiết. */
export interface SidebarItem {
  kind: "audio_job" | "meeting";
  id: string;
  title: string;
  at: string;
  duration_sec: number | null;
  status: string;
  has_transcript: boolean;
  has_summary: boolean;
}

/** Nguồn đang mở giữ nguyên object gốc, không làm phẳng hoặc bịa field. */
export type ActiveSource =
  | { kind: "audio_job"; job: AudioJob }
  | { kind: "meeting"; meeting: MeetingSummary };
