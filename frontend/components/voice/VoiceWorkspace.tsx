"use client";

import {
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { VoiceAiPanel } from "@/components/voice/VoiceAiPanel";
import { useVoiceUpload } from "@/hooks/useVoiceUpload";


const allowedTypes = [
  "audio/mpeg",
  "audio/wav",
  "audio/x-wav",
  "video/mp4",
  "audio/mp4",
  "audio/m4a",
  "audio/x-m4a",
];

const MAX_FILE_SIZE =
  100 * 1024 * 1024;


export function VoiceWorkspace() {
  const inputRef =
    useRef<HTMLInputElement>(null);

  const [
    file,
    setFile,
  ] = useState<File | null>(null);

  const [
    title,
    setTitle,
  ] = useState("");

  const [
    dragging,
    setDragging,
  ] = useState(false);

  // Tăng lên sau mỗi lần upload xong để VoiceAiPanel nạp lại danh sách file.
  const [
    reloadKey,
    setReloadKey,
  ] = useState(0);

  const {
    status,
    job,
    error,
    upload,
    reset,
  } = useVoiceUpload();


  function choose(next?: File) {
    if (!next) {
      return;
    }

    const validExtension =
      /\.(mp3|wav|mp4|m4a)$/i.test(
        next.name,
      );

    if (
      !allowedTypes.includes(
        next.type,
      )
      && !validExtension
    ) {
      alert(
        "Chỉ hỗ trợ MP3, WAV, M4A hoặc MP4.",
      );

      return;
    }

    if (
      next.size >
      MAX_FILE_SIZE
    ) {
      alert(
        "Dung lượng tối đa là 100 MB.",
      );

      return;
    }

    setFile(next);

    // Mặc định title = tên file bỏ extension.
    setTitle(
      next.name.replace(
        /\.[^.]+$/,
        "",
      ),
    );

    reset();
  }


  async function start() {
    if (!file) {
      return;
    }

    const ket_qua = await upload(
      file,
      title,
    );

    if (ket_qua) {
      setReloadKey((n) => n + 1);
    }
  }


  function clear() {
    setFile(null);
    setTitle("");

    reset();

    if (inputRef.current) {
      inputRef.current.value = "";
    }
  }


  return (
    <div>
      <section className="page-heading">
        <div>
          <span className="eyebrow">
            VOICE INTELLIGENCE
          </span>

          <h1>
            Tải file âm thanh
          </h1>

          <p>
            Tải file âm thanh hoặc video.
            File sẽ được lưu an toàn trên hệ thống
            và chuyển sang hàng chờ để AI xử lý.
          </p>
        </div>
      </section>


      <section className="workspace-grid">
        <div className="panel upload-panel">

          <div className="panel-head">
            <div>
              <span className="eyebrow">
                BƯỚC 1
              </span>

              <h3>
                Chọn file cần tải lên
              </h3>
            </div>

            <small>
              Tối đa 100 MB
            </small>
          </div>


          <div
            className={
              `drop-zone ${
                dragging
                  ? "dragging"
                  : ""
              }`
            }
            onDragOver={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => {
              setDragging(false);
            }}
            onDrop={(event) => {
              event.preventDefault();

              setDragging(false);

              choose(
                event.dataTransfer
                  .files[0],
              );
            }}
            onClick={() => {
              inputRef.current?.click();
            }}
          >

            <input
              ref={inputRef}
              hidden
              type="file"
              accept={
                ".mp3,.wav,.m4a,.mp4,"
                + "audio/*,video/mp4"
              }
              onChange={(event) => {
                choose(
                  event.target
                    .files?.[0],
                );
              }}
            />

            <span className="upload-illustration">
              <Icon
                name="upload"
                size={29}
              />
            </span>

            <h3>
              Kéo thả file vào đây
            </h3>

            <p>
              hoặc nhấn để chọn file
              từ thiết bị
            </p>

            <small>
              MP3 · WAV · M4A · MP4
            </small>
          </div>


          {file && (
            <>
              <div className="selected-file">

                <span className="file-icon">
                  <Icon
                    name={
                      file.type.startsWith(
                        "video",
                      )
                        ? "video"
                        : "audio"
                    }
                  />
                </span>

                <div>
                  <b>
                    {file.name}
                  </b>

                  <small>
                    {(
                      file.size
                      / 1024
                      / 1024
                    ).toFixed(2)}
                    {" MB"}
                  </small>
                </div>

                <button
                  type="button"
                  onClick={clear}
                  disabled={
                    status
                    === "uploading"
                  }
                >
                  ×
                </button>

              </div>


              <div
                style={{
                  marginTop: 16,
                }}
              >
                <label
                  htmlFor="voice-title"
                  style={{
                    display: "block",
                    marginBottom: 8,
                    fontWeight: 600,
                  }}
                >
                  Tên hiển thị
                </label>

                <input
                  id="voice-title"
                  type="text"
                  maxLength={255}
                  value={title}
                  disabled={
                    status
                    === "uploading"
                  }
                  onChange={(event) => {
                    setTitle(
                      event.target.value,
                    );
                  }}
                  placeholder={
                    "Nhập tên cho file"
                  }
                  style={{
                    width: "100%",
                    minHeight: 44,
                    padding:
                      "0 14px",
                    border:
                      "1px solid var(--border, #d9dee8)",
                    borderRadius: 10,
                    font: "inherit",
                  }}
                />
              </div>
            </>
          )}


          {status === "uploading" && (
            <div className="processing-card">
              <div>
                <span>
                  <Icon
                    name="upload"
                    size={16}
                  />

                  Đang tải file lên...
                </span>
              </div>

              <small>
                File đang được lưu vào
                Cloudflare R2.
              </small>
            </div>
          )}


          {job && status === "success" && (
            <div className="processing-card">
              <div>
                <span>
                  <Icon
                    name="check"
                    size={16}
                  />

                  Tải file thành công
                </span>
              </div>

              <small>
                File đã được lưu và
                đang chờ hệ thống AI xử lý.
              </small>

              <small>
                Trạng thái:{" "}
                <b>
                  {job.status === "pending"
                    ? "Chờ xử lý"
                    : job.status}
                </b>
              </small>
            </div>
          )}


          {error && (
            <p className="form-error">
              {error}
            </p>
          )}


          <Button
            size="lg"
            disabled={
              !file
              || status === "uploading"
            }
            onClick={start}
          >
            <Icon
              name="upload"
              size={18}
            />

            {status === "uploading"
              ? "Đang tải lên..."
              : status === "success"
                ? "Tải file thành công"
                : "Tải file lên"}
          </Button>

        </div>


        <aside className="panel process-guide">
          <div className="process-guide-header">
            <div>
              <span className="eyebrow">
                QUY TRÌNH
              </span>

              <h3>
                File sẽ được xử lý thế nào?
              </h3>

              <p>
                File được lưu trên R2, sau đó
                bạn tự bấm chạy nhận dạng
                giọng nói và tóm tắt ở
                bước 2 bên dưới.
              </p>
            </div>

            <span className="process-status">
              <span aria-hidden="true" />
              Sẵn sàng
            </span>
          </div>


          <div className="process-timeline">

            {[
              {
                icon: "upload" as const,
                title:
                  "Kiểm tra file",
                description:
                  "Kiểm tra định dạng và dung lượng file trước khi upload.",
                label:
                  "Kiểm tra đầu vào",
              },
              {
                icon: "storage" as const,
                title:
                  "Lưu trên Cloudflare R2",
                description:
                  "File gốc được lưu theo tài khoản và audio job.",
                label:
                  "Object Storage",
              },
              {
                icon: "check" as const,
                title:
                  "Tạo Audio Job",
                description:
                  "Tạo bản ghi với trạng thái pending để AI xử lý sau.",
                label:
                  "PostgreSQL",
              },
            ].map(
              (
                step,
                index,
                steps,
              ) => (
                <div
                  className="process-step"
                  key={step.title}
                >
                  <div
                    className="process-step-rail"
                    aria-hidden="true"
                  >
                    <span className="process-step-number">
                      {String(
                        index + 1,
                      ).padStart(
                        2,
                        "0",
                      )}
                    </span>

                    {index
                      < steps.length
                        - 1 && (
                      <span className="process-step-line" />
                    )}
                  </div>


                  <div className="process-step-card">

                    <div className="process-step-icon">
                      <Icon
                        name={step.icon}
                        size={22}
                      />
                    </div>

                    <div className="process-step-content">
                      <span className="process-step-label">
                        {step.label}
                      </span>

                      <h4>
                        {step.title}
                      </h4>

                      <p>
                        {
                          step.description
                        }
                      </p>
                    </div>

                    <span
                      className="process-step-state"
                      aria-hidden="true"
                    >
                      <Icon
                        name="check"
                        size={14}
                      />
                    </span>

                  </div>
                </div>
              ),
            )}
          </div>


          <div className="process-note">
            <span
              className="process-note-icon"
              aria-hidden="true"
            >
              <Icon
                name="sparkles"
                size={17}
              />
            </span>

            <div>
              <b>
                Hai bước AI tách riêng
              </b>

              <p>
                Nhận dạng giọng nói chạy
                trước và cho ra văn bản ngay.
                Tóm tắt là bước riêng, chỉ
                chạy khi bạn bấm.
              </p>
            </div>
          </div>

        </aside>
      </section>


      <VoiceAiPanel reloadKey={reloadKey} />
    </div>
  );
}