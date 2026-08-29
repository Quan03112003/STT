"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import {
  buildChuHienThi,
  chuThichChu,
  demChuTheoMau,
  laDoanCuratorBoTay,
} from "@/lib/curatorSpans";
import { NGUONG_TIN_CAY_MAC_DINH, reviewAudioWindow } from "@/lib/hitlUi";
import { reviewMeetingTranscript } from "@/lib/meetingSecurityApi";
import { SafeText } from "@/lib/safeText";
import {
  formatTranscriptTimestamp,
  prepareTranscriptReviewRows,
  type TranscriptReviewRow,
} from "@/lib/transcriptReview";
import type { MeetingTranscript } from "@/types/meeting";

/**
 * Soát transcript CUỘC HỌP — cùng ngữ nghĩa màu với màn file MP3.
 *
 *   NORMAL — không có gì đáng chú ý
 *   ĐỎ     — PhoWhisper nghe không chắc và Curator KHÔNG sửa
 *   VÀNG   — AI Curator đã đổi chữ đó (KHÔNG bật cho bản người dùng tự sửa)
 *
 * Màu và tooltip lấy từ `lib/curatorSpans.ts`, đúng module mà `TranscriptEditor` của màn
 * file MP3 đang dùng. Cố ý KHÔNG viết lại luật màu ở đây: hai màn duyệt mà có hai định
 * nghĩa "vàng nghĩa là gì" thì màu mất hết giá trị.
 */
export function TranscriptReviewPanel({ meetingId }: { meetingId: string }) {
  const router = useRouter();
  const [rows, setRows] = useState<TranscriptReviewRow[]>([]);
  const [title, setTitle] = useState("");
  const [nguong, setNguong] = useState(NGUONG_TIN_CAY_MAC_DINH);
  const [recordingUrl, setRecordingUrl] = useState<string | null>(null);
  const [durationMs, setDurationMs] = useState(0);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dangPhat, setDangPhat] = useState<string | null>(null);

  const audioRef = useRef<HTMLAudioElement>(null);
  /** Listener canh mốc dừng của lần phát hiện tại — React không tự gỡ listener gắn tay. */
  const mocDungRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.getMeetingTranscript(meetingId).then((data: MeetingTranscript) => {
      if (cancelled) return;
      setTitle(data.title);
      setRows(prepareTranscriptReviewRows(data));
      setNguong(data.confidence_threshold ?? NGUONG_TIN_CAY_MAC_DINH);
      setRecordingUrl(data.recording_url ?? null);
      setDurationMs((data.total_duration_sec ?? 0) * 1000);
    }).catch((err: Error) => {
      if (!cancelled) setError(err.message);
    });
    return () => {
      cancelled = true;
      const audio = audioRef.current;
      audio?.pause();
      if (audio && mocDungRef.current) {
        audio.removeEventListener("timeupdate", mocDungRef.current);
        mocDungRef.current = null;
      }
    };
  }, [meetingId]);

  function goBoMocDung() {
    const audio = audioRef.current;
    if (audio && mocDungRef.current) audio.removeEventListener("timeupdate", mocDungRef.current);
    mocDungRef.current = null;
  }

  /**
   * Phát một khoảng rồi TỰ DỪNG — cùng cách làm với `TranscriptEditor.phatHoacDung`:
   * một `<audio>` duy nhất, theo dõi bằng `timeupdate` để đổi đoạn không phải tải lại file.
   */
  function phatHoacDung(batDauMs: number, key: string, ketMs: number) {
    const audio = audioRef.current;
    if (!audio) return;

    if (dangPhat === key && !audio.paused) {
      audio.pause();
      goBoMocDung();
      setDangPhat(null);
      return;
    }
    goBoMocDung();
    setDangPhat(key);

    const tua = () => {
      audio.currentTime = batDauMs / 1000;
      const canhChung = () => {
        if (audio.currentTime * 1000 >= ketMs) {
          audio.pause();
          goBoMocDung();
          setDangPhat(null);
        }
      };
      audio.addEventListener("timeupdate", canhChung);
      mocDungRef.current = canhChung;
      void audio.play().catch(() => setDangPhat(null));
    };
    if (audio.readyState >= 1) tua();
    else audio.addEventListener("loadedmetadata", tua, { once: true });
  }

  /** Nghe lại đúng một chữ, có nới hai đầu để còn nghe ra ngữ cảnh. */
  function ngheChu(rowKey: string, batDauMs: number, ketMs: number) {
    const cua_so = reviewAudioWindow(batDauMs, ketMs, durationMs || ketMs + 1_500);
    phatHoacDung(cua_so.start_ms, `${rowKey}:${batDauMs}`, cua_so.end_ms);
  }

  const tongKet = useMemo(() => {
    let so_do = 0;
    let so_vang = 0;
    for (const row of rows) {
      const { do: d, vang: v } = demChuTheoMau(buildChuHienThi(row, nguong));
      so_do += d;
      so_vang += v;
    }
    return { so_do, so_vang };
  }, [rows, nguong]);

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
    <section style={{ maxWidth: 820, margin: "0 auto", padding: "1.5rem" }}>
      <h1 style={{ fontSize: 20, marginBottom: 8 }}>Soát transcript</h1>
      <p className="muted" style={{ marginBottom: 12 }}>
        <SafeText text={title || "Cuộc họp"} /> — sửa số/tên STT nghe sai rồi duyệt. Tóm tắt chỉ chạy sau bước này.
      </p>

      {recordingUrl && (
        // eslint-disable-next-line jsx-a11y/media-has-caption
        <audio ref={audioRef} src={recordingUrl} preload="metadata" onEnded={() => setDangPhat(null)} />
      )}

      {(tongKet.so_do > 0 || tongKet.so_vang > 0) && (
        <p className="tx-review-hint">
          {tongKet.so_do > 0 && <>{tongKet.so_do} chữ máy nghe không chắc và chưa được sửa. </>}
          {tongKet.so_vang > 0 && <>{tongKet.so_vang} chữ AI đã sửa. </>}
          Bấm vào chữ có màu để nghe lại đúng chỗ đó trong bản ghi.
        </p>
      )}

      {error ? <p style={{ color: "#b42318" }}>{error}</p> : null}
      {done ? <p style={{ color: "#027a48" }}>{done}</p> : null}

      <ul className="transcript-review-list">
        {rows.map((row, index) => {
          const chu = buildChuHienThi(row, nguong);
          const boTay = laDoanCuratorBoTay(row);
          const coMau = chu.some((c) => c.status !== "normal") || boTay;
          const key = `seg:${row.key}`;
          return (
            <li key={row.key}>
              <div className={`transcript-review-card${coMau ? " is-review" : ""}`}>
                <button
                  type="button"
                  className={`tx-play tx-play-sm${dangPhat === key ? " is-playing" : ""}`}
                  onClick={() => phatHoacDung(row.start_ms, key, row.end_ms)}
                  title="Nghe cả câu này"
                  disabled={!recordingUrl}
                >
                  ▶
                </button>

                <div>
                  <div className="transcript-review-meta">
                    <time>{formatTranscriptTimestamp(row.start_ms)}</time>
                    <span className="transcript-review-who">
                      <SafeText text={row.speaker_name} />
                    </span>
                  </div>

                  {boTay && (
                    <span
                      className="tx-tung-tu-nhan"
                      title="Router đã gửi đoạn này sang Curator nhưng AI không sửa được gì — cần người đọc lại"
                    >
                      Curator không sửa được
                    </span>
                  )}

                  {coMau && (
                    <p className="tx-tung-tu-cau">
                      {chu.map((t) => (
                        t.status === "normal"
                          ? <span key={t.key}>{t.text} </span>
                          : (
                              <button
                                key={t.key}
                                type="button"
                                className={t.status === "yellow" ? "tx-tu-sua" : "tx-tu-te"}
                                title={chuThichChu(t)}
                                onClick={() => ngheChu(
                                  row.key,
                                  t.start_ms ?? row.start_ms,
                                  t.end_ms ?? row.end_ms,
                                )}
                                disabled={!recordingUrl}
                              >
                                {t.text}
                              </button>
                            )
                      ))}
                    </p>
                  )}

                  <textarea
                    className="transcript-review-textarea"
                    value={row.text_raw}
                    onChange={(event) => {
                      const value = event.target.value;
                      setRows((current) => current.map((item, i) => (
                        i === index ? { ...item, text_raw: value } : item
                      )));
                    }}
                    rows={2}
                  />
                </div>
              </div>
            </li>
          );
        })}
      </ul>

      <button
        type="button"
        className="button button-primary button-md"
        onClick={onSubmit}
        disabled={busy || rows.length === 0}
        style={{ marginTop: 16 }}
      >
        {busy ? "Đang lưu…" : "Duyệt transcript"}
      </button>
      {reviewed ? (
        <button
          type="button"
          className="button button-secondary button-md"
          onClick={() => router.push(`/dashboard/zoom?summary=${encodeURIComponent(meetingId)}`)}
          style={{ marginTop: 16, marginLeft: 8 }}
        >
          Chạy tóm tắt ngay
        </button>
      ) : null}
    </section>
  );
}
