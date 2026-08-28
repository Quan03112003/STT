"use client";

/**
 * Bản nháp biên bản SỐNG — hiện đúng bố cục mẫu Word của người dùng, sửa thẳng trên văn bản.
 *
 * VÌ SAO KHÔNG TỰ DỰNG BỐ CỤC Ở ĐÂY: mẫu là file của người dùng, mỗi mẫu một kiểu. Bất kỳ bản
 * dựng lại nào ở frontend cũng sẽ lệch với file `.docx` xuất ra — mà lệch ở màn duyệt nghĩa là
 * người dùng ký một đằng, sếp nhận một nẻo. Nên `blocks` được backend đọc thẳng từ file mẫu
 * (`GET /contracts/fill/{id}/preview`), FE chỉ render lại.
 *
 * NGUỒN GIÁ TRỊ: `blocks` chỉ dùng cho BỐ CỤC. Giá trị từng ô luôn đọc từ `fields` (state của
 * `FilledDocumentReview`), không đọc từ `part.value`. Nhờ vậy sửa ở cột trái hay sửa ngay trên
 * văn bản đều hiện ngay lập tức ở cả hai chỗ, không phải tải lại bản xem trước.
 */

import { useEffect, useRef } from "react";

import type {
  FilledDocumentField,
  PreviewBlock,
  PreviewPart,
} from "@/types/contract";

type Props = {
  blocks: PreviewBlock[];
  fields: FilledDocumentField[];
  biCat: boolean;
  onSua: (fieldId: string, giaTri: string) => void;
};

export function MinutesPreview({ blocks, fields, biCat, onSua }: Props) {
  const truongTheoId = new Map(fields.map((f) => [f.id, f]));

  return (
    <div className="minutes-preview">
      <div className="minutes-preview-head">
        <span className="eyebrow">BẢN NHÁP</span>
        <p>Sửa thẳng trên văn bản — bấm vào ô tô vàng rồi gõ.</p>
      </div>

      <div className="minutes-preview-page">
        {blocks.map((block, i) =>
          block.kind === "table" ? (
            <BangXemTruoc
              key={i}
              block={block}
              truongTheoId={truongTheoId}
              onSua={onSua}
            />
          ) : (
            <DoanXemTruoc
              key={i}
              block={block}
              truongTheoId={truongTheoId}
              onSua={onSua}
            />
          ),
        )}
      </div>

      {biCat ? (
        <p className="minutes-preview-cut">
          Mẫu quá dài — bản xem trước bị cắt bớt phần cuối. File xuất ra vẫn đầy đủ.
        </p>
      ) : null}
    </div>
  );
}

function DoanXemTruoc({
  block,
  truongTheoId,
  onSua,
}: {
  block: PreviewBlock;
  truongTheoId: Map<string, FilledDocumentField>;
  onSua: (fieldId: string, giaTri: string) => void;
}) {
  /* Đoạn rỗng trong mẫu là khoảng cách trình bày — giữ lại để bản nháp thở đúng như file. */
  if (block.parts.length === 0) {
    return <p className="minutes-preview-empty-line" />;
  }

  return (
    <p
      className={`minutes-preview-para${block.dam ? " is-bold" : ""}`}
      style={{ textAlign: block.align ?? undefined }}
    >
      {block.parts.map((part, i) => (
        <Manh key={i} part={part} truongTheoId={truongTheoId} onSua={onSua} />
      ))}
    </p>
  );
}

function BangXemTruoc({
  block,
  truongTheoId,
  onSua,
}: {
  block: PreviewBlock;
  truongTheoId: Map<string, FilledDocumentField>;
  onSua: (fieldId: string, giaTri: string) => void;
}) {
  return (
    <table className="minutes-preview-table">
      <tbody>
        {block.rows.map((row, r) => (
          <tr key={r}>
            {row.map((cell, c) => (
              <td key={c}>
                {cell.map((part, i) => (
                  <Manh
                    key={i}
                    part={part}
                    truongTheoId={truongTheoId}
                    onSua={onSua}
                  />
                ))}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Manh({
  part,
  truongTheoId,
  onSua,
}: {
  part: PreviewPart;
  truongTheoId: Map<string, FilledDocumentField>;
  onSua: (fieldId: string, giaTri: string) => void;
}) {
  if (part.kind === "text") {
    return <span>{part.text}</span>;
  }
  const field = part.field_id ? truongTheoId.get(part.field_id) : undefined;
  if (!field) {
    /* Biến có trong mẫu nhưng không có trường tương ứng — hiện nguyên văn, không nuốt: nuốt
       đi thì bản nháp trông đủ trong khi file xuất ra vẫn còn {{ten_bien}} chình ình. */
    return <span>{part.text}</span>;
  }
  return <ODien field={field} onSua={onSua} />;
}

function ODien({
  field,
  onSua,
}: {
  field: FilledDocumentField;
  onSua: (fieldId: string, giaTri: string) => void;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const giaTri = field.value ?? "";

  /*
   * Ghi lại nội dung khi giá trị đổi từ BÊN NGOÀI (người dùng sửa ở cột trái). Không dùng
   * children của React cho vùng contentEditable: React sẽ ghi đè DOM giữa lúc đang gõ và con
   * trỏ nhảy về đầu dòng sau mỗi ký tự.
   */
  useEffect(() => {
    const el = ref.current;
    if (el && el.textContent !== giaTri) {
      el.textContent = giaTri;
    }
  }, [giaTri]);

  const trong = !giaTri.trim();

  return (
    <span
      ref={ref}
      contentEditable
      suppressContentEditableWarning
      role="textbox"
      aria-label={field.label}
      tabIndex={0}
      data-nhan={field.label}
      title={`${field.label}${trong ? " — chưa có nội dung" : ""}`}
      className={`minutes-preview-field${trong ? " is-empty" : ""}${
        field.needs_review ? " is-review" : ""
      }`}
      onBlur={(e) => {
        const moi = e.currentTarget.textContent ?? "";
        if (moi !== giaTri) onSua(field.id, moi);
      }}
      onKeyDown={(e) => {
        /* Enter = xuống dòng thật cho trường nhiều dòng; Esc = bỏ sửa, trả lại giá trị cũ. */
        if (e.key === "Escape") {
          e.currentTarget.textContent = giaTri;
          e.currentTarget.blur();
          return;
        }
        if (e.key === "Enter" && field.field_type !== "list") {
          e.preventDefault();
          e.currentTarget.blur();
        }
      }}
    />
  );
}
