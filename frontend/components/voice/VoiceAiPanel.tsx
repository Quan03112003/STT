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
  const total =
    Math.floor(ms / 1000);

  const h =
    Math.floor(total / 3600);

  const m =
    Math.floor(
      (total % 3600) / 60,
    );

  const s =
    total % 60;

  const mm =
    String(m).padStart(
      2,
      "0",
    );

  const ss =
    String(s).padStart(
      2,
      "0",
    );

  return h
    ? `${h}:${mm}:${ss}`
    : `${mm}:${ss}`;
}


const NHAN_TRANG_THAI:
Record<AudioJob["status"], string> = {
  pending: "Chờ xử lý",
  processing: "Đang xử lý",
  done: "Hoàn tất",
  error: "Lỗi",
};


type Props = {
  reloadKey?: number;

  /*
   * Job vừa upload.
   * Có thể dùng sau này để auto select.
   */
  initialJobId?: string;

  /*
   * Báo job hiện tại lên VoiceWorkspace
   * để cập nhật progress guide.
   */
  onJobChange?: (
    job: AudioJob | null,
  ) => void;
};


export function VoiceAiPanel({
  reloadKey = 0,
  initialJobId,
  onJobChange,
}: Props) {

  const [
    jobs,
    setJobs,
  ] = useState<AudioJob[]>([]);

  const [
    loading,
    setLoading,
  ] = useState(true);

  const [
    listError,
    setListError,
  ] = useState<string | null>(
    null,
  );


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


  const napDanhSach =
    useCallback(
      async () => {
        setLoading(true);

        try {
          const result =
            await api.listVoiceJobs();

          setJobs(result);
          setListError(null);

          /*
           * Nếu vừa upload file mới,
           * tự chọn file đó.
           */
          if (initialJobId) {
            const newJob =
              result.find(
                (item) =>
                  item.id ===
                  initialJobId,
              );

            if (
              newJob
              && newJob.id
                !== job?.id
            ) {
              await select(
                newJob,
              );
            }
          }

        } catch {
          setListError(
            "Không tải được danh sách file",
          );
        } finally {
          setLoading(false);
        }
      },
      [
        initialJobId,
        job?.id,
        select,
      ],
    );


  useEffect(() => {
    void napDanhSach();
  }, [
    napDanhSach,
    reloadKey,
  ]);


  useEffect(() => {
    if (
      job
      && job.status
        !== "processing"
    ) {
      void napDanhSach();
    }

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    job?.status,
    job?.id,
  ]);


  useEffect(() => {
    onJobChange?.(
      job ?? null,
    );
  }, [
    job,
    onJobChange,
  ]);


  const step1Done =
    Boolean(job);

  const step2Done =
    Boolean(
      job?.has_transcript,
    );

  const step3Done =
    Boolean(
      job?.has_summary,
    );


  return (
    <section className="voice-ai voice-ai-v2">

      {/* =========================
          FILE LIST
      ========================== */}

      <aside className="panel voice-ai-list voice-library">

        <div className="voice-library-header">

          <div>
            <span className="eyebrow">
              FILE ĐÃ TẢI LÊN
            </span>

            <h3>
              Chọn file để xử lý
            </h3>

            <p>
              Chọn một file trong danh sách
              để chuyển thành văn bản
              và tóm tắt.
            </p>
          </div>


          <button
            type="button"
            className="voice-ai-refresh"
            onClick={() =>
              void napDanhSach()
            }
            title="Tải lại danh sách"
          >
            <Icon
              name="retry"
              size={15}
            />
          </button>

        </div>


        {loading && (
          <div className="voice-library-loading">
            <span className="voice-ai-spinner" />

            <small>
              Đang tải danh sách...
            </small>
          </div>
        )}


        {listError && (
          <p className="voice-ai-error">
            {listError}
          </p>
        )}


        {!loading
          && !jobs.length
          && (
            <div className="voice-library-empty">

              <span>
                <Icon
                  name="audio"
                  size={22}
                />
              </span>

              <b>
                Chưa có file
              </b>

              <small>
                Hãy tải một file
                ở phần phía trên.
              </small>

            </div>
          )}


        <ul className="voice-ai-items">

          {jobs.map((item) => {

            const active =
              item.id === job?.id;

            return (
              <li key={item.id}>

                <button
                  type="button"
                  className={
                    `voice-ai-item voice-file-card ${
                      active
                        ? "active"
                        : ""
                    }`
                  }
                  onClick={() =>
                    void select(item)
                  }
                >

                  <span className="voice-ai-item-icon">
                    <Icon
                      name="audio"
                      size={17}
                    />
                  </span>


                  <span className="voice-ai-item-body">

                    <b>
                      {item.title}
                    </b>

                    <small>
                      {
                        NHAN_TRANG_THAI[
                          item.status
                        ]
                      }

                      {item.duration_sec
                        ? ` · ${
                          mmss(
                            item.duration_sec
                            * 1000,
                          )
                        }`
                        : ""}
                    </small>

                  </span>


                  <span className="voice-file-progress-icons">

                    <span
                      className={
                        item.has_transcript
                          ? "done"
                          : ""
                      }
                      title={
                        item.has_transcript
                          ? "Đã có transcript"
                          : "Chưa chuyển thành văn bản"
                      }
                    >
                      {item.has_transcript ? (
                        <Icon
                          name="check"
                          size={12}
                        />
                      ) : (
                        "T"
                      )}
                    </span>

                    <span
                      className={
                        item.has_summary
                          ? "done"
                          : ""
                      }
                      title={
                        item.has_summary
                          ? "Đã tóm tắt"
                          : "Chưa tóm tắt AI"
                      }
                    >
                      {item.has_summary ? (
                        <Icon
                          name="check"
                          size={12}
                        />
                      ) : (
                        "AI"
                      )}
                    </span>

                  </span>

                </button>

              </li>
            );
          })}

        </ul>

      </aside>


      {/* =========================
          PROCESSING
      ========================== */}

      <div className="panel voice-ai-result voice-processing-panel">

        {!job && (
          <div className="voice-ai-empty voice-ai-empty-v2">

            <span>
              <Icon
                name="audio"
                size={28}
              />
            </span>

            <h3>
              Chọn một file để bắt đầu
            </h3>

            <p>
              Chọn file ở danh sách bên trái.
              Sau đó hệ thống sẽ hướng dẫn
              bạn qua từng bước xử lý.
            </p>

          </div>
        )}


        {job && (
          <>

            <div className="voice-processing-header">

              <div className="voice-processing-file">

                <span className="voice-processing-file-icon">
                  <Icon
                    name="audio"
                    size={21}
                  />
                </span>

                <div>
                  <span className="eyebrow">
                    FILE ĐANG CHỌN
                  </span>

                  <h3>
                    {job.title}
                  </h3>
                </div>

              </div>


              <span
                className={
                  `voice-ai-badge ${
                    job.status
                  }`
                }
              >
                {
                  NHAN_TRANG_THAI[
                    job.status
                  ]
                }
              </span>

            </div>


            {/* =====================
                3 STEPS
            ====================== */}

            <div className="voice-job-flow">

              <div
                className={
                  `voice-job-step ${
                    step1Done
                      ? "done"
                      : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step1Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "01"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 1
                  </small>

                  <b>
                    Chọn file
                  </b>

                  <p>
                    File đã sẵn sàng
                    để xử lý.
                  </p>
                </div>

              </div>


              <span
                className={
                  `voice-job-connector ${
                    step2Done
                      ? "done"
                      : ""
                  }`
                }
              />


              <div
                className={
                  `voice-job-step ${
                    step2Done
                      ? "done"
                      : busy
                        && !step2Done
                        ? "active"
                        : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step2Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "02"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 2
                  </small>

                  <b>
                    Chuyển thành văn bản
                  </b>

                  <p>
                    Speech-to-Text
                    từ file âm thanh.
                  </p>
                </div>

              </div>


              <span
                className={
                  `voice-job-connector ${
                    step3Done
                      ? "done"
                      : ""
                  }`
                }
              />


              <div
                className={
                  `voice-job-step ${
                    step3Done
                      ? "done"
                      : step2Done
                        && !step3Done
                        ? "ready"
                        : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step3Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "03"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 3
                  </small>

                  <b>
                    Tóm tắt bằng AI
                  </b>

                  <p>
                    Phân tích transcript
                    và tóm tắt nội dung.
                  </p>
                </div>

              </div>

            </div>


            {/* =====================
                ACTIONS
            ====================== */}

            <div className="voice-ai-actions voice-ai-actions-v2">

              <Button
                onClick={() =>
                  void runTranscribe(
                    job.id,
                  )
                }
                disabled={busy}
              >
                <Icon
                  name={
                    job.has_transcript
                      ? "retry"
                      : "mic"
                  }
                  size={17}
                />

                {job.has_transcript
                  ? "Nhận dạng lại"
                  : "Chuyển thành văn bản"}
              </Button>


              <Button
                variant="secondary"
                onClick={() =>
                  void runSummarize(
                    job.id,
                  )
                }
                disabled={
                  busy
                  || !job.has_transcript
                }
              >
                <Icon
                  name="sparkles"
                  size={17}
                />

                {job.has_summary
                  ? "Tóm tắt lại"
                  : "Tóm tắt bằng AI"}
              </Button>

            </div>


            {job.status
              === "processing"
              && (
                <div className="voice-ai-progress">

                  <span
                    className="voice-ai-spinner"
                    aria-hidden="true"
                  />

                  <div>
                    <b>
                      {job.progress_stage
                        ?? "Đang xử lý..."}
                    </b>

                    <small>
                      Quá trình đang chạy,
                      vui lòng chờ hoàn tất.
                    </small>
                  </div>

                </div>
              )}


            {error && (
              <p className="voice-ai-error">
                {error}
              </p>
            )}


            {/* =====================
                TRANSCRIPT
            ====================== */}

            {transcript
              && transcript.segments.length
              > 0
              && (
                <div className="voice-ai-block">

                  <div className="voice-ai-block-head">

                    <h4>
                      Văn bản nhận dạng

                      <small>
                        {
                          transcript
                            .segments
                            .length
                        }{" "}
                        đoạn
                      </small>
                    </h4>


                    <button
                      type="button"
                      onClick={() => {
                        void navigator
                          .clipboard
                          .writeText(
                            transcript
                              .full_text,
                          );
                      }}
                    >
                      <Icon
                        name="copy"
                        size={14}
                      />

                      Sao chép
                    </button>

                  </div>


                  <div className="voice-ai-transcript">

                    {transcript
                      .segments
                      .map((segment) => (
                        <p
                          key={
                            segment.id
                          }
                        >
                          <span className="voice-ai-time">
                            {mmss(
                              segment
                                .start_ms,
                            )}
                          </span>

                          {segment
                            .speaker_label
                            && (
                              <b>
                                {
                                  segment
                                    .speaker_label
                                }
                                :{" "}
                              </b>
                            )}

                          {segment.text}
                        </p>
                      ))}

                  </div>

                </div>
              )}


            {/* =====================
                SUMMARY
            ====================== */}

            {summary && (
              <div className="voice-ai-block">

                <div className="voice-ai-block-head">
                  <h4>
                    Tóm tắt của AI
                  </h4>
                </div>


                {summary.summary_text && (
                  <p className="voice-ai-overview">
                    {
                      summary
                        .summary_text
                    }
                  </p>
                )}


                <ol className="voice-ai-points">

                  {summary.items.map(
                    (item) => (
                      <li
                        key={
                          item
                            .order_index
                        }
                      >

                        <div className="voice-ai-point-head">

                          {item.topic && (
                            <span>
                              {item.topic}
                            </span>
                          )}

                          {item.confidence
                            < 1
                            && (
                              <em
                                title={
                                  `Độ tin cậy ${
                                    Math.round(
                                      item
                                        .confidence
                                      * 100,
                                    )
                                  }%`
                                }
                              >
                                AI suy luận
                              </em>
                            )}

                        </div>


                        <p>
                          {item.content}
                        </p>


                        {item.citations.map(
                          (
                            citation,
                            index,
                          ) => (
                            <blockquote
                              key={index}
                            >
                              <span className="voice-ai-time">
                                {mmss(
                                  citation
                                    .start_ms,
                                )}
                              </span>

                              {
                                citation
                                  .quote
                              }
                            </blockquote>
                          ),
                        )}

                      </li>
                    ),
                  )}

                </ol>


                {summary
                  .highlights
                  .length > 0
                  && (
                    <div className="voice-ai-highlights">

                      <h4>
                        Đoạn audio nổi bật
                      </h4>

                      <ul>

                        {summary
                          .highlights
                          .map(
                            (highlight) => (
                              <li
                                key={
                                  highlight
                                    .order_index
                                }
                              >
                                <span className="voice-ai-time">
                                  {mmss(
                                    highlight
                                      .start_ms,
                                  )}
                                  {" – "}
                                  {mmss(
                                    highlight
                                      .end_ms,
                                  )}
                                </span>

                                {
                                  highlight
                                    .label
                                }
                              </li>
                            ),
                          )}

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