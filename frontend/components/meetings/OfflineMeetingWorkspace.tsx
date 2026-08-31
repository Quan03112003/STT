"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { LiveTranscriptPanel } from "@/components/meetings/LiveTranscriptPanel";
import { useAudioWorkletCapture } from "@/hooks/useAudioWorkletCapture";
import { api, ApiError } from "@/lib/api";
import { moTaLoiMic } from "@/lib/loiMic";
import { authStore } from "@/lib/authStore";
import type { OfflineLiveTranscript } from "@/types/meeting";

type Phase = "idle" | "recording" | "finalizing" | "done" | "error";

function clock(seconds: number) {
  return [Math.floor(seconds / 3600), Math.floor((seconds % 3600) / 60), seconds % 60]
    .map((value) => value.toString().padStart(2, "0")).join(":");
}

async function retryUpload(operation: () => Promise<unknown>, attempts = 3) {
  let lastError: unknown;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      await operation();
      return;
    } catch (error) {
      lastError = error;
      if (attempt < attempts) {
        await new Promise((resolve) => window.setTimeout(resolve, attempt * 500));
      }
    }
  }
  throw lastError;
}

export function OfflineMeetingWorkspace() {
  const [title, setTitle] = useState("");
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [phase, setPhase] = useState<Phase>("idle");
  const [elapsed, setElapsed] = useState(0);
  const [message, setMessage] = useState("Chọn microphone và bắt đầu ghi âm.");
  /* `canonicalStatus` — trạng thái pipeline PhoWhisper GPU + diarization nền (CANONICAL,
     không phải live). Đây KHÔNG còn là nguồn transcript hiển thị chính; xem `LiveTranscriptPanel`
     bên dưới cho phần trực tiếp (ZipFormer CPU, tái dùng nguyên hạ tầng Online). Hai luồng
     tách bạch có chủ đích — không gộp text của chúng vào cùng một danh sách. */
  const [canonicalStatus, setCanonicalStatus] = useState<OfflineLiveTranscript | null>(null);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const meetingId = useRef<string | null>(null);
  const meetingStartedAt = useRef<string | null>(null);
  const media = useRef<MediaStream | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const archiveSequence = useRef(0);
  const archiveQueue = useRef<Promise<void>>(Promise.resolve());

  const { flushAndStop: flushLiveCaption } = useAudioWorkletCapture({
    meetingId: meetingId.current,
    meetingStartedAt: meetingStartedAt.current,
    audioTrack: micStream?.getAudioTracks()[0] ?? null,
    isEnabled: phase === "recording",
    token: authStore.getToken(),
  });

  useEffect(() => {
    void api.prewarmOfflineStt().catch(() => undefined);
    void navigator.mediaDevices.enumerateDevices().then((items) => {
      const microphones = items.filter((item) => item.kind === "audioinput");
      setDevices(microphones);
      setDeviceId(microphones[0]?.deviceId || "");
    });
  }, []);
  useEffect(() => {
    if (phase !== "recording") return undefined;
    const timer = window.setInterval(() => setElapsed((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [phase]);
  useEffect(() => {
    if (phase !== "recording" || !meetingId.current) return undefined;
    let cancelled = false;
    const refresh = async () => {
      const id = meetingId.current;
      if (!id) return;
      try {
        const result = await api.getOfflineLiveTranscript(id);
        if (!cancelled) setCanonicalStatus(result);
      } catch {
        // Recording branch must continue even if the live preview is temporarily unavailable.
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [phase]);
  async function start() {
    try {
      setMessage("Đang mở microphone…");
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error(
          "Trình duyệt không cho phép dùng microphone ở địa chỉ này. "
          + "Microphone chỉ hoạt động trên HTTPS hoặc localhost.",
        );
      }
      // `ideal` chứ KHÔNG `exact`: `exact` mà thiết bị vừa bị rút hoặc id đã đổi thì
      // getUserMedia ném OverconstrainedError và không mic nào được chọn, dù máy vẫn còn
      // mic khác dùng được. `ideal` thì trình duyệt tự lùi về mic mặc định.
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: deviceId ? { deviceId: { ideal: deviceId } } : true,
        video: false,
      });
      const session = await api.createOfflineMeeting({ title: title.trim() || undefined });
      meetingId.current = session.id;
      meetingStartedAt.current = session.started_at;
      media.current = stream;
      setMicStream(stream);
      archiveSequence.current = 0;
      archiveQueue.current = Promise.resolve();
      setCanonicalStatus(null);
      setElapsed(0);

      const mediaRecorder = new MediaRecorder(stream, MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? { mimeType: "audio/webm;codecs=opus" } : undefined);
      mediaRecorder.ondataavailable = (event) => {
        const id = meetingId.current;
        if (!id || !event.data.size) return;
        const sequence = archiveSequence.current++;
        archiveQueue.current = archiveQueue.current.then(() => retryUpload(
          () => api.uploadOfflineRecordingChunk(id, sequence, event.data),
        ));
      };
      mediaRecorder.start(1000);
      recorder.current = mediaRecorder;
      setPhase("recording");
      setMessage("Đang ghi âm — Transcript trực tiếp hiển thị ngay bên dưới. Bản ghi chất lượng cao xử lý nền theo khoảng lặng.");
    } catch (error) {
      media.current?.getTracks().forEach((track) => track.stop());
      setMicStream(null);
      setPhase("error");
      // Lỗi microphone là DOMException, KHÔNG phải ApiError — bản trước nuốt hết thành
      // "Không thể bắt đầu họp offline", che mất nguyên nhân thật nên người dùng không
      // biết phải làm gì. Mỗi tên lỗi ứng với một cách xử lý khác hẳn nhau.
      setMessage(moTaLoiMic(error));
    }
  }

  async function stop() {
    const id = meetingId.current;
    if (!id) return;
    setPhase("finalizing");
    setMessage("Đang flush phần đuôi và ổn định nhãn người nói…");
    try {
      // Bàn giao phần đuôi PCM trước — không quyết định thành/bại của End Meeting: nếu
      // ZipFormer/Redis/WS hỏng, ghi âm bền (đường dưới) vẫn phải hoàn tất bình thường.
      try {
        await flushLiveCaption();
      } catch (error) {
        console.warn("Offline live caption tail handoff failed; durable recording continues", error);
      }
      setMicStream(null);
      await new Promise<void>((resolve) => {
        const item = recorder.current;
        if (!item || item.state === "inactive") return resolve();
        item.addEventListener("stop", () => resolve(), { once: true });
        item.stop();
      });
      media.current?.getTracks().forEach((track) => track.stop());
      await archiveQueue.current;
      await api.endOfflineMeeting(id, archiveSequence.current - 1);
      for (let attempt = 0; attempt < 600; attempt += 1) {
        const transcript = await api.getMeetingTranscript(id);
        if (transcript.status === "done" && transcript.progress_pct === 100) {
          const count = transcript.blocks.reduce((sum, block) => sum + block.segments.length, 0);
          setPhase("done");
          setMessage(`Hoàn tất ${count} đoạn theo khoảng lặng và người nói.`);
          return;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
      }
      throw new Error("timeout");
    } catch (error) {
      setPhase("error");
      setMessage(error instanceof ApiError ? error.message : "Không thể chốt transcript offline.");
    }
  }

  const busy = phase === "recording" || phase === "finalizing";
  return <div className="offline-room-page"><section className="offline-room-card">
    <div className="offline-room-icon"><Icon name="mic" size={27}/></div>
    <span className="offline-room-kicker">OFFLINE ROOM · STT + DIARIZATION</span>
    <h1>Họp offline</h1>
    <p>Một microphone chung. Transcript cắt theo khoảng lặng và lượt người nói.</p>
    <label>Tiêu đề<input value={title} disabled={busy} onChange={(event) => setTitle(event.target.value)} placeholder="Họp giao ban sáng"/></label>
    <label>Microphone<select value={deviceId} disabled={busy} onChange={(event) => setDeviceId(event.target.value)}>{devices.map((device, index) => <option key={device.deviceId} value={device.deviceId}>{device.label || `Microphone ${index + 1}`}</option>)}</select></label>
    <div className={`offline-room-status is-${phase}`}><span/><div><b>{phase === "recording" ? clock(elapsed) : phase === "finalizing" ? "Đang hoàn tất" : phase === "done" ? "Transcript sẵn sàng" : "Sẵn sàng"}</b><small>{message}</small></div></div>
    {/* Trạng thái pipeline NỀN (PhoWhisper GPU + diarization) — CHỈ MỘT DÒNG trạng thái,
        không phải danh sách văn bản. Text trực tiếp và text chất lượng cao là hai luồng
        độc lập, cố ý không gộp chung một chỗ hiển thị (xem LiveTranscriptPanel bên dưới). */}
    {phase === "recording" && canonicalStatus && (
      <p className="offline-canonical-status">
        Bản ghi chất lượng cao:{" "}
        {canonicalStatus.status === "ready"
          ? "đã xử lý xong đến hiện tại"
          : `đang xử lý nền, còn ${canonicalStatus.lag_chunks}s chưa xong`}
        {canonicalStatus.last_error ? ` · lỗi worker: ${canonicalStatus.last_error}` : ""}
      </p>
    )}
    <section className={`offline-live-transcript${phase === "recording" && meetingId.current ? " is-reused" : ""}`}>
      {phase === "recording" && meetingId.current
        ? <LiveTranscriptPanel meetingId={meetingId.current} token={authStore.getToken()} />
        : <div className="offline-live-head"><div><i/><b>Transcript trực tiếp</b></div><small>Bắt đầu ghi âm để xem</small></div>}
    </section>
    {phase === "recording"
      ? <button className="offline-room-stop" onClick={() => void stop()}><Icon name="stop" size={17}/> Kết thúc cuộc họp</button>
      : <button className="offline-room-start" disabled={phase === "finalizing"} onClick={() => void start()}><Icon name="mic" size={17}/> Bắt đầu ghi âm</button>}
  </section></div>;
}
