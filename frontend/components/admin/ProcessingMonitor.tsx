"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { ProcessingJob } from "@/types/admin";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { StatusBadge } from "@/components/ui/StatusBadge";

export function ProcessingMonitor() {
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [filter, setFilter] = useState("ALL");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => { api.getJobs().then(setJobs).finally(() => setLoading(false)); }, []);
  useEffect(() => {
    const timer = window.setInterval(() => setJobs((current) => current.map((job) => {
      if (job.status !== "processing" || job.progress >= 98) return job;
      const next = Math.min(job.progress + Math.ceil(Math.random() * 4), 98);
      return { ...job, progress: next, step: next > 80 ? "AI Summary" : job.step };
    })), 1800);
    return () => window.clearInterval(timer);
  }, []);

  const visible = useMemo(() => filter === "ALL" ? jobs : jobs.filter((job) => job.status === filter), [jobs, filter]);
  const counts = {
    processing: jobs.filter((job) => job.status === "processing").length,
    success: jobs.filter((job) => job.status === "success").length,
    failed: jobs.filter((job) => job.status === "failed").length,
  };

  async function retry(id: string) {
    setBusyId(id);
    try { await api.retryJob(id); setJobs((current) => current.map((job) => job.id === id ? { ...job, status: "processing", progress: 5, step: "Khởi động lại", error: undefined, elapsed: "00:00" } : job)); }
    finally { setBusyId(null); }
  }
  async function cancel(id: string) {
    setBusyId(id);
    try { await api.cancelJob(id); setJobs((current) => current.map((job) => job.id === id ? { ...job, status: "cancelled", step: "Đã hủy", error: "Đã hủy bởi quản trị viên" } : job)); }
    finally { setBusyId(null); }
  }

  return <div>
    <section className="page-heading"><div><span className="eyebrow">AI PROCESSING MONITOR</span><h1>Giám sát xử lý AI</h1><p>Theo dõi pipeline Speech-to-Text và AI Summary theo thời gian thực.</p></div><span className="last-update"><span/>Live monitoring</span></section>
    <section className="monitor-summary"><article><span className="status-icon processing-bg"><Icon name="activity"/></span><div><small>Đang xử lý</small><b>{counts.processing}</b></div></article><article><span className="status-icon success-bg"><Icon name="check"/></span><div><small>Thành công</small><b>{counts.success}</b></div></article><article><span className="status-icon failed-bg"><Icon name="retry"/></span><div><small>Thất bại</small><b>{counts.failed}</b></div></article><article><span className="status-icon neutral-bg"><Icon name="clock"/></span><div><small>Thời gian trung bình</small><b>2m 18s</b></div></article></section>
    <section className="panel table-panel"><div className="table-toolbar"><div><span className="eyebrow">ACTIVE PIPELINE</span><h3>Danh sách job</h3></div><select value={filter} onChange={(e) => setFilter(e.target.value)}><option value="ALL">Tất cả trạng thái</option><option value="processing">Đang xử lý</option><option value="success">Thành công</option><option value="failed">Thất bại</option><option value="cancelled">Đã hủy</option></select></div><div className="table-scroll"><table><thead><tr><th>Job / File</th><th>Bước hiện tại</th><th>Tiến trình</th><th>Thời gian</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody>
      {loading && <tr><td colSpan={6} className="empty-cell">Đang tải pipeline...</td></tr>}
      {!loading && visible.map((job) => <tr key={job.id}><td><div className="job-cell"><code>{job.id}</code><b>{job.fileName}</b>{job.error && <small className="error-text">{job.error}</small>}</div></td><td>{job.step}</td><td><div className="job-progress"><div className="progress"><span style={{ width: `${job.progress}%` }}/></div><b>{job.progress}%</b></div></td><td>{job.elapsed}</td><td><StatusBadge status={job.status === "cancelled" ? "neutral" : job.status} label={job.status === "success" ? "Hoàn thành" : job.status === "processing" ? "Đang chạy" : job.status === "cancelled" ? "Đã hủy" : "Thất bại"}/></td><td>{job.status === "failed" || job.status === "cancelled" ? <Button size="sm" variant="secondary" disabled={busyId === job.id} onClick={() => retry(job.id)}><Icon name="retry" size={14}/>Retry</Button> : job.status === "processing" ? <Button size="sm" variant="danger" disabled={busyId === job.id} onClick={() => cancel(job.id)}><Icon name="stop" size={14}/>Hủy</Button> : <span className="muted">—</span>}</td></tr>)}
    </tbody></table></div></section>
  </div>;
}
