"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Icon } from "@/components/ui/Icon";
import { useCurrentUser } from "@/hooks/useAuth";
import { api, ApiError, API_BASE_URL } from "@/lib/api";
import { authStore } from "@/lib/authStore";
import {
  getLiveCaptionMediaPolicy,
  LIVE_CAPTIONS_PREFERENCE_KEY,
} from "@/lib/liveCaptions";
import type { ContractTemplate } from "@/types/contract";
import type { LiveMeetingSummary, MeetingDetail, MeetingSummary } from "@/types/meeting";
import { useLiveKitRoom } from "./useLiveKitRoom";
import { LiveTranscriptPanel } from "./LiveTranscriptPanel";
import { useAudioWorkletCapture } from "@/hooks/useAudioWorkletCapture";

function initials(name: string) {
  return name.split(" ").map((w) => w[0]).slice(-2).join("").toUpperCase();
}

function formatClock(sec: number) {
  const h = Math.floor(sec / 3600).toString().padStart(2, "0");
  const m = Math.floor((sec % 3600) / 60).toString().padStart(2, "0");
  const s = (sec % 60).toString().padStart(2, "0");
  return `${h}:${m}:${s}`;
}

function formatDuration(sec: number) {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h) return `${h}g ${m}p`;
  if (m) return `${m}p ${s}s`;
  return `${s}s`;
}

const LIVE_STT_WINDOW_SECONDS = 10;

/** Luôn giữ <video> khi có stream — tắt cam chỉ ẩn hình, KHÔNG unmount (tránh mất mic). */
function RemoteMedia({ stream, camOff }: { stream?: MediaStream; camOff: boolean }) {
  const ref = useRef<HTMLVideoElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (el.srcObject !== stream) {
      el.srcObject = stream ?? null;
    }
    if (stream) void el.play().catch(() => undefined);
  }, [stream]);
  if (!stream) return null;
  return (
    <video
      ref={ref}
      className="zoom-local-video"
      autoPlay
      playsInline
      // camOff: ẩn hình nhưng vẫn phát audio track trong cùng stream
      style={{ opacity: camOff ? 0 : 1 }}
    />
  );
}

async function downloadRecording(meetingId: string, title: string) {
  const token = authStore.getToken();
  const response = await fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/recording`, {
    credentials: "include",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) throw new Error("Không tải được ghi âm");
  const blob = await response.blob();
  const ext = (response.headers.get("content-type") || "").includes("mpeg") ? "mp3" : "webm";
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${title || meetingId}.${ext}`;
  a.click();
  URL.revokeObjectURL(url);
}

type ToastKind = "success" | "error" | "info";

const TOAST_ICON: Record<ToastKind, "check" | "close" | "bell"> = {
  success: "check",
  error: "close",
  info: "bell",
};

export function MeetingWorkspace() {
  const user = useCurrentUser();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [phase, setPhase] = useState<"lobby" | "prejoin" | "meeting" | "summarizing" | "summary">("lobby");
  const [lastSummary, setLastSummary] = useState<LiveMeetingSummary | null>(null);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [endingHint, setEndingHint] = useState<string | null>(null);
  const [summaryPct, setSummaryPct] = useState(0);
  const [meeting, setMeeting] = useState<MeetingDetail | null>(null);
  const [pendingMeeting, setPendingMeeting] = useState<MeetingDetail | null>(null);
  const [history, setHistory] = useState<MeetingSummary[]>([]);
  const [tab, setTab] = useState<"create" | "join">(searchParams.get("join") ? "join" : "create");
  const [title, setTitle] = useState("");
  const [password, setPassword] = useState("");
  const [joinCode, setJoinCode] = useState(searchParams.get("join") ?? "");
  const [joinPass, setJoinPass] = useState("");
  const [busy, setBusy] = useState(false);
  // Mức độ đi CÙNG thông báo, không suy ra từ nội dung chữ. Bản cũ hiện dấu ✗ đỏ cho MỌI
  // toast trừ đúng một chuỗi bắt đầu bằng "Transcript đã sẵn sàng" — nên "Đã sao chép mã
  // phòng" hay "Cuộc họp đã kết thúc" đều trông như lỗi.
  const [toast, setToast] = useState<{ text: string; kind: ToastKind } | null>(null);
  // `thongBao` = trung tính, `thongBaoOk` = thành công, `thongBaoLoi` = lỗi.
  const thongBao = useCallback((text: string) => setToast({ text, kind: "info" }), []);
  const thongBaoOk = useCallback((text: string) => setToast({ text, kind: "success" }), []);
  const thongBaoLoi = useCallback((text: string) => setToast({ text, kind: "error" }), []);
  const [chatOpen, setChatOpen] = useState(false);
  const [transcriptOpen, setTranscriptOpen] = useState(true);
  const [liveCaptionsEnabled, setLiveCaptionsEnabled] = useState<boolean | null>(null);
  const [showMembers, setShowMembers] = useState(false);
  const [showInvite, setShowInvite] = useState(false);
  const [chatInput, setChatInput] = useState("");
  const [leaving, setLeaving] = useState(false);
  const [ending, setEnding] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [isCamOff, setIsCamOff] = useState(false);
  const [isSharing, setIsSharing] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [copied, setCopied] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [localStream, setLocalStream] = useState<MediaStream | null>(null);
  const [historyQuery, setHistoryQuery] = useState("");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [minutesTemplates, setMinutesTemplates] = useState<ContractTemplate[]>([]);
  const [minutesTemplate, setMinutesTemplate] = useState<ContractTemplate | null>(null);
  const [minutesTemplatesLoading, setMinutesTemplatesLoading] = useState(false);
  const [minutesTemplateUploading, setMinutesTemplateUploading] = useState(false);
  const [minutesFillBusy, setMinutesFillBusy] = useState(false);
  const [minutesError, setMinutesError] = useState<string | null>(null);
  /** User đã mở WS / vào phòng thật (không tính đang prejoin) */
  const [inCallIds, setInCallIds] = useState<Set<string>>(() => new Set());
  const localVideoRef = useRef<HTMLVideoElement | null>(null);
  const prejoinVideoRef = useRef<HTMLVideoElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const mixDestRef = useRef<MediaStreamAudioDestinationNode | null>(null);
  const mixConnectedRef = useRef<Set<string>>(new Set());
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  /** Stage 7: incremental recording — index segment tiếp theo + timer flush định kỳ */
  const recordingSegmentIndexRef = useRef<number>(0);
  const recordingFlushTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const recordingUploadQueueRef = useRef<Promise<void>>(Promise.resolve());
  const livePcmSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const livePcmProcessorRef = useRef<ScriptProcessorNode | null>(null);
  const livePcmSinkRef = useRef<GainNode | null>(null);
  const livePcmFramesRef = useRef<Float32Array[]>([]);
  const livePcmSamplesRef = useRef(0);
  const livePcmSequenceRef = useRef(0);
  const livePcmOffsetMsRef = useRef(0);
  const livePcmMeetingIdRef = useRef<string | null>(null);
  const livePcmQueueRef = useRef<Promise<void>>(Promise.resolve());
  const finalizationStartedAtRef = useRef<number | null>(null);
  const meetingDurationAtEndRef = useRef(0);
  const summaryQueryHandledRef = useRef(false);
  const handledInviteIdRef = useRef<string | null>(null);
  /** Ghi riêng mic local → 1 file MP3 / người khi leave/end */
  const speakerRecorderRef = useRef<MediaRecorder | null>(null);
  const speakerChunksRef = useRef<Blob[]>([]);
  /** Luôn trỏ stream hiện tại — tránh exitToLobby stale không stop được cam */
  const localStreamRef = useRef<MediaStream | null>(null);
  /** true sau khi user chủ động rời/kết thúc — chặn poll kéo lại vào phòng */
  const leftSessionRef = useRef(false);
  const liveCaptionPolicy = getLiveCaptionMediaPolicy(liveCaptionsEnabled === true);

  const { flushAndStop: flushStreamingAudio } = useAudioWorkletCapture({
    meetingId: meeting?.id ?? null,
    meetingStartedAt: meeting?.started_at ?? null,
    audioTrack: localStream?.getAudioTracks()[0] ?? null,
    isEnabled: phase === "meeting" && !isMuted && liveCaptionPolicy.streamPcm,
    token: authStore.getToken(),
  });

  const isHost = Boolean(user && meeting && meeting.host_id === user.id);

  useEffect(() => {
    localStreamRef.current = localStream;
  }, [localStream]);

  useEffect(() => {
    const stored = window.localStorage.getItem(LIVE_CAPTIONS_PREFERENCE_KEY);
    setLiveCaptionsEnabled(stored === null ? true : stored === "true");
  }, []);

  /** Tắt hẳn mic/cam (track.stop) — enabled=false vẫn để đèn webcam sáng. */
  function stopLocalMediaHard() {
    const stream = localStreamRef.current;
    if (stream) {
      stream.getTracks().forEach((track) => {
        try {
          track.stop();
        } catch { /* ignore */ }
      });
    }
    localStreamRef.current = null;
    setLocalStream(null);
    if (localVideoRef.current) {
      localVideoRef.current.srcObject = null;
      try { localVideoRef.current.load(); } catch { /* ignore */ }
    }
    if (prejoinVideoRef.current) {
      prejoinVideoRef.current.srcObject = null;
      try { prejoinVideoRef.current.load(); } catch { /* ignore */ }
    }
  }

  const reloadHistory = useCallback(async (
    q?: string,
    options: { background?: boolean } = {},
  ) => {
    if (!options.background) setHistoryLoading(true);
    try {
      setHistory(await api.listMeetings({
        q: q ?? historyQuery,
      }));
    } catch {
      // Poll nền lỗi tạm thời không được xóa danh sách mà người dùng đang xem.
      if (!options.background) setHistory([]);
    } finally {
      if (!options.background) setHistoryLoading(false);
    }
  }, [historyQuery]);

  useEffect(() => {
    const t = setTimeout(() => {
      void reloadHistory(historyQuery);
    }, 300);
    return () => clearTimeout(t);
  }, [historyQuery, reloadHistory]);

  useEffect(() => {
    if (!history.some((item) => item.processing_status === "processing")) return undefined;
    const timer = window.setInterval(
      () => void reloadHistory(undefined, { background: true }),
      3000,
    );
    return () => window.clearInterval(timer);
  }, [history, reloadHistory]);

  useEffect(() => {
    if (phase !== "summary") return undefined;
    let cancelled = false;
    setMinutesTemplatesLoading(true);
    setMinutesError(null);
    void api.listContractTemplates("minutes")
      .then((templates) => {
        if (cancelled) return;
        const parsed = templates.filter((template) => template.status === "parsed");
        setMinutesTemplates(parsed);
        setMinutesTemplate((current) => {
          if (current?.status === "uploaded") return current;
          return parsed.find((template) => template.id === current?.id) ?? parsed[0] ?? null;
        });
      })
      .catch((error) => {
        if (!cancelled) {
          setMinutesError(error instanceof ApiError ? error.message : "Không tải được danh sách mẫu biên bản");
        }
      })
      .finally(() => {
        if (!cancelled) setMinutesTemplatesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [phase, lastSummary?.meeting_id]);

  // Prejoin che cold-start của PhoWhisper; fire-and-forget, không cản user vào phòng.
  useEffect(() => {
    if (phase !== "prejoin" || !liveCaptionPolicy.prewarmStreamingStt) return;
    const token = authStore.getToken();
    if (!token) return;
    void fetch(`${API_BASE_URL}/api/v1/meetings/stream/warm-gpu`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }).catch(() => undefined);
  }, [phase, liveCaptionPolicy.prewarmStreamingStt]);

  useEffect(() => {
    if (!minutesTemplate || minutesTemplate.status !== "uploaded") return undefined;
    const templateId = minutesTemplate.id;
    const timer = window.setInterval(() => {
      void api.getContractTemplate(templateId).then((updated) => {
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

  /** Gọi disconnect LiveKit khi về lobby (hook khai báo sau). */
  const disconnectLiveKitRef = useRef<() => Promise<void>>(async () => undefined);

  const exitToLobby = useCallback(() => {
    leftSessionRef.current = true;
    stopRecorderOnly();
    void disconnectLiveKitRef.current();
    stopLocalMediaHard();
    teardownMix();
    setMeeting(null);
    setPendingMeeting(null);
    setPhase("lobby");
    setElapsed(0);
    setIsMuted(false);
    setIsCamOff(false);
    setInCallIds(new Set());
  }, []);

  const onMeetingEnded = useCallback(() => {
    const meetingId = meeting?.id;
    thongBao("Chủ phòng đã kết thúc cuộc họp");
    void (async () => {
      if (meetingId) void uploadMySpeakerMp3(meetingId);
      exitToLobby();
      void reloadHistory();
    })();
  }, [exitToLobby, meeting?.id, reloadHistory]);

  const onPeerLeft = useCallback((peerId: string, fullName?: string) => {
    // Mất mạng / rời phòng → gỡ khỏi danh sách ngay (không treo "Đang kết nối...")
    const id = String(peerId);
    const leftAt = new Date().toISOString();
    setInCallIds((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    setMeeting((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        participants: prev.participants.map((p) =>
          String(p.user_id) === id && !p.left_at ? { ...p, left_at: leftAt } : p,
        ),
      };
    });
    thongBao(`${fullName?.trim() || "Một thành viên"} đã thoát phòng`);
  }, []);

  const onPeerJoined = useCallback((peerId: string, fullName?: string) => {
    // Vào phòng thật (WS) — hiện tile cam; clear left_at nếu vào lại
    const id = String(peerId);
    setInCallIds((prev) => new Set(prev).add(id));
    setMeeting((prev) => {
      if (!prev) return prev;
      const exists = prev.participants.some((p) => String(p.user_id) === id);
      if (!exists) return prev;
      return {
        ...prev,
        participants: prev.participants.map((p) =>
          String(p.user_id) === id ? { ...p, left_at: null } : p,
        ),
      };
    });
    if (fullName?.trim()) thongBao(`${fullName.trim()} đã vào phòng`);
  }, []);

  const onPeerMedia = useCallback((peerId: string, state: { isMuted: boolean; isCameraOff: boolean }) => {
    const id = String(peerId);
    setMeeting((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        participants: prev.participants.map((p) =>
          String(p.user_id) === id
            ? { ...p, is_muted: state.isMuted, is_camera_off: state.isCameraOff }
            : p,
        ),
      };
    });
  }, []);

  const onLiveKitError = useCallback((message: string) => {
    thongBao(message);
    setMediaError(message);
  }, []);

  const { remoteStreams, applyLocalMedia, disconnect: disconnectLiveKit } = useLiveKitRoom({
    meetingId: meeting?.id ?? null,
    userId: user?.id ?? null,
    localStream,
    // Chỉ nối LiveKit sau khi bấm "Vào phòng" từ hàng chờ
    enabled: Boolean(phase === "meeting" && meeting && meeting.status === "live" && localStream && user?.id),
    onPeerLeft,
    onPeerJoined,
    onPeerMedia,
    onError: onLiveKitError,
  });

  useEffect(() => {
    disconnectLiveKitRef.current = disconnectLiveKit;
  }, [disconnectLiveKit]);

  // Có remote stream → chắc chắn đang in-call (phòng trường hợp miss peer-joined)
  useEffect(() => {
    const ids = Object.keys(remoteStreams);
    if (!ids.length) return;
    setInCallIds((prev) => {
      let changed = false;
      const next = new Set(prev);
      for (const id of ids) {
        if (!next.has(id)) {
          next.add(id);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [remoteStreams]);

  async function copyRoomCode() {
    try {
      await navigator.clipboard.writeText(meeting?.room_name ?? "");
      setCopied(true);
      thongBaoOk("Đã sao chép mã phòng");
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      thongBaoLoi("Không thể sao chép mã phòng");
    }
  }

  async function inviteByEmail() {
    const recipient = inviteEmail.trim();
    if (!recipient || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(recipient)) {
      thongBaoLoi("Vui lòng nhập địa chỉ email hợp lệ");
      return;
    }
    if (!meeting) return;

    try {
      await api.sendMeetingInvite(meeting.id, recipient);
      setInviteEmail("");
      thongBaoOk(`Đã gửi email mời tới ${recipient}`);
    } catch (error) {
      // Tương thích backend cũ hoặc race giữa hai lần bấm: lời mời đã tồn tại vẫn là
      // kết quả thành công idempotent, không được hiện dấu × đỏ.
      if (
        error instanceof ApiError
        && error.status === 409
        && error.message.includes("đã nhận lời mời")
      ) {
        setInviteEmail("");
        thongBaoOk(`Đã gửi email mời tới ${recipient}`);
        return;
      }
      thongBaoLoi(error instanceof ApiError ? error.message : "Không thể gửi email mời");
    }
  }

  function teardownMix() {
    stopLivePcmCapture();
    try {
      recorderRef.current?.state !== "inactive" && recorderRef.current?.stop();
    } catch { /* ignore */ }
    recorderRef.current = null;
    mixConnectedRef.current.clear();
    mixDestRef.current = null;
    void audioCtxRef.current?.close().catch(() => undefined);
    audioCtxRef.current = null;
    chunksRef.current = [];
    if (recordingFlushTimerRef.current) {
      clearInterval(recordingFlushTimerRef.current);
      recordingFlushTimerRef.current = null;
    }
  }

  function queueLivePcm(pcm: Float32Array, sampleRate: number) {
    const meetingId = livePcmMeetingIdRef.current;
    if (!meetingId || pcm.length < sampleRate) return;
    const sequence = livePcmSequenceRef.current++;
    const startMs = livePcmOffsetMsRef.current;
    livePcmOffsetMsRef.current += Math.round((pcm.length / sampleRate) * 1000);
    const bytes = pcm.slice().buffer;
    livePcmQueueRef.current = livePcmQueueRef.current
      .catch(() => undefined)
      .then(async () => {
        await api.uploadLiveMeetingPcm(
          meetingId,
          new Blob([bytes], { type: "application/octet-stream" }),
          { sequence, startMs, sampleRate },
        );
      })
      .catch((error) => {
        // Không làm gián đoạn cuộc họp nếu một cửa sổ mạng/Modal lỗi; cửa sổ sau vẫn tiếp tục.
        console.warn("Live STT window failed", error);
      });
  }

  function flushLivePcm(sampleRate?: number) {
    const frames = livePcmFramesRef.current;
    const total = livePcmSamplesRef.current;
    livePcmFramesRef.current = [];
    livePcmSamplesRef.current = 0;
    if (!sampleRate || !total) return;
    const pcm = new Float32Array(total);
    let offset = 0;
    frames.forEach((frame) => {
      pcm.set(frame, offset);
      offset += frame.length;
    });
    queueLivePcm(pcm, sampleRate);
  }

  function stopLivePcmCapture() {
    const processor = livePcmProcessorRef.current;
    const sampleRate = audioCtxRef.current?.sampleRate;
    try { processor?.disconnect(); } catch { /* ignore */ }
    try { livePcmSourceRef.current?.disconnect(); } catch { /* ignore */ }
    try { livePcmSinkRef.current?.disconnect(); } catch { /* ignore */ }
    livePcmProcessorRef.current = null;
    livePcmSourceRef.current = null;
    livePcmSinkRef.current = null;
    flushLivePcm(sampleRate);
  }

  function startLivePcmCapture() {
    if (!isHost || livePcmProcessorRef.current) return;
    const pipeline = ensureMixPipeline();
    const meetingId = meeting?.id;
    if (!pipeline || !meetingId || !pipeline.dest.stream.getAudioTracks().length) return;
    try {
      livePcmMeetingIdRef.current = meetingId;
      livePcmFramesRef.current = [];
      livePcmSamplesRef.current = 0;
      livePcmSequenceRef.current = 0;
      livePcmOffsetMsRef.current = elapsed * 1000;
      const source = pipeline.ctx.createMediaStreamSource(pipeline.dest.stream);
      const processor = pipeline.ctx.createScriptProcessor(4096, 1, 1);
      const sink = pipeline.ctx.createGain();
      sink.gain.value = 0;
      processor.onaudioprocess = (event) => {
        const frame = new Float32Array(event.inputBuffer.getChannelData(0));
        livePcmFramesRef.current.push(frame);
        livePcmSamplesRef.current += frame.length;
        if (livePcmSamplesRef.current >= pipeline.ctx.sampleRate * LIVE_STT_WINDOW_SECONDS) {
          flushLivePcm(pipeline.ctx.sampleRate);
        }
      };
      source.connect(processor);
      processor.connect(sink);
      sink.connect(pipeline.ctx.destination);
      livePcmSourceRef.current = source;
      livePcmProcessorRef.current = processor;
      livePcmSinkRef.current = sink;
    } catch (error) {
      console.warn("Live STT capture unavailable", error);
    }
  }

  function stopRecorderOnly() {
    try {
      if (recorderRef.current && recorderRef.current.state !== "inactive") recorderRef.current.stop();
    } catch { /* ignore */ }
  }

  function ensureMixPipeline() {
    if (!isHost) return null;
    if (!audioCtxRef.current) {
      const ctx = new AudioContext();
      audioCtxRef.current = ctx;
      mixDestRef.current = ctx.createMediaStreamDestination();
    }
    return { ctx: audioCtxRef.current!, dest: mixDestRef.current! };
  }

  function connectStreamToMix(key: string, stream: MediaStream) {
    if (!isHost || mixConnectedRef.current.has(key) || !stream.getAudioTracks().length) return;
    const pipeline = ensureMixPipeline();
    if (!pipeline) return;
    try {
      const source = pipeline.ctx.createMediaStreamSource(stream);
      source.connect(pipeline.dest);
      mixConnectedRef.current.add(key);
    } catch {
      /* ignore */
    }
  }

  function startHostAudioRecorder() {
    if (!isHost) return;
    const pipeline = ensureMixPipeline();
    if (!pipeline) return;
    chunksRef.current = [];
    recordingSegmentIndexRef.current = 0;
    recordingUploadQueueRef.current = Promise.resolve();
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
    const recorder = mime
      ? new MediaRecorder(pipeline.dest.stream, { mimeType: mime })
      : new MediaRecorder(pipeline.dest.stream);
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunksRef.current.push(event.data);
    };
    recorderRef.current = recorder;
    recorder.start(1000);

    // Stage 7: cứ ~30 giây (≥ 15 chunk) upload 1 segment ghi âm lên server — không
    // giữ toàn bộ cuộc họp trong RAM. Lỗi mạng → trả blob lại buffer, lần sau thử lại.
    recordingFlushTimerRef.current = setInterval(() => {
      if (recorderRef.current?.state !== "recording") return;
      if (chunksRef.current.length < 15) return;
      const pending = chunksRef.current;
      chunksRef.current = [];
      const blob = new Blob(pending, { type: "audio/webm" });
      const meetingId = meeting?.id;
      if (!meetingId) return;
      recordingUploadQueueRef.current = recordingUploadQueueRef.current
        .catch(() => undefined)
        .then(async () => {
          await api.uploadRecordingSegment(meetingId, blob, recordingSegmentIndexRef.current);
          recordingSegmentIndexRef.current += 1;
        })
        .catch((error) => {
          chunksRef.current.unshift(blob);
          if (chunksRef.current.length > 60) chunksRef.current = chunksRef.current.slice(-40);
          throw error;
        });
    }, 30000);
  }

  /** Stage 7: upload nốt buffer + blob cuối thành segment, trả về tổng segment đã gửi. */
  async function flushRecordingSegments(meetingId: string, finalBlob: Blob | null): Promise<number> {
    if (recordingFlushTimerRef.current) {
      clearInterval(recordingFlushTimerRef.current);
      recordingFlushTimerRef.current = null;
    }
    await recordingUploadQueueRef.current.catch(() => undefined);
    const pending = chunksRef.current;
    chunksRef.current = [];
    if (pending.length) {
      const blob = new Blob(pending, { type: "audio/webm" });
      try {
        await api.uploadRecordingSegment(meetingId, blob, recordingSegmentIndexRef.current);
        recordingSegmentIndexRef.current += 1;
      } catch {
        chunksRef.current.unshift(blob);
      }
    }
    if (finalBlob && finalBlob.size > 200) {
      try {
        await api.uploadRecordingSegment(meetingId, finalBlob, recordingSegmentIndexRef.current);
        recordingSegmentIndexRef.current += 1;
      } catch { /* phần cuối mất — vẫn ghép được phần đã upload */ }
    }
    return recordingSegmentIndexRef.current;
  }

  function stopSpeakerRecorderDiscard() {
    const recorder = speakerRecorderRef.current;
    speakerRecorderRef.current = null;
    speakerChunksRef.current = [];
    if (!recorder || recorder.state === "inactive") return;
    recorder.ondataavailable = null;
    try { recorder.stop(); } catch { /* ignore */ }
  }

  async function stopHostAudioBlob(): Promise<Blob | null> {
    const recorder = recorderRef.current;
    if (!recorder) {
      const chunks = chunksRef.current;
      chunksRef.current = [];
      return chunks.length ? new Blob(chunks, { type: "audio/webm" }) : null;
    }
    if (recorder.state === "inactive") {
      const chunks = chunksRef.current;
      chunksRef.current = [];
      return chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null;
    }
    return new Promise((resolve) => {
      recorder.onstop = () => {
        const chunks = chunksRef.current;
        chunksRef.current = [];
        resolve(chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null);
      };
      try { recorder.stop(); } catch { resolve(null); }
    });
  }

  function startSpeakerMicRecorder(stream: MediaStream | null) {
    if (!stream?.getAudioTracks().length) return;
    const existing = speakerRecorderRef.current;
    if (existing && existing.state === "recording") return;
    try {
      if (existing && existing.state !== "inactive") existing.stop();
    } catch { /* ignore */ }
    speakerChunksRef.current = [];
    const audioOnly = new MediaStream(stream.getAudioTracks());
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : "";
    const recorder = mime
      ? new MediaRecorder(audioOnly, { mimeType: mime })
      : new MediaRecorder(audioOnly);
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) speakerChunksRef.current.push(event.data);
    };
    speakerRecorderRef.current = recorder;
    try {
      recorder.start(1000);
      if (meeting) {
        void api.createMeetingRecordingAnchor(meeting.id).catch(() => {
          thongBaoLoi("Không đồng bộ được mốc ghi âm với server");
        });
      }
    } catch {
      speakerRecorderRef.current = null;
    }
  }

  async function stopSpeakerMicBlob(): Promise<Blob | null> {
    const recorder = speakerRecorderRef.current;
    speakerRecorderRef.current = null;
    if (!recorder) {
      const chunks = speakerChunksRef.current;
      speakerChunksRef.current = [];
      return chunks.length ? new Blob(chunks, { type: "audio/webm" }) : null;
    }
    if (recorder.state === "inactive") {
      const chunks = speakerChunksRef.current;
      speakerChunksRef.current = [];
      return chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null;
    }
    return new Promise((resolve) => {
      recorder.onstop = () => {
        const chunks = speakerChunksRef.current;
        speakerChunksRef.current = [];
        resolve(chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null);
      };
      try {
        if (recorder.state === "recording") recorder.requestData();
        recorder.stop();
      } catch {
        resolve(null);
      }
    });
  }

  /** Upload mic → server lưu MP3 + JSON start_ms/end_ms */
  async function uploadMySpeakerMp3(meetingId: string, captured?: Blob | null) {
    // `captured` cho phép chỗ gọi tự dừng recorder trước (vd. End Meeting cần blob này
    // làm bản ghi dự phòng) — `stopSpeakerMicBlob` chỉ trả dữ liệu được một lần.
    const blob = captured !== undefined ? captured : await stopSpeakerMicBlob();
    if (!blob || blob.size < 100) return false;
    try {
      await api.uploadSpeakerMp3(meetingId, blob);
      return true;
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không lưu được MP3 mic của bạn");
      return false;
    }
  }

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3200);
    return () => clearTimeout(t);
  }, [toast]);

  // Poll thành viên / tin nhắn — bỏ qua nếu user đã rời phòng
  useEffect(() => {
    if (!meeting || meeting.status !== "live") return;
    const meetingId = meeting.id;
    const t = setInterval(async () => {
      if (leftSessionRef.current) return;
      try {
        const latest = await api.getMeeting(meetingId);
        if (leftSessionRef.current) return;
        if (latest.status === "ended") {
          leftSessionRef.current = true;
          thongBaoOk("Cuộc họp đã kết thúc");
          void uploadMySpeakerMp3(meetingId);
          exitToLobby();
          void reloadHistory();
          return;
        }
        setMeeting(latest);
      } catch (error) {
        // 403/404: đã bị đá / không còn quyền → về lobby (không kẹt phòng chết)
        if (leftSessionRef.current) {
          exitToLobby();
          return;
        }
        if (error instanceof ApiError && (error.status === 403 || error.status === 404)) {
          thongBao("Bạn không còn trong phòng họp");
          exitToLobby();
          void reloadHistory();
        }
      }
    }, 2500);
    return () => clearInterval(t);
  }, [meeting?.id, meeting?.status, reloadHistory, exitToLobby]);

  useEffect(() => {
    if (!meeting || meeting.status !== "live" || ending) return;
    const t = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [meeting?.id, meeting?.status, ending]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [meeting?.messages, chatOpen]);

  // Preview hàng chờ
  useEffect(() => {
    if (phase !== "prejoin" || !prejoinVideoRef.current) return;
    prejoinVideoRef.current.srcObject = isCamOff ? null : localStream;
    if (localStream && !isCamOff) void prejoinVideoRef.current.play().catch(() => undefined);
  }, [phase, localStream, isCamOff]);

  // Gắn local video trong phòng (luôn gắn stream; cam tắt chỉ ẩn bằng CSS) + mix ghi âm host
  useEffect(() => {
    if (phase !== "meeting") return;
    const el = localVideoRef.current;
    if (el && localStream) {
      if (el.srcObject !== localStream) el.srcObject = localStream;
      void el.play().catch(() => undefined);
    }
    if (localStream && isHost) {
      connectStreamToMix("local", localStream);
      if (!recorderRef.current) startHostAudioRecorder();
      // Per-participant AudioWorklet → Redis Stream is the canonical live STT path.
      // The old host-only /transcript/live-pcm path waited synchronously on Modal
      // and could build a multi-minute serialized queue before End.
    }
    // Mỗi người ghi mic riêng → 1 MP3 / user khi leave/end
    if (localStream) startSpeakerMicRecorder(localStream);
  }, [phase, localStream, isHost, meeting?.id]);

  // Remote audio vào mix khi có peer mới (chỉ host ghi)
  useEffect(() => {
    if (!isHost) return;
    Object.entries(remoteStreams).forEach(([peerId, stream]) => {
      connectStreamToMix(`remote:${peerId}`, stream);
    });
  }, [remoteStreams, isHost]);

  useEffect(() => () => {
    // Unmount trang — tắt cam/mic thật
    stopLocalMediaHard();
    teardownMix();
  }, []);

  async function startLocalMedia() {
    stopLocalMediaHard();
    teardownMix();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
      localStreamRef.current = stream;
      setLocalStream(stream);
      setMediaError(null);
      setIsMuted(false);
      setIsCamOff(false);
      return stream;
    } catch {
      setMediaError("Không bật được camera/mic — hãy cho phép quyền trình duyệt.");
      setIsCamOff(true);
      setIsMuted(true);
      return null;
    }
  }

  async function enterMeeting(
    detail: MeetingDetail,
    stream: MediaStream | null,
    muted: boolean,
    camOff: boolean,
  ) {
    if (!user?.id) return;
    stream?.getAudioTracks().forEach((track) => { track.enabled = !muted; });
    stream?.getVideoTracks().forEach((track) => { track.enabled = !camOff; });
    setInCallIds(new Set([String(user.id)]));
    setMeeting(detail);
    setPendingMeeting(null);
    setPhase("meeting");
    setElapsed(0);
    try {
      await api.updateMeetingMedia(detail.id, {
        is_muted: muted,
        is_camera_off: camOff,
      });
    } catch { /* ignore */ }
  }

  /** Sau tạo/join → hàng chờ; lời mời đã đồng ý thì vào thẳng sau khi xin quyền thiết bị. */
  function goToPrejoin(
    detail: MeetingDetail,
    options: { autoEnter?: boolean } = {},
  ) {
    leftSessionRef.current = false;
    setPendingMeeting(detail);
    setPhase("prejoin");
    setChatOpen(false);
    setElapsed(0);
    void startLocalMedia().then((stream) => {
      if (!options.autoEnter) return;
      const mediaUnavailable = stream === null;
      void enterMeeting(detail, stream, mediaUnavailable, mediaUnavailable);
    });
  }

  /** Từ hàng chờ bấm OK → vào phòng + bật LiveKit. */
  async function confirmEnterMeeting() {
    if (!pendingMeeting || !user?.id) return;
    await enterMeeting(pendingMeeting, localStream, isMuted, isCamOff);
  }

  /** Hủy hàng chờ: rời phòng đã tạo/join, về lobby. */
  async function cancelPrejoin() {
    if (!pendingMeeting || leaving) return;
    const detail = pendingMeeting;
    const isPendingHost = detail.host_id === user?.id;
    setLeaving(true);
    leftSessionRef.current = true;
    try {
      if (isPendingHost) await api.endMeeting(detail.id, null);
      else await api.leaveMeeting(detail.id);
    } catch { /* vẫn về lobby */ }
    finally {
      stopLocalMediaHard();
      setPendingMeeting(null);
      setMeeting(null);
      setPhase("lobby");
      setLeaving(false);
      void reloadHistory();
    }
  }

  async function handleCreate() {
    if (busy) return;
    setBusy(true);
    try {
      const detail = await api.createMeeting({
        title: title.trim() || undefined,
        password: password.trim() || undefined,
      });
      setBusy(false);
      goToPrejoin(detail);
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không tạo được phòng");
      setBusy(false);
    }
  }

  async function handleJoin(
    roomName?: string,
    options: { autoEnter?: boolean } = {},
  ) {
    if (busy) return;
    const normalizedRoomName = (roomName ?? joinCode).trim().toUpperCase();
    if (!normalizedRoomName) {
      thongBaoLoi("Vui lòng nhập mã phòng");
      return;
    }
    setBusy(true);
    try {
      const detail = await api.joinMeeting({
        room_name: normalizedRoomName,
        password: joinPass.trim() || undefined,
      });
      setBusy(false);
      goToPrejoin(detail, options);
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không tham gia được phòng");
      setBusy(false);
    }
  }

  useEffect(() => {
    const inviteId = searchParams.get("invite");
    const invitedRoomName = searchParams.get("join")?.trim() ?? "";
    if (!inviteId || !invitedRoomName || handledInviteIdRef.current === inviteId) return;
    handledInviteIdRef.current = inviteId;
    setTab("join");
    setJoinCode(invitedRoomName);
    void handleJoin(invitedRoomName, { autoEnter: true });
    // Chỉ auto-join sau khi người dùng chủ động chấp nhận lời mời từ chuông thông báo.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  async function toggleMute() {
    const next = !isMuted;
    setIsMuted(next);
    // Prejoin: chỉ local stream. Meeting: stream + RTC senders (bên kia im ngay)
    if (phase === "meeting") applyLocalMedia({ muted: next });
    else localStream?.getAudioTracks().forEach((track) => { track.enabled = !next; });

    if (phase !== "meeting" || !meeting || !user?.id) return;
    setMeeting((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        participants: prev.participants.map((p) =>
          String(p.user_id) === String(user.id) ? { ...p, is_muted: next } : p,
        ),
      };
    });
    try {
      await api.updateMeetingMedia(meeting.id, { is_muted: next });
    } catch (error) {
      setIsMuted(!next);
      applyLocalMedia({ muted: !next });
      setMeeting((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          participants: prev.participants.map((p) =>
            String(p.user_id) === String(user.id) ? { ...p, is_muted: !next } : p,
          ),
        };
      });
      thongBaoLoi(error instanceof ApiError ? error.message : "Không cập nhật được mic");
    }
  }

  async function toggleCam() {
    const next = !isCamOff;
    setIsCamOff(next);
    if (phase === "meeting") applyLocalMedia({ camOff: next });
    else localStream?.getVideoTracks().forEach((track) => { track.enabled = !next; });

    if (phase !== "meeting" || !meeting || !user?.id) return;
    setMeeting((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        participants: prev.participants.map((p) =>
          String(p.user_id) === String(user.id) ? { ...p, is_camera_off: next } : p,
        ),
      };
    });
    try {
      await api.updateMeetingMedia(meeting.id, { is_camera_off: next });
    } catch (error) {
      setIsCamOff(!next);
      applyLocalMedia({ camOff: !next });
      setMeeting((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          participants: prev.participants.map((p) =>
            String(p.user_id) === String(user.id) ? { ...p, is_camera_off: !next } : p,
          ),
        };
      });
      thongBaoLoi(error instanceof ApiError ? error.message : "Không cập nhật được camera");
    }
  }

  async function handleSendChat() {
    if (!meeting || !chatInput.trim()) return;
    const content = chatInput.trim();
    setChatInput("");
    try {
      const msg = await api.sendMeetingMessage(meeting.id, content);
      setMeeting((prev) => (prev ? { ...prev, messages: [...prev.messages, msg] } : prev));
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không gửi được tin nhắn");
    }
  }

  /** Thành viên rời phòng ngay; speaker archive is best-effort and non-blocking. */
  async function handleLeave() {
    if (!meeting || leaving || ending) return;
    const meetingId = meeting.id;
    setLeaving(true);
    leftSessionRef.current = true;
    try {
      void uploadMySpeakerMp3(meetingId);
      await api.leaveMeeting(meetingId);
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không rời được phòng");
    } finally {
      exitToLobby();
      setLeaving(false);
      void reloadHistory();
    }
  }

  async function waitForTranscriptSegments(meetingId: string) {
    for (let i = 0; i < 6; i += 1) {
      try {
        const transcript = await api.getMeetingTranscript(meetingId);
        const count = transcript.blocks.reduce((sum, block) => sum + block.segments.length, 0);
        if (count > 0) return count;
      } catch {
        /* STT có thể chưa xong */
      }
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    return 0;
  }

  function setWait(stage: string, pct: number) {
    setEndingHint(stage);
    setSummaryPct(pct);
  }

  async function pollMeetingSummary(meetingId: string) {
    let summary = await api.runMeetingSummary(meetingId);
    setWait(summary.progress_stage || "Đang chờ trong hàng đợi tóm tắt", summary.progress_pct ?? 50);
    for (let i = 0; i < 90; i += 1) {
      if (summary.status === "done" || summary.status === "error") return summary;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      summary = await api.getMeetingSummary(meetingId);
      setWait(summary.progress_stage || "Đang tóm tắt...", summary.progress_pct ?? summaryPct);
    }
    throw new Error("Tóm tắt quá lâu, thử lại từ lịch sử họp");
  }

  async function waitForEndedMeetingTranscript(meetingId: string) {
    // STT file dài có thể mất nhiều phút. Giữ màn hình rõ ràng thay vì đưa người dùng
    // về lobby rồi buộc họ tự đoán transcript đã sẵn sàng hay chưa.
    for (let i = 0; i < 1_200; i += 1) {
      try {
        const transcript = await api.getMeetingTranscript(meetingId);
        const pct = transcript.progress_pct ?? (transcript.status === "processing" ? 5 : 0);
        setWait(transcript.progress_stage || "Đang chuẩn bị voice-to-text...", pct);

        if (transcript.status === "done") {
          setWait("Voice-to-text đã hoàn tất", 100);
          const segmentCount = transcript.blocks.reduce((total, block) => total + block.segments.length, 0);
          const completedAfterSec = finalizationStartedAtRef.current === null
            ? 0
            : Math.max(0, Math.round((performance.now() - finalizationStartedAtRef.current) / 1000));
          // Có lời nói -> thành công; không nhận được gì -> đó là hỏng, đừng tô xanh.
          (segmentCount > 0 ? thongBaoOk : thongBaoLoi)(
            segmentCount > 0
              ? `Transcript đã sẵn sàng · Cuộc họp ${formatDuration(meetingDurationAtEndRef.current)} · chuyển text sau ${formatDuration(completedAfterSec)}.`
              : "Voice-to-text đã hoàn tất nhưng không nhận được lời nói. Hãy kiểm tra microphone và bản ghi.",
          );
          setIsTranscribing(false);
          setPhase("lobby");
          void reloadHistory();
          return;
        }

        if (transcript.status === "empty" && transcript.progress_pct === null) {
          thongBaoLoi(transcript.progress_stage || "Voice-to-text chưa thể chạy. Bản ghi vẫn được giữ lại.");
          setIsTranscribing(false);
          setPhase("lobby");
          void reloadHistory();
          return;
        }
      } catch {
        setWait("Đang kết nối lại để kiểm tra tiến độ voice-to-text...", 5);
      }
      await new Promise((resolve) => setTimeout(resolve, 2_000));
    }

    thongBao("Bản ghi vẫn đang được xử lý. Bạn có thể kiểm tra lại trong lịch sử cuộc họp.");
    setIsTranscribing(false);
    setPhase("lobby");
    void reloadHistory();
  }

  /** Host kết thúc: lưu mix và để worker chạy voice-to-text nền. */
  async function handleEndMeeting() {
    if (!meeting || !isHost || ending || leaving) return;
    const meetingId = meeting.id;
    // Chốt đồng hồ ngay tại thao tác người dùng bấm End, không đợi upload WebM/RQ.
    const startedAtMs = meeting.started_at ? new Date(meeting.started_at).getTime() : Date.now();
    const capturedDurationSec = Math.max(0, Math.floor((Date.now() - startedAtMs) / 1000));
    setElapsed(capturedDurationSec);
    meetingDurationAtEndRef.current = capturedDurationSec;
    finalizationStartedAtRef.current = performance.now();
    setEnding(true);
    leftSessionRef.current = true;
    try {
      setWait("Đang bàn giao phần âm thanh cuối...", 70);
      try {
        await flushStreamingAudio();
      } catch (error) {
        console.warn("Final PCM tail handoff failed; durable mix recording remains available", error);
      }
      stopLivePcmCapture();
      stopSpeakerRecorderDiscard();

      const mixBlob = await stopHostAudioBlob();
      const segmentCount = await flushRecordingSegments(meetingId, mixBlob);
      if (segmentCount <= 0) {
        throw new Error("Không bàn giao được bản ghi âm. Hãy kiểm tra kết nối và thử lại.");
      }
      setWait("Đang xếp hàng hoàn tất cuộc họp...", 90);
      await api.endMeeting(meetingId, null, segmentCount);
      stopRecorderOnly();
      void disconnectLiveKitRef.current();
      stopLocalMediaHard();
      teardownMix();
      setMeeting(null);
      setPendingMeeting(null);
      setElapsed(0);
      setInCallIds(new Set());
      setIsTranscribing(false);
      setPhase("lobby");
      thongBaoOk("Cuộc họp đã kết thúc. Hệ thống đang xử lý bản ghi và transcript.");
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không thể kết thúc cuộc họp hoặc xếp voice-to-text");
      setIsTranscribing(false);
      exitToLobby();
    } finally {
      setEnding(false);
      void reloadHistory();
    }
  }

  async function openHistorySummary(meetingId: string) {
    setIsTranscribing(false);
    setWait("Đang kiểm tra bản tóm tắt...", 10);
    setPhase("summarizing");
    setBusy(true);
    try {
      const summary = await api.getMeetingSummary(meetingId);
      if (summary.status === "empty") {
        thongBaoLoi("Cuộc họp này chưa có transcript");
        setPhase("lobby");
        return;
      }
      if (summary.status === "done" && summary.overview) {
        setLastSummary(summary);
        setPhase("summary");
        return;
      }
      await api.runMeetingSummary(meetingId);
      thongBaoOk("Đã xếp hàng tóm tắt. Bạn có thể đóng trình duyệt và quay lại sau.");
      setPhase("lobby");
      void reloadHistory();
    } catch (error) {
      thongBaoLoi(error instanceof ApiError ? error.message : "Không tải được tóm tắt");
      setPhase("lobby");
    } finally {
      setBusy(false);
      setEndingHint(null);
    }
  }

  useEffect(() => {
    const summaryMeetingId = searchParams.get("summary");
    if (!summaryMeetingId || summaryQueryHandledRef.current) return;
    summaryQueryHandledRef.current = true;
    router.replace("/dashboard/zoom");
    void openHistorySummary(summaryMeetingId);
    // Chỉ xử lý query điều hướng từ trang duyệt một lần khi workspace được mở.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
    } catch (error) {
      setMinutesError(error instanceof ApiError ? error.message : "Không tải được mẫu biên bản");
    } finally {
      setMinutesTemplateUploading(false);
    }
  }

  async function createMinutesFromMeeting() {
    if (!lastSummary || !minutesTemplate || minutesTemplate.status !== "parsed") return;
    setMinutesFillBusy(true);
    setMinutesError(null);
    try {
      const filled = await api.createContractFill({
        template_id: minutesTemplate.id,
        source_type: "meeting",
        source_id: lastSummary.meeting_id,
      });
      router.push(`/dashboard/contracts?filledId=${filled.id}`);
    } catch (error) {
      setMinutesError(
        error instanceof ApiError ? error.message : "Không tạo được biên bản điền tự động",
      );
      setMinutesFillBusy(false);
    }
  }

  if (phase === "summarizing") {
    return (
      <div className="zoom-root">
        {toast && <div className={`zoom-toast zoom-toast-${toast.kind}`}><Icon name={TOAST_ICON[toast.kind]} size={16}/>{toast.text}</div>}
        <div className="zoom-lobby">
          <div className={`zoom-card ${isTranscribing ? "zoom-transcription-card" : ""}`} style={{ maxWidth: isTranscribing ? 640 : 520, margin: "2rem auto" }}>
            <div className={`zoom-card-head ${isTranscribing ? "zoom-transcription-head" : ""}`}>
              <div className={`emoji ${isTranscribing ? "zoom-transcription-icon" : ""}`}>
                {isTranscribing ? (
                  <span className="zoom-transcription-wave" aria-label="Đang xử lý voice-to-text"><i/><i/><i/><i/></span>
                ) : <Icon name="loader" size={36} className="zoom-spin"/>}
              </div>
              {isTranscribing && <span className="zoom-transcription-kicker">AI TRANSCRIPTION · MODAL GPU</span>}
              <h1>{isTranscribing ? "Đang chuyển giọng nói thành văn bản" : "Đang xử lý cuộc họp"}</h1>
              <p>
                {endingHint || (isTranscribing ? "Đang xếp hàng voice-to-text..." : "Đang xếp hàng tóm tắt...")}
              </p>
            </div>
            <div className={`zoom-card-body ${isTranscribing ? "zoom-transcription-body" : ""}`}>
              <>
                  {isTranscribing && (
                    <div className="zoom-transcription-live">
                      <span /> PhoWhisper đang xử lý bản ghi
                    </div>
                  )}
                  <div className={`zoom-progress-wrap ${isTranscribing ? "zoom-transcription-progress" : ""}`}>
                    <div className="zoom-progress-meta">
                      <span>Tiến trình</span>
                      <b>{Math.max(0, Math.min(100, summaryPct))}%</b>
                    </div>
                    <div className="zoom-progress-track" role="progressbar" aria-valuenow={summaryPct} aria-valuemin={0} aria-valuemax={100}>
                      <span className="zoom-progress-fill" style={{ width: `${Math.max(0, Math.min(100, summaryPct))}%` }} />
                    </div>
                  </div>
                  {isTranscribing && (
                    <div className="zoom-transcription-steps" aria-label="Các bước xử lý voice-to-text">
                      <div className="is-done"><span>1</span><p><b>Bản ghi đã lưu</b><small>Âm thanh được bảo toàn an toàn</small></p></div>
                      <div className={summaryPct >= 100 ? "is-done" : "is-active"}><span>2</span><p><b>PhoWhisper Modal</b><small>Nhận dạng giọng nói và tạo mốc thời gian</small></p></div>
                      <div className={summaryPct >= 100 ? "is-done" : ""}><span>3</span><p><b>Transcript sẵn sàng</b><small>Hiển thị trong lịch sử cuộc họp</small></p></div>
                    </div>
                  )}
                  <p style={{ margin: "1rem 0 0", textAlign: "center", color: "var(--zoom-muted)" }}>
                    {isTranscribing
                      ? "Bạn có thể rời trang — hệ thống vẫn tiếp tục xử lý bản ghi an toàn."
                      : "Đang xử lý ghi âm và tóm tắt. Vui lòng không đóng trang."}
                  </p>
                  {isTranscribing && (
                    <button
                      type="button"
                      className="zoom-secondary"
                      style={{ marginTop: "1rem", width: "100%" }}
                      onClick={() => {
                        setIsTranscribing(false);
                        setPhase("lobby");
                        void reloadHistory();
                      }}
                    >
                      Về lịch sử cuộc họp
                    </button>
                  )}
              </>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (phase === "summary" && lastSummary) {
    return (
      <div className="zoom-root">
        {toast && <div className={`zoom-toast zoom-toast-${toast.kind}`}><Icon name={TOAST_ICON[toast.kind]} size={16}/>{toast.text}</div>}
        <div className="zoom-lobby">
          <div className="zoom-card" style={{ maxWidth: 720, margin: "2rem auto" }}>
            <div className="zoom-card-head">
              <div className="emoji">AI</div>
              <h1>Tóm tắt cuộc họp</h1>
              <p>{lastSummary.title} · {lastSummary.segment_count} đoạn · {lastSummary.start_ms}-{lastSummary.end_ms} ms</p>
            </div>
            <div className="zoom-card-body" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              {lastSummary.pipeline_error && (
                <p style={{ color: "var(--danger, #f23d4c)" }}>{lastSummary.pipeline_error}</p>
              )}
              <section>
                <h2 style={{ fontSize: "1rem", marginBottom: ".4rem" }}>Tổng quan</h2>
                <p>{lastSummary.overview || "Chưa có nội dung tóm tắt (họp quá ngắn hoặc chỉ xã giao)."}</p>
              </section>
              {lastSummary.items.length > 0 && (
                <section>
                  <h2 style={{ fontSize: "1rem", marginBottom: ".4rem" }}>Các ý chính</h2>
                  <ul style={{ paddingLeft: "1.1rem", display: "grid", gap: ".5rem" }}>
                    {lastSummary.items.map((item, index) => (
                      <li key={`${item.topic || "y"}-${index}`}>
                        {item.topic ? <b>{item.topic}: </b> : null}
                        {item.content}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {lastSummary.facts.length > 0 && (
                <section>
                  <h2 style={{ fontSize: "1rem", marginBottom: ".4rem" }}>Sự kiện</h2>
                  <ul style={{ paddingLeft: "1.1rem", display: "grid", gap: ".5rem" }}>
                    {lastSummary.facts.map((fact, index) => (
                      <li key={`${fact.type || "f"}-${index}`}>
                        {fact.type ? <b>{fact.type}: </b> : null}
                        {fact.content}
                        {fact.needs_review ? " (cần duyệt)" : ""}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              <section className="voice-contract-fill">
                <div className="voice-contract-fill-head">
                  <Icon name="files" size={18} />
                  <div>
                    <h4>Tạo biên bản từ cuộc họp này</h4>
                    <p>Chọn mẫu đã có hoặc tải format Word mới (.docx hoặc .doc), rồi hệ thống tự điền từ kết quả vừa tóm tắt.</p>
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
                    style={{ padding: ".65rem .75rem", borderRadius: 8, border: "1px solid #d8dce8" }}
                  >
                    <option value="">
                      {minutesTemplatesLoading ? "Đang tải mẫu..." : "Chọn một mẫu biên bản"}
                    </option>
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
                    <span>
                      <Icon name="check" size={14} /> Đã sẵn sàng: {minutesTemplate.title}
                    </span>
                    <button
                      type="button"
                      className="zoom-primary"
                      disabled={minutesFillBusy}
                      onClick={() => void createMinutesFromMeeting()}
                    >
                      <Icon name="sparkles" size={17} />
                      {minutesFillBusy ? "Đang tạo biên bản..." : "Điền tự động và xem lại"}
                    </button>
                  </div>
                ) : null}
              </section>
              <button
                type="button"
                className="zoom-primary"
                onClick={() => {
                  setLastSummary(null);
                  setPhase("lobby");
                }}
              >
                Về hàng chờ
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ── Hàng chờ kiểu Zoom: preview cam/mic rồi mới vào phòng ──
  if (phase === "prejoin" && pendingMeeting) {
    return (
      <div className="zoom-root">
        {toast && <div className={`zoom-toast zoom-toast-${toast.kind}`}><Icon name={TOAST_ICON[toast.kind]} size={16}/>{toast.text}</div>}
        <div className="zoom-prejoin">
          <div className="zoom-prejoin-card">
            <div className="zoom-prejoin-head">
              <h2>Sẵn sàng vào phòng?</h2>
              <p>
                <code>{pendingMeeting.room_name}</code>
                <span> · {pendingMeeting.title}</span>
              </p>
            </div>

            <div className="zoom-prejoin-preview">
              {!isCamOff && localStream ? (
                <video ref={prejoinVideoRef} className="zoom-prejoin-video" autoPlay muted playsInline />
              ) : (
                <div className="zoom-prejoin-avatar">
                  <span>{initials(user?.full_name || "Bạn")}</span>
                  <small>{isCamOff ? "Camera đang tắt" : (mediaError || "Đang mở camera...")}</small>
                </div>
              )}
              <div className="zoom-prejoin-name">{user?.full_name || "Bạn"}</div>
            </div>

            <div className="zoom-prejoin-controls">
              <button type="button" className={`zoom-ctrl ${isMuted ? "zoom-ctrl-active" : ""}`} onClick={() => void toggleMute()}>
                <span className="zoom-ctrl-pad">{isMuted ? <Icon name="mic-off" size={18}/> : <Icon name="mic" size={18}/>}</span>
                <span>{isMuted ? "Mic tắt" : "Mic bật"}</span>
              </button>
              <button type="button" className={`zoom-ctrl ${isCamOff ? "zoom-ctrl-active" : ""}`} onClick={() => void toggleCam()}>
                <span className="zoom-ctrl-pad">{isCamOff ? <Icon name="video-off" size={18}/> : <Icon name="video" size={18}/>}</span>
                <span>{isCamOff ? "Cam tắt" : "Cam bật"}</span>
              </button>
              <button
                type="button"
                className={`zoom-ctrl ${liveCaptionsEnabled === false ? "zoom-ctrl-active" : "zoom-ctrl-blue"}`}
                aria-pressed={liveCaptionsEnabled !== false}
                onClick={() => {
                  const enabled = liveCaptionsEnabled === false;
                  setLiveCaptionsEnabled(enabled);
                  window.localStorage.setItem(LIVE_CAPTIONS_PREFERENCE_KEY, String(enabled));
                  if (!enabled) setTranscriptOpen(false);
                }}
              >
                <span className="zoom-ctrl-pad"><Icon name="files" size={18}/></span>
                <span>Live Captions {liveCaptionsEnabled === false ? "OFF" : "ON"}</span>
              </button>
            </div>

            <div className="zoom-prejoin-actions">
              <button type="button" className="zoom-prejoin-cancel" disabled={leaving} onClick={() => void cancelPrejoin()}>
                Hủy
              </button>
              <button type="button" className="zoom-primary zoom-prejoin-ok" disabled={leaving} onClick={() => void confirmEnterMeeting()}>
                <Icon name="arrow" size={16}/> Vào phòng
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (phase !== "meeting" || !meeting) {
    return (
      <div className="zoom-root">
        {toast && <div className={`zoom-toast zoom-toast-${toast.kind}`}><Icon name={TOAST_ICON[toast.kind]} size={16}/>{toast.text}</div>}
        <div className="zoom-lobby">
          <div className="zoom-lobby-grid">
            <div className="zoom-card">
              <div className="zoom-card-head">
                <div className="emoji">🎙️</div>
                <h1>VinaVoice</h1>
                <p>Họp trực tuyến — thành viên là tài khoản đã đăng nhập</p>
              </div>
              <div className="zoom-card-body">
                <div className="zoom-tabs">
                  <button type="button" className={`zoom-tab ${tab === "create" ? "zoom-tab-active" : ""}`} onClick={() => setTab("create")}>Tạo phòng mới</button>
                  <button type="button" className={`zoom-tab ${tab === "join" ? "zoom-tab-active" : ""}`} onClick={() => setTab("join")}>Tham gia phòng</button>
                </div>
                {tab === "create" ? (
                  <>
                    <label className="zoom-label">Tiêu đề cuộc họp</label>
                    <div className="zoom-field">
                      <Icon name="video" size={15}/>
                      <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={`Họp của ${user?.full_name ?? "bạn"}`}/>
                    </div>
                    <label className="zoom-label">Mật khẩu phòng (tuỳ chọn)</label>
                    <div className="zoom-field">
                      <span aria-hidden>🔒</span>
                      <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••"/>
                    </div>
                    <button type="button" className="zoom-primary" disabled={busy} onClick={() => void handleCreate()}>
                      {busy ? <><Icon name="loader" size={16} className="zoom-spin"/> Đang tạo...</> : <><Icon name="plus" size={16}/> Tạo phòng họp</>}
                    </button>
                  </>
                ) : (
                  <>
                    <label className="zoom-label">Mã phòng</label>
                    <div className="zoom-field">
                      <Icon name="link" size={15}/>
                      <input value={joinCode} onChange={(e) => setJoinCode(e.target.value)} placeholder="PHONG-AB12-CD34" style={{ fontFamily: "ui-monospace, monospace" }}/>
                    </div>
                    <label className="zoom-label">Mật khẩu (nếu có)</label>
                    <div className="zoom-field">
                      <span aria-hidden>🔒</span>
                      <input type="password" value={joinPass} onChange={(e) => setJoinPass(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void handleJoin()} placeholder="••••••"/>
                    </div>
                    <button type="button" className="zoom-primary" disabled={busy} onClick={() => void handleJoin()}>
                      {busy ? <><Icon name="loader" size={16} className="zoom-spin"/> Đang vào...</> : <><Icon name="arrow" size={16}/> Tham gia ngay</>}
                    </button>
                  </>
                )}
              </div>
              <div className="zoom-card-foot"><span>Đăng nhập: {user?.email ?? "chưa rõ"}</span></div>
            </div>

            <section className="zoom-history">
              <h2>Lịch sử cuộc họp</h2>
              <p>Theo dõi xử lý bản ghi, transcript và tóm tắt kể cả sau khi đóng trình duyệt.</p>

              <div className="zoom-history-toolbar">
                <div className="zoom-field zoom-history-search">
                  <Icon name="search" size={15}/>
                  <input
                    value={historyQuery}
                    onChange={(e) => setHistoryQuery(e.target.value)}
                    placeholder="Tìm theo tên hoặc mã phòng..."
                    aria-label="Tìm kiếm ghi âm cuộc họp"
                  />
                </div>
              </div>

              {historyLoading ? (
                <div className="zoom-history-empty">Đang tải...</div>
              ) : history.length === 0 ? (
                <div className="zoom-history-empty">
                  {historyQuery.trim() ? "Không tìm thấy ghi âm." : "Chưa có bản ghi âm nào."}
                </div>
              ) : (
                <div className="zoom-history-list">
                  {history.map((item) => (
                    <article key={item.id} className="zoom-history-item">
                      <Icon name="audio" size={18} style={{ color: "var(--primary)", flexShrink: 0 }}/>
                      <div>
                        <b>{item.title}</b>
                        <small>{item.room_name} · {formatDuration(item.duration_sec)} · {item.participant_count} người</small>
                        <small>
                          {item.processing_status === "processing"
                            ? `Đang xử lý...${item.progress_pct == null ? "" : ` ${item.progress_pct}%`}`
                            : item.processing_status === "transcript_ready"
                              ? "Transcript đã sẵn sàng"
                              : item.processing_status === "failed"
                                ? "Xử lý thất bại — có thể thử lại"
                                : "Hoàn tất"}
                        </small>
                      </div>
                      <div className="zoom-history-actions">
                        {item.is_host && (
                          <button
                            type="button"
                            className="zoom-link-btn"
                            disabled={!item.has_transcript}
                            onClick={() => router.push(`/dashboard/meetings/${item.id}/review`)}
                          >
                            <Icon name="files" size={14}/> Duyệt transcript
                          </button>
                        )}
                        <button
                          type="button"
                          className="zoom-link-btn"
                          disabled={busy || !item.has_transcript}
                          onClick={() => void openHistorySummary(item.id)}
                        >
                          <Icon name="files" size={14}/> Tóm tắt
                        </button>
                        <button
                          type="button"
                          className="zoom-link-btn"
                          disabled={!item.recording_url}
                          onClick={() => void downloadRecording(item.id, item.title).catch((e) => thongBaoLoi(String(e.message)))}
                        >
                          <Icon name="download" size={14}/> Tải
                        </button>
                        <button
                          type="button"
                          className="zoom-link-btn zoom-danger-btn"
                          disabled={deletingId === item.id || !item.recording_url}
                          onClick={() => {
                            if (!window.confirm(`Xóa file ghi âm “${item.title}”?`)) return;
                            setDeletingId(item.id);
                            void api.deleteMeetingRecording(item.id)
                              .then(() => {
                                thongBaoOk("Đã xóa file ghi âm");
                                void reloadHistory();
                              })
                              .catch((error) => {
                                thongBaoLoi(error instanceof ApiError ? error.message : "Không xóa được ghi âm");
                              })
                              .finally(() => setDeletingId(null));
                          }}
                        >
                          <Icon name="trash" size={14}/> {deletingId === item.id ? "..." : "Xóa"}
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          </div>
        </div>
      </div>
    );
  }

  const activeParticipants = meeting.participants.filter((p) => !p.left_at);
  const me = activeParticipants.find((p) => p.user_id === user?.id);
  // Chỉ hiện tile cam người đã vào phòng thật (WS) — prejoin không còn "Đang kết nối..."
  const othersInCall = activeParticipants.filter(
    (p) => p.user_id !== user?.id && inCallIds.has(String(p.user_id)),
  );
  const waitingParticipants = activeParticipants.filter(
    (p) => p.user_id !== user?.id && !inCallIds.has(String(p.user_id)),
  );
  const gridCount = 1 + othersInCall.length;

  return (
    <div className="zoom-root">
      {toast && <div className={`zoom-toast zoom-toast-${toast.kind}`}><Icon name={TOAST_ICON[toast.kind]} size={16}/>{toast.text}</div>}
      {(ending || leaving) && (
        <div className="zoom-ending-overlay">
          <Icon name="loader" size={28} className="zoom-spin"/>
          {ending ? (endingHint || "Đang kết thúc & lưu ghi âm...") : "Đang rời phòng..."}
        </div>
      )}

      <header className="zoom-header">
        <div className="zoom-header-left">
          <span className="zoom-brand">VinaVoice · HTQT</span>
          <span className="zoom-code-pill">{meeting.room_name}</span>
          <button
            type="button"
            className="zoom-ghost-btn"
            aria-expanded={showInvite}
            onClick={() => setShowInvite((visible) => !visible)}
          >
            <Icon name="user-plus" size={14}/> Mời
          </button>
        </div>
        <div className="zoom-header-center">
          <span>👥 <b style={{ color: "#fff" }}>{1 + othersInCall.length}</b> trong phòng{waitingParticipants.length > 0 ? ` · ${waitingParticipants.length} chờ vào` : ""}</span>
          <span className="zoom-sep-inline"/>
          <span style={{ fontFamily: "ui-monospace, monospace", color: "var(--text)" }}>⏱️ {formatClock(elapsed)}</span>
          {isHost && <span style={{ color: "var(--primary)", fontSize: 12 }}>● Đang ghi âm</span>}
        </div>
        {isHost ? (
          <button type="button" className="zoom-leave-btn" disabled={ending} onClick={() => void handleEndMeeting()}>
            Kết thúc
          </button>
        ) : (
          <button type="button" className="zoom-leave-btn" disabled={leaving} onClick={() => void handleLeave()}>
            Rời phòng
          </button>
        )}
      </header>

      {showInvite && (
        <div className="zoom-invite-anchor">
          <section className="zoom-popup zoom-popup-wide zoom-invite-popup" aria-label="Mời tham gia cuộc họp">
            <div className="zoom-popup-head">
              <span>Mời tham gia</span>
              <button type="button" className="zoom-icon-btn" onClick={() => setShowInvite(false)}><Icon name="close" size={16}/></button>
            </div>
            <div className="zoom-popup-body zoom-invite-body">
              <p className="zoom-invite-help">Gửi mã phòng để người nhận đăng nhập VinaVoice và tham gia cuộc họp.</p>
              <div className="zoom-invite-code">
                <span>Mã phòng</span>
                <code>{meeting.room_name}</code>
              </div>
              <button
                type="button"
                className="zoom-invite-copy"
                onClick={() => void copyRoomCode()}
              >
                <Icon name={copied ? "check" : "copy"} size={15}/> {copied ? "Đã sao chép mã" : "Sao chép mã phòng"}
              </button>
              <div className="zoom-invite-divider"><span>hoặc mời qua email</span></div>
              <label className="zoom-invite-email">
                <span>Email người nhận</span>
                <div className="zoom-field">
                  <Icon name="mail" size={15}/>
                  <input
                    type="email"
                    value={inviteEmail}
                    onChange={(event) => setInviteEmail(event.target.value)}
                    onKeyDown={(event) => event.key === "Enter" && void inviteByEmail()}
                    placeholder="name@example.com"
                  />
                </div>
              </label>
              <button type="button" className="zoom-primary zoom-invite-email-button" onClick={() => void inviteByEmail()}>
                <Icon name="mail" size={15}/> Gửi email mời
              </button>
            </div>
          </section>
        </div>
      )}

      <div className="zoom-body">
        <div className="zoom-video-area">
          {mediaError && <div className="zoom-media-banner">{mediaError}</div>}
          <div
            className="zoom-grid"
            style={{
              gridTemplateColumns: `repeat(${Math.min(gridCount || 1, 3)}, 1fr)`,
              gridTemplateRows: "1fr",
            }}
          >
            <div className={`zoom-tile ${!isMuted ? "zoom-tile-active" : ""}`}>
              {localStream && (
                <video
                  ref={localVideoRef}
                  className="zoom-local-video"
                  autoPlay
                  muted
                  playsInline
                  style={{ opacity: isCamOff ? 0 : 1 }}
                />
              )}
              {(isCamOff || !localStream) && (
                <div className="zoom-tile-inner">
                  <div className="zoom-avatar" style={{ width: 80, height: 80, fontSize: 28, background: "linear-gradient(145deg, var(--primary), var(--primary-2))" }}>
                    {initials(me?.full_name || user?.full_name || "Bạn")}
                  </div>
                  <small style={{ position: "absolute", bottom: 36, color: "var(--muted)" }}>
                    {isCamOff ? "Camera tắt" : "Đang mở camera..."}
                  </small>
                </div>
              )}
              <div className="zoom-name-tag">{me?.full_name || user?.full_name || "Bạn"} (Bạn){isHost ? " · Host" : ""}</div>
              {isMuted && <div className="zoom-mute-badge"><Icon name="mic-off" size={14}/></div>}
            </div>

            {othersInCall.map((p) => {
              const stream = remoteStreams[String(p.user_id)];
              const camOff = Boolean(p.is_camera_off);
              const connecting = !stream && !camOff;
              return (
                <div key={p.user_id} className="zoom-tile">
                  <RemoteMedia stream={stream} camOff={camOff} />
                  {(camOff || !stream) && (
                    <div className="zoom-tile-inner">
                      <div className="zoom-avatar" style={{ width: 72, height: 72, fontSize: 24, background: p.is_host ? "var(--success)" : "linear-gradient(145deg, var(--primary), var(--primary-2))" }}>
                        {initials(p.full_name)}
                      </div>
                      <small style={{ position: "absolute", bottom: 36, color: "var(--muted)" }}>
                        {camOff ? "Camera tắt" : connecting ? "Đang kết nối..." : ""}
                      </small>
                    </div>
                  )}
                  <div className="zoom-name-tag">{p.full_name}{p.is_host ? " · Host" : ""}</div>
                  {p.is_muted && <div className="zoom-mute-badge"><Icon name="mic-off" size={14}/></div>}
                </div>
              );
            })}
          </div>
        </div>

        {chatOpen && (
          <aside className="zoom-chat">
            <div className="zoom-chat-head">
              <span>Tin nhắn</span>
              <button type="button" className="zoom-icon-btn" onClick={() => setChatOpen(false)}><Icon name="close" size={16}/></button>
            </div>
            <div className="zoom-chat-body">
              {meeting.messages.map((msg) => {
                const mine = msg.sender_id === user?.id;
                return (
                  <div key={msg.id} className={`zoom-msg ${mine ? "zoom-msg-me" : "zoom-msg-other"}`}>
                    {!mine && <span className="zoom-msg-sender">{msg.sender_name}</span>}
                    <div className="zoom-bubble">{msg.content}</div>
                    <span className="zoom-msg-time">{new Date(msg.created_at).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })}</span>
                  </div>
                );
              })}
              <div ref={chatEndRef}/>
            </div>
            <div className="zoom-chat-foot">
              <div className="zoom-chat-input">
                <input value={chatInput} onChange={(e) => setChatInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void handleSendChat()} placeholder="Nhập tin nhắn..."/>
                <button type="button" className={`zoom-send ${chatInput.trim() ? "zoom-send-ready" : ""}`} onClick={() => void handleSendChat()}>
                  <Icon name="send" size={14}/>
                </button>
              </div>
            </div>
          </aside>
        )}

        {liveCaptionPolicy.showLiveTranscript && transcriptOpen && meeting && (
          <aside className="zoom-transcript-aside">
            <LiveTranscriptPanel meetingId={meeting.id} token={authStore.getToken()} />
          </aside>
        )}
      </div>

      <div className="zoom-controls">
        {showMembers && (
          <div className="zoom-popup">
            <div className="zoom-popup-head">
              <span>Thành viên ({activeParticipants.length})</span>
              <button type="button" className="zoom-icon-btn" onClick={() => setShowMembers(false)}><Icon name="close" size={16}/></button>
            </div>
            <div style={{ maxHeight: 260, overflow: "auto", padding: "8px 0" }}>
              {activeParticipants.map((p) => {
                const inCall = p.user_id === user?.id || inCallIds.has(String(p.user_id));
                return (
                  <div key={p.user_id} className="zoom-member-row">
                    <div className="zoom-avatar" style={{ width: 32, height: 32, fontSize: 12, background: p.is_host ? "var(--success)" : "var(--primary)", flexShrink: 0 }}>{initials(p.full_name)}</div>
                    <span style={{ flex: 1, minWidth: 0 }}>
                      <b style={{ display: "block", fontSize: 13, color: "var(--text)" }}>{p.full_name}{p.user_id === user?.id ? " (Bạn)" : ""}</b>
                      <small style={{ color: inCall ? "var(--muted)" : "#d97706" }}>
                        {inCall ? p.email : "Đang chờ vào phòng…"}
                      </small>
                    </span>
                    <span style={{ display: "flex", gap: 6, color: "#F23D4C" }}>
                      {inCall && p.is_muted && <Icon name="mic-off" size={13}/>}
                      {inCall && p.is_camera_off && <Icon name="video-off" size={13}/>}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <button type="button" className={`zoom-ctrl ${isMuted ? "zoom-ctrl-active" : ""}`} onClick={() => void toggleMute()}>
          <span className="zoom-ctrl-pad">{isMuted ? <Icon name="mic-off" size={18}/> : <Icon name="mic" size={18}/>}</span>
          <span>{isMuted ? "Bật mic" : "Tắt mic"}</span>
        </button>
        <button type="button" className={`zoom-ctrl ${isCamOff ? "zoom-ctrl-active" : ""}`} onClick={() => void toggleCam()}>
          <span className="zoom-ctrl-pad">{isCamOff ? <Icon name="video-off" size={18}/> : <Icon name="video" size={18}/>}</span>
          <span>{isCamOff ? "Bật cam" : "Tắt cam"}</span>
        </button>
        <button type="button" className={`zoom-ctrl ${isSharing ? "zoom-ctrl-green" : ""}`} onClick={() => setIsSharing((v) => !v)}>
          <span className="zoom-ctrl-pad">{isSharing ? <Icon name="monitor-off" size={18}/> : <Icon name="monitor" size={18}/>}</span>
          <span>Chia sẻ</span>
        </button>
        <div className="zoom-sep"/>
        <button type="button" className={`zoom-ctrl ${chatOpen ? "zoom-ctrl-blue" : ""}`} onClick={() => { setChatOpen((v) => !v); setShowMembers(false); }}>
          <span className="zoom-ctrl-pad"><Icon name="chat" size={18}/></span>
          <span>Chat</span>
        </button>
        {liveCaptionPolicy.showLiveTranscript && (
          <button type="button" className={`zoom-ctrl ${transcriptOpen ? "zoom-ctrl-blue" : ""}`} onClick={() => setTranscriptOpen((v) => !v)}>
            <span className="zoom-ctrl-pad"><Icon name="files" size={18}/></span>
            <span>Transcript</span>
          </button>
        )}
        <button type="button" className={`zoom-ctrl ${showMembers ? "zoom-ctrl-blue" : ""}`} onClick={() => setShowMembers((v) => !v)}>
          <span className="zoom-ctrl-pad"><Icon name="users" size={18}/></span>
          <span>Thành viên</span>
        </button>
        <div className="zoom-sep"/>
        {isHost ? (
          <button type="button" className="zoom-ctrl zoom-ctrl-danger" onClick={() => void handleEndMeeting()}>
            <span className="zoom-ctrl-pad"><Icon name="phone-off" size={20}/></span>
            <span>Kết thúc</span>
          </button>
        ) : (
          <button type="button" className="zoom-ctrl zoom-ctrl-danger" onClick={() => void handleLeave()}>
            <span className="zoom-ctrl-pad"><Icon name="phone-off" size={20}/></span>
            <span>Rời phòng</span>
          </button>
        )}
      </div>
    </div>
  );
}
