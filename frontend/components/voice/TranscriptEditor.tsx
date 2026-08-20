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


/** Gom SPEAKER_0 / speaker_00 / SPEAKER_00 về một mã chuẩn ok. */
function chuanHoaNhan(label: string): string {
  const raw = label.trim();
  const m = raw.match(/^speaker[_\s-]?(\d+)$/i);
  if (m) return `SPEAKER_${String(Number(m[1])).padStart(2, "0")}`;
  return raw;
}


/**
 * Badge độ tin cậy STT cho một đoạn (HITL #1).
 *
 * `confidence === null` -> KHÔNG hiện gì: đoạn nhận dạng trước khi có tính năng, hoặc app
 * Modal đang chạy bản deploy cũ. Hiện "0%" trong ca đó sẽ nói dối người dùng rằng máy nghe
 * rất tệ, trong khi thực tế là chưa đo được.
 */
function BadgeDoTinCay({ segment }: { segment: TranscriptSegmentItem }) {
  if (segment.confidence === null) {
    return null;
  }

  const phanTram = Math.round(segment.confidence * 100);

  if (!segment.needs_review) {
    return (
      <span className="tx-seg-conf tx-seg-conf-ok" title="Máy nghe rõ đoạn này">
        {phanTram}%
      </span>
    );
  }

  return (
    <span
      className="tx-seg-conf tx-seg-conf-warn"
      title="Máy nghe không rõ đoạn này — hãy nghe lại và sửa nếu sai"
    >
      <Icon name="bell" size={10} />
      {phanTram}%
    </span>
  );
}


type RoleRow = {
  /** Mã chuẩn dùng làm key UI / gửi rename. */
  canonical: string;
  /** Các nhãn gốc trong DB (có thể lệch format) — rename phải đụng hết. */
  originals: string[];
  segments: TranscriptSegmentItem[];
};


/**
 * Sửa transcript ngay trong panel.
 * Role chỉ hiện 1 lần / người nói; nút nghe bấm lần nữa để dừng.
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
  const [dangXacNhanHet, setDangXacNhanHet] = useState(false);

  const audioRef = useRef<HTMLAudioElement>(null);

  const soDoanCanXemLai = useMemo(
    function demDoanCanXemLai() {
      let dem = 0;
      for (const s of segments) {
        if (s.needs_review) dem += 1;
      }
      return dem;
    },
    [segments],
  );
  const confidenceCoverage = useMemo(
    () => (
      segments.length === 0
        ? 0
        : segments.filter((segment) => segment.confidence !== null).length / segments.length
    ),
    [segments],
  );

  async function xacNhanHetCacDoanConLai() {
    setSaveError(null);
    setDangXacNhanHet(true);
    try {
      await api.confirmTranscriptReviews(jobId);
      await onSaved();
    } catch (err) {
      setSaveError(
        err instanceof ApiError ? err.message : "Không xác nhận được các đoạn còn lại",
      );
    } finally {
      setDangXacNhanHet(false);
    }
  }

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
      audioRef.current?.pause();
    };
  }, [jobId]);

  const roles = useMemo((): RoleRow[] => {
    const map = new Map<string, RoleRow>();
    for (const s of segments) {
      if (!s.speaker_label?.trim()) continue;
      const canonical = chuanHoaNhan(s.speaker_label);
      const row = map.get(canonical);
      if (!row) {
        map.set(canonical, {
          canonical,
          originals: [s.speaker_label],
          segments: [s],
        });
        continue;
      }
      if (!row.originals.includes(s.speaker_label)) {
        row.originals.push(s.speaker_label);
      }
      row.segments.push(s);
    }
    return [...map.values()];
  }, [segments]);

  // Prefill: nếu nhãn đã là tên thật (không còn SPEAKER_xx) thì hiện sẵn để sửa.
  useEffect(() => {
    setSpeakerNames((prev) => {
      const next = { ...prev };
      for (const r of roles) {
        if (next[r.canonical] !== undefined) continue;
        const daLaTenThat = !/^SPEAKER_\d+$/i.test(r.canonical);
        next[r.canonical] = daLaTenThat ? r.canonical : "";
      }
      return next;
    });
  }, [roles]);

  function dungPhat() {
    const audio = audioRef.current;
    if (audio) {
      audio.pause();
    }
    setDangPhat(null);
  }

  function phatHoacDung(ms: number, key: string) {
    const audio = audioRef.current;
    if (!audio) return;

    // Cùng nút đang phát → dừng.
    if (dangPhat === key && !audio.paused) {
      dungPhat();
      return;
    }

    setDangPhat(key);
    const tua = () => {
      audio.currentTime = ms / 1000;
      void audio.play().catch(() => setDangPhat(null));
    };
    if (audio.readyState >= 1) tua();
    else audio.addEventListener("loadedmetadata", tua, { once: true });
  }

  function tenHienThi(label: string | null): string {
    if (!label) return "";
    const c = chuanHoaNhan(label);
    const typed = speakerNames[c]?.trim();
    return typed || c;
  }

  async function luuThayDoi() {
    setSaving(true);
    setSaveError(null);
    dungPhat();

    try {
      const editedSegments = segments
        .map((s) => ({ id: s.id, text: (texts[s.id] ?? s.text).trim() }))
        .filter((s, i) => s.text !== segments[i].text);

      // Đổi tên: gửi đủ mọi biến thể gốc (SPEAKER_0 / SPEAKER_00) → cùng tên thật.
      const tenHopLe: Record<string, string> = {};
      for (const r of roles) {
        const ten = (speakerNames[r.canonical] ?? "").trim();
        if (!ten) continue;
        for (const goc of r.originals) {
          if (ten !== goc) tenHopLe[goc] = ten;
        }
      }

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
    <div className="tx-editor">
      {audioUrl && (
        // eslint-disable-next-line jsx-a11y/media-has-caption
        <audio
          ref={audioRef}
          src={audioUrl}
          preload="metadata"
          onEnded={() => setDangPhat(null)}
        />
      )}

      {audioError && <p className="tx-editor-error">{audioError}</p>}

      {roles.length > 0 && (
        <section className="tx-roles">
          <header className="tx-roles-head">
            <div>
              <b>Gán tên người nói</b>
              <span>Mỗi role chỉ điền một lần</span>
            </div>
            <em>{roles.length} người</em>
          </header>

          <ul className="tx-roles-list">
            {roles.map((r) => {
              const key = `sp:${r.canonical}`;
              const mocDau = r.segments[0];
              const dangNghe = dangPhat === key;
              return (
                <li key={r.canonical} className="tx-role-row">
                  <button
                    type="button"
                    className={`tx-play ${dangNghe ? "is-playing" : ""}`}
                    onClick={() => phatHoacDung(mocDau.start_ms, key)}
                    title={dangNghe ? "Dừng nghe" : `Nghe thử ${r.canonical}`}
                    disabled={!audioUrl}
                  >
                    <Icon name={dangNghe ? "stop" : "play"} size={13} />
                  </button>

                  <div className="tx-role-meta">
                    <strong>{r.canonical}</strong>
                    <small>
                      {r.segments.length} đoạn · bắt đầu {mmss(mocDau.start_ms)}
                    </small>
                  </div>

                  <input
                    type="text"
                    className="tx-role-input"
                    value={speakerNames[r.canonical] ?? ""}
                    onChange={(e) =>
                      setSpeakerNames((p) => ({
                        ...p,
                        [r.canonical]: e.target.value,
                      }))
                    }
                    placeholder="Tên thật, vd: Anh Nam"
                    disabled={saving}
                  />
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section className="tx-segments">
        <header className="tx-segments-head">
          <b>Sửa nội dung từng đoạn</b>
          <span>
            {soDoanCanXemLai > 0
              ? `${soDoanCanXemLai}/${segments.length} đoạn máy nghe không rõ`
              : `${segments.length} đoạn`}
          </span>
        </header>

        {segments.length > 0 && confidenceCoverage === 0 && (
          <p className="tx-review-hint">
            <Icon name="bell" size={13} />
            Không đo được độ tin cậy STT cho file này. Worker STT có thể đang chạy bản cũ;
            không thể bảo đảm kiểm tra HITL #1.
          </p>
        )}

        {soDoanCanXemLai > 0 && (
          <p className="tx-review-hint">
            <Icon name="bell" size={13} />
            Các đoạn viền vàng có độ tin cậy thấp — nghe lại và sửa nếu sai.
            Sửa xong đoạn nào là đoạn đó tự được xác nhận.
          </p>
        )}

        <div className="tx-segments-list">
          {segments.map((s) => {
            const key = `seg:${s.id}`;
            const dangNghe = dangPhat === key;
            const who = tenHienThi(s.speaker_label);
            return (
              <div
                key={s.id}
                className={`tx-seg-row${s.needs_review ? " tx-seg-needs-review" : ""}`}
              >
                <button
                  type="button"
                  className={`tx-play tx-play-sm ${dangNghe ? "is-playing" : ""}`}
                  onClick={() => phatHoacDung(s.start_ms, key)}
                  title={dangNghe ? "Dừng nghe" : "Nghe đoạn này"}
                  disabled={!audioUrl}
                >
                  <Icon name={dangNghe ? "stop" : "play"} size={11} />
                </button>

                <div className="tx-seg-body">
                  <div className="tx-seg-meta">
                    <time>{mmss(s.start_ms)}</time>
                    {who ? <span className="tx-seg-who">{who}</span> : null}
                    <BadgeDoTinCay segment={s} />
                  </div>
                  <textarea
                    value={texts[s.id] ?? s.text}
                    onChange={(e) =>
                      setTexts((p) => ({ ...p, [s.id]: e.target.value }))
                    }
                    rows={Math.max(2, Math.ceil((texts[s.id] ?? s.text).length / 72))}
                    disabled={saving}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {saveError && <p className="tx-editor-error">{saveError}</p>}

      <div className="tx-editor-actions">
        {/* Lối thoát bắt buộc (kế hoạch §2.2): ASR không bao giờ đạt 100%, luôn còn vài đoạn
            dưới ngưỡng dù người dùng đọc thấy vẫn đúng. Không có nút này thì cổng 409 khoá
            bước tóm tắt vĩnh viễn. */}
        {soDoanCanXemLai > 0 && (
          <button
            type="button"
            className="button button-ghost button-md tx-confirm-all"
            onClick={function bamXacNhanHet() {
              void xacNhanHetCacDoanConLai();
            }}
            disabled={saving || dangXacNhanHet}
            title="Giữ nguyên nội dung, chỉ đánh dấu đã xem xong"
          >
            <Icon name="check" size={14} />
            {dangXacNhanHet
              ? "Đang xác nhận..."
              : `Tôi đã xem, bỏ qua ${soDoanCanXemLai} cảnh báo còn lại`}
          </button>
        )}

        <button
          type="button"
          className="button button-secondary button-md"
          onClick={() => {
            dungPhat();
            onCancel();
          }}
          disabled={saving}
        >
          Huỷ
        </button>
        <button
          type="button"
          className="button button-primary button-md"
          onClick={() => void luuThayDoi()}
          disabled={saving}
        >
          {saving ? "Đang lưu..." : "Lưu thay đổi"}
        </button>
      </div>
    </div>
  );
}
