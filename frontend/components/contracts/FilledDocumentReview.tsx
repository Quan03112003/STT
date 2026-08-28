"use client";

/**
 * Màn HITL #2 — xem lại 1 lần "điền tự động", sửa tay hoặc chọn Top-5 candidate cho từng
 * trường, rồi xuất `.docx`. Xem docs/planning/contract_autofill_plan.md §2.4/§2.5.
 *
 * Điểm vào: `VoiceAiPanel` hoặc `MeetingWorkspace` tạo fill xong sẽ điều hướng tới
 * `/dashboard/contracts?filledId=...`.
 */

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { MinutesPreview } from "@/components/contracts/MinutesPreview";
import { PdfPreview } from "@/components/contracts/PdfPreview";
import { WordPreview } from "@/components/contracts/WordPreview";
import { Icon } from "@/components/ui/Icon";
import { useAudioSnippet } from "@/hooks/useAudioSnippet";
import { api, ApiError } from "@/lib/api";
import { countFieldsNeedingReview } from "@/lib/hitlUi";
import { formatDuration } from "@/lib/utils";

import type {
  FilledDocument,
  FilledDocumentField,
  FilledDocumentPreview,
} from "@/types/contract";

type Props = {
  filledDocumentId: string;
};

/** Đoạn nghe lại cho 1 trường = hợp các mốc citation của nó (min start -> max end) — cùng
 * cách `FileJobChat.khoangPhat` đã làm cho citation của chat. */
function phamViNgheLai(field: FilledDocumentField): { startMs: number; endMs: number } | null {
  if (field.citations.length === 0) return null;
  const startMs = Math.min(...field.citations.map((c) => c.start_ms));
  const endMs = Math.max(...field.citations.map((c) => c.end_ms));
  return { startMs, endMs };
}

export function FilledDocumentReview({ filledDocumentId }: Props) {
  const [filled, setFilled] = useState<FilledDocument | null>(null);
  const [dangTai, setDangTai] = useState(true);
  const [loi, setLoi] = useState<string | null>(null);
  const [dangXuat, setDangXuat] = useState(false);
  const [urlTaiVe, setUrlTaiVe] = useState<string | null>(null);
  const [xemTruoc, setXemTruoc] = useState<FilledDocumentPreview | null>(null);
  const [loiXemTruoc, setLoiXemTruoc] = useState<string | null>(null);
  const [tabNhap, setTabNhap] = useState<"sua" | "word" | "pdf">("sua");
  /* Tab nào NGƯỜI DÙNG đã mở ít nhất một lần. Mở rồi thì giữ luôn trong DOM (ẩn bằng CSS)
     thay vì unmount: unmount xong quay lại là tải file + render lại từ đầu, mà bản PDF còn
     phải đi một vòng Modal. Không dựng sẵn cả ba từ đầu vì như thế là trả giá Modal cho người
     chưa bao giờ bấm vào tab đó. */
  const [tabDaMo, setTabDaMo] = useState<Set<string>>(() => new Set(["sua"]));
  /* Ẩn cột trường để khung xem trước chiếm trọn bề ngang. Không chỉ để "cho to": trang A4
     rộng 794px, ép vào nửa màn hình thì phải thu còn ~91%, và ở tỉ lệ lẻ nét chữ rơi vào giữa
     hai điểm ảnh nên trông nhoè. Rộng ra là bớt phải thu, chữ nét lại. */
  const [moRong, setMoRong] = useState(false);

  function chonTab(tab: "sua" | "word" | "pdf") {
    setTabNhap(tab);
    setTabDaMo((truoc) => (truoc.has(tab) ? truoc : new Set(truoc).add(tab)));
  }
  /* Tăng mỗi lần một trường được lưu -> `WordPreview` render lại từ file mới. Bản Word
     là CHỈ ĐỌC nên không tự cập nhật như `MinutesPreview` (vốn đọc thẳng `filled.fields`). */
  const [lanSua, setLanSua] = useState(0);
  /* Giá trị người dùng ĐANG GÕ ở từng dòng, chưa bấm "Xác nhận".
     Cần ở đây vì "Xác nhận tất cả" nằm ngoài `FieldRow`: nếu chỉ đọc `field.value` từ server
     thì ai vừa sửa một ô rồi bấm xác nhận tất cả sẽ bị nuốt mất phần vừa gõ. */
  const [giaTriDangSua, setGiaTriDangSua] = useState<Record<string, string>>({});
  const [dangXacNhanTatCa, setDangXacNhanTatCa] = useState(false);

  // Hook hiện phát URL của audio_job. Meeting dùng endpoint recording riêng nên tạm ẩn
  // "Nghe lại" thay vì gọi nhầm URL; việc duyệt/điền/xuất biên bản không phụ thuộc audio.
  const { phatDoan, doanDangPhat, dangTai: dangTaiAudio } = useAudioSnippet(
    filled?.source_type === "audio_job" ? filled.source_id : "",
  );

  async function taiLai() {
    try {
      const data = await api.getContractFill(filledDocumentId);
      setFilled(data);
      setLoi(null);
    } catch (err) {
      setLoi(err instanceof ApiError ? err.message : "Không tải được tài liệu");
    } finally {
      setDangTai(false);
    }
  }

  useEffect(() => {
    void taiLai();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filledDocumentId]);

  useEffect(() => {
    if (!filled || filled.status !== "processing") return;
    const timer = setInterval(() => void taiLai(), 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filled?.status]);

  /** Giá trị RỖNG là một xác nhận hợp lệ: "đã xem, mục này không có nội dung". Cuộc họp không
   * ra quyết định nào thì mục "Các quyết định" để trống là đúng nghiệp vụ thư ký — chặn nó
   * khiến trường không bao giờ hết needs_review, kéo theo bản xuất vĩnh viễn là BẢN NHÁP. */
  /* Bố cục bản nháp — tải MỘT LẦN. Giá trị từng ô vẫn đọc từ `filled.fields`, nên sửa xong
     không phải tải lại; chỉ tải lại khi tài liệu đổi trạng thái. */
  useEffect(() => {
    let huy = false;
    async function tai() {
      try {
        const kq = await api.getContractFillPreview(filledDocumentId);
        if (huy) return;
        setXemTruoc(kq);
        setLoiXemTruoc(null);
      } catch (err) {
        // Không dựng được bản xem trước thì cột trái vẫn duyệt/xuất bình thường — KHÔNG chặn.
        // Nhưng phải BÁO: nuốt im lặng thì khung nháp biến mất mà không ai biết vì sao (đo
        // được 2026-08-26 — endpoint trả 404 vì backend chạy code cũ, giao diện chỉ đơn giản
        // là không hiện gì).
        if (huy) return;
        setXemTruoc(null);
        setLoiXemTruoc(
          err instanceof ApiError ? err.message : "Không dựng được bản nháp xem trước",
        );
      }
    }
    if (filled && filled.status !== "processing") void tai();
    return function huyTai() {
      huy = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filledDocumentId, filled?.status]);

  async function xacNhanTruong(field: FilledDocumentField, giaTri: string) {
    if (!filled) return;
    try {
      const daCapNhat = await api.updateContractFillField(filled.id, field.id, {
        value: giaTri.trim(),
        needs_review: false,
      });
      setFilled({
        ...filled,
        fields: filled.fields.map((f) => (f.id === field.id ? daCapNhat : f)),
      });
      // File đã xuất trước đó không còn khớp nội dung vừa sửa -> bỏ link cũ, buộc xuất lại.
      setUrlTaiVe(null);
      setLanSua((n) => n + 1);
    } catch (err) {
      setLoi(err instanceof ApiError ? err.message : "Không lưu được trường này");
    }
  }

  /** Xác nhận MỌI trường còn `needs_review` trong một lần bấm.
   *
   *  Chạy TUẦN TỰ chứ không `Promise.all`: mỗi lần gọi API trả về bản ghi mới của một
   *  trường và ta phải hợp nhất vào cùng một `filled`. Bắn song song thì các `setFilled`
   *  đua nhau ghi đè trên cùng ảnh chụp cũ và phần lớn kết quả biến mất khỏi giao diện. */
  async function xacNhanTatCa() {
    if (!filled) return;
    const canXacNhan = filled.fields.filter((f) => f.needs_review);
    if (canXacNhan.length === 0) return;

    setDangXacNhanTatCa(true);
    setLoi(null);
    const theoId = new Map(filled.fields.map((f) => [f.id, f]));
    let hong = 0;
    for (const field of canXacNhan) {
      const giaTri = (giaTriDangSua[field.id] ?? field.value ?? "").trim();
      try {
        theoId.set(
          field.id,
          await api.updateContractFillField(filled.id, field.id, {
            value: giaTri,
            needs_review: false,
          }),
        );
      } catch {
        // Một trường lỗi KHÔNG được huỷ các trường đã xác nhận xong trước đó.
        hong += 1;
      }
    }

    setFilled({ ...filled, fields: filled.fields.map((f) => theoId.get(f.id) ?? f) });
    setGiaTriDangSua({});
    setUrlTaiVe(null);
    setLanSua((n) => n + 1);
    setDangXacNhanTatCa(false);
    if (hong > 0) {
      setLoi(`Còn ${hong} trường chưa lưu được. Hãy xác nhận lại riêng từng trường đó.`);
    }
  }

  async function xuatFile(allowDraft: boolean) {
    if (!filled) return;
    setDangXuat(true);
    setLoi(null);
    try {
      const { url } = await api.exportContractFill(filled.id, {
        format: "docx",
        allow_draft: allowDraft,
      });
      setUrlTaiVe(url);
      await taiLai();
    } catch (err) {
      setLoi(err instanceof ApiError ? err.message : "Không xuất được file");
    } finally {
      setDangXuat(false);
    }
  }

  if (dangTai) {
    return <div className="filled-document-review filled-document-review-loading">Đang tải...</div>;
  }
  if (!filled) {
    return <div className="filled-document-review filled-document-review-error">{loi ?? "Không tìm thấy"}</div>;
  }
  if (filled.status === "processing") {
    return (
      <div className="filled-document-review filled-document-review-loading">
        <Icon name="clock" size={16} />
        <span>Đang điền tự động từ facts của cuộc họp...</span>
      </div>
    );
  }
  if (filled.status === "failed") {
    return (
      <div className="filled-document-review filled-document-review-error">
        <span>Điền tự động thất bại: {filled.error_message ?? "lỗi không rõ"}</span>
      </div>
    );
  }

  const soTruongCanXemLai = countFieldsNeedingReview(filled.fields);
  const conCanXemLai = soTruongCanXemLai > 0;

  return (
    <section className="filled-document-review">
      <header className="filled-document-review-head">
        <span className="eyebrow">
          {filled.source_type === "meeting" ? "XEM LẠI BIÊN BẢN" : "XEM LẠI HỢP ĐỒNG"}
        </span>
        <h3>{filled.status === "exported" ? "Đã xuất file" : "Xác nhận từng trường trước khi xuất"}</h3>

        {/* Lối tắt cho trường hợp phổ biến nhất: đã đọc lướt và thấy máy điền đúng hết.
            KHÔNG thay thế nút xác nhận từng trường — ai muốn soát kỹ từng mục vẫn làm như cũ. */}
        {conCanXemLai ? (
          <div className="filled-document-bulk">
            <span>{soTruongCanXemLai} trường chưa xác nhận</span>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={dangXacNhanTatCa || dangXuat}
              onClick={() => void xacNhanTatCa()}
            >
              <Icon name="check" size={14} />
              {dangXacNhanTatCa ? "Đang xác nhận..." : "Xác nhận tất cả"}
            </Button>
          </div>
        ) : null}
      </header>

      {loi ? <p className="form-error">{loi}</p> : null}

      <div className={`filled-document-body${moRong ? " is-expanded" : ""}`}>
        <div className="filled-document-fields" hidden={moRong}>
        {filled.fields.map((field) => {
          const doan = filled.source_type === "audio_job" ? phamViNgheLai(field) : null;
          const dangPhat =
            doan !== null &&
            doanDangPhat !== null &&
            doanDangPhat.startMs === doan.startMs &&
            doanDangPhat.endMs === doan.endMs;
          return (
            <FieldRow
              key={field.id}
              field={field}
              doan={doan}
              onXacNhan={(giaTri) => void xacNhanTruong(field, giaTri)}
              onThayDoi={(giaTri) =>
                setGiaTriDangSua((truoc) => ({ ...truoc, [field.id]: giaTri }))
              }
              onNgheLai={() => {
                if (doan) void phatDoan(doan.startMs, doan.endMs);
              }}
              dangPhat={dangPhat}
              dangTaiAudio={dangTaiAudio}
            />
          );
          })}
        </div>

        {loiXemTruoc ? (
          <div className="minutes-preview minutes-preview-loi">
            <Icon name="bell" size={14} />
            <span>
              Không hiện được bản nháp xem trước: {loiXemTruoc}. Bạn vẫn duyệt và
              xuất file bình thường ở cột bên trái.
            </span>
          </div>
        ) : null}

        {xemTruoc ? (
          <div className="filled-document-preview-pane">
            <div className="preview-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={tabNhap === "sua"}
                className={tabNhap === "sua" ? "is-active" : ""}
                onClick={() => chonTab("sua")}
              >
                Sửa trực tiếp
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tabNhap === "word"}
                className={tabNhap === "word" ? "is-active" : ""}
                onClick={() => chonTab("word")}
              >
                Bản Word
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tabNhap === "pdf"}
                className={tabNhap === "pdf" ? "is-active" : ""}
                onClick={() => chonTab("pdf")}
                title="Dàn trang thật bằng Word/LibreOffice — sát bản in nhất"
              >
                Bản in (PDF)
              </button>

              <button
                type="button"
                className="preview-expand-btn"
                onClick={() => setMoRong((truoc) => !truoc)}
                title={
                  moRong
                    ? "Hiện lại danh sách trường"
                    : "Ẩn danh sách trường để xem văn bản rộng hơn (chữ nét hơn)"
                }
              >
                {moRong ? "Thu gọn" : "Mở rộng"}
              </button>
            </div>

            <div hidden={tabNhap !== "sua"}>
              <MinutesPreview
                blocks={xemTruoc.blocks}
                fields={filled.fields}
                biCat={xemTruoc.bi_cat}
                onSua={(fieldId, giaTri) => {
                  const field = filled.fields.find((f) => f.id === fieldId);
                  if (field) void xacNhanTruong(field, giaTri);
                }}
              />
            </div>

            {tabDaMo.has("word") ? (
              <div hidden={tabNhap !== "word"}>
                <WordPreview
                  filledDocumentId={filledDocumentId}
                  khoaLamMoi={lanSua}
                  dangHien={tabNhap === "word"}
                />
              </div>
            ) : null}

            {tabDaMo.has("pdf") ? (
              <div hidden={tabNhap !== "pdf"}>
                <PdfPreview
                  filledDocumentId={filledDocumentId}
                  khoaLamMoi={lanSua}
                  onLuiVeWord={() => chonTab("word")}
                />
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      <footer className="filled-document-review-footer">
        {/* Link tải KHÔNG thay thế nút xuất: xác nhận thêm trường rồi thì phải xuất lại được
            bản chính thức, nếu không thì bản nháp đầu tiên là bản duy nhất tải về được. */}
        {urlTaiVe ? (
          <a href={urlTaiVe} target="_blank" rel="noreferrer" className="button button-primary">
            <Icon name="download" size={16} />
            Tải file đã xuất
          </a>
        ) : null}
        <Button
          type="button"
          disabled={conCanXemLai || dangXuat}
          onClick={() => void xuatFile(false)}
          title={conCanXemLai ? "Còn trường cần xác nhận" : undefined}
        >
          <Icon name="download" size={16} />
          {dangXuat ? "Đang xuất..." : urlTaiVe ? "Xuất lại .docx" : "Xuất .docx"}
        </Button>
        {conCanXemLai ? (
          <Button
            type="button"
            variant="secondary"
            disabled={dangXuat}
            onClick={() => void xuatFile(true)}
          >
            Xuất bản nháp (còn {soTruongCanXemLai} trường chưa xác nhận)
          </Button>
        ) : null}
      </footer>
    </section>
  );
}

function FieldRow({
  field,
  doan,
  onXacNhan,
  onThayDoi,
  onNgheLai,
  dangPhat,
  dangTaiAudio,
}: {
  field: FilledDocumentField;
  doan: { startMs: number; endMs: number } | null;
  onXacNhan: (giaTri: string) => void;
  onThayDoi: (giaTri: string) => void;
  onNgheLai: () => void;
  dangPhat: boolean;
  dangTaiAudio: boolean;
}) {
  const [giaTri, setGiaTri] = useState(field.value ?? "");
  const coNgheLai = doan !== null;
  const placeholderRong = field.co_vai
    ? "Chưa tìm thấy trong cuộc họp"
    : "Cần nhập tay — hệ thống không có dữ liệu cho mục này";

  useEffect(() => {
    setGiaTri(field.value ?? "");
  }, [field.value]);

  return (
    <div className={`filled-field-row${field.needs_review ? " filled-field-needs-review" : ""}`}>
      <div className="filled-field-label">
        <span>{field.label}</span>
        {field.detected_by === "heuristic" ? (
          <span className="filled-field-badge filled-field-badge-warn">
            Máy đoán — cần kiểm
          </span>
        ) : field.needs_review ? (
          <span className="filled-field-badge filled-field-badge-warn">
            {Math.round(field.confidence * 100)}%
          </span>
        ) : (
          <span className="filled-field-badge filled-field-badge-ok">
            <Icon name="check" size={12} />
          </span>
        )}
      </div>

      {field.field_type === "list" ? (
        <p className="filled-field-hint">
          Tự động tổng hợp từ dữ liệu cuộc họp (facts đã duyệt) — sửa trực tiếp bên dưới nếu cần.
        </p>
      ) : null}

      <div className="filled-field-input-row">
        {field.field_type === "list" ? (
          <textarea
            rows={Math.max(3, giaTri.split("\n").length)}
            value={giaTri}
            placeholder={field.value === null ? placeholderRong : ""}
            onChange={(e) => {
              setGiaTri(e.target.value);
              onThayDoi(e.target.value);
            }}
            onBlur={() => {
              if (giaTri !== (field.value ?? "")) onXacNhan(giaTri);
            }}
          />
        ) : (
          <input
            type="text"
            value={giaTri}
            placeholder={field.value === null ? placeholderRong : ""}
            onChange={(e) => {
              setGiaTri(e.target.value);
              onThayDoi(e.target.value);
            }}
            onBlur={() => {
              if (giaTri !== (field.value ?? "")) onXacNhan(giaTri);
            }}
          />
        )}
        {coNgheLai && doan ? (
          <button
            type="button"
            className="filled-field-play"
            disabled={dangTaiAudio}
            onClick={onNgheLai}
            title={dangPhat ? "Dừng" : `Nghe lại (${formatDuration((doan.endMs - doan.startMs) / 1000)})`}
          >
            <Icon name={dangPhat ? "stop" : "play"} size={14} />
            {formatDuration((doan.endMs - doan.startMs) / 1000)}
          </button>
        ) : null}
      </div>

      {field.needs_review ? (
        <Button
          type="button"
          size="sm"
          onClick={() => onXacNhan(giaTri)}
        >
          {!giaTri.trim()
            ? "Xác nhận để trống"
            : giaTri === field.value
              ? "Xác nhận"
              : "Lưu chỉnh sửa"}
        </Button>
      ) : null}

      {field.candidates.length > 1 ? (
        <div className="filled-field-candidates">
          {field.candidates.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`filled-field-candidate${c.candidate_value === field.value ? " filled-field-candidate-active" : ""}`}
              onClick={() => onXacNhan(c.candidate_value)}
              title={`plausibility ${Math.round(c.plausibility * 100)}%`}
            >
              {c.candidate_value}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
