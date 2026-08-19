"use client";

import {
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { VoiceAiPanel } from "@/components/voice/VoiceAiPanel";
import { useVoiceUpload } from "@/hooks/useVoiceUpload";

import type { AudioJob } from "@/types/voice";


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

  const [
    reloadKey,
    setReloadKey,
  ] = useState(0);

  /*
   * Job đang được chọn ở VoiceAiPanel ok.
   *
   * Parent cần biết job này để phần Quy trình phía trên
   * có thể tích xanh đúng theo has_transcript / has_summary.
   */
  const [
    activeAiJob,
    setActiveAiJob,
  ] = useState<AudioJob | null>(null);


  const {
    status,
    job: uploadedJob,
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

    const result = await upload(
      file,
      title,
    );

    if (result) {
      setReloadKey(
        (value) => value + 1,
      );

      /*
       * Upload xong coi job vừa tạo
       * là job hiện tại của workflow.
       */
      setActiveAiJob(result);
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


  const step1Done =
    Boolean(activeAiJob)
    || Boolean(
      uploadedJob
      && status === "success",
    );

  const step2Done =
    Boolean(
      activeAiJob?.has_transcript,
    );

  const step3Done =
    Boolean(
      activeAiJob?.has_summary,
    );


  const steps = [
    {
      number: "01",
      icon: "upload" as const,
      label: "BƯỚC ĐẦU TIÊN",
      title: "Chọn file",
      description:
        "Tải file mới hoặc chọn một file đã có trong danh sách bên dưới.",
      done: step1Done,
      active:
        !step1Done,
    },
    {
      number: "02",
      icon: "mic" as const,
      label: "SPEECH TO TEXT",
      title: "Chuyển thành văn bản",
      description:
        "Nhận dạng giọng nói và chuyển toàn bộ nội dung audio thành transcript.",
      done: step2Done,
      active:
        step1Done
        && !step2Done,
    },
    {
      number: "03",
      icon: "sparkles" as const,
      label: "AI SUMMARY",
      title: "Tóm tắt bằng AI",
      description:
        "Phân tích transcript, rút ra nội dung chính và các điểm quan trọng.",
      done: step3Done,
      active:
        step2Done
        && !step3Done,
    },
  ];


  return (
    <div>

      <section className="page-heading">
        <div>
          <span className="eyebrow">
            VOICE INTELLIGENCE
          </span>

          <h1>
            Phân tích file âm thanh
          </h1>

          <p>
            Tải file lên, chuyển giọng nói
            thành văn bản và tóm tắt nội dung
            bằng AI theo từng bước.
          </p>
        </div>
      </section>


      <section className="workspace-grid">

        {/* =========================
            UPLOAD
        ========================== */}

        <div className="panel upload-panel">

          <div className="panel-head">
            <div>
              <span className="eyebrow">
                BƯỚC 1
              </span>

              <h3>
                Chọn file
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


              <div className="voice-title-field">

                <label
                  htmlFor="voice-title"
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
                  placeholder="Nhập tên cho file"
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
                File đang được lưu
                trên hệ thống.
              </small>

            </div>
          )}


          {uploadedJob
            && status === "success"
            && (
              <div className="voice-upload-success">

                <span className="voice-upload-success-icon">
                  <Icon
                    name="check"
                    size={17}
                  />
                </span>

                <div>
                  <b>
                    Tải file thành công
                  </b>

                  <small>
                    Bây giờ bạn có thể
                    chuyển file thành văn bản
                    ở phần bên dưới.
                  </small>
                </div>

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
              name={
                status === "success"
                  ? "check"
                  : "upload"
              }
              size={18}
            />

            {status === "uploading"
              ? "Đang tải lên..."
              : status === "success"
                ? "Đã tải file"
                : "Tải file lên"}
          </Button>

        </div>


        {/* =========================
            WORKFLOW
        ========================== */}

        <aside className="panel process-guide">

          <div className="process-guide-header">

            <div>
              <span className="eyebrow">
                QUY TRÌNH XỬ LÝ
              </span>

              <h3>
                3 bước từ audio đến kết quả AI
              </h3>

              <p>
                Hoàn thành từng bước theo thứ tự.
                Khi một bước xử lý thành công,
                hệ thống sẽ tự đánh dấu hoàn tất.
              </p>
            </div>


            <span className="process-status">
              <span aria-hidden="true" />

              {step3Done
                ? "Hoàn tất"
                : step1Done
                  ? "Đang thực hiện"
                  : "Sẵn sàng"}
            </span>

          </div>


          <div className="process-timeline">

            {steps.map(
              (step, index) => (
                <div
                  className={
                    `process-step ${
                      step.done
                        ? "process-step-done"
                        : step.active
                          ? "process-step-active"
                          : "process-step-waiting"
                    }`
                  }
                  key={step.number}
                >

                  <div
                    className="process-step-rail"
                    aria-hidden="true"
                  >

                    <span className="process-step-number">
                      {step.done
                        ? (
                          <Icon
                            name="check"
                            size={15}
                          />
                        )
                        : step.number}
                    </span>

                    {index
                      < steps.length - 1
                      && (
                        <span className="process-step-line" />
                      )}

                  </div>


                  <div className="process-step-card">

                    <div className="process-step-icon">
                      <Icon
                        name={step.icon}
                        size={21}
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
                        {step.description}
                      </p>

                    </div>


                    <span className="process-step-state">

                      {step.done ? (
                        <Icon
                          name="check"
                          size={15}
                        />
                      ) : step.active ? (
                        <span className="voice-step-pulse" />
                      ) : (
                        <span className="voice-step-dot" />
                      )}

                    </span>

                  </div>

                </div>
              ),
            )}

          </div>


          <div className="process-note">

            <span className="process-note-icon">
              <Icon
                name="sparkles"
                size={17}
              />
            </span>

            <div>
              <b>
                Xử lý từng bước
              </b>

              <p>
                Chuyển thành văn bản phải
                hoàn tất trước khi bạn có thể
                sử dụng tính năng tóm tắt AI.
              </p>
            </div>

          </div>

        </aside>

      </section>


      <VoiceAiPanel
        reloadKey={reloadKey}
        initialJobId={
          uploadedJob?.id
        }
        onJobChange={
          setActiveAiJob
        }
      />

    </div>
  );
}