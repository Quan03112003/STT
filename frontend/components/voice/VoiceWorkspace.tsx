"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useTranscription } from "@/hooks/useTranscription";

const allowedTypes = ["audio/mpeg", "audio/wav", "audio/x-wav", "video/mp4", "audio/mp4"];

export function VoiceWorkspace() {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [tab, setTab] = useState<"summary" | "transcript">("summary");
  const { status, progress, result, error, transcribe, reset } = useTranscription();

  function choose(next?: File) {
    if (!next) return;
    if (!allowedTypes.includes(next.type) && !/\.(mp3|wav|mp4|m4a)$/i.test(next.name)) return alert("Chỉ hỗ trợ MP3, WAV, M4A hoặc MP4.");
    if (next.size > 100 * 1024 * 1024) return alert("Dung lượng tối đa là 100 MB.");
    setFile(next); reset();
  }

  async function start() { if (file) await transcribe(file); }
  function clear() { setFile(null); reset(); if (inputRef.current) inputRef.current.value = ""; }

  return <div>
    <section className="page-heading"><div><span className="eyebrow">VOICE INTELLIGENCE</span><h1>Tóm tắt nội dung file</h1><p>Tải file âm thanh hoặc video để chuyển thành văn bản và sinh bản tóm tắt bằng AI.</p></div></section>
    <section className="workspace-grid">
      <div className="panel upload-panel">
        <div className="panel-head"><div><span className="eyebrow">BƯỚC 1</span><h3>Chọn file cần xử lý</h3></div><small>Tối đa 100 MB</small></div>
        <div className={`drop-zone ${dragging ? "dragging" : ""}`} onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={(e) => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files[0]); }} onClick={() => inputRef.current?.click()}>
          <input ref={inputRef} hidden type="file" accept=".mp3,.wav,.m4a,.mp4,audio/*,video/mp4" onChange={(e) => choose(e.target.files?.[0])}/>
          <span className="upload-illustration"><Icon name="upload" size={29}/></span><h3>Kéo thả file vào đây</h3><p>hoặc nhấn để chọn file từ thiết bị</p><small>MP3 · WAV · M4A · MP4</small>
        </div>
        {file && <div className="selected-file"><span className="file-icon"><Icon name={file.type.startsWith("video") ? "video" : "audio"}/></span><div><b>{file.name}</b><small>{(file.size / 1024 / 1024).toFixed(2)} MB</small></div><button onClick={clear}>×</button></div>}
        {status === "processing" && <div className="processing-card"><div><span><Icon name="sparkles" size={16}/>AI đang xử lý file</span><b>{progress}%</b></div><div className="progress"><span style={{ width: `${progress}%` }}/></div><small>{progress < 35 ? "Đang tải file..." : progress < 75 ? "Đang chuyển giọng nói thành văn bản..." : "Đang tạo bản tóm tắt..."}</small></div>}
        {error && <p className="form-error">{error}</p>}
        <Button size="lg" disabled={!file || status === "processing"} onClick={start}><Icon name="sparkles" size={18}/>{status === "processing" ? "Đang xử lý..." : "Bắt đầu phân tích"}</Button>
      </div>
      <aside className="panel process-guide">
        <div className="process-guide-header">
          <div>
            <span className="eyebrow">QUY TRÌNH XỬ LÝ</span>
            <h3>AI sẽ làm gì với file?</h3>
            <p>
              File của bạn sẽ đi qua ba bước xử lý tự động trước khi tạo
              transcript và bản tóm tắt.
            </p>
          </div>

          <span className="process-status" aria-label="Hệ thống sẵn sàng">
            <span aria-hidden="true" />
            Sẵn sàng
          </span>
        </div>

        <div className="process-timeline">
          {[
            {
              icon: "upload" as const,
              title: "Tải và kiểm tra file",
              description:
                "Kiểm tra định dạng, dung lượng và tính hợp lệ của file đầu vào.",
              label: "Kiểm tra đầu vào",
            },
            {
              icon: "audio" as const,
              title: "Speech-to-Text",
              description:
                "Nhận diện giọng nói và chuyển toàn bộ nội dung thành văn bản.",
              label: "Chuyển đổi nội dung",
            },
            {
              icon: "sparkles" as const,
              title: "AI Summary",
              description:
                "Phân tích transcript, tóm tắt ý chính và trích xuất công việc.",
              label: "Phân tích bằng AI",
            },
          ].map((step, index, steps) => (
            <div className="process-step" key={step.title}>
              <div className="process-step-rail" aria-hidden="true">
                <span className="process-step-number">
                  {String(index + 1).padStart(2, "0")}
                </span>
                {index < steps.length - 1 && (
                  <span className="process-step-line" />
                )}
              </div>

              <div className="process-step-card">
                <div className="process-step-icon">
                  <Icon name={step.icon} size={22} />
                </div>

                <div className="process-step-content">
                  <span className="process-step-label">{step.label}</span>
                  <h4>{step.title}</h4>
                  <p>{step.description}</p>
                </div>

                <span className="process-step-state" aria-hidden="true">
                  <Icon name="check" size={14} />
                </span>
              </div>
            </div>
          ))}
        </div>

        <div className="process-note">
          <span className="process-note-icon" aria-hidden="true">
            <Icon name="sparkles" size={17} />
          </span>
          <div>
            <b>Dữ liệu được xử lý an toàn</b>
            <p>File chỉ được sử dụng để tạo transcript và kết quả tóm tắt.</p>
          </div>
        </div>
      </aside>
    </section>
    {result && <section className="panel result-panel"><div className="result-header"><div><span className="eyebrow">KẾT QUẢ AI</span><h2>{result.title}</h2><p>{result.duration} · {result.wordCount.toLocaleString("vi-VN")} từ</p></div><div className="result-actions"><Button variant="secondary" onClick={() => navigator.clipboard.writeText(tab === "summary" ? result.summary : result.transcript)}>Sao chép</Button><Button onClick={() => window.print()}>Xuất kết quả</Button></div></div><div className="result-tabs"><button className={tab === "summary" ? "active" : ""} onClick={() => setTab("summary")}>Bản tóm tắt</button><button className={tab === "transcript" ? "active" : ""} onClick={() => setTab("transcript")}>Transcript</button></div>{tab === "summary" ? <div className="result-body"><section><h3>Tóm tắt nội dung</h3><p>{result.summary}</p></section><section><h3>Điểm chính</h3><ul className="key-points">{result.keyPoints.map((point) => <li key={point}><Icon name="check" size={16}/><span>{point}</span></li>)}</ul></section><div className="fake-player"><button><Icon name="play"/></button><div><b>Nghe AI đọc bản tóm tắt</b><div className="progress"><span style={{ width: "0%" }}/></div></div><time>00:00</time></div></div> : <div className="transcript-box large">{result.transcript}</div>}</section>}
  </div>;
}
