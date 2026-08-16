"use client";

import { useEffect, useMemo, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { ProcessingJob } from "@/types/admin";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { StatusBadge } from "@/components/ui/StatusBadge";

export function ProcessingMonitor() {
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [filter, setFilter] = useState("ALL");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function loadJobs(silent = false) {
    if (!silent) setLoading(true);

    try {
      setJobs(await api.getJobs());
      setMessage(null);
    } catch (error) {
      setMessage(
        error instanceof ApiError
          ? error.message
          : "Không tải được trạng thái pipeline.",
      );
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    void loadJobs();

    // Poll dữ liệu THẬT từ Postgres/RQ, không tăng progress bằng Math.random().
    const timer = window.setInterval(
      () => void loadJobs(true),
      2_500,
    );

    return () => window.clearInterval(timer);
  }, []);

  const visible = useMemo(
    () =>
      filter === "ALL"
        ? jobs
        : jobs.filter((job) => job.status === filter),
    [jobs, filter],
  );

  const counts = {
    processing: jobs.filter((job) => job.status === "processing").length,
    success: jobs.filter((job) => job.status === "success").length,
    failed: jobs.filter((job) => job.status === "failed").length,
  };

  const completed = jobs.filter(
    (job) => job.status === "success" && job.elapsed !== "00:00",
  );

  async function retry(id: string) {
    setBusyId(id);
    try {
      await api.retryJob(id);
      await loadJobs(true);
      setMessage("Đã đưa job vào hàng đợi chạy lại.");
    } catch (error) {
      setMessage(
        error instanceof ApiError
          ? error.message
          : "Không retry được job.",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function cancel(id: string) {
    if (!window.confirm("Hủy job đang chạy này?")) return;

    setBusyId(id);
    try {
      await api.cancelJob(id);
      await loadJobs(true);
      setMessage("Đã gửi lệnh hủy job.");
    } catch (error) {
      setMessage(
        error instanceof ApiError
          ? error.message
          : "Không hủy được job.",
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div>
      <section className="page-heading">
        <div>
          <span className="eyebrow">AI PROCESSING MONITOR</span>
          <h1>Giám sát xử lý AI</h1>
          <p>
            Theo dõi progress_stage, PhoWhisper STT, diarization và RQ thật.
          </p>
        </div>
        <span className="last-update">
          <span />
          Poll mỗi 2.5 giây
        </span>
      </section>

      {message && <div className="error-box">{message}</div>}

      <section className="monitor-summary">
        <article>
          <span className="status-icon processing-bg">
            <Icon name="activity" />
          </span>
          <div>
            <small>Đang xử lý</small>
            <b>{counts.processing}</b>
          </div>
        </article>

        <article>
          <span className="status-icon success-bg">
            <Icon name="check" />
          </span>
          <div>
            <small>Thành công</small>
            <b>{counts.success}</b>
          </div>
        </article>

        <article>
          <span className="status-icon failed-bg">
            <Icon name="retry" />
          </span>
          <div>
            <small>Thất bại</small>
            <b>{counts.failed}</b>
          </div>
        </article>

        <article>
          <span className="status-icon neutral-bg">
            <Icon name="clock" />
          </span>
          <div>
            <small>Job hoàn thành</small>
            <b>{completed.length}</b>
          </div>
        </article>
      </section>

      <section className="panel table-panel">
        <div className="table-toolbar">
          <div>
            <span className="eyebrow">ACTIVE PIPELINE</span>
            <h3>Danh sách job</h3>
          </div>

          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="ALL">Tất cả trạng thái</option>
            <option value="processing">Đang xử lý</option>
            <option value="success">Thành công</option>
            <option value="failed">Thất bại</option>
            <option value="cancelled">Đã hủy</option>
          </select>
        </div>

        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Job / File</th>
                <th>Bước hiện tại</th>
                <th>Tiến trình</th>
                <th>Thời gian</th>
                <th>Trạng thái</th>
                <th>Thao tác</th>
              </tr>
            </thead>

            <tbody>
              {loading && (
                <tr>
                  <td colSpan={6} className="empty-cell">
                    Đang tải pipeline...
                  </td>
                </tr>
              )}

              {!loading && visible.length === 0 && (
                <tr>
                  <td colSpan={6} className="empty-cell">
                    Không có job phù hợp.
                  </td>
                </tr>
              )}

              {!loading &&
                visible.map((job) => (
                  <tr key={job.id}>
                    <td>
                      <div className="job-cell">
                        <code>{job.id}</code>
                        <b>{job.fileName}</b>
                        {job.rqJobId && (
                          <small>RQ: {job.rqJobId}</small>
                        )}
                        {job.error && (
                          <small className="error-text">
                            {job.error}
                          </small>
                        )}
                      </div>
                    </td>

                    <td>
                      {job.step}
                      {(job.progressStt !== null &&
                        job.progressStt !== undefined) ||
                      (job.progressDiarize !== null &&
                        job.progressDiarize !== undefined) ? (
                        <small style={{ display: "block" }}>
                          STT {job.progressStt ?? "—"}% · Diarize{" "}
                          {job.progressDiarize ?? "—"}%
                        </small>
                      ) : null}
                    </td>

                    <td>
                      <div className="job-progress">
                        <div className="progress">
                          <span
                            style={{ width: `${job.progress}%` }}
                          />
                        </div>
                        <b>{job.progress}%</b>
                      </div>
                    </td>

                    <td>{job.elapsed}</td>

                    <td>
                      <StatusBadge
                        status={
                          job.status === "cancelled"
                            ? "neutral"
                            : job.status
                        }
                        label={
                          job.status === "success"
                            ? "Hoàn thành"
                            : job.status === "processing"
                              ? "Đang chạy"
                              : job.status === "cancelled"
                                ? "Đã hủy"
                                : "Thất bại"
                        }
                      />
                    </td>

                    <td>
                      {job.status === "failed" ||
                      job.status === "cancelled" ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busyId === job.id}
                          onClick={() => void retry(job.id)}
                        >
                          <Icon name="retry" size={14} />
                          Retry
                        </Button>
                      ) : job.status === "processing" ? (
                        <Button
                          size="sm"
                          variant="danger"
                          disabled={busyId === job.id}
                          onClick={() => void cancel(job.id)}
                        >
                          <Icon name="stop" size={14} />
                          Hủy
                        </Button>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}