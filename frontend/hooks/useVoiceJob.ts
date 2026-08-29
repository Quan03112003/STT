"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

import {
  ApiError,
  api,
} from "@/lib/api";

import type {
  AudioJob,
  JobSummary,
  JobTranscript,
} from "@/types/voice";


/**
 * Khoảng cách giữa 2 lần hỏi trạng thái.
 *
 * STT một file 40 phút mất vài phút, tóm tắt còn lâu hơn (4 agent × nhiều lô LLM).
 * Poll dày hơn nữa chỉ tạo request rác chứ không làm việc xử lý nhanh lên; 2 giây đủ
 * để thanh tiến trình nhìn vẫn "sống".
 */
const POLL_MS = 2000;


export function useVoiceJob() {
  const [job, setJob] = useState<AudioJob | null>(null);
  const [transcript, setTranscript] = useState<JobTranscript | null>(null);
  const [summary, setSummary] = useState<JobSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  /** Đang chờ request POST trả về — khác với `job.status === "processing"`. */
  const [starting, setStarting] = useState(false);
  const [canceling, setCanceling] = useState(false);

  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  /**
   * Tăng lên mỗi lần đổi job / unmount. Vòng poll cũ so số này với số hiện tại,
   * lệch thì tự dừng — nếu không, chọn file B trong lúc file A đang poll sẽ khiến
   * kết quả của A ghi đè lên màn hình của B.
   */
  const phienRef = useRef(0);

  const dungPoll = useCallback(() => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  // Dọn timer khi rời màn — thiếu bước này thì React cảnh báo set state
  // trên component đã unmount, và request vẫn chạy ngầm mãi.
  useEffect(() => {
    return () => {
      phienRef.current += 1;
      dungPoll();
    };
  }, [dungPoll]);


  /**
   * `phien` PHẢI kiểm tra lại NGAY TRƯỚC MỖI setState, không phải một lần ở đầu hàm.
   *
   * Lỗi thật đã xảy ra: bấm job A (có tóm tắt) → bắt đầu tải tóm tắt A qua mạng → chưa
   * xong thì bấm sang job B (chưa có gì) → state bị xoá đúng lúc đó → nhưng request tải
   * tóm tắt A đã bay ra mạng từ trước, resolve TRỄ, rồi setSummary(tóm tắt A) đè lên state
   * vừa xoá — kết quả: màn hình hiện đúng tiêu đề job B nhưng tóm tắt của job A.
   *
   * Kiểm tra `phien` một lần trước khi gọi `napKetQua` (như bản cũ) không đủ, vì bản thân
   * hai lệnh `await` bên trong mới là chỗ có độ trễ thật; giữa hai lệnh đó `phien` có thể
   * đã đổi.
   */
  const napKetQua = useCallback(
    async (moi: AudioJob, phien: number) => {
      if (moi.has_transcript) {
        const tr = await api.getVoiceTranscript(moi.id);
        if (phien !== phienRef.current) return;
        setTranscript(tr);
      }

      if (moi.has_summary) {
        const tt = await api.getVoiceSummary(moi.id);
        if (phien !== phienRef.current) return;
        setSummary(tt);
      }
    },
    [],
  );


  /** Hỏi lại trạng thái tới khi backend chạy xong, rồi nạp transcript/tóm tắt mới. */
  const poll = useCallback(
    (jobId: string, phien: number) => {
      timerRef.current = setTimeout(async () => {
        if (phien !== phienRef.current) return;

        try {
          const moi = await api.getVoiceJob(jobId);
          if (phien !== phienRef.current) return;

          setJob(moi);

          if (moi.status === "processing") {
            poll(jobId, phien);
            return;
          }

          if (moi.status === "error") {
            setError(moi.error_message ?? "Xử lý thất bại");
            setErrorCode(null);
          }

          await napKetQua(moi, phien);
        } catch (err) {
          if (phien !== phienRef.current) return;
          setError(err instanceof ApiError ? err.message : "Mất kết nối tới máy chủ");
          setErrorCode(err instanceof ApiError ? err.code : null);
        }
      }, POLL_MS);
    },
    [napKetQua],
  );


  /** Mở một job: nạp trạng thái + kết quả đã có, và bắt poll tiếp nếu nó đang chạy dở. */
  const select = useCallback(
    async (moi: AudioJob) => {
      phienRef.current += 1;
      const phien = phienRef.current;

      dungPoll();
      setJob(moi);
      setTranscript(null);
      setSummary(null);
      setError(moi.status === "error" ? moi.error_message : null);
      setErrorCode(null);

      try {
        await napKetQua(moi, phien);
      } catch (err) {
        if (phien !== phienRef.current) return;
        setError(err instanceof ApiError ? err.message : "Không tải được kết quả");
        setErrorCode(err instanceof ApiError ? err.code : null);
      }

      // Người dùng có thể F5 giữa chừng, hoặc bấm chạy ở tab khác.
      if (moi.status === "processing" && phien === phienRef.current) {
        poll(moi.id, phien);
      }
    },
    [dungPoll, napKetQua, poll],
  );


  const chay = useCallback(
    async (
      jobId: string,
      dat: (id: string) => Promise<AudioJob>,
    ) => {
      setStarting(true);
      setError(null);
      setErrorCode(null);

      try {
        const dangCho = await dat(jobId);

        phienRef.current += 1;
        const phien = phienRef.current;

        // Backend mới nhận lệnh, chưa kịp đổi sang "processing" — hiện tạm để nút
        // khoá lại ngay, giá trị thật sẽ đến ở lần poll đầu tiên.
        setJob({
          ...dangCho,
          status: "processing",
          progress_stage: "đang khởi động",
          progress_stt: null,
          progress_diarize: null,
        });
        poll(jobId, phien);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Không gửi được yêu cầu");
        setErrorCode(err instanceof ApiError ? err.code : null);
      } finally {
        setStarting(false);
      }
    },
    [poll],
  );


  const runTranscribe = useCallback(
    (jobId: string, numSpeakers?: number | null, hotwords?: string | null) =>
      chay(
        jobId,
        (id) => api.startTranscribe(id, numSpeakers, hotwords),
      ),
    [chay],
  );


  const runSummarize = useCallback(
    (jobId: string) => chay(jobId, api.startSummarize),
    [chay],
  );

  const cancelActiveOperation = useCallback(async () => {
    const current = job;
    const operation = current?.active_operation;
    if (!current || !operation || !["queued", "running", "cancel_requested"].includes(operation.status)) {
      return;
    }
    setCanceling(true);
    setError(null);
    try {
      await api.cancelVoiceOperation(current.id, operation.run_id);
      phienRef.current += 1;
      const phien = phienRef.current;
      dungPoll();
      const refreshed = await api.getVoiceJob(current.id);
      if (phien !== phienRef.current) return;
      setJob(refreshed);
      await napKetQua(refreshed, phien);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Không huỷ được tiến trình");
      setErrorCode(err instanceof ApiError ? err.code : null);
    } finally {
      setCanceling(false);
    }
  }, [dungPoll, job, napKetQua]);

  const refreshSpeakerSuggestions = useCallback(async (jobId: string) => {
    const phien = phienRef.current;
    const refreshed = await api.refreshVoiceSpeakerSuggestions(jobId);
    if (phien === phienRef.current) setTranscript(refreshed);
  }, []);


  const reset = useCallback(() => {
    phienRef.current += 1;
    dungPoll();
    setJob(null);
    setTranscript(null);
    setSummary(null);
    setError(null);
    setErrorCode(null);
  }, [dungPoll]);


  return {
    job,
    transcript,
    summary,
    error,
    errorCode,
    starting,
    canceling,
    busy: starting || job?.status === "processing" || ["queued", "running", "cancel_requested"].includes(job?.active_operation?.status ?? ""),
    select,
    runTranscribe,
    runSummarize,
    cancelActiveOperation,
    refreshSpeakerSuggestions,
    reset,
  };
}
