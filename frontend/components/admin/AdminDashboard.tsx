"use client";

import { useEffect, useMemo, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { AdminDashboardData } from "@/types/admin";
import { Icon } from "@/components/ui/Icon";
import { StatusBadge } from "@/components/ui/StatusBadge";

function formatBytes(bytes: number) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`;
}

function formatDuration(sec: number) {
  if (!sec) return "0s";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m ? `${m}m ${s}s` : `${s}s`;
}

function relativeTime(value: string) {
  const diff = Math.max(0, Date.now() - new Date(value).getTime());
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return "vừa xong";
  if (minutes < 60) return `${minutes} phút trước`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} giờ trước`;
  return `${Math.floor(hours / 24)} ngày trước`;
}

function statusLabel(status: string) {
  if (status === "success") return "Hoàn thành";
  if (status === "processing") return "Đang xử lý";
  if (status === "cancelled") return "Đã hủy";
  return "Thất bại";
}

export function AdminDashboard() {
  const [data, setData] = useState<AdminDashboardData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);

  useEffect(() => {
    let active = true;

    const load = async () => {
      try {
        const result = await api.getAdminDashboard();
        if (!active) return;
        setData(result);
        setError(null);
        setUpdatedAt(new Date());
      } catch (err) {
        if (!active) return;
        setError(
          err instanceof ApiError
            ? err.message
            : "Không tải được số liệu Dashboard.",
        );
      }
    };

    void load();
    const timer = window.setInterval(() => void load(), 10_000);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  const chart = useMemo(() => {
    const points = data?.uploads7d ?? [];
    const max = Math.max(1, ...points.map((item) => item.count));
    const width = 700;
    const height = 200;

    const coords = points.map((item, index) => {
      const x =
        points.length <= 1
          ? width / 2
          : (index * width) / (points.length - 1);
      const y = height - (item.count / max) * 160 - 20;
      return { ...item, x, y };
    });

    return {
      coords,
      polyline: coords.map((point) => `${point.x},${point.y}`).join(" "),
    };
  }, [data]);

  if (!data) {
    return (
      <div>
        <section className="page-heading">
          <div>
            <span className="eyebrow">ADMIN CONTROL CENTER</span>
            <h1>Tổng quan hệ thống</h1>
            <p>{error ?? "Đang tải dữ liệu thật từ hệ thống..."}</p>
          </div>
        </section>
      </div>
    );
  }

  const stats = [
    {
      i: "users" as const,
      l: "Tổng người dùng",
      v: data.totalUsers.toLocaleString("vi-VN"),
      d: `${data.totalUsers}`,
      t: "tài khoản trong hệ thống",
    },
    {
      i: "files" as const,
      l: "Tổng file",
      v: data.totalFiles.toLocaleString("vi-VN"),
      d: `${data.successJobs}`,
      t: "job đã hoàn thành",
    },
    {
      i: "activity" as const,
      l: "Đang xử lý",
      v: data.processingJobs.toLocaleString("vi-VN"),
      d: `${data.pendingJobs}`,
      t: "job đang chờ",
    },
    {
      i: "storage" as const,
      l: "Dung lượng",
      v: formatBytes(data.totalStorageBytes),
      d: formatDuration(data.averageProcessingSec),
      t: "thời gian xử lý TB",
    },
  ];

  return (
    <div>
      <section className="page-heading">
        <div>
          <span className="eyebrow">ADMIN CONTROL CENTER</span>
          <h1>Tổng quan hệ thống</h1>
          <p>Theo dõi dữ liệu thật của người dùng, file và pipeline AI.</p>
        </div>
        <span className="last-update">
          <span />
          {error
            ? error
            : updatedAt
              ? `Cập nhật ${updatedAt.toLocaleTimeString("vi-VN")}`
              : "Đang cập nhật"}
        </span>
      </section>

      <section className="admin-stats">
        {stats.map((stat) => (
          <article className="admin-stat" key={stat.l}>
            <span className="stat-icon">
              <Icon name={stat.i} />
            </span>
            <small>{stat.l}</small>
            <b>{stat.v}</b>
            <p>
              <em>{stat.d}</em> {stat.t}
            </p>
          </article>
        ))}
      </section>

      <section className="admin-grid">
        <div className="panel chart-panel">
          <div className="panel-head">
            <div>
              <span className="eyebrow">UPLOAD ACTIVITY</span>
              <h3>Lượng file tải lên</h3>
            </div>
            <span>7 ngày gần nhất</span>
          </div>

          <div className="chart">
            <svg viewBox="0 0 700 220" preserveAspectRatio="none">
              {chart.polyline && (
                <polyline
                  className="line"
                  points={chart.polyline}
                  fill="none"
                  vectorEffect="non-scaling-stroke"
                />
              )}
              {chart.coords.map((point) => (
                <circle
                  key={point.date}
                  cx={point.x}
                  cy={point.y}
                  r="4"
                />
              ))}
            </svg>

            <div className="chart-x">
              {chart.coords.map((point) => (
                <span key={point.date}>
                  {new Date(`${point.date}T00:00:00`).toLocaleDateString(
                    "vi-VN",
                    { weekday: "short" },
                  )}
                  <small style={{ display: "block" }}>{point.count}</small>
                </span>
              ))}
            </div>
          </div>
        </div>

        <aside className="panel status-overview">
          <div className="panel-head">
            <div>
              <span className="eyebrow">AI STATUS</span>
              <h3>Trạng thái xử lý</h3>
            </div>
          </div>

          <div className="donut-wrap">
            <div className="donut">
              <span>
                <b>{data.totalFiles.toLocaleString("vi-VN")}</b>
                <small>Tổng job</small>
              </span>
            </div>
          </div>

          <div className="legend">
            <p>
              <span className="legend-dot success-bg" />
              Thành công <b>{data.successJobs}</b>
            </p>
            <p>
              <span className="legend-dot processing-bg" />
              Đang xử lý <b>{data.processingJobs + data.pendingJobs}</b>
            </p>
            <p>
              <span className="legend-dot failed-bg" />
              Thất bại <b>{data.failedJobs}</b>
            </p>
          </div>
        </aside>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <span className="eyebrow">MỚI NHẤT</span>
            <h3>Hoạt động gần đây</h3>
          </div>
          <a href="/admin/monitor">
            Xem tất cả <Icon name="arrow" size={15} />
          </a>
        </div>

        <div className="file-list">
          {data.recentActivity.length === 0 && (
            <div className="empty-cell">Chưa có hoạt động upload.</div>
          )}

          {data.recentActivity.map((item) => (
            <div className="file-row" key={item.id}>
              <span className="file-icon">
                <Icon
                  name={
                    item.fileName.toLowerCase().endsWith(".mp4")
                      ? "video"
                      : "audio"
                  }
                />
              </span>
              <div className="file-info">
                <b>{item.fileName}</b>
                <small>
                  {item.ownerEmail} · {relativeTime(item.createdAt)}
                </small>
              </div>
              <StatusBadge
                status={
                  item.status === "cancelled" ? "neutral" : item.status
                }
                label={statusLabel(item.status)}
              />
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}