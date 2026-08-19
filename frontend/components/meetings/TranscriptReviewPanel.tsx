"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { reviewMeetingTranscript } from "@/lib/meetingSecurityApi";
import { SafeText } from "@/lib/safeText";
import type { MeetingTranscript } from "@/types/meeting";

type Draft = { start_ms: number; speaker_user_id: string | null; text_raw: string; label: string };

export function TranscriptReviewPanel({ meetingId }: { meetingId: string }) {
  const router = useRouter();
  const [rows, setRows] = useState<Draft[]>([]);
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api.getMeetingTranscript(meetingId).then((data: MeetingTranscript) => {
      if (cancelled) return;
      setTitle(data.title);
      const next: Draft[] = [];
      for (const block of data.blocks ?? []) {
        for (const seg of block.segments ?? []) {
          next.push({
            start_ms: seg.start_ms,
            speaker_user_id: seg.speaker_user_id,
            text_raw: seg.text_raw ?? "",
            label: seg.speaker_label ?? "",
          });
        }
      }
      setRows(next);
    }).catch((err: Error) => {
      if (!cancelled) setError(err.message);
    });
    return () => {
      cancelled = true;
    };
  }, [meetingId]);

  async function onSubmit() {
    setBusy(true);
    setError("");
    setDone("");
    try {
      const result = await reviewMeetingTranscript(meetingId, {
        segments: rows.map((r) => ({
          start_ms: r.start_ms,
          speaker_user_id: r.speaker_user_id,
          text_raw: r.text_raw,
        })),
      });
      setDone(`Đã duyệt ${result.updated_segments} câu. Có thể chạy tóm tắt.`);
      setReviewed(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Duyệt thất bại");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section style={{ maxWidth: 720, margin: "0 auto", padding: "1.5rem" }}>
      <h1 style={{ fontSize: 20, marginBottom: 8 }}>Soát transcript</h1>
      <p style={{ color: "#6b7385", marginBottom: 16 }}>
        <SafeText text={title || "Cuộc họp"} /> — sửa số/tên STT nghe sai rồi duyệt. Tóm tắt chỉ chạy sau bước này.
      </p>
      {error ? <p style={{ color: "#b42318" }}>{error}</p> : null}
      {done ? <p style={{ color: "#027a48" }}>{done}</p> : null}
      <ul style={{ listStyle: "none", padding: 0, display: "grid", gap: 12 }}>
        {rows.map((row, index) => (
          <li key={`${row.start_ms}-${index}`}>
            <label style={{ display: "grid", gap: 4, fontSize: 13 }}>
              <span style={{ color: "#6b7385" }}>
                {row.label} · {row.start_ms}ms
              </span>
              <textarea
                value={row.text_raw}
                onChange={(event) => {
                  const value = event.target.value;
                  setRows((current) => current.map((item, i) => (i === index ? { ...item, text_raw: value } : item)));
                }}
                rows={2}
                style={{ width: "100%", padding: 8 }}
              />
            </label>
          </li>
        ))}
      </ul>
      <button type="button" onClick={onSubmit} disabled={busy || rows.length === 0} style={{ marginTop: 16 }}>
        {busy ? "Đang lưu…" : "Duyệt transcript"}
      </button>
      {reviewed ? (
        <button
          type="button"
          onClick={() => router.push(`/dashboard/zoom?summary=${encodeURIComponent(meetingId)}`)}
          style={{ marginTop: 16, marginLeft: 8 }}
        >
          Chạy tóm tắt ngay
        </button>
      ) : null}
    </section>
  );
}
