"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Icon } from "@/components/ui/Icon";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { useDashboard } from "@/hooks/useDashboard";

import type {
  AudioJobStatus,
  DashboardRecentFile,
} from "@/types/dashboard";


function formatBytes(
  bytes: number,
): string {
  if (!bytes) {
    return "0 MB";
  }

  const units = [
    "B",
    "KB",
    "MB",
    "GB",
    "TB",
  ];

  let value = bytes;
  let unitIndex = 0;

  while (
    value >= 1024
    && unitIndex < units.length - 1
  ) {
    value /= 1024;
    unitIndex += 1;
  }

  const decimals =
    unitIndex >= 2
      ? 1
      : 0;

  return `${value.toFixed(
    decimals,
  )} ${units[unitIndex]}`;
}


function formatDuration(
  durationSec: number | null,
): string {
  if (
    durationSec === null
    || durationSec <= 0
  ) {
    return "--:--";
  }

  const hours = Math.floor(
    durationSec / 3600,
  );

  const minutes = Math.floor(
    (durationSec % 3600) / 60,
  );

  const seconds =
    durationSec % 60;

  if (hours > 0) {
    return [
      hours,
      minutes
        .toString()
        .padStart(2, "0"),
      seconds
        .toString()
        .padStart(2, "0"),
    ].join(":");
  }

  return [
    minutes,
    seconds
      .toString()
      .padStart(2, "0"),
  ].join(":");
}


function formatCreatedAt(
  value: string,
): string {
  const date = new Date(value);

  return new Intl.DateTimeFormat(
    "vi-VN",
    {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    },
  ).format(date);
}


function formatToday(): string {
  return new Intl.DateTimeFormat(
    "vi-VN",
    {
      weekday: "long",
      day: "2-digit",
      month: "long",
    },
  )
    .format(new Date())
    .toUpperCase();
}


function getGreeting(): string {
  const hour =
    new Date().getHours();

  if (hour < 12) {
    return "Chào buổi sáng";
  }

  if (hour < 18) {
    return "Chào buổi chiều";
  }

  return "Chào buổi tối";
}


function getStatusBadge(
  status: AudioJobStatus,
): {
  status:
    | "success"
    | "processing";
  label: string;
} {
  switch (status) {
    case "done":
      return {
        status: "success",
        label: "Hoàn thành",
      };

    case "processing":
      return {
        status: "processing",
        label: "Đang xử lý",
      };

    case "error":
      return {
        status: "processing",
        label: "Có lỗi",
      };

    case "pending":
    default:
      return {
        status: "processing",
        label: "Chờ xử lý",
      };
  }
}


function isVideoFile(
  file: DashboardRecentFile,
): boolean {
  return /\.(mp4)$/i.test(
    file.file_name,
  );
}


export function UserDashboard() {
  const {
    data,
    loading,
    error,
    reload,
  } = useDashboard();

  // Chỉ format ngày/giờ sau mount — tránh lệch SSR (Node) vs client (browser locale/timezone).
  const [todayLabel, setTodayLabel] = useState("");
  const [greeting, setGreeting] = useState("Xin chào");
  useEffect(() => {
    setTodayLabel(formatToday());
    setGreeting(getGreeting());
  }, []);


  if (loading && !data) {
    return (
      <div>
        <section className="page-heading">
          <div>
            <span className="eyebrow">
              {todayLabel}
            </span>

            <h1>
              Đang tải Dashboard...
            </h1>
          </div>
        </section>

        <section className="panel">
          <p>
            Đang lấy dữ liệu của bạn.
          </p>
        </section>
      </div>
    );
  }


  if (error && !data) {
    return (
      <div>
        <section className="page-heading">
          <div>
            <span className="eyebrow">
              {todayLabel}
            </span>

            <h1>
              Không thể tải Dashboard
            </h1>

            <p className="form-error">
              {error}
            </p>
          </div>
        </section>

        <button
          className="button button-primary button-md"
          onClick={() => {
            void reload();
          }}
        >
          Thử lại
        </button>
      </div>
    );
  }


  if (!data) {
    return null;
  }


  return (
    <div>

      <section className="page-heading">
        <div>
          <span className="eyebrow">
            {todayLabel}
          </span>

          <h1>
            {greeting},{" "}
            {data.user_name}{" "}
            <span>👋</span>
          </h1>

          <p>
            Hôm nay bạn muốn biến
            ý tưởng nào thành hành động?
          </p>
        </div>

        <Link
          className="button button-primary button-md"
          href="/dashboard/summarize"
        >
          <Icon
            name="plus"
            size={18}
          />

          Tải file mới
        </Link>
      </section>


      <section className="hero-panel">

        <div>
          <span className="hero-kicker">
            <Icon
              name="sparkles"
              size={16}
            />

            AI VOICE INTELLIGENCE
          </span>

          <h2>
            Từ âm thanh đến hành động,
            <br />

            <em>
              chỉ trong vài phút.
            </em>
          </h2>

          <p>
            Tải lên file cuộc họp,
            bài giảng hoặc ghi âm.
            Hệ thống sẽ lưu file và
            chuyển sang hàng chờ
            để AI xử lý.
          </p>

          <div className="hero-actions">
            <Link
              className="button button-primary button-lg"
              href="/dashboard/summarize"
            >
              <Icon
                name="upload"
                size={18}
              />

              Tải file lên
            </Link>

            <Link
              className="button button-ghost button-lg"
              href="/dashboard/chat"
            >
              <Icon
                name="mic"
                size={18}
              />

              Nhắn tin
            </Link>
          </div>
        </div>


        <div className="hero-art">

          <div className="sound-disc">
            <Icon
              name="audio"
              size={32}
            />

            {Array
              .from({
                length: 18,
              })
              .map((_, i) => (
                <span
                  key={i}
                  style={{
                    transform:
                      `rotate(${i * 20}deg) translateY(-72px)`,
                    height:
                      `${12 + (i % 5) * 7}px`,
                  }}
                />
              ))}
          </div>


          <div className="floating-note note-one">
            <Icon
              name="files"
              size={16}
            />

            <span>
              <b>
                {data.total_files} file
              </b>

              <small>
                Đã tải lên hệ thống
              </small>
            </span>
          </div>


          <div className="floating-note note-two">
            <Icon
              name="clock"
              size={16}
            />

            <span>
              <b>
                {data.pending_files} đang chờ
              </b>

              <small>
                Sẵn sàng cho AI xử lý
              </small>
            </span>
          </div>

        </div>
      </section>


      <section className="stats-grid">

        <article className="stat-card">
          <span className="stat-icon">
            <Icon name="files" />
          </span>

          <div>
            <small>
              File đã tải lên
            </small>

            <b>
              {data.total_files}
            </b>

            <em>
              +{data.files_this_month}
              {" "}trong tháng này
            </em>
          </div>
        </article>


        <article className="stat-card">
          <span className="stat-icon">
            <Icon name="clock" />
          </span>

          <div>
            <small>
              Đang chờ xử lý
            </small>

            <b>
              {data.pending_files}
            </b>

            <em>
              Trạng thái pending
            </em>
          </div>
        </article>


        <article className="stat-card">
          <span className="stat-icon">
            <Icon name="storage" />
          </span>

          <div>
            <small>
              Dung lượng sử dụng
            </small>

            <b>
              {formatBytes(
                data.storage_bytes,
              )}
            </b>

            <em>
              Tổng file đã upload
            </em>
          </div>
        </article>

      </section>


      <section className="content-grid">

        <div className="panel">

          <div className="panel-head">
            <div>
              <span className="eyebrow">
                GẦN ĐÂY
              </span>

              <h3>
                File của bạn
              </h3>
            </div>

            <Link href="/dashboard/summarize">
              Xem tất cả{" "}

              <Icon
                name="arrow"
                size={15}
              />
            </Link>
          </div>


          <div className="file-list">

            {data.recent_files.length === 0 ? (
              <div
                style={{
                  padding:
                    "28px 12px",
                  textAlign:
                    "center",
                }}
              >
                <p>
                  Bạn chưa tải file nào.
                </p>

                <Link
                  href="/dashboard/summarize"
                  className="button button-primary button-md"
                >
                  <Icon
                    name="upload"
                    size={17}
                  />

                  Tải file đầu tiên
                </Link>
              </div>
            ) : (
              data.recent_files.map(
                (file) => {
                  const badge =
                    getStatusBadge(
                      file.status,
                    );

                  return (
                    <div
                      className="file-row"
                      key={file.id}
                    >

                      <span className="file-icon">
                        <Icon
                          name={
                            isVideoFile(file)
                              ? "video"
                              : "audio"
                          }
                        />
                      </span>


                      <div className="file-info">
                        <b>
                          {file.title}
                        </b>

                        <small>
                          {formatCreatedAt(
                            file.created_at,
                          )}
                          {" · "}
                          {formatBytes(
                            file.file_size_bytes,
                          )}
                        </small>
                      </div>


                      <StatusBadge
                        status={
                          badge.status
                        }
                        label={
                          badge.label
                        }
                      />


                      <span className="file-duration">
                        {formatDuration(
                          file.duration_sec,
                        )}
                      </span>


                      <button
                        className="icon-button"
                        type="button"
                        title={
                          file.file_name
                        }
                      >
                        <Icon
                          name="more"
                          size={18}
                        />
                      </button>

                    </div>
                  );
                },
              )
            )}

          </div>
        </div>


        <aside className="panel quick-panel">

          <div className="panel-head">
            <div>
              <span className="eyebrow">
                TRUY CẬP NHANH
              </span>

              <h3>
                Bắt đầu công việc
              </h3>
            </div>
          </div>


          <Link
            href="/dashboard/chat"
            className="quick-link"
          >
            <span>
              <Icon name="chat" />
            </span>

            <div>
              <b>
                Nhắn tin
              </b>

              <small>
                Trao đổi cùng nhóm
                và AI
              </small>
            </div>

            <Icon
              name="arrow"
              size={17}
            />
          </Link>


          <Link
            href="/dashboard/summarize"
            className="quick-link"
          >
            <span>
              <Icon name="sparkles" />
            </span>

            <div>
              <b>
                Tải và tóm tắt file
              </b>

              <small>
                Upload file lên hệ thống
              </small>
            </div>

            <Icon
              name="arrow"
              size={17}
            />
          </Link>


          <Link
            href="/dashboard/plans"
            className="quick-link"
          >
            <span>
              <Icon name="calendar" />
            </span>

            <div>
              <b>
                Kế hoạch của tôi
              </b>

              <small>
                Lên lịch theo tuần
                và tháng
              </small>
            </div>

            <Icon
              name="arrow"
              size={17}
            />
          </Link>

        </aside>

      </section>

    </div>
  );
}