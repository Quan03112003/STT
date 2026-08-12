"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { Icon } from "@/components/ui/Icon";
import { ApiError, api } from "@/lib/api";

import type { TranscriptSegmentItem } from "@/types/voice";


function mmss(ms: number) {
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}


/**
 * Sửa transcript NGAY TẠI CHỖ trong panel — không phải popup riêng.
 *
 * Render thay thế cho khối đọc (`voice-ai-transcript`) khi bật chế độ sửa, dùng đúng
 * layout/vị trí đó nên người dùng không mất ngữ cảnh đang xem đoạn nào.
 *
 * Ba việc gộp vào một lần "Lưu thay đổi":
 *   1. Sửa câu chữ từng dòng (PhoWhisper/diarization không phải lúc nào cũng đúng).
 *   2. Gán tên thật cho nhãn thô "SPEAKER_01" — sherpa chỉ đánh số cụm giọng, không biết
 *      đó là ai.
 *   3. Nghe lại đúng đoạn audio gốc của người đó để xác nhận trước khi gõ tên — tua bằng
 *      `currentTime` trên URL tạm từ R2, không tải lại file mỗi lần bấm.
 */
export function TranscriptEditor({
  jobId,
  segments,
  onCancel,
  onSaved,
}: {
  jobId: string;
  segments: TranscriptSegmentItem[];
  onCancel: () => void;
  /** Gọi sau khi lưu thành công, để màn cha nạp lại transcript mới nhất rồi thoát chế độ sửa. */
  onSaved: () => void | Promise<void>;
}) {
  const [texts, setTexts] = useState<Record<string, string>>(
    () => Object.fromEntries(segments.map((s) => [s.id, s.text])),
  );
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({});
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioError, setAudioError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [dangPhat, setDangPhat] = useState<string | null>(null);

  const audioRef = useRef<HTMLAudioElement>(null);

  // Nạp URL nghe audio đúng một lần khi vào chế độ sửa (không phải mỗi lần bấm ▶).
  useEffect(() => {
    let huy = false;
    api
      .getVoiceAudioUrl(jobId)
      .then((res) => {
        if (!huy) setAudioUrl(res.url);
      })
      .catch(() => {
        if (!huy) setAudioError("Không tải được audio gốc để nghe thử");
      });
    return () => {
      huy = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  const nguoiNoi = useMemo(() => {
    const gap = new Map<string, TranscriptSegmentItem[]>();
    for (const s of segments) {
      if (!s.speaker_label) continue;
      if (!gap.has(s.speaker_label)) gap.set(s.speaker_label, []);
      gap.get(s.speaker_label)!.push(s);
    }
    return [...gap.entries()];
  }, [segments]);

  function phatTu(ms: number, key: string) {
    const audio = audioRef.current;
    if (!audio) return;
    setDangPhat(key);
    const tua = () => {
      audio.currentTime = ms / 1000;
      void audio.play();
    };
    if (audio.readyState >= 1) tua();
    else audio.addEventListener("loadedmetadata", tua, { once: true });
  }

  async function luuThayDoi() {
    setSaving(true);
    setSaveError(null);

    try {
      const editedSegments = segments
        .map((s) => ({ id: s.id, text: (texts[s.id] ?? s.text).trim() }))
        .filter((s, i) => s.text !== segments[i].text);

      const tenHopLe = Object.fromEntries(
        Object.entries(speakerNames)
          .map(([nhan, ten]) => [nhan, ten.trim()] as const)
          .filter(([nhan, ten]) => ten && ten !== nhan),
      );

      await api.updateVoiceTranscript(jobId, {
        segments: editedSegments,
        speaker_names: tenHopLe,
      });

      await onSaved();
    } catch (err) {
      setSaveError(err instanceof ApiError ? err.message : "Không lưu được, thử lại");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="voice-ai-transcript-editor">
      {audioUrl && (
        // eslint-disable-next-line jsx-a11y/media-has-caption
        <audio ref={audioRef} src={audioUrl} onEnded={() => setDangPhat(null)} preload="metadata" />
      )}

      {audioError && (
        <p style={{ fontSize: 13, color: "var(--danger, #dc2626)", marginBottom: 12 }}>
          {audioError}
        </p>
      )}

      {nguoiNoi.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <b style={{ fontSize: 13, display: "block", marginBottom: 6 }}>
            Người nói là ai?{" "}
            <span style={{ fontWeight: 400, color: "var(--text-muted, #6b7280)" }}>
              — bấm ▶ nghe thử rồi gõ tên
            </span>
          </b>

          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {nguoiNoi.map(([nhan, doanCua]) => {
              const mocDau = doanCua[0];
              const key = `sp:${nhan}`;
              return (
                <div
                  key={nhan}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    padding: "6px 8px",
                    border: "1px solid var(--border, #e5e7eb)",
                    borderRadius: 10,
                  }}
                >
                  <button
                    type="button"
                    onClick={() => phatTu(mocDau.start_ms, key)}
                    title={`Nghe thử ${nhan}: "${mocDau.text.slice(0, 40)}"`}
                    style={{
                      width: 28,
                      height: 28,
                      flex: "none",
                      borderRadius: "50%",
                      border: "none",
                      display: "grid",
                      placeItems: "center",
                      background: dangPhat === key ? "var(--success, #16a34a)" : "var(--primary, #6d5efc)",
                      color: "#fff",
                    }}
                  >
                    <Icon name="play" size={13} />
                  </button>

                  <span style={{ fontSize: 12, color: "var(--text-muted, #6b7280)", flex: "none" }}>
                    {nhan}
                  </span>

                  <input
                    type="text"
                    value={speakerNames[nhan] ?? ""}
                    onChange={(e) => setSpeakerNames((p) => ({ ...p, [nhan]: e.target.value }))}
                    placeholder="Tên thật, vd: Anh Nam"
                    style={{
                      flex: 1,
                      minHeight: 30,
                      padding: "0 8px",
                      border: "1px solid var(--border, #d9dee8)",
                      borderRadius: 7,
                      font: "inherit",
                      fontSize: 13,
                    }}
                  />
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {segments.map((s) => {
          const key = `seg:${s.id}`;
          return (
            <div key={s.id} style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
              <button
                type="button"
                onClick={() => phatTu(s.start_ms, key)}
                title="Nghe đoạn này"
                style={{
                  width: 24,
                  height: 24,
                  flex: "none",
                  marginTop: 2,
                  borderRadius: "50%",
                  border: "none",
                  display: "grid",
                  placeItems: "center",
                  background: dangPhat === key ? "var(--success, #16a34a)" : "var(--border, #e5e7eb)",
                  color: dangPhat === key ? "#fff" : "var(--text-muted, #6b7280)",
                }}
              >
                <Icon name="play" size={10} />
              </button>

              <div style={{ flex: 1 }}>
                <small style={{ display: "block", fontSize: 11, color: "var(--text-muted, #6b7280)", marginBottom: 2 }}>
                  {mmss(s.start_ms)}
                  {s.speaker_label ? ` · ${speakerNames[s.speaker_label]?.trim() || s.speaker_label}` : ""}
                </small>

                <textarea
                  value={texts[s.id] ?? s.text}
                  onChange={(e) => setTexts((p) => ({ ...p, [s.id]: e.target.value }))}
                  rows={Math.max(1, Math.ceil((texts[s.id] ?? s.text).length / 70))}
                  style={{
                    width: "100%",
                    resize: "vertical",
                    padding: "6px 8px",
                    border: "1px solid var(--border, #d9dee8)",
                    borderRadius: 8,
                    font: "inherit",
                    fontSize: 13,
                    lineHeight: 1.4,
                  }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {saveError && (
        <p style={{ fontSize: 13, color: "var(--danger, #dc2626)", marginTop: 12 }}>{saveError}</p>
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
        <button type="button" onClick={onCancel} disabled={saving}>
          Huỷ
        </button>

        <button type="button" className="button" onClick={() => void luuThayDoi()} disabled={saving}>
          {saving ? "Đang lưu..." : "Lưu thay đổi"}
        </button>
      </div>
    </div>
  );
}
