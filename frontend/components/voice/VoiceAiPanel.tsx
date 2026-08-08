"use client";

import {
  useCallback,
  useEffect,
  useState,
} from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { api } from "@/lib/api";
import { useVoiceJob } from "@/hooks/useVoiceJob";

import type { AudioJob } from "@/types/voice";


function mmss(ms: number) {
  const total = Math.floor(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");

  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}


const NHAN_TRANG_THAI: Record<AudioJob["status"], string> = {
  pending: "Chờ xử lý",
  processing: "Đang xử lý",
  done: "Hoàn tất",
  error: "Lỗi",
};


/**
 * `reloadKey` đổi giá trị mỗi lần upload xong → nạp lại danh sách file.
 * Truyền từ ngoài vào thay vì để panel tự đoán, vì ô upload nằm ở component khác.
 */
export function VoiceAiPanel({ reloadKey = 0 }: { reloadKey?: number }) {
  const [jobs, setJobs] = useState<AudioJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  const {
    job,
    transcript,
    summary,
    error,
    busy,
    select,
    runTranscribe,
    runSummarize,
  } = useVoiceJob();


  const napDanhSach = useCallback(async () => {
    setLoading(true);

    try {
      setJobs(await api.listVoiceJobs());
      setListError(null);
    } catch {
      setListError("Không tải được danh sách file");
    } finally {
      setLoading(false);
    }
  }, []);


  useEffect(() => {
    void napDanhSach();
  }, [napDanhSach, reloadKey]);


  // Job đang chọn vừa chạy xong → làm mới danh sách để trạng thái/thời lượng bên
  // trái khớp với kết quả bên phải.
  useEffect(() => {
    if (job && job.status !== "processing") {
      void napDanhSach();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.status, job?.id]);


  return (
    <section className="voice-ai">

      <aside className="panel voice-ai-list">
        <div className="voice-ai-head">
          <div>
            <span className="eyebrow">BƯỚC 2</span>
            <h3>Chọn file để xử lý</h3>
          </div>

          <button
            type="button"
            className="voice-ai-refresh"
            onClick={() => void napDanhSach()}
            title="Tải lại danh sách"
          >
            <Icon name="retry" size={15} />
          </button>
        </div>

        {loading && <small>Đang tải...</small>}
        {listError && <p className="voice-ai-error">{listError}</p>}

        {!loading && !jobs.length && (
          <small>Chưa có file nào. Hãy tải một file lên trước.</small>
        )}

        <ul className="voice-ai-items">
          {jobs.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                className={
                  `voice-ai-item ${item.id === job?.id ? "active" : ""}`
                }
                onClick={() => void select(item)}
              >
                <span className="voice-ai-item-icon">
                  <Icon name="audio" size={16} />
                </span>

                <span className="voice-ai-item-body">
                  <b>{item.title}</b>

                  <small>
                    {NHAN_TRANG_THAI[item.status]}
                    {item.duration_sec
                      ? ` · ${mmss(item.duration_sec * 1000)}`
                      : ""}
                  </small>
                </span>

                <span className="voice-ai-flags">
                  {item.has_transcript && <em title="Đã có transcript">T</em>}
                  {item.has_summary && <em title="Đã tóm tắt">AI</em>}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>


      <div className="panel voice-ai-result">
        {!job && (
          <div className="voice-ai-empty">
            <span><Icon name="sparkles" size={26} /></span>
            <h3>Chưa chọn file</h3>
            <p>
              Chọn một file ở danh sách bên trái, sau đó bấm
              {" "}<b>Chuyển thành văn bản</b>.
            </p>
          </div>
        )}

        {job && (
          <>
            <div className="voice-ai-head">
              <div>
                <span className="eyebrow">ĐANG XỬ LÝ</span>
                <h3>{job.title}</h3>
              </div>

              <span className={`voice-ai-badge ${job.status}`}>
                {NHAN_TRANG_THAI[job.status]}
              </span>
            </div>


            <div className="voice-ai-actions">
              <Button
                onClick={() => void runTranscribe(job.id)}
                disabled={busy}
              >
                <Icon name="mic" size={17} />
                {job.has_transcript
                  ? "Nhận dạng lại"
                  : "Chuyển thành văn bản"}
              </Button>

              <Button
                variant="secondary"
                onClick={() => void runSummarize(job.id)}
                /* Chưa có transcript thì backend cũng từ chối — khoá luôn ở đây
                   để không phải bấm mới biết. */
                disabled={busy || !job.has_transcript}
              >
                <Icon name="sparkles" size={17} />
                {job.has_summary ? "Tóm tắt lại" : "Tóm tắt bằng AI"}
              </Button>
            </div>


            {job.status === "processing" && (
              <div className="voice-ai-progress">
                <span className="voice-ai-spinner" aria-hidden="true" />

                <div>
                  <b>{job.progress_stage ?? "Đang xử lý..."}</b>
                  <small>
                    Có thể đóng tab, quá trình vẫn chạy trên máy chủ.
                  </small>
                </div>
              </div>
            )}

            {error && <p className="voice-ai-error">{error}</p>}


            {transcript && transcript.segments.length > 0 && (
              <div className="voice-ai-block">
                <div className="voice-ai-block-head">
                  <h4>
                    Văn bản nhận dạng
                    <small>{transcript.segments.length} đoạn</small>
                  </h4>

                  <button
                    type="button"
                    onClick={() => {
                      void navigator.clipboard.writeText(transcript.full_text);
                    }}
                  >
                    <Icon name="copy" size={14} />
                    Sao chép
                  </button>
                </div>

                <div className="voice-ai-transcript">
                  {transcript.segments.map((s) => (
                    <p key={s.id}>
                      <span className="voice-ai-time">{mmss(s.start_ms)}</span>
                      {s.speaker_label && <b>{s.speaker_label}: </b>}
                      {s.text}
                    </p>
                  ))}
                </div>
              </div>
            )}


            {summary && (
              <div className="voice-ai-block">
                <div className="voice-ai-block-head">
                  <h4>Tóm tắt của AI</h4>
                </div>

                {summary.summary_text && (
                  <p className="voice-ai-overview">{summary.summary_text}</p>
                )}

                <ol className="voice-ai-points">
                  {summary.items.map((item) => (
                    <li key={item.order_index}>
                      <div className="voice-ai-point-head">
                        {item.topic && <span>{item.topic}</span>}

                        {/* Critic hạ điểm khi bằng chứng yếu — nói rõ cho người
                            đọc biết ý nào là suy luận, ý nào có câu gốc chống lưng. */}
                        {item.confidence < 1 && (
                          <em title={`Độ tin cậy ${Math.round(item.confidence * 100)}%`}>
                            AI suy luận
                          </em>
                        )}
                      </div>

                      <p>{item.content}</p>

                      {item.citations.map((c, i) => (
                        <blockquote key={i}>
                          <span className="voice-ai-time">{mmss(c.start_ms)}</span>
                          {c.quote}
                        </blockquote>
                      ))}
                    </li>
                  ))}
                </ol>

                {summary.highlights.length > 0 && (
                  <div className="voice-ai-highlights">
                    <h4>Đoạn audio nổi bật</h4>

                    <ul>
                      {summary.highlights.map((h) => (
                        <li key={h.order_index}>
                          <span className="voice-ai-time">
                            {mmss(h.start_ms)} – {mmss(h.end_ms)}
                          </span>
                          {h.label}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
