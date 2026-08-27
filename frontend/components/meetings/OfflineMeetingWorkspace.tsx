"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { api, ApiError } from "@/lib/api";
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
  const [liveTranscript, setLiveTranscript] = useState<OfflineLiveTranscript | null>(null);
  const meetingId = useRef<string | null>(null);
  const media = useRef<MediaStream | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const context = useRef<AudioContext | null>(null);
  const worklet = useRef<AudioWorkletNode | null>(null);
  const archiveSequence = useRef(0);
  const pcmSequence = useRef(0);
  const pcmOffsetMs = useRef(0);
  const archiveQueue = useRef<Promise<void>>(Promise.resolve());
  const pcmQueue = useRef<Promise<void>>(Promise.resolve());
  const liveBody = useRef<HTMLDivElement | null>(null);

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
        if (!cancelled) setLiveTranscript(result);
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
  useEffect(() => {
    const body = liveBody.current;
    if (body) body.scrollTo({ top: body.scrollHeight, behavior: "smooth" });
  }, [liveTranscript?.segments.length]);

  async function start() {
    try {
      setMessage("Đang mở microphone…");
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: deviceId ? { deviceId: { exact: deviceId } } : true,
        video: false,
      });
      const session = await api.createOfflineMeeting({ title: title.trim() || undefined });
      meetingId.current = session.id;
      media.current = stream;
      archiveSequence.current = 0;
      pcmSequence.current = 0;
      pcmOffsetMs.current = 0;
      archiveQueue.current = Promise.resolve();
      pcmQueue.current = Promise.resolve();
      setLiveTranscript(null);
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

      const audioContext = new AudioContext();
      await audioContext.audioWorklet.addModule("/offline-pcm-worklet.js");
      const source = audioContext.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(audioContext, "offline-pcm-processor");
      const silent = audioContext.createGain();
      silent.gain.value = 0;
      source.connect(node); node.connect(silent); silent.connect(audioContext.destination);
      node.port.onmessage = (event: MessageEvent<ArrayBuffer | string>) => {
        if (!(event.data instanceof ArrayBuffer)) return;
        const pcm = event.data;
        const id = meetingId.current;
        if (!id) return;
        const sequence = pcmSequence.current++;
        const startMs = pcmOffsetMs.current;
        const durationMs = Math.round(pcm.byteLength / 64);
        pcmOffsetMs.current += durationMs;
        pcmQueue.current = pcmQueue.current.then(() => retryUpload(() => api.uploadOfflinePcmChunk(
          id,
          { sequence, startMs, endMs: startMs + durationMs, sampleRate: 16000 },
          pcm,
        )));
      };
      context.current = audioContext;
      worklet.current = node;
      setPhase("recording");
      setMessage("Recording bền và STT + diarization đang chạy song song.");
    } catch (error) {
      media.current?.getTracks().forEach((track) => track.stop());
      setPhase("error");
      setMessage(error instanceof ApiError ? error.message : "Không thể bắt đầu họp offline.");
    }
  }

  async function stop() {
    const id = meetingId.current;
    if (!id) return;
    setPhase("finalizing");
    setMessage("Đang flush phần đuôi và ổn định nhãn người nói…");
    try {
      await new Promise<void>((resolve) => {
        const node = worklet.current;
        if (!node) return resolve();
        const flushed = (event: MessageEvent<ArrayBuffer | string>) => {
          if (event.data !== "flushed") return;
          node.port.removeEventListener("message", flushed);
          resolve();
        };
        node.port.addEventListener("message", flushed);
        node.port.postMessage("flush");
      });
      worklet.current?.disconnect();
      await context.current?.close();
      await new Promise<void>((resolve) => {
        const item = recorder.current;
        if (!item || item.state === "inactive") return resolve();
        item.addEventListener("stop", () => resolve(), { once: true });
        item.stop();
      });
      media.current?.getTracks().forEach((track) => track.stop());
      await Promise.all([archiveQueue.current, pcmQueue.current]);
      await api.endOfflineMeeting(id, pcmSequence.current - 1);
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
    <section className="offline-live-transcript">
      <div className="offline-live-head"><div><i/><b>Transcript trực tiếp</b></div><small>{liveTranscript ? `Trễ ${liveTranscript.lag_chunks} chunk` : "Đang chờ cửa sổ đầu tiên…"}</small></div>
      <div className="offline-live-body" ref={liveBody}>
        {liveTranscript?.segments.length
          ? liveTranscript.segments.slice(-8).map((segment) => <article key={`${segment.start_ms}-${segment.end_ms}`}>
            <span>{segment.speaker_label}</span><p>{segment.text}</p><time>{clock(Math.floor(segment.start_ms / 1000))}</time>
          </article>)
          : <p className="offline-live-empty">Nội dung sẽ xuất hiện sau cửa sổ nhận dạng đầu tiên.</p>}
      </div>
      {liveTranscript?.last_error && <p className="offline-live-error">Worker: {liveTranscript.last_error}</p>}
    </section>
    {phase === "recording"
      ? <button className="offline-room-stop" onClick={() => void stop()}><Icon name="stop" size={17}/> Kết thúc cuộc họp</button>
      : <button className="offline-room-start" disabled={phase === "finalizing"} onClick={() => void start()}><Icon name="mic" size={17}/> Bắt đầu ghi âm</button>}
  </section></div>;
}
