export interface LiveTranscriptItem {
  id: string;
  meeting_id: string;
  speaker_user_id: string;
  speaker_name: string;
  start_ms: number;
  end_ms: number;
  text: string;
  is_final: boolean;
  display_state?: "idle" | "recognizing" | "stable_partial" | "final" | "unavailable";
  stability?: Record<string, number | string | boolean | null>;
  stream_session_id?: string | null;
  utterance_sequence?: number | null;
  utterance_started_at_ms?: number | null;
  timestamp?: string;
  timing?: Record<string, number | string | boolean | null>;
}

export type LiveTranscriptDisplayState = NonNullable<LiveTranscriptItem["display_state"]>;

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
  const byId = new Map(previous.map((item) => [item.id, item]));
  for (const item of incoming) {
    if (item.display_state === "idle" && !item.text.trim()) {
      byId.delete(item.id);
    } else {
      byId.set(item.id, item);
    }
  }
  return Array.from(byId.values()).sort(compareLiveTranscriptSpeechOrder);
}

/** Sort by when speech began, never by when PhoWhisper/Redis finished. */
export function compareLiveTranscriptSpeechOrder(
  left: LiveTranscriptItem,
  right: LiveTranscriptItem,
): number {
  const leftStarted = left.utterance_started_at_ms;
  const rightStarted = right.utterance_started_at_ms;
  if (leftStarted != null && rightStarted != null && leftStarted !== rightStarted) {
    return leftStarted - rightStarted;
  }
  if (
    left.utterance_sequence != null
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
