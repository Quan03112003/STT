export interface LiveTranscriptItem {
  id: string;
  meeting_id: string;
  speaker_user_id: string;
  speaker_name: string;
  start_ms: number;
  end_ms: number;
  text: string;
  is_final: boolean;
  utterance_id?: string | null;
  revision?: number | null;
  display_state?: "idle" | "recognizing" | "stable_partial" | "final" | "unavailable";
  stability?: Record<string, number | string | boolean | null>;
  stream_session_id?: string | null;
  utterance_sequence?: number | null;
  utterance_started_at_ms?: number | null;
  speech_started_at_ms?: number | null;
  timestamp?: string;
  timing?: Record<string, number | string | boolean | null>;
}

export type LiveTranscriptDisplayState = NonNullable<LiveTranscriptItem["display_state"]>;

export function liveTranscriptIdentity(item: LiveTranscriptItem): string {
  return item.utterance_id || item.id;
}

export interface MeetingClockAnchor {
  /** Mốc epoch ms dùng làm gốc 00:00 của transcript. */
  startedAtMs: number;
  /** true = đã neo vào `started_at` thật của server, không cần neo lại nữa. */
  anchored: boolean;
}

/**
 * Quyết định mốc 00:00 của transcript khi capture (khởi động lại).
 *
 * Đây là gốc của lỗi "00:03 hiện dưới 00:21": bản cũ gán `Date.now()` mỗi lần capture khởi
 * động lại, nên sau mỗi lần mute/unmute đồng hồ lại chạy về 0 và câu nói ở phút 20 bị đóng
 * dấu như vừa mới bắt đầu họp.
 *
 * Quy tắc: đã neo vào `started_at` thật thì GIỮ NGUYÊN, dù capture restart bao nhiêu lần.
 * Chưa có `started_at` thì dùng tạm `now` nhưng KHÔNG chốt, để lần sau neo lại cho đúng.
 */
export function resolveMeetingClockAnchor(
  previous: MeetingClockAnchor | null,
  meetingStartedAt: string | null,
  now: number,
): MeetingClockAnchor {
  if (previous?.anchored) return previous;
  const parsed = meetingStartedAt ? Date.parse(meetingStartedAt) : Number.NaN;
  if (Number.isFinite(parsed)) return { startedAtMs: parsed, anchored: true };
  return { startedAtMs: previous?.startedAtMs ?? now, anchored: false };
}

export function getLiveTranscriptDisplayState(
  item: LiveTranscriptItem,
): LiveTranscriptDisplayState {
  return item.display_state ?? (item.is_final ? "final" : "stable_partial");
}

/** Replace partial text in-place when the worker publishes the same utterance id. */
export function mergeLiveTranscriptItems(
  previous: LiveTranscriptItem[],
  incoming: LiveTranscriptItem[],
): LiveTranscriptItem[] {
  const byId = new Map(previous.map((item) => [liveTranscriptIdentity(item), item]));
  for (const item of incoming) {
    const identity = liveTranscriptIdentity(item);
    const current = byId.get(identity);
    // FINAL đã đóng utterance -> partial đến trễ không được mở lại.
    if (current?.is_final && !item.is_final) continue;
    // Revision cũ hơn (hoặc bằng) không được ghi đè bản mới hơn.
    if (
      current?.revision != null
      && item.revision != null
      && item.revision <= current.revision
    ) continue;
    if (item.display_state === "idle" && !item.text.trim()) {
      byId.delete(identity);
    } else {
      byId.set(identity, item);
    }
  }
  return Array.from(byId.values()).sort(compareLiveTranscriptSpeechOrder);
}

/** Sort by when speech began, never by when PhoWhisper/Redis finished. */
export function compareLiveTranscriptSpeechOrder(
  left: LiveTranscriptItem,
  right: LiveTranscriptItem,
): number {
  const leftStarted = left.speech_started_at_ms ?? left.utterance_started_at_ms;
  const rightStarted = right.speech_started_at_ms ?? right.utterance_started_at_ms;
  if (leftStarted != null && rightStarted != null && leftStarted !== rightStarted) {
    return leftStarted - rightStarted;
  }
  if (
    // `utterance_sequence` là bộ đếm RIÊNG theo từng người nói, nên chỉ so được khi cùng
    // người — so chéo hai người sẽ ra thứ tự vô nghĩa.
    left.speaker_user_id === right.speaker_user_id
    && left.utterance_sequence != null
    && right.utterance_sequence != null
    && left.utterance_sequence !== right.utterance_sequence
  ) {
    return left.utterance_sequence - right.utterance_sequence;
  }
  if (left.start_ms !== right.start_ms) return left.start_ms - right.start_ms;
  if (left.speaker_user_id !== right.speaker_user_id) {
    return left.speaker_user_id.localeCompare(right.speaker_user_id);
  }
  return left.id.localeCompare(right.id);
}
