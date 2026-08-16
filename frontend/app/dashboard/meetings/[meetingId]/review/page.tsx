"use client";

import { useParams } from "next/navigation";
import { TranscriptReviewPanel } from "@/components/meetings/TranscriptReviewPanel";

export default function MeetingTranscriptReviewPage() {
  const params = useParams<{ meetingId: string }>();
  const meetingId = params.meetingId;
  if (!meetingId) return null;
  return <TranscriptReviewPanel meetingId={meetingId} />;
}
