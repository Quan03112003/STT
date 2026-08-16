import { API_BASE_URL } from "@/lib/api";
import { authStore } from "@/lib/authStore";

export type TranscriptReviewPayload = {
  segments: Array<{
    start_ms: number;
    speaker_user_id?: string | null;
    text_raw: string;
  }>;
};

export type TranscriptReviewResult = {
  meeting_id: string;
  reviewed_at: string;
  reviewed_by: string;
  updated_segments: number;
};

export async function reviewMeetingTranscript(meetingId: string, body: TranscriptReviewPayload) {
  const token = authStore.getToken();
  const response = await fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/transcript/review`, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(String(data?.error?.message ?? data?.detail ?? response.statusText));
  }
  return data as TranscriptReviewResult;
}
