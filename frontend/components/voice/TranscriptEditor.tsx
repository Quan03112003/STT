"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import type { ReactNode } from "react";

import { Icon } from "@/components/ui/Icon";
import { ApiError, api } from "@/lib/api";
import {
  buildChuHienThi,
  chuThichChu,
  demChuTheoMau,
  laDoanCuratorBoTay,
} from "@/lib/curatorSpans";
import {
  NGUONG_TIN_CAY_MAC_DINH,
  doanNgheKhongRo,
  locDoanHienThi,
  mocDungPhat,
  mucCanhBao,
  reviewAudioWindow,
  tyLeTuDangNgo,
} from "@/lib/hitlUi";
import { mergeSpeakerNameDefaults } from "@/lib/speakerIdentityUi";
import { doDaiChuTaiViTri, timChu } from "@/lib/timChu";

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
/**
 * Bản transcript có tô màu đúng chữ đáng chú ý.
 *
 *   ĐỎ   — bản thô nghe không chắc và Curator KHÔNG sửa.
 *   VÀNG — Curator (DeepSeek) đã sửa chữ này từ bản PhoWhisper thô.
 *
 * Đây cũng chính là vùng sửa. Dùng `contentEditable` để giữ được màu từng chữ mà không cần
 * chồng hai lớp text (rất dễ lệch font/line-height), đồng thời người dùng không phải cuộn
 * xuống một textarea khác mới sửa được.
 *
 * Bấm vào một chữ ĐỎ hoặc VÀNG để nghe lại đúng khúc audio GỐC của nó. Mốc thời gian của
 * chữ vàng là hợp mốc các từ thô mà nó thay thế ("memory" <- "me mô ri"), do backend căn
 * sẵn; thiếu mốc từng từ thì backend đã rơi về mốc cả đoạn nên nút không bao giờ chết.
 */
function DongTungTu({
  segment,
  text,
  nguong,
  onNgheTu,
  onSuaText,
  disabled,
}: {
  segment: TranscriptSegmentItem;
  text: string;
  nguong: number;
  onNgheTu: (batDauMs: number, ketMs: number) => void;
  onSuaText: (text: string) => void;
  disabled: boolean;
}) {
  const chu = buildChuHienThi(segment, nguong);
  const boTay = laDoanCuratorBoTay(segment);
  const daNhapRef = useRef(false);
  // Nếu component được mount lại sau khi đoạn đã sửa, không gán màu/mốc audio cũ vào chữ
  // mới. Trong lần mount hiện tại, React giữ nguyên DOM contentEditable để con trỏ không
  // nhảy về đầu sau mỗi lần nhập.
  const coTheToMauRef = useRef(text === segment.text);

  const { do: soDo, vang: soVang } = demChuTheoMau(chu);

  const noiDung: ReactNode[] = [];
  let conTro = 0;
  let khopDuocTungChu = coTheToMauRef.current && chu.length > 0;
  if (khopDuocTungChu) {
    for (const t of chu) {
      const viTri = timChu(segment.text, t.text, conTro);
      if (viTri < conTro) {
        khopDuocTungChu = false;
        break;
      }
      if (viTri > conTro) noiDung.push(segment.text.slice(conTro, viTri));
      noiDung.push(
        <span
          key={t.key}
          className={
            t.status === "yellow"
              ? "tx-tu-sua"
              : t.status === "red"
                ? "tx-tu-te"
                : "tx-tu-thuong"
          }
          title={t.status === "normal" ? "Sửa trực tiếp" : `${chuThichChu(t)}; sửa trực tiếp`}
          onClick={t.status === "normal" ? undefined : () => onNgheTu(
            t.start_ms ?? segment.start_ms,
            t.end_ms ?? segment.end_ms,
          )}
        >
          {t.text}
        </span>,
      );
      conTro = viTri + t.text.length;
    }
    if (khopDuocTungChu && conTro < segment.text.length) {
      noiDung.push(segment.text.slice(conTro));
    }
  }

  return (
    <div className={`tx-tung-tu${soDo > 0 || soVang > 0 || boTay ? " co-canh-bao" : ""}`}>
      {boTay && (
        <span
          className="tx-tung-tu-nhan"
          title="Router đã gửi đoạn này sang Curator nhưng AI không sửa được gì — cần người đọc lại"
        >
          Curator không sửa được
        </span>
      )}
      {soDo > 0 && <span className="tx-tung-tu-nhan">{soDo} chữ cần kiểm</span>}
      {soVang > 0 && (
        <span className="tx-tung-tu-nhan tx-tung-tu-nhan-sua">{soVang} chữ AI đã sửa</span>
      )}
      <div
        className="tx-tung-tu-cau tx-tung-tu-sua-truc-tiep"
        contentEditable={!disabled}
        suppressContentEditableWarning
        role="textbox"
        aria-label="Sửa nội dung đoạn transcript"
        aria-multiline="true"
        aria-disabled={disabled}
        onInput={() => {
          daNhapRef.current = true;
        }}
        onBlur={(event) => {
          if (!daNhapRef.current) return;
          daNhapRef.current = false;
          onSuaText(event.currentTarget.innerText.replaceAll("\u00a0", " "));
        }}
      >
        {khopDuocTungChu ? noiDung : text}
      </div>
    </div>
  );
}


function BadgeDoTinCay({
  segment,
  nguong,
}: {
  segment: TranscriptSegmentItem;
  nguong: number;
}) {
  if (segment.confidence === null) {
    return null;
  }

  const phanTram = Math.round(segment.confidence * 100);
  const muc = mucCanhBao(segment, nguong);
  const tyLe = tyLeTuDangNgo(segment, nguong);

  // Con số này là xác suất của TỪ NGHE KÉM NHẤT trong đoạn (`confidence` = min các từ),
  // KHÔNG phải điểm chất lượng của cả đoạn. Với đoạn 1639 từ, "27%" là điểm của đúng một
  // từ trong khi trung vị là 100% — nên chú thích phải nói rõ, nếu không người duyệt đọc
  // thành "máy chỉ nghe được 27% đoạn này" và mất niềm tin vào toàn bộ transcript.
  const gocSo = `Từ nghe kém nhất trong đoạn: ${phanTram}%`;
  const veTyLe = tyLe === null
    ? " (đoạn này không có dữ liệu từng từ)"
    : ` — ${(tyLe * 100).toFixed(1)}% số từ dưới ngưỡng`;

  if (muc === "khong") {
    return (
      <span
        className="tx-seg-conf tx-seg-conf-ok"
        title={`${gocSo}${veTyLe}. Cả đoạn nhìn chung ổn; chữ đỏ lẻ (nếu có) vẫn nên soát.`}
      >
        {phanTram}%
      </span>
    );
  }

  return (
    <span
      className={`tx-seg-conf ${muc === "nang" ? "tx-seg-conf-nang" : "tx-seg-conf-warn"}`}
      title={
        muc === "nang"
          ? `${gocSo}${veTyLe} — nhiều chỗ đáng ngờ, phải nghe lại cả đoạn`
          : `${gocSo}${veTyLe} — hãy nghe lại các chữ được tô và sửa nếu sai`
      }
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
  suggestedName: string | null;
  matchConfidence: number | null;
  matchStatus: "high_confidence" | "review" | null;
};


/**
 * Sửa transcript ngay trong panel.
 * Role chỉ hiện 1 lần / người nói; nút nghe bấm lần nữa để dừng.
 */
export function TranscriptEditor({
  jobId,
  segments,
  nguongTinCay,
  onCancel,
  onSaved,
  onRefreshSpeakerSuggestions,
}: {
  jobId: string;
  segments: TranscriptSegmentItem[];
  /** Ngưỡng backend trả về; thiếu thì lùi về mặc định — xem `doanNgheKhongRo`. */
  nguongTinCay?: number;
  onCancel: () => void;
  onSaved: () => void | Promise<void>;
  onRefreshSpeakerSuggestions: () => void | Promise<void>;
}) {
  const nguong = nguongTinCay ?? NGUONG_TIN_CAY_MAC_DINH;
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
  const [dangDoiChieuGiong, setDangDoiChieuGiong] = useState(false);
  /** Chỉ hiện đoạn máy nghe không rõ. Cuộc họp dài có hàng trăm đoạn, mà cần sửa thường
      chỉ vài đoạn — không có bộ lọc thì phải cuộn tìm viền vàng bằng mắt. */
  const [chiHienCanXemLai, setChiHienCanXemLai] = useState(false);

  const audioRef = useRef<HTMLAudioElement>(null);
  /** Listener đang canh mốc dừng của đoạn hiện tại (nếu có) — xem `phatHoacDung`. */
  const mocDungRef = useRef<(() => void) | null>(null);
  const suggestionJobRef = useRef<string | null>(null);

  const soDoanCanXemLai = useMemo(
    function demDoanCanXemLai() {
      let dem = 0;
      for (const s of segments) {
        if (doanNgheKhongRo(s, nguong)) dem += 1;
      }
      return dem;
    },
    [segments, nguong],
  );
  const doanHienThi = useMemo(
    () => locDoanHienThi(segments, chiHienCanXemLai, nguong),
    [segments, chiHienCanXemLai, nguong],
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
      const audio = audioRef.current;
      audio?.pause();
      // Gỡ luôn listener canh mốc dừng: React không tự gỡ listener gắn tay như thế này.
      if (audio && mocDungRef.current) {
        audio.removeEventListener("timeupdate", mocDungRef.current);
        mocDungRef.current = null;
      }
    };
  }, [jobId]);

  useEffect(() => {
    const needsSuggestion = segments.some((segment) => (
      /^speaker[_\s-]?\d+$/i.test(segment.speaker_label?.trim() ?? "")
      && !segment.suggested_person_id
    ));
    if (!needsSuggestion || suggestionJobRef.current === jobId) return undefined;

    let cancelled = false;
    suggestionJobRef.current = jobId;
    setDangDoiChieuGiong(true);
    void Promise.resolve(onRefreshSpeakerSuggestions())
      .catch(() => {
        if (!cancelled) setSaveError("Không đối chiếu được giọng nói đã biết");
      })
      .finally(() => {
        if (!cancelled) setDangDoiChieuGiong(false);
      });
    return () => {
      cancelled = true;
    };
  }, [jobId, onRefreshSpeakerSuggestions, segments]);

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
          suggestedName: s.suggested_name ?? null,
          matchConfidence: s.speaker_match_confidence ?? null,
          matchStatus: s.speaker_match_status ?? null,
        });
        continue;
      }
      if (!row.originals.includes(s.speaker_label)) {
        row.originals.push(s.speaker_label);
      }
      row.segments.push(s);
      const confidence = s.speaker_match_confidence ?? null;
      if (
        confidence !== null
        && (row.matchConfidence === null || confidence > row.matchConfidence)
      ) {
        row.suggestedName = s.suggested_name ?? null;
        row.matchConfidence = confidence;
        row.matchStatus = s.speaker_match_status ?? null;
      }
    }
    return [...map.values()];
  }, [segments]);

  // Prefill: nếu nhãn đã là tên thật (không còn SPEAKER_xx) thì hiện sẵn để sửa.
  useEffect(() => {
    setSpeakerNames((prev) => mergeSpeakerNameDefaults(prev, roles));
  }, [roles]);

  /** Gỡ listener canh mốc dừng. Gọi ở mọi lối ra, nếu không mốc cũ cắt ngang lần phát sau. */
  function goBoMocDung() {
    const audio = audioRef.current;
    if (audio && mocDungRef.current) {
      audio.removeEventListener("timeupdate", mocDungRef.current);
    }
    mocDungRef.current = null;
  }

  function dungPhat() {
    const audio = audioRef.current;
    if (audio) {
      audio.pause();
    }
    goBoMocDung();
    setDangPhat(null);
  }

  /**
   * Phát một khoảng audio rồi TỰ DỪNG ở `ketMs`.
   *
   * Trước đây chỉ tua tới `ms` rồi phát tiếp tới hết file. Người dùng bấm nghe lại một đoạn
   * nghe không rõ thì audio chạy luôn sang các đoạn sau, phải tự bấm dừng — đúng thao tác
   * lặp lại nhiều nhất ở màn này lại là thao tác khó chịu nhất.
   *
   * Không dùng `<audio>` fragment (`#t=a,b`) vì đổi khoảng là phải đổi `src`, tải lại từ
   * đầu. Ở đây theo dõi bằng `timeupdate` để đổi đoạn tức thì trên cùng một file đã tải.
   */
  function phatHoacDung(ms: number, key: string, ketMs?: number) {
    const audio = audioRef.current;
    if (!audio) return;

    // Cùng nút đang phát → dừng.
    if (dangPhat === key && !audio.paused) {
      dungPhat();
      return;
    }

    // Bấm sang đoạn khác khi đang phát: bỏ mốc dừng cũ, nếu không nó cắt ngang đoạn mới.
    goBoMocDung();

    setDangPhat(key);
    const tua = () => {
      audio.currentTime = ms / 1000;

      // `timeupdate` bắn ~4 lần/giây, nên có thể trễ tối đa ~250 ms so với `ketMs`. Chấp
      // nhận được khi chỉ để nghe lại; đổi lại không phải hẹn giờ (setTimeout lệch hẳn khi
      // người dùng tạm dừng hoặc kéo thanh trượt).
      const moc = mocDungPhat(ms, ketMs);
      if (moc !== null) {
        const canhChung = () => {
          if (audio.currentTime * 1000 >= moc) {
            audio.pause();
            goBoMocDung();
            setDangPhat(null);
          }
        };
        audio.addEventListener("timeupdate", canhChung);
        mocDungRef.current = canhChung;
      }

      void audio.play().catch(() => setDangPhat(null));
    };
    if (audio.readyState >= 1) tua();
    else audio.addEventListener("loadedmetadata", tua, { once: true });
  }

  /**
   * Nghe lại đúng MỘT chữ (đỏ hoặc vàng), có nới hai đầu.
   *
   * Một từ chỉ dài vài trăm ms — phát trần đúng chừng đó thì nghe như tiếng click, không đủ
   * để phán đoán máy nghe đúng hay sai. `reviewAudioWindow` nới `DEM_NGHE_LAI_MS` mỗi bên
   * rồi kẹp trong [0, độ dài file] để không tua ra ngoài.
   *
   * Chữ VÀNG dùng CHUNG đường này với chữ đỏ: mốc của nó là hợp khoảng thời gian của các từ
   * thô mà Curator đã thay ("memory" <- "me mô ri"), do backend căn sẵn.
   */
  function ngheChu(segment: TranscriptSegmentItem, batDauMs: number, ketMs: number) {
    const audio = audioRef.current;
    const tongMs = audio && Number.isFinite(audio.duration)
      ? audio.duration * 1000
      // Chưa nạp xong metadata thì lấy cuối đoạn làm biên — vẫn hơn là kẹp về 0.
      : Math.max(ketMs, segment.end_ms);
    const cua_so = reviewAudioWindow(batDauMs, ketMs, tongMs);
    phatHoacDung(cua_so.start_ms, `tu:${segment.id}:${batDauMs}`, cua_so.end_ms);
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
              {dangDoiChieuGiong ? <span>Đang đối chiếu giọng nói đã biết…</span> : null}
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
                    onClick={() => phatHoacDung(mocDau.start_ms, key, mocDau.end_ms)}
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
                    {r.suggestedName && r.matchConfidence !== null ? (
                      <small className={`tx-role-suggestion ${r.matchStatus === "high_confidence" ? "is-high" : ""}`}>
                        {r.matchStatus === "high_confidence"
                          ? `Khớp giọng nói: ${r.suggestedName}`
                          : `Gợi ý cần xác nhận: ${r.suggestedName}`}
                        {` · ${Math.round(r.matchConfidence * 100)}%`}
                      </small>
                    ) : null}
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
          {soDoanCanXemLai > 0 && (
            <label className="tx-loc-canxemlai">
              <input
                type="checkbox"
                checked={chiHienCanXemLai}
                onChange={(e) => setChiHienCanXemLai(e.target.checked)}
              />
              Chỉ hiện đoạn cần nghe lại
            </label>
          )}
        </header>

        {segments.length > 0 && confidenceCoverage === 0 && (
          <p className="tx-review-hint">
            <Icon name="bell" size={13} />
            Transcript này không có metadata độ tin cậy STT, nên hệ thống không thể tự động
            xác minh chất lượng nhận dạng.
          </p>
        )}

        {soDoanCanXemLai > 0 && (
          <p className="tx-review-hint">
            <Icon name="bell" size={13} />
            <span>
              <strong>Viền vàng:</strong> nội dung đã được AI chỉnh sửa.{" "}
              <strong>Màu đỏ:</strong> nội dung có độ tin cậy thấp — hãy nghe lại và sửa nếu cần.
              {" "}Sau khi bạn chỉnh sửa, đoạn sẽ được xác nhận.
            </span>
          </p>
        )}

        {chiHienCanXemLai && doanHienThi.length === 0 && (
          <p className="tx-review-hint">
            <Icon name="check" size={13} />
            Không còn đoạn nào cần nghe lại. Bỏ chọn ô trên để xem lại toàn bộ.
          </p>
        )}

        <div className="tx-segments-list">
          {doanHienThi.map((s) => {
            const key = `seg:${s.id}`;
            const dangNghe = dangPhat === key;
            const who = tenHienThi(s.speaker_label);
            return (
              <div
                key={s.id}
                className={`tx-seg-row${
                  mucCanhBao(s, nguong) === "nang"
                    ? " tx-seg-needs-review tx-seg-nang"
                    : mucCanhBao(s, nguong) === "vua"
                      ? " tx-seg-needs-review"
                      : ""
                }`}
              >
                <button
                  type="button"
                  className={`tx-play tx-play-sm ${dangNghe ? "is-playing" : ""}`}
                  onClick={() => phatHoacDung(s.start_ms, key, s.end_ms)}
                  title={dangNghe ? "Dừng nghe" : "Nghe đoạn này"}
                  disabled={!audioUrl}
                >
                  <Icon name={dangNghe ? "stop" : "play"} size={11} />
                </button>

                <div className="tx-seg-body">
                  <div className="tx-seg-meta">
                    <time>{mmss(s.start_ms)}</time>
                    {who ? <span className="tx-seg-who">{who}</span> : null}
                    <BadgeDoTinCay segment={s} nguong={nguong} />
                  </div>
                  <DongTungTu
                    segment={s}
                    text={texts[s.id] ?? s.text}
                    nguong={nguong}
                    onNgheTu={(bd, kt) => ngheChu(s, bd, kt)}
                    onSuaText={(text) =>
                      setTexts((p) => ({ ...p, [s.id]: text }))
                    }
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
