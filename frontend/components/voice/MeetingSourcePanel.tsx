"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Modal } from "@/components/ui/Modal";
import { FileJobChat } from "@/components/voice/FileJobChat";
import { api, ApiError } from "@/lib/api";
import type { ContractTemplate } from "@/types/contract";
import type { LiveMeetingSummary, MeetingSummary, MeetingTranscript } from "@/types/meeting";

const REVIEW_TOOLTIP = "Cuộc họp nhận dạng theo từng mic — sửa transcript ở trang duyệt";

export function MeetingSourcePanel({
  meeting,
  expanded,
  onToggleExpanded,
  chatOpen,
  onCloseChat,
}: {
  meeting: MeetingSummary;
  expanded: boolean;
  onToggleExpanded: () => void;
  chatOpen: boolean;
  onCloseChat: () => void;
}) {
  const router = useRouter();
  const [transcript, setTranscript] = useState<MeetingTranscript | null>(null);
  const [summary, setSummary] = useState<LiveMeetingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [startingSummary, setStartingSummary] = useState(false);
  const [startingRetranscribe, setStartingRetranscribe] = useState(false);
  const [canceling, setCanceling] = useState(false);
  const [cancelDialogOpen, setCancelDialogOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [minutesTemplates, setMinutesTemplates] = useState<ContractTemplate[]>([]);
  const [minutesTemplate, setMinutesTemplate] = useState<ContractTemplate | null>(null);
  const [minutesTemplatesLoading, setMinutesTemplatesLoading] = useState(false);
  const [minutesTemplateUploading, setMinutesTemplateUploading] = useState(false);
  const [minutesFillBusy, setMinutesFillBusy] = useState(false);
  const [minutesError, setMinutesError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setTranscript(null);
    setSummary(null);

    void Promise.allSettled([
      api.getMeetingTranscript(meeting.id),
      api.getMeetingSummary(meeting.id),
    ]).then(([transcriptResult, summaryResult]) => {
      if (cancelled) return;
      if (transcriptResult.status === "fulfilled") {
        setTranscript(transcriptResult.value);
      } else {
        setError("Không tải được transcript cuộc họp");
      }
      if (summaryResult.status === "fulfilled") {
        setSummary(summaryResult.value);
      } else if (transcriptResult.status === "fulfilled") {
        setError("Không tải được trạng thái tóm tắt cuộc họp");
      }
      setLoading(false);
    });

    return () => {
      cancelled = true;
    };
  }, [meeting.id]);

  const activeStatuses = ["queued", "running", "cancel_requested"];
  const activeOperation = (
    transcript?.active_operation && activeStatuses.includes(transcript.active_operation.status)
      ? transcript.active_operation
      : summary?.active_operation && activeStatuses.includes(summary.active_operation.status)
        ? summary.active_operation
        : null
  );
  const retranscribing = startingRetranscribe || activeOperation?.operation_type === "retranscribe";
  const summarizing = startingSummary || activeOperation?.operation_type === "summary";

  useEffect(() => {
    if (!activeOperation) return undefined;
    let cancelled = false;
    const runId = activeOperation.run_id;
    const timer = window.setInterval(() => {
      void Promise.all([
        api.getMeetingTranscript(meeting.id),
        api.getMeetingSummary(meeting.id),
      ]).then(([nextTranscript, nextSummary]) => {
        if (cancelled) return;
        const returnedRunIds = [
          nextTranscript.active_operation?.run_id,
          nextSummary.active_operation?.run_id,
        ];
        // Một response trễ của lượt cũ không được làm UI sống lại sau cancel/re-run.
        if (returnedRunIds.some((candidate) => candidate && candidate !== runId)) return;
        setTranscript(nextTranscript);
        setSummary(nextSummary);
      }).catch(() => undefined);
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeOperation?.run_id, meeting.id]);

  useEffect(() => {
    if (summary?.status !== "done") return undefined;
    let cancelled = false;
    setMinutesTemplatesLoading(true);
    setMinutesError(null);
    void api.listContractTemplates("minutes")
      .then((templates) => {
        if (cancelled) return;
        const parsed = templates.filter((template) => template.status === "parsed");
        setMinutesTemplates(parsed);
        setMinutesTemplate((current) => (
          parsed.find((template) => template.id === current?.id) ?? parsed[0] ?? null
        ));
      })
      .catch((requestError) => {
        if (!cancelled) {
          setMinutesError(
            requestError instanceof ApiError
              ? requestError.message
              : "Không tải được danh sách mẫu biên bản",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setMinutesTemplatesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [summary?.status, meeting.id]);

  useEffect(() => {
    if (!minutesTemplate || minutesTemplate.status !== "uploaded") return undefined;
    const timer = window.setInterval(() => {
      void api.getContractTemplate(minutesTemplate.id).then((updated) => {
        setMinutesTemplate(updated);
        if (updated.status === "parsed") {
          setMinutesTemplates((current) => [
            updated,
            ...current.filter((template) => template.id !== updated.id),
          ]);
        }
        if (updated.status === "failed") {
          setMinutesError(updated.error_message ?? "Phân tích mẫu biên bản thất bại");
        }
      }).catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [minutesTemplate]);

  /** Dùng transcript vừa tải thay vì cờ `has_transcript` của danh sách: sau khi nhận dạng
   *  lại, cờ trong `meeting` (đến từ lần tải sidebar) vẫn cũ nên nút tóm tắt sẽ kẹt disabled. */
  const transcriptCoNoiDung =
    meeting.has_transcript
    || (transcript?.blocks.some((block) => block.segments.length > 0) ?? false);

  async function runRetranscribe() {
    setStartingRetranscribe(true);
    setError(null);
    try {
      const moi = await api.retranscribeMeeting(meeting.id);
      setTranscript(moi);
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : "Không nhận dạng lại được cuộc họp",
      );
    } finally {
      setStartingRetranscribe(false);
    }
  }

  async function runSummary() {
    setStartingSummary(true);
    setError(null);
    try {
      const current = await api.runMeetingSummary(meeting.id);
      setSummary(current);
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Không tóm tắt được cuộc họp");
    } finally {
      setStartingSummary(false);
    }
  }

  async function cancelOperation() {
    if (!activeOperation) return;
    setCanceling(true);
    setError(null);
    try {
      await api.cancelMeetingOperation(meeting.id, activeOperation.run_id);
      const [nextTranscript, nextSummary] = await Promise.all([
        api.getMeetingTranscript(meeting.id),
        api.getMeetingSummary(meeting.id),
      ]);
      setTranscript(nextTranscript);
      setSummary(nextSummary);
      setCancelDialogOpen(false);
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Không huỷ được tiến trình");
    } finally {
      setCanceling(false);
    }
  }

  async function uploadMinutesTemplate(file: File) {
    setMinutesTemplateUploading(true);
    setMinutesError(null);
    try {
      const created = await api.uploadContractTemplate(file, undefined, "minutes");
      setMinutesTemplate(created);
      if (created.status === "parsed") {
        setMinutesTemplates((current) => [
          created,
          ...current.filter((template) => template.id !== created.id),
        ]);
      }
    } catch (requestError) {
      setMinutesError(
        requestError instanceof ApiError ? requestError.message : "Không tải được mẫu biên bản",
      );
    } finally {
      setMinutesTemplateUploading(false);
    }
  }

  async function createMinutesFromMeeting() {
    if (!minutesTemplate || minutesTemplate.status !== "parsed") return;
    setMinutesFillBusy(true);
    setMinutesError(null);
    try {
      const filled = await api.createContractFill({
        template_id: minutesTemplate.id,
        source_type: "meeting",
        source_id: meeting.id,
      });
      router.push(`/dashboard/contracts?filledId=${filled.id}`);
    } catch (requestError) {
      setMinutesError(
        requestError instanceof ApiError ? requestError.message : "Không tạo được biên bản điền tự động",
      );
      setMinutesFillBusy(false);
    }
  }

  const waitingReview = summary?.status === "waiting_review";
  const reviewUrl = `/dashboard/meetings/${meeting.id}/review`;
  const speakerLabels = new Map(
    transcript?.speakers.map((speaker) => [speaker.speaker_user_id, speaker.speaker_label]) ?? [],
  );

  return (
    <div className="voice-meeting-source">
      <div className="voice-processing-header">
        <div className="voice-processing-file">
          <span className="voice-processing-file-icon"><Icon name="video" size={21} /></span>
          <div>
            <span className="eyebrow">CUỘC HỌP ĐANG CHỌN</span>
            <h3>{meeting.title}</h3>
          </div>
        </div>
        <div className="voice-processing-header-actions">
          <span className={`voice-ai-badge ${meeting.status}`}>{meeting.status}</span>
          <button type="button" className="voice-ai-expand-button" onClick={onToggleExpanded}>
            <span className="voice-ai-expand-icon" aria-hidden="true">{expanded ? "⊟" : "⛶"}</span>
            <span>{expanded ? "Thu gọn" : "Phóng to"}</span>
          </button>
        </div>
      </div>

      <div className="voice-ai-actions voice-ai-actions-v2">
        <div className="voice-ai-action-buttons">
          <Button
            disabled={retranscribing || summarizing || !meeting.is_host}
            title={
              meeting.is_host
                ? "Chạy lại nhận dạng theo từng track mic — giữ nguyên tên người nói"
                : "Chỉ chủ phòng được nhận dạng lại"
            }
            onClick={() => void runRetranscribe()}
          >
            <Icon name="retry" size={17} />
            {retranscribing ? "Đang nhận dạng lại..." : "Nhận dạng lại"}
          </Button>
          <Button
            variant="secondary"
            disabled={summarizing || retranscribing || !transcriptCoNoiDung}
            title={
              transcriptCoNoiDung
                ? undefined
                : "Chưa có transcript — bấm “Nhận dạng lại” trước"
            }
            onClick={() => void runSummary()}
          >
            <Icon name="sparkles" size={17} />
            {meeting.has_summary ? "Tóm tắt lại" : "Tóm tắt bằng AI"}
          </Button>
          {activeOperation ? (
            <Button
              variant="secondary"
              disabled={canceling || activeOperation.status === "cancel_requested"}
              onClick={() => setCancelDialogOpen(true)}
            >
              <Icon name="close" size={17} />
              {canceling || activeOperation.status === "cancel_requested" ? "Đang huỷ..." : "Huỷ"}
            </Button>
          ) : null}
          <Link className="zoom-link-btn" href={reviewUrl} title={REVIEW_TOOLTIP}>
            <Icon name="edit" size={14} /> Sửa transcript ở trang duyệt
          </Link>
        </div>
      </div>

      {loading ? <p className="voice-library-loading"><span className="voice-ai-spinner" /> Đang tải cuộc họp...</p> : null}
      {error ? <p className="voice-ai-error">{error}</p> : null}

      {waitingReview ? (
        <div className="voice-contract-hint">
          <Icon name="bell" size={14} />
          {meeting.is_host ? (
            <Link href={reviewUrl}>Duyệt transcript để tiếp tục tóm tắt</Link>
          ) : (
            <span>Đang chờ chủ phòng duyệt transcript</span>
          )}
        </div>
      ) : null}

      {summary?.status === "processing" ? (
        <div className="voice-ai-progress">
          <span className="voice-ai-spinner" aria-hidden="true" />
          <div>
            <b>{summary.progress_stage ?? "Đang tóm tắt cuộc họp..."}</b>
            <small>Vui lòng chờ hoàn tất.</small>
          </div>
        </div>
      ) : null}

      <div className={`voice-ai-content-layout ${chatOpen ? "voice-ai-content-layout-with-chat" : ""}`}>
        <div className="voice-ai-content-column">
          {transcript && transcript.blocks.length > 0 ? (
            <div className="voice-ai-block voice-ai-transcript-block">
              <div className="voice-ai-block-head">
                <h4>Văn bản cuộc họp <small>{transcript.speakers.length} người nói</small></h4>
              </div>
              <div className="voice-ai-transcript">
                {transcript.blocks.map((block) => (
                  <section key={block.block_id}>
                    <h5>{block.header}</h5>
                    {block.segments.map((segment) => (
                      <p key={segment.id}>
                        <b>
                          {(segment.speaker_user_id
                            ? speakerLabels.get(segment.speaker_user_id)
                            : null) ?? segment.speaker_label ?? "Người nói"}: {" "}
                        </b>
                        {segment.text_cleaned || segment.text_raw}
                      </p>
                    ))}
                  </section>
                ))}
              </div>
            </div>
          ) : null}
        </div>

        <div className="voice-ai-content-column">
          {summary?.status === "done" ? (
            <div className="voice-ai-block">
              <div className="voice-ai-block-head"><h4>Tóm tắt cuộc họp</h4></div>
              <p>{summary.overview || "Cuộc họp chưa có nội dung tổng quan."}</p>
              {summary.items.length > 0 ? (
                <ul>
                  {summary.items.map((item, index) => (
                    <li key={`${item.topic ?? "item"}-${index}`}>
                      {item.topic ? <b>{item.topic}: </b> : null}{item.content}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>

        {chatOpen ? (
          <div className="voice-ai-content-column voice-ai-chat-column">
            <FileJobChat meetingId={meeting.id} jobTitle={meeting.title} ready={transcriptCoNoiDung} onClose={onCloseChat} />
          </div>
        ) : null}
      </div>

      {summary?.status === "done" ? (
        <section className="voice-contract-fill">
          <div className="voice-contract-fill-head">
            <Icon name="files" size={18} />
            <div>
              <h4>Tạo biên bản từ cuộc họp này</h4>
              <p>Chọn mẫu đã có hoặc tải format Word mới (.docx hoặc .doc), rồi hệ thống tự điền từ kết quả tóm tắt.</p>
            </div>
          </div>
          {minutesError ? <p className="voice-ai-error">{minutesError}</p> : null}
          <label style={{ display: "grid", gap: ".35rem", fontSize: ".85rem" }}>
            <span>Mẫu biên bản đã nhận diện</span>
            <select
              value={minutesTemplate?.status === "parsed" ? minutesTemplate.id : ""}
              disabled={minutesTemplatesLoading || minutesTemplateUploading || minutesFillBusy}
              onChange={(event) => {
                setMinutesTemplate(
                  minutesTemplates.find((template) => template.id === event.target.value) ?? null,
                );
              }}
            >
              <option value="">{minutesTemplatesLoading ? "Đang tải mẫu..." : "Chọn một mẫu biên bản"}</option>
              {minutesTemplates.map((template) => (
                <option key={template.id} value={template.id}>{template.title}</option>
              ))}
            </select>
          </label>
          <div className="voice-contract-upload-row">
            <label className="voice-contract-upload">
              <input
                type="file"
                accept=".docx,.doc"
                hidden
                disabled={minutesTemplateUploading || minutesFillBusy}
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  event.currentTarget.value = "";
                  if (file) void uploadMinutesTemplate(file);
                }}
              />
              <Icon name="upload" size={16} />
              {minutesTemplateUploading ? "Đang tải mẫu..." : "Tải format Word mới"}
            </label>
          </div>
          {minutesTemplate?.status === "uploaded" ? (
            <div className="voice-contract-template-status">
              <span className="voice-ai-spinner" aria-hidden="true" />
              Đang nhận diện các trường trong “{minutesTemplate.original_filename}”...
            </div>
          ) : null}
          {minutesTemplate?.status === "parsed" ? (
            <div className="voice-contract-template-ready">
              <span><Icon name="check" size={14} /> Đã sẵn sàng: {minutesTemplate.title}</span>
              <Button disabled={minutesFillBusy} onClick={() => void createMinutesFromMeeting()}>
                <Icon name="sparkles" size={17} />
                {minutesFillBusy ? "Đang tạo biên bản..." : "Điền tự động và xem lại"}
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      <Modal
        open={cancelDialogOpen}
        title="Huỷ tiến trình?"
        onClose={() => { if (!canceling) setCancelDialogOpen(false); }}
      >
        <p>
          {activeOperation?.operation_type === "summary"
            ? "Tóm tắt đang được xử lý. Nếu huỷ, tiến trình hiện tại sẽ dừng và bạn sẽ quay lại kết quả transcript hiện có."
            : "Nhận dạng đang được xử lý. Nếu huỷ, tiến trình hiện tại sẽ dừng và kết quả chưa hoàn tất sẽ không được sử dụng."}
        </p>
        <div className="voice-ai-action-buttons" style={{ justifyContent: "flex-end", marginTop: 20 }}>
          <Button variant="secondary" disabled={canceling} onClick={() => setCancelDialogOpen(false)}>
            Tiếp tục xử lý
          </Button>
          <Button disabled={canceling} onClick={() => void cancelOperation()}>
            {canceling ? "Đang huỷ..." : "Xác nhận huỷ"}
          </Button>
        </div>
      </Modal>
    </div>
  );
}
