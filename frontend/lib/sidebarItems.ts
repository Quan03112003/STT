import type { MeetingSummary } from "@/types/meeting";
import type { AudioJob } from "@/types/voice";
import type { SidebarItem } from "@/types/workspace";

export function tuAudioJob(job: AudioJob): SidebarItem {
  return {
    kind: "audio_job",
    id: job.id,
    title: job.title,
    at: job.created_at,
    duration_sec: job.duration_sec,
    status: job.status,
    has_transcript: job.has_transcript,
    has_summary: job.has_summary,
  };
}

export function tuMeeting(meeting: MeetingSummary): SidebarItem {
  return {
    kind: "meeting",
    id: meeting.id,
    title: meeting.title,
    at: meeting.started_at ?? meeting.created_at,
    duration_sec: meeting.duration_sec,
    status: meeting.status,
    has_transcript: meeting.has_transcript,
    has_summary: meeting.has_summary,
  };
}
