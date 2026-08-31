"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import type { ChangeEvent } from "react";
import { buocTienDo, soHienThi } from "@/lib/tienDoMuot";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Modal } from "@/components/ui/Modal";
import { FileJobChat } from "@/components/voice/FileJobChat";
import { MeetingSourcePanel } from "@/components/voice/MeetingSourcePanel";
import { TranscriptEditor } from "@/components/voice/TranscriptEditor";
import { api, ApiError } from "@/lib/api";
import { tuAudioJob, tuMeeting } from "@/lib/sidebarItems";
import { SourceSelectionState, sameSelection } from "@/lib/sourceSelection";
import { useVoiceJob } from "@/hooks/useVoiceJob";

import type { AudioJob } from "@/types/voice";
import type { ContractTemplate } from "@/types/contract";
import type { MeetingSummary } from "@/types/meeting";
import type { ActiveSource } from "@/types/workspace";


/* =========================================================
   PROGRESS BAR
========================================================= */

function ThanhTienDo({
  nhan,
  phanTram,
}: {
  nhan: string;
  phanTram: number | null;
}) {
  // Số đang hiển thị, bò dần về `phanTram` thay vì nhảy một phát. Xem `lib/tienDoMuot.ts`
  // để biết vì sao: đo thật trên production, một file 73 giây chỉ đổi số ĐÚNG 2 LẦN
  // (diarization: 1 -> 100), nên thanh đứng im rồi nhảy cóc.
  const [soMuot, setSoMuot] = useState(phanTram ?? 0);
  const soMuotRef = useRef(soMuot);
  soMuotRef.current = soMuot;

  useEffect(() => {
    if (phanTram === null || phanTram === undefined) return;

    // Tôn trọng người tắt hiệu ứng chuyển động trong hệ điều hành: nhảy thẳng, không bò.
    const itChuyenDong = typeof window !== "undefined"
      && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (itChuyenDong || phanTram <= soMuotRef.current) {
      setSoMuot(phanTram);
      return;
    }

    let khung = 0;
    const chay = () => {
      const tiep = buocTienDo(soMuotRef.current, phanTram);
      setSoMuot(tiep);
      if (tiep < phanTram) khung = requestAnimationFrame(chay);
    };
    khung = requestAnimationFrame(chay);
    return () => cancelAnimationFrame(khung);
  }, [phanTram]);

  if (
    phanTram === null
    || phanTram === undefined
  ) {
    return null;
  }

  // `xong` bám số THẬT của server, không bám số đang bò: thanh còn đang chạy tới 100 mà
  // đã hiện "Xong" thì sai, còn ngược lại người dùng phải chờ hiệu ứng mới thấy chữ Xong.
  const xong = phanTram >= 100;
  const chuaCoSo = phanTram <= 0;
  const soHien = soHienThi(soMuot);

  return (
    <div style={{ marginTop: 10 }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 12,
          marginBottom: 4,
          color: "var(--text-muted, #6b7280)",
        }}
      >
        <span>
          {nhan}

          {chuaCoSo && (
            <span
              className="voice-ai-progress-dots"
              aria-hidden="true"
            >
              <span />
              <span />
              <span />
            </span>
          )}
        </span>

        <b>
          {xong
            ? "Xong"
            : chuaCoSo
              ? "đang phân tích..."
              : `${soHien}%`}
        </b>
      </div>

      <div
        role="progressbar"
        aria-label={nhan}
        aria-valuenow={
          chuaCoSo
            ? undefined
            : soHien
        }
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuetext={
          chuaCoSo
            ? "Đang phân tích, chưa có số cụ thể"
            : undefined
        }
        style={{
          height: 6,
          borderRadius: 999,
          background:
            "var(--border, #e5e7eb)",
          overflow: "hidden",
        }}
      >
        <span
          className={
            chuaCoSo
              ? "voice-ai-progress-indeterminate"
              : undefined
          }
          style={{
            display: "block",
            height: "100%",

            // Bám số ĐANG BÒ, không bám số thật: có vậy vạch mới trượt cùng nhịp với
            // con số bên trên, thay vì vạch nhảy trước còn số bò theo sau.
            width: chuaCoSo
              ? "30%"
              : `${soMuot.toFixed(2)}%`,

            borderRadius: 999,

            background: xong
              ? "var(--success, #16a34a)"
              : "var(--primary, #6d5efc)",

            transition: chuaCoSo
              ? undefined
              : "width .4s ease",
          }}
        />
      </div>
    </div>
  );
}


/* =========================================================
   TIME FORMAT
========================================================= */

function mmss(ms: number) {
  const total =
    Math.floor(ms / 1000);

  const h =
    Math.floor(total / 3600);

  const m =
    Math.floor(
      (total % 3600) / 60,
    );

  const s =
    total % 60;

  const mm =
    String(m).padStart(
      2,
      "0",
    );

  const ss =
    String(s).padStart(
      2,
      "0",
    );

  return h
    ? `${h}:${mm}:${ss}`
    : `${mm}:${ss}`;
}


/* =========================================================
   STATUS LABEL
========================================================= */

const NHAN_TRANG_THAI:
Record<AudioJob["status"], string> = {
  pending: "Chờ xử lý",
  processing: "Đang xử lý",
  done: "Hoàn tất",
  error: "Lỗi",
};


/* =========================================================
   PROPS
========================================================= */

type Props = {
  reloadKey?: number;

  /*
   * Job vừa upload ok.
   * Có thể dùng sau này để auto select.
   */
  initialJobId?: string;

  /*
   * Báo job hiện tại lên VoiceWorkspace
   * để cập nhật progress guide.
   */
  onJobChange?: (
    job: AudioJob | null,
  ) => void;
};


/* =========================================================
   COMPONENT
========================================================= */

export function VoiceAiPanel({
  reloadKey = 0,
  initialJobId,
  onJobChange,
}: Props) {

  const router = useRouter();


  /* =======================================================
     FILE LIST
  ======================================================= */

  const [
    jobs,
    setJobs,
  ] = useState<AudioJob[]>([]);

  const [
    meetings,
    setMeetings,
  ] = useState<MeetingSummary[]>([]);

  const [
    active,
    setActive,
  ] = useState<ActiveSource | null>(null);

  // The identity is synchronous so an in-flight refresh always sees the latest user click.
  const selectionStateRef = useRef<SourceSelectionState | null>(null);
  if (selectionStateRef.current === null) {
    selectionStateRef.current = new SourceSelectionState();
  }
  const activeRef = useRef<ActiveSource | null>(null);

  const setCanonicalActive = useCallback((next: ActiveSource | null) => {
    activeRef.current = next;
    setActive(next);
  }, []);

  const [
    loading,
    setLoading,
  ] = useState(true);

  const [
    listError,
    setListError,
  ] = useState<string | null>(
    null,
  );

  const [
    meetingListError,
    setMeetingListError,
  ] = useState<string | null>(null);

  /** Chuỗi rỗng = null (tự nhận dạng). Chỉ gửi số khi user nhập 1–20. */
  const [
    numSpeakersInput,
    setNumSpeakersInput,
  ] = useState("");

  /**
   * "Tạo tài liệu từ mẫu" — mẫu .docx vừa upload/đang được parse cho job hiện tại.
   * null = chưa upload mẫu nào ở phiên này.
   */
  const [
    contractTemplate,
    setContractTemplate,
  ] = useState<ContractTemplate | null>(null);

  const [
    dangTaiMau,
    setDangTaiMau,
  ] = useState(false);

  const [
    dangTaiMauChuan,
    setDangTaiMauChuan,
  ] = useState(false);

  const [
    dangDungMauCoSan,
    setDangDungMauCoSan,
  ] = useState(false);

  const [
    dangDienTuDong,
    setDangDienTuDong,
  ] = useState(false);

  const [
    loiHopDong,
    setLoiHopDong,
  ] = useState<string | null>(null);

  const [
    hotwordsInput,
    setHotwordsInput,
  ] = useState("");


  /* =======================================================
     CURRENT JOB
  ======================================================= */

  const {
    job,
    transcript,
    summary,
    error,
    errorCode,
    busy,
    canceling,
    select,
    runTranscribe,
    runSummarize,
    cancelActiveOperation,
    refreshSpeakerSuggestions,
    reset,
  } = useVoiceJob();

  const [cancelDialogOpen, setCancelDialogOpen] = useState(false);


  /* =======================================================
     UI STATE
  ======================================================= */

  const [
    dangSuaTranscript,
    setDangSuaTranscript,
  ] = useState(false);

  const [
    deletingId,
    setDeletingId,
  ] = useState<string | null>(
    null,
  );

  /* Danh sách file có thể thu gọn độc lập ở chế độ bình thường. */
  const [
    fileSidebarCollapsed,
    setFileSidebarCollapsed,
  ] = useState(false);

  /* Chat chỉ xuất hiện khi người dùng bấm icon chatbot. */
  const [
    chatOpen,
    setChatOpen,
  ] = useState(false);


  /*
   * false: hiển thị danh sách file.
   * true: chỉ ẩn hoàn toàn danh sách file để tăng không gian.
   *
   * Lưu ý: trạng thái này KHÔNG thay đổi phần xử lý,
   * transcript, summary hay chatbot.
   */
  const [
    moRongKetQua,
    setMoRongKetQua,
  ] = useState(false);


  /* =======================================================
     FILE SIDEBAR STATE
  ======================================================= */

  useEffect(() => {
    try {
      setFileSidebarCollapsed(
        window.localStorage.getItem("vinavoice-file-sidebar-collapsed") === "true",
      );
    } catch {
      // localStorage không khả dụng cũng không ảnh hưởng chức năng chính.
    }
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        "vinavoice-file-sidebar-collapsed",
        String(fileSidebarCollapsed),
      );
    } catch {
      // Bỏ qua lỗi localStorage.
    }
  }, [fileSidebarCollapsed]);


  /* =======================================================
     DELETE FILE
  ======================================================= */

  const xoaFile = useCallback(
    async (item: AudioJob) => {
      if (deletingId) return;

      const dongY =
        window.confirm(
          `Xóa file “${item.title}”?\n\n${
            item.status === "processing"
              ? "Tiến trình đang chạy sẽ bị dừng.\n"
              : ""
          }Transcript và bản tóm tắt liên quan cũng sẽ bị xóa.`,
        );

      if (!dongY) return;

      setDeletingId(
        item.id,
      );

      setListError(
        null,
      );

      try {
        await api.deleteVoiceJob(
          item.id,
        );

        const remainingJobs = jobs.filter((candidate) => candidate.id !== item.id);
        const deletedSelection = { kind: "audio_job" as const, id: item.id };
        const wasSelected = sameSelection(
          selectionStateRef.current!.current,
          deletedSelection,
        );
        const fallback = selectionStateRef.current!.delete(
          deletedSelection,
          remainingJobs.map((candidate) => candidate.id),
          meetings.map((meeting) => meeting.id),
        );

        if (wasSelected) {
          reset();
          setCanonicalActive(null);

          setDangSuaTranscript(
            false,
          );

          setChatOpen(false);
          setMoRongKetQua(false);

          if (fallback?.kind === "audio_job") {
            const nextJob = remainingJobs.find((candidate) => candidate.id === fallback.id);
            if (nextJob) {
              setCanonicalActive({ kind: "audio_job", job: nextJob });
              await select(nextJob);
            }
          } else if (fallback?.kind === "meeting") {
            const nextMeeting = meetings.find((meeting) => meeting.id === fallback.id);
            if (nextMeeting) {
              setCanonicalActive({ kind: "meeting", meeting: nextMeeting });
            }
          }
        }

        setJobs(remainingJobs);
      } catch (err) {
        setListError(
          err instanceof Error
            ? err.message
            : "Không xóa được file",
        );
      } finally {
        setDeletingId(
          null,
        );
      }
    },
    [
      deletingId,
      jobs,
      meetings,
      reset,
      select,
      setCanonicalActive,
    ],
  );


  /* =======================================================
     LOAD FILE LIST
  ======================================================= */

  const chonAudio = useCallback(
    async (item: AudioJob) => {
      selectionStateRef.current!.select({ kind: "audio_job", id: item.id });
      setCanonicalActive({ kind: "audio_job", job: item });
      await select(item);
    },
    [select, setCanonicalActive],
  );

  const chonMeeting = useCallback(
    (meeting: MeetingSummary) => {
      selectionStateRef.current!.select({ kind: "meeting", id: meeting.id });
      reset();
      setDangSuaTranscript(false);
      setChatOpen(false);
      setMoRongKetQua(false);
      setCanonicalActive({ kind: "meeting", meeting });
    },
    [reset, setCanonicalActive],
  );

  const napDanhSach =
    useCallback(
      async () => {
        const refreshVersion = selectionStateRef.current!.beginRefresh();
        setLoading(true);

        const [audioResult, meetingResult] = await Promise.allSettled([
          api.listVoiceJobs(),
          api.listMeetings({ recordings_only: true }),
        ]);

        if (!selectionStateRef.current!.isCurrentRefresh(refreshVersion)) {
          return;
        }

        const nextJobs = audioResult.status === "fulfilled" ? audioResult.value : null;
        const nextMeetings = meetingResult.status === "fulfilled" ? meetingResult.value : null;

        if (nextJobs) {
          setJobs(nextJobs);
          setListError(null);
        } else {
          setListError("Không tải được danh sách file");
        }

        if (nextMeetings) {
          setMeetings(nextMeetings);
          setMeetingListError(null);
        } else {
          setMeetingListError("Không tải được danh sách cuộc họp");
        }

        const selected = selectionStateRef.current!.applyRefresh(
          refreshVersion,
          {
            audioJobIds: nextJobs?.map((item) => item.id) ?? null,
            meetingIds: nextMeetings?.map((meeting) => meeting.id) ?? null,
          },
          initialJobId,
        );

        const currentIdentity = activeRef.current
          ? activeRef.current.kind === "audio_job"
            ? { kind: "audio_job" as const, id: activeRef.current.job.id }
            : { kind: "meeting" as const, id: activeRef.current.meeting.id }
          : null;

        if (selected?.kind === "audio_job") {
          const selectedJob = nextJobs?.find((item) => item.id === selected.id);
          if (selectedJob) {
            if (sameSelection(currentIdentity, selected)) {
              setCanonicalActive({ kind: "audio_job", job: selectedJob });
            } else {
              await chonAudio(selectedJob);
            }
          }
        } else if (selected?.kind === "meeting") {
          const selectedMeeting = nextMeetings?.find((meeting) => meeting.id === selected.id);
          if (selectedMeeting) {
            if (sameSelection(currentIdentity, selected)) {
              setCanonicalActive({ kind: "meeting", meeting: selectedMeeting });
            } else {
              chonMeeting(selectedMeeting);
            }
          }
        } else if (!selected) {
          reset();
          setCanonicalActive(null);
        }

        setLoading(false);
      },
      [
        chonAudio,
        chonMeeting,
        initialJobId,
        reset,
        setCanonicalActive,
      ],
    );


  /* =======================================================
     EFFECTS
  ======================================================= */

  useEffect(() => {
    void napDanhSach();
  }, [
    napDanhSach,
    reloadKey,
  ]);


  useEffect(() => {
    if (
      job
      && job.status
      !== "processing"
    ) {
      void napDanhSach();
    }

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    job?.status,
    job?.id,
  ]);


  useEffect(() => {
    onJobChange?.(
      job ?? null,
    );
  }, [
    job,
    onJobChange,
  ]);


  useEffect(() => {
    setHotwordsInput(job?.stt_hotwords ?? "");
  }, [job?.id, job?.stt_hotwords]);

  useEffect(() => {
    setChatOpen(false);
  }, [job?.id]);

  /*
   * Đổi sang file khác -> mẫu .docx vừa upload cho file cũ không còn liên quan
   * (mẫu gắn với 1 lượt điền, không gắn với job) -> xoá để tránh hiểu nhầm.
   */
  useEffect(
    function xoaMauKhiDoiJob() {
      setContractTemplate(null);
      setLoiHopDong(null);
    },
    [job?.id],
  );


  /*
   * Poll trạng thái mẫu .docx trong lúc backend đang parse (RQ job
   * `parse_template_job`) — dừng khi đã "parsed"/"failed".
   */
  useEffect(
    function theoDoiTrangThaiMau() {
      if (
        !contractTemplate
        || contractTemplate.status !== "uploaded"
      ) {
        return undefined;
      }

      const templateId = contractTemplate.id;

      async function kiemTraLaiTrangThai() {
        try {
          const capNhat = await api.getContractTemplate(templateId);
          setContractTemplate(capNhat);
        } catch {
          // bỏ qua lỗi tạm thời của 1 lần poll — lần sau sẽ thử lại
        }
      }

      const timer = setInterval(function tick() {
        void kiemTraLaiTrangThai();
      }, 2000);

      return function dungPoll() {
        clearInterval(timer);
      };
    },
    [contractTemplate],
  );


  async function handleStartTranscribe() {
    if (!job) {
      return;
    }

    const raw = numSpeakersInput.trim();
    let n: number | null = null;

    if (raw !== "") {
      const parsed = Number.parseInt(raw, 10);

      if (
        !Number.isFinite(parsed)
        || parsed < 1
        || parsed > 20
      ) {
        window.alert(
          "Số người nói phải từ 1 đến 20, hoặc để trống.",
        );
        return;
      }

      n = parsed;
    }

    void runTranscribe(job.id, n, hotwordsInput);
  }

  async function handleUploadMauDocx(file: File) {
    setLoiHopDong(null);
    setDangTaiMau(true);

    try {
      const created = await api.uploadContractTemplate(file);
      setContractTemplate(created);
    } catch (loi) {
      setLoiHopDong(
        loi instanceof ApiError
          ? loi.message
          : "Không tải lên được mẫu .docx này.",
      );
    } finally {
      setDangTaiMau(false);
    }
  }

  function handleChonMauDocx(
    event: ChangeEvent<HTMLInputElement>,
  ) {
    const file = event.target.files?.[0];
    const inputEl = event.target;

    if (file) {
      void handleUploadMauDocx(file).finally(function resetInput() {
        inputEl.value = "";
      });
    }
  }

  /** Dùng THẲNG mẫu biên bản có sẵn của hệ thống.
   *
   * Trước đây chỗ này chỉ tải file về máy, rồi người dùng phải tự tìm nó trong thư mục
   * Downloads và tải ngược lên — ba thao tác cho một việc mà máy tự làm được. Backend
   * đưa file đóng gói sẵn qua đúng đường của bản tải lên, nên `contractTemplate` trả về
   * giống hệt và mọi bước sau (chờ phân tích, điền, xuất) không đổi một dòng nào. */
  async function handleDungMauCoSan() {
    setLoiHopDong(null);
    setDangDungMauCoSan(true);

    try {
      setContractTemplate(await api.useStarterMinutesTemplate());
    } catch (loi) {
      setLoiHopDong(
        loi instanceof ApiError
          ? loi.message
          : "Không dùng được mẫu biên bản có sẵn.",
      );
    } finally {
      setDangDungMauCoSan(false);
    }
  }

  /** Tải mẫu biên bản .docx CHUẨN về máy người dùng — đã cắm sẵn đúng bộ từ khoá
   * MinutesFieldResolver nhận ra, để họ không phải tự gõ {{ten_bien}} vào Word. */
  async function handleTaiMauChuan() {
    setLoiHopDong(null);
    setDangTaiMauChuan(true);

    try {
      const blob = await api.downloadStarterMinutesTemplate();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "mau_bien_ban_chuan.docx";
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (loi) {
      setLoiHopDong(
        loi instanceof ApiError
          ? loi.message
          : "Không tải được mẫu biên bản chuẩn.",
      );
    } finally {
      setDangTaiMauChuan(false);
    }
  }

  async function handleDienTuDong() {
    if (!job || !contractTemplate) {
      return;
    }

    setLoiHopDong(null);
    setDangDienTuDong(true);

    try {
      const filled = await api.createContractFill({
        template_id: contractTemplate.id,
        source_type: "audio_job",
        source_id: job.id,
      });

      router.push(
        `/dashboard/contracts?filledId=${filled.id}`,
      );
    } catch (loi) {
      setLoiHopDong(
        loi instanceof ApiError
          ? loi.message
          : "Không tạo được tài liệu điền tự động.",
      );
      setDangDienTuDong(false);
    }
  }


  /*
   * Số đoạn máy nghe không rõ — THUẦN CẢNH BÁO.
   *
   * Không được đưa biến này vào điều kiện `disabled` của nút "Tóm tắt bằng AI". Soát lại là
   * bước tự chọn giúp tăng độ chính xác; người dùng có quyền chấp nhận transcript chưa hoàn
   * hảo và tóm tắt ngay. Backend cũng đã bỏ cổng chặn tương ứng.
   */
  const soDoanCanXemLai = (transcript?.segments ?? []).filter(
    function laDoanCanXemLai(s) {
      return s.needs_review;
    },
  ).length;



  /* =======================================================
     STEP STATUS
  ======================================================= */

  const step1Done =
    Boolean(job);

  const step2Done =
    Boolean(
      job?.has_transcript,
    );

  const step3Done =
    Boolean(
      job?.has_summary,
    );

  const hasResults =
    Boolean(
      (transcript
        && transcript.segments.length
        > 0)
      || summary,
    );

  const audioSidebarItems = jobs.map((audioJob) => ({
    item: tuAudioJob(audioJob),
    source: audioJob,
  }));
  const meetingSidebarItems = meetings.map((meeting) => ({
    item: tuMeeting(meeting),
    source: meeting,
  }));


  /* =======================================================
     RENDER
  ======================================================= */

  return (
    <section
      className={
        `voice-ai voice-ai-v2 ${
          moRongKetQua
            ? "voice-ai-workspace-expanded"
            : ""
        } ${
          fileSidebarCollapsed && !moRongKetQua
            ? "voice-file-sidebar-collapsed"
            : ""
        }`
      }
    >

      {/* ===================================================
          FILE LIST
      =================================================== */}

      {!moRongKetQua && (
        <aside
          className={`panel voice-ai-list voice-library ${
            fileSidebarCollapsed ? "collapsed" : ""
          }`}
        >
          {fileSidebarCollapsed ? (
            <div className="voice-library-collapsed">
              <button
                type="button"
                className="voice-library-expand-button"
                onClick={() => setFileSidebarCollapsed(false)}
                title="Mở danh sách file"
                aria-label="Mở danh sách file"
              >
                <Icon name="arrow-right" size={18} />
              </button>

              <div className="voice-library-collapsed-icon" title="File đã tải lên">
                <Icon name="audio" size={19} />
              </div>

              <span className="voice-library-collapsed-count">{jobs.length + meetings.length}</span>

              {active && (
                <button
                  type="button"
                  className="voice-library-current-file"
                  title={active.kind === "audio_job" ? active.job.title : active.meeting.title}
                  onClick={() => setFileSidebarCollapsed(false)}
                >
                  <Icon name="files" size={17} />
                </button>
              )}
            </div>
          ) : (
            <>
              <div className="voice-library-header">
                <div>
                  <span className="eyebrow">NGUỒN DỮ LIỆU</span>
                  <h3>Chọn nội dung để xử lý</h3>
                  <p>
                    Chọn file đã tải lên hoặc một cuộc họp đã ghi âm.
                  </p>
                </div>

                <div className="voice-library-header-actions">
                  <button
                    type="button"
                    className="voice-ai-refresh"
                    onClick={() => void napDanhSach()}
                    title="Tải lại danh sách"
                  >
                    <Icon name="retry" size={15} />
                  </button>

                  <button
                    type="button"
                    className="voice-library-collapse-button"
                    onClick={() => setFileSidebarCollapsed(true)}
                    title="Thu gọn danh sách file"
                    aria-label="Thu gọn danh sách file"
                  >
                    <Icon name="arrow-left" size={16} />
                  </button>
                </div>
              </div>

              {loading && (
                <div className="voice-library-loading">
                  <span className="voice-ai-spinner" />
                  <small>Đang tải danh sách...</small>
                </div>
              )}

              <h4 className="voice-library-section-title">File đã tải lên</h4>
              {listError && <p className="voice-ai-error">{listError}</p>}

              {!loading && !jobs.length && (
                <div className="voice-library-empty">
                  <span><Icon name="audio" size={22} /></span>
                  <b>Chưa có file</b>
                  <small>Hãy tải một file ở phần phía trên.</small>
                </div>
              )}

              <ul className="voice-ai-items">
                {audioSidebarItems.map(({ item, source }) => {
                  const isActive = active?.kind === "audio_job" && item.id === active.job.id;

                  return (
                    <li key={item.id} className="voice-file-row">
                      <button
                        type="button"
                        className={`voice-ai-item voice-file-card ${isActive ? "active" : ""}`}
                        onClick={() => void chonAudio(source)}
                      >
                        <span className="voice-ai-item-icon">
                          <Icon name="audio" size={17} />
                        </span>

                        <span className="voice-ai-item-body">
                          <b>{item.title}</b>
                          <small>
                            {NHAN_TRANG_THAI[source.status]}
                            {item.duration_sec ? ` · ${mmss(item.duration_sec * 1000)}` : ""}
                          </small>
                        </span>

                        <span className="voice-file-progress-icons">
                          <span
                            className={item.has_transcript ? "done" : ""}
                            title={
                              item.has_transcript
                                ? "Đã có transcript"
                                : "Chưa chuyển thành văn bản"
                            }
                          >
                            {item.has_transcript ? <Icon name="check" size={12} /> : "T"}
                          </span>

                          <span
                            className={item.has_summary ? "done" : ""}
                            title={item.has_summary ? "Đã tóm tắt" : "Chưa tóm tắt AI"}
                          >
                            {item.has_summary ? <Icon name="check" size={12} /> : "AI"}
                          </span>
                        </span>
                      </button>

                      <button
                        type="button"
                        className="voice-file-delete"
                        onClick={() => void xoaFile(source)}
                        disabled={deletingId === item.id}
                        title={
                          source.status === "processing"
                            ? "Dừng xử lý và xóa file"
                            : "Xóa file"
                        }
                        aria-label={`Xóa ${item.title}`}
                      >
                        {deletingId === item.id ? (
                          <span className="voice-ai-spinner" />
                        ) : (
                          <Icon name="trash" size={14} />
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>

              <h4 className="voice-library-section-title">Cuộc họp</h4>
              {meetingListError && <p className="voice-ai-error">{meetingListError}</p>}
              {!loading && !meetings.length && !meetingListError ? (
                <div className="voice-library-empty">
                  <span><Icon name="video" size={22} /></span>
                  <b>Chưa có cuộc họp</b>
                  <small>Cuộc họp có ghi âm sẽ xuất hiện tại đây.</small>
                </div>
              ) : null}
              <ul className="voice-ai-items">
                {meetingSidebarItems.map(({ item, source }) => {
                  const isActive = active?.kind === "meeting" && item.id === active.meeting.id;
                  return (
                    <li key={item.id} className="voice-file-row">
                      <button
                        type="button"
                        className={`voice-ai-item voice-file-card ${isActive ? "active" : ""}`}
                        onClick={() => chonMeeting(source)}
                      >
                        <span className="voice-ai-item-icon"><Icon name="video" size={17} /></span>
                        <span className="voice-ai-item-body">
                          <b>{item.title}</b>
                          <small>
                            Cuộc họp{item.duration_sec ? ` · ${mmss(item.duration_sec * 1000)}` : ""}
                          </small>
                        </span>
                        <span className="voice-file-progress-icons">
                          <span className={item.has_transcript ? "done" : ""} title="Transcript cuộc họp">
                            {item.has_transcript ? <Icon name="check" size={12} /> : "T"}
                          </span>
                          <span className={item.has_summary ? "done" : ""} title="Tóm tắt cuộc họp">
                            {item.has_summary ? <Icon name="check" size={12} /> : "AI"}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
        </aside>
      )}


      {/* ===================================================
          MAIN RESULT PANEL
      =================================================== */}

      <div className={`panel voice-ai-result voice-processing-panel${hasResults || active?.kind === "meeting" ? " has-results" : ""}`}>

        {!active && (
          <div
            className="
              voice-ai-empty
              voice-ai-empty-v2
            "
          >

            <span>
              <Icon
                name="audio"
                size={28}
              />
            </span>

            <h3>
              Chọn một file để bắt đầu
            </h3>

            <p>
              Chọn file ở danh sách
              bên trái. Sau đó hệ thống
              sẽ hướng dẫn bạn qua
              từng bước xử lý.
            </p>

          </div>
        )}


        {active?.kind === "meeting" && (
          <MeetingSourcePanel
            key={active.meeting.id}
            meeting={active.meeting}
            expanded={moRongKetQua}
            onToggleExpanded={() => setMoRongKetQua((current) => !current)}
            chatOpen={chatOpen}
            onCloseChat={() => setChatOpen(false)}
          />
        )}

        {active?.kind === "audio_job" && job && (
          <>

            {/* =============================================
                FILE HEADER
            ============================================= */}

            <div className="voice-processing-header">

              <div className="voice-processing-file">

                <span className="voice-processing-file-icon">
                  <Icon
                    name="audio"
                    size={21}
                  />
                </span>

                <div>
                  <span className="eyebrow">
                    FILE ĐANG CHỌN
                  </span>

                  <h3>
                    {job.title}
                  </h3>
                </div>

              </div>


              <div className="voice-processing-header-actions">

                <span
                  className={
                    `voice-ai-badge ${
                      job.status
                    }`
                  }
                >
                  {
                    NHAN_TRANG_THAI[
                      job.status
                    ]
                  }
                </span>


                {/* =======================================
                    EXPAND / COLLAPSE BUTTON
                ======================================= */}

                <button
                  type="button"
                  className="voice-ai-expand-button"
                  onClick={() => setMoRongKetQua((current) => !current)}
                  title={
                    moRongKetQua
                      ? "Hiện lại danh sách file"
                      : "Ẩn danh sách file"
                  }
                >
                  <span
                    className="voice-ai-expand-icon"
                    aria-hidden="true"
                  >
                    {moRongKetQua ? "⊟" : "⛶"}
                  </span>

                  <span>
                    {moRongKetQua ? "Thu gọn" : "Phóng to"}
                  </span>
                </button>

              </div>

            </div>


            {/* =============================================
                3 STEPS
            ============================================= */}

            <div className="voice-job-flow">

              {/* STEP 1 */}

              <div
                className={
                  `voice-job-step ${
                    step1Done
                      ? "done"
                      : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step1Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "01"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 1
                  </small>

                  <b>
                    Chọn file
                  </b>

                  <p>
                    File đã sẵn sàng
                    để xử lý.
                  </p>
                </div>

              </div>


              <span
                className={
                  `voice-job-connector ${
                    step2Done
                      ? "done"
                      : ""
                  }`
                }
              />


              {/* STEP 2 */}

              <div
                className={
                  `voice-job-step ${
                    step2Done
                      ? "done"
                      : busy
                        && !step2Done
                        ? "active"
                        : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step2Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "02"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 2
                  </small>

                  <b>
                    Chuyển thành văn bản
                  </b>

                  <p>
                    Speech-to-Text
                    từ file âm thanh.
                  </p>
                </div>

              </div>


              <span
                className={
                  `voice-job-connector ${
                    step3Done
                      ? "done"
                      : ""
                  }`
                }
              />


              {/* STEP 3 */}

              <div
                className={
                  `voice-job-step ${
                    step3Done
                      ? "done"
                      : step2Done
                        && !step3Done
                        ? "ready"
                        : ""
                  }`
                }
              >

                <span className="voice-job-step-number">
                  {step3Done ? (
                    <Icon
                      name="check"
                      size={14}
                    />
                  ) : (
                    "03"
                  )}
                </span>

                <div>
                  <small>
                    BƯỚC 3
                  </small>

                  <b>
                    Tóm tắt bằng AI
                  </b>

                  <p>
                    Phân tích transcript
                    và tóm tắt nội dung.
                  </p>
                </div>

              </div>

            </div>


            {/* =============================================
                ACTIONS
            ============================================= */}

            <div
              className="
                voice-ai-actions
                voice-ai-actions-v2
              "
            >

              <div className="voice-speakers-bar">
                <div className="voice-speakers-main">
                  <div className="voice-speakers-copy">
                    <label htmlFor="voice-num-speakers">
                      Số người nói
                      <em>không bắt buộc</em>
                    </label>
                    <p>
                      Để trống để tự nhận dạng. Điền đúng số người
                      sẽ chính xác hơn.
                    </p>
                  </div>

                  <div className="voice-speakers-control">
                    <button
                      type="button"
                      className="voice-speakers-step"
                      aria-label="Giảm số người nói"
                      disabled={busy || !numSpeakersInput}
                      onClick={() => {
                        const cur = Number.parseInt(numSpeakersInput, 10);
                        if (!Number.isFinite(cur) || cur <= 1) {
                          setNumSpeakersInput("");
                          return;
                        }
                        setNumSpeakersInput(String(cur - 1));
                      }}
                    >
                      −
                    </button>
                    <input
                      id="voice-num-speakers"
                      type="number"
                      min={1}
                      max={20}
                      inputMode="numeric"
                      placeholder="Auto"
                      disabled={busy}
                      value={numSpeakersInput}
                      onChange={(e) => {
                        setNumSpeakersInput(e.target.value);
                      }}
                    />
                    <button
                      type="button"
                      className="voice-speakers-step"
                      aria-label="Tăng số người nói"
                      disabled={busy}
                      onClick={() => {
                        const cur = Number.parseInt(numSpeakersInput, 10);
                        const next = Number.isFinite(cur) ? cur + 1 : 1;
                        setNumSpeakersInput(String(Math.min(20, next)));
                      }}
                    >
                      +
                    </button>
                  </div>
                </div>
              </div>

              <div className="voice-speakers-bar">
                <div className="voice-speakers-copy">
                  <label htmlFor="voice-hotwords">
                    Tên riêng và thuật ngữ
                    <em>tăng độ chính xác</em>
                  </label>
                  <p>
                    Tối đa 6 cụm, ngăn cách bằng dấu phẩy. Ví dụ: Bến Lức, VEC,
                    J3-1, XL-NG51. Chỉ nhập từ có khả năng xuất hiện trong audio.
                  </p>
                </div>
                <textarea
                  id="voice-hotwords"
                  className="voice-hotwords-input"
                  rows={2}
                  maxLength={180}
                  disabled={busy}
                  value={hotwordsInput}
                  placeholder="Tên người, công ty, địa danh, mã hồ sơ..."
                  onChange={(event) => setHotwordsInput(event.target.value)}
                />
              </div>

              <div className="voice-ai-action-buttons">
                <Button
                  onClick={handleStartTranscribe}
                  disabled={busy}
                >
                  <Icon
                    name={
                      job.has_transcript
                        ? "retry"
                        : "mic"
                    }
                    size={17}
                  />

                  {job.has_transcript
                    ? "Nhận dạng lại"
                    : "Chuyển thành văn bản"}
                </Button>

                <Button
                  variant="secondary"
                  onClick={() =>
                    void runSummarize(
                      job.id,
                    )
                  }
                  /* Chỉ chặn vì lý do KỸ THUẬT: đang chạy, hoặc chưa có transcript để tóm.
                     Cảnh báo độ tin cậy thấp KHÔNG được thêm vào đây. */
                  disabled={
                    busy
                    || !job.has_transcript
                  }
                >
                  <Icon
                    name="sparkles"
                    size={17}
                  />

                  {job.has_summary
                    ? "Tóm tắt lại"
                    : "Tóm tắt bằng AI"}
                </Button>

                {job.active_operation && ["queued", "running", "cancel_requested"].includes(job.active_operation.status) ? (
                  <Button
                    variant="secondary"
                    disabled={canceling || job.active_operation.status === "cancel_requested"}
                    onClick={() => setCancelDialogOpen(true)}
                  >
                    <Icon name="close" size={17} />
                    {canceling || job.active_operation.status === "cancel_requested" ? "Đang huỷ..." : "Huỷ"}
                  </Button>
                ) : null}
              </div>

              {soDoanCanXemLai > 0 && (
                <p className="voice-contract-hint">
                  <Icon
                    name="bell"
                    size={14}
                  />
                  Còn {soDoanCanXemLai} đoạn có độ tin cậy thấp. Bạn có thể soát lại để
                  tăng độ chính xác, hoặc tóm tắt ngay.
                </p>
              )}


            </div>


            {/* =============================================
                TẠO TÀI LIỆU TỪ MẪU (hợp đồng/biên bản)
                Năng lực CHUẨN của mọi job đã có transcript — không còn
                "chế độ hợp đồng" phải bật trước. Việc ĐIỀN vẫn cần tóm tắt.
            ============================================= */}

            {job.has_transcript
              && (
                <div className="voice-contract-fill">

                  <div className="voice-contract-fill-head">
                    <Icon
                      name="files"
                      size={18}
                    />
                    <div>
                      <h4>
                        Tạo tài liệu từ mẫu
                      </h4>
                      <p>
                        Dùng ngay mẫu biên bản có sẵn của hệ thống, hoặc
                        tải lên mẫu .docx của bạn — hệ thống nhận ra các mục
                        theo nhãn tiếng Việt ("Thành phần tham dự", "Nội dung
                        cuộc họp", "Kết luận"...) rồi điền từ nội dung cuộc
                        họp này. Mẫu có sẵn biến
                        {" {{ten_bien}} "}
                        cũng dùng được.
                      </p>
                    </div>
                  </div>

                  {loiHopDong && (
                    <p className="voice-ai-error">
                      {loiHopDong}
                    </p>
                  )}

                  {/* Chưa tóm tắt -> chưa có fact nào -> điền ra tài liệu trống trơn.
                      Chỉ chặn HÀNH ĐỘNG ĐIỀN, không ẩn tính năng: mẫu vẫn tải lên được
                      trước, người dùng tóm tắt sau rồi bấm điền. */}
                  {!job.has_summary && (
                    <p className="voice-contract-hint">
                      <Icon
                        name="clock"
                        size={14}
                      />
                      Vui lòng tạo tóm tắt để hệ thống có dữ liệu điền vào mẫu. Bạn vẫn
                      có thể tải mẫu lên trước.
                    </p>
                  )}

                  {!contractTemplate && (
                    <div className="voice-contract-upload-row">
                      <label className="voice-contract-upload">
                        <input
                          type="file"
                          accept=".docx,.doc"
                          hidden
                          disabled={dangTaiMau}
                          onChange={handleChonMauDocx}
                        />
                        <Icon
                          name="upload"
                          size={16}
                        />
                        {dangTaiMau
                          ? "Đang tải mẫu lên..."
                          : "Chọn file Word (.docx/.doc)"}
                      </label>

                      <button
                        type="button"
                        className="voice-contract-starter-use"
                        disabled={dangDungMauCoSan || dangTaiMau}
                        onClick={() => void handleDungMauCoSan()}
                      >
                        <Icon
                          name="files"
                          size={14}
                        />
                        {dangDungMauCoSan
                          ? "Đang chuẩn bị mẫu..."
                          : "Dùng mẫu biên bản có sẵn"}
                      </button>

                      <button
                        type="button"
                        className="voice-contract-starter-link"
                        disabled={dangTaiMauChuan}
                        onClick={() => void handleTaiMauChuan()}
                      >
                        <Icon
                          name="download"
                          size={14}
                        />
                        {dangTaiMauChuan
                          ? "Đang tải..."
                          : "Tải mẫu về máy"}
                      </button>
                    </div>
                  )}

                  {contractTemplate
                    && contractTemplate.status === "uploaded"
                    && (
                      <div className="voice-contract-template-status">
                        <span
                          className="voice-ai-spinner"
                          aria-hidden="true"
                        />
                        Đang phân tích mẫu "
                        {contractTemplate.original_filename}
                        "...
                      </div>
                    )}

                  {contractTemplate
                    && contractTemplate.status === "failed"
                    && (
                      <p className="voice-ai-error">
                        Phân tích mẫu thất bại:
                        {" "}
                        {contractTemplate.error_message
                          ?? "lỗi không rõ"}
                      </p>
                    )}

                  {contractTemplate
                    && contractTemplate.status === "parsed"
                    && (
                      <div className="voice-contract-template-ready">
                        <span>
                          <Icon
                            name="check"
                            size={14}
                          />
                          {" Đã nhận diện "}
                          {contractTemplate.fields.length}
                          {" trường trong \""}
                          {contractTemplate.original_filename}
                          {"\""}
                        </span>

                        <Button
                          onClick={handleDienTuDong}
                          disabled={dangDienTuDong || !job.has_summary}
                          title={
                            job.has_summary
                              ? undefined
                              : "Cần tóm tắt trước để có dữ liệu điền vào mẫu"
                          }
                        >
                          <Icon
                            name="sparkles"
                            size={17}
                          />
                          {dangDienTuDong
                            ? "Đang điền..."
                            : "Điền tự động bằng AI"}
                        </Button>
                      </div>
                    )}

                </div>
              )}


            {/* =============================================
                PROCESSING
            ============================================= */}

            {(job.status === "processing" || (job.active_operation && ["queued", "running", "cancel_requested"].includes(job.active_operation.status)))
              && (
                <div className="voice-ai-progress">

                  <span
                    className="voice-ai-spinner"
                    aria-hidden="true"
                  />

                  <div style={{ flex: 1 }}>

                    <b>
                      {job.progress_stage
                        ?? "Đang xử lý..."}
                    </b>

                    <small>
                      Quá trình đang chạy,
                      vui lòng chờ hoàn tất.
                    </small>


                    <ThanhTienDo
                      nhan="Chuyển thành văn bản"
                      phanTram={
                        job.progress_stt
                      }
                    />


                    <ThanhTienDo
                      nhan="Tách người nói"
                      phanTram={
                        job.progress_diarize
                      }
                    />

                  </div>

                </div>
              )}


            {error && (
              <p className="voice-ai-error">
                {error}
              </p>
            )}

            <Modal
              open={cancelDialogOpen}
              title="Huỷ tiến trình?"
              onClose={() => { if (!canceling) setCancelDialogOpen(false); }}
            >
              <p>
                {job.active_operation?.operation_type === "summary"
                  ? "Tóm tắt đang được xử lý. Nếu huỷ, tiến trình hiện tại sẽ dừng và bạn sẽ quay lại kết quả transcript hiện có."
                  : "Nhận dạng đang được xử lý. Nếu huỷ, tiến trình hiện tại sẽ dừng và kết quả chưa hoàn tất sẽ không được sử dụng."}
              </p>
              <div className="voice-ai-action-buttons" style={{ justifyContent: "flex-end", marginTop: 20 }}>
                <Button variant="secondary" disabled={canceling} onClick={() => setCancelDialogOpen(false)}>
                  Tiếp tục xử lý
                </Button>
                <Button
                  disabled={canceling}
                  onClick={() => void cancelActiveOperation().then(() => setCancelDialogOpen(false))}
                >
                  {canceling ? "Đang huỷ..." : "Xác nhận huỷ"}
                </Button>
              </div>
            </Modal>


            {/* =================================================
                RESULT CONTENT

                Bình thường:
                Transcript
                Summary

                Khi mở chatbot:
                Transcript | Summary | Chat
            ================================================= */}

            <div
              className={
                `voice-ai-content-layout ${
                  chatOpen
                    ? "voice-ai-content-layout-with-chat"
                    : ""
                }`
              }
            >

              {/* =============================================
                  LEFT - TRANSCRIPT
              ============================================= */}

              <div className="voice-ai-content-column">

                {transcript
                  && transcript.segments.length
                  > 0
                  && (
                    <div
                      className="
                        voice-ai-block
                        voice-ai-transcript-block
                      "
                    >

                      <div className="voice-ai-block-head">

                        <h4>
                          Văn bản nhận dạng

                          <small>
                            {
                              transcript
                                .segments
                                .length
                            }{" "}
                            đoạn
                          </small>
                        </h4>


                        {dangSuaTranscript ? (

                          <small
                            style={{
                              color:
                                "var(--text-muted, #6b7280)",
                            }}
                          >
                            Đang chỉnh sửa
                          </small>

                        ) : (

                          <div
                            style={{
                              display: "flex",
                              gap: 8,
                            }}
                          >

                            {/* =================================
                                EDIT TRANSCRIPT
                            ================================= */}

                            <button
                              type="button"
                              onClick={() =>
                                setDangSuaTranscript(
                                  true,
                                )
                              }
                            >
                              <Icon
                                name="edit"
                                size={14}
                              />

                              Chỉnh sửa
                            </button>


                            {/* =================================
                                COPY TRANSCRIPT
                            ================================= */}

                            <button
                              type="button"
                              onClick={() => {
                                void navigator
                                  .clipboard
                                  .writeText(
                                    transcript
                                      .full_text,
                                  );
                              }}
                            >
                              <Icon
                                name="copy"
                                size={14}
                              />

                              Sao chép
                            </button>

                          </div>
                        )}

                      </div>


                      {/* =======================================
                          EDIT MODE
                      ======================================= */}

                      {dangSuaTranscript
                        && job
                        ? (
                          <TranscriptEditor
                            jobId={
                              job.id
                            }
                            segments={
                              transcript
                                .segments
                            }
                            nguongTinCay={
                              transcript
                                .confidence_threshold
                            }
                            onCancel={() =>
                              setDangSuaTranscript(
                                false,
                              )
                            }
                            onSaved={
                              async () => {
                                await select(
                                  job,
                                );

                                setDangSuaTranscript(
                                  false,
                                );
                              }
                            }
                            onRefreshSpeakerSuggestions={() =>
                              refreshSpeakerSuggestions(job.id)
                            }
                          />
                        )

                        /* =====================================
                           READ MODE
                        ===================================== */

                        : (
                          <div className="voice-ai-transcript">

                            {transcript
                              .segments
                              .map(
                                (
                                  segment,
                                ) => (
                                  <p
                                    key={
                                      segment.id
                                    }
                                  >

                                    <span className="voice-ai-time">
                                      {mmss(
                                        segment
                                          .start_ms,
                                      )}
                                    </span>


                                    {segment
                                      .speaker_label
                                      && (
                                        <b>
                                          {
                                            segment
                                              .speaker_label
                                          }
                                          :{" "}
                                        </b>
                                      )}


                                    {
                                      segment.text
                                    }

                                  </p>
                                ),
                              )}

                          </div>
                        )}

                    </div>
                  )}

                </div>


              {/* =============================================
                  RIGHT - AI SUMMARY
              ============================================= */}

              <div className="voice-ai-content-column">

                {summary && (

                  <div
                    className="
                      voice-ai-block
                      voice-ai-summary-block
                    "
                  >

                    <div className="voice-ai-block-head">

                      <h4>
                        Tóm tắt của AI
                      </h4>

                    </div>


                    {summary.summary_text
                      && (
                        <p className="voice-ai-overview">
                          {
                            summary
                              .summary_text
                          }
                        </p>
                      )}


                    <ol className="voice-ai-points">

                      {summary.items.map(
                        (item) => (
                          <li
                            key={
                              item
                                .order_index
                            }
                          >

                            <div className="voice-ai-point-head">

                              {item.topic
                                && (
                                  <span>
                                    {
                                      item.topic
                                    }
                                  </span>
                                )}


                              {item.confidence
                                < 1
                                && (
                                  <em
                                    title={
                                      `Độ tin cậy ${
                                        Math.round(
                                          item
                                            .confidence
                                          * 100,
                                        )
                                      }%`
                                    }
                                  >
                                    AI suy luận
                                  </em>
                                )}

                            </div>


                            <p>
                              {item.content}
                            </p>


                            {item.citations.map(
                              (
                                citation,
                                index,
                              ) => (
                                <blockquote
                                  key={
                                    index
                                  }
                                >

                                  <span className="voice-ai-time">
                                    {mmss(
                                      citation
                                        .start_ms,
                                    )}
                                  </span>

                                  {
                                    citation
                                      .quote
                                  }

                                </blockquote>
                              ),
                            )}

                          </li>
                        ),
                      )}

                    </ol>


                    {summary
                      .highlights
                      .length > 0
                      && (
                        <div className="voice-ai-highlights">

                          <h4>
                            Đoạn audio nổi bật
                          </h4>

                          <ul>

                            {summary
                              .highlights
                              .map(
                                (
                                  highlight,
                                ) => (
                                  <li
                                    key={
                                      highlight
                                        .order_index
                                    }
                                  >

                                    <span className="voice-ai-time">

                                      {mmss(
                                        highlight
                                          .start_ms,
                                      )}

                                      {" – "}

                                      {mmss(
                                        highlight
                                          .end_ms,
                                      )}

                                    </span>

                                    {
                                      highlight
                                        .label
                                    }

                                  </li>
                                ),
                              )}

                          </ul>

                        </div>
                      )}

                  </div>
                )}

              </div>

              {chatOpen && (
                <div className="voice-ai-content-column voice-ai-chat-column">
                  <FileJobChat
                    jobId={job.id}
                    jobTitle={job.title}
                    ready={job.has_summary}
                    onClose={() => setChatOpen(false)}
                  />
                </div>
              )}

            </div>

          </>
        )}

      </div>


      {/* ===================================================
          FLOATING CHATBOT
      =================================================== */}

      {active && (active.kind === "meeting" || (active.kind === "audio_job" && job)) && (
        <button
          type="button"
          className={`file-chat-floating-button ${chatOpen ? "active" : ""}`}
          onClick={() => {
            if (chatOpen) {
              setChatOpen(false);
              return;
            }

            setChatOpen(true);
          }}
          aria-label={chatOpen ? "Đóng chatbot" : "Hỏi AI về file này"}
          title={chatOpen ? "Đóng chatbot" : "Hỏi AI về file này"}
        >
          {chatOpen ? (
            <Icon name="close" size={20} />
          ) : (
            <>
              <Icon name="sparkles" size={20} />
              <span className="file-chat-floating-dot" />
            </>
          )}
        </button>
      )}

    </section>
  );
}
