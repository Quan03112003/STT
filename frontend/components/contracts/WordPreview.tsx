"use client";

/**
 * Render bản `.docx` THẬT ngay trong trình duyệt bằng `docx-preview` (đọc thẳng OOXML: style,
 * bảng, canh lề, ngắt trang).
 *
 * VÌ SAO KHÔNG DÙNG TRÌNH XEM CỦA MICROSOFT (`view.officeapps.live.com`): nó là dịch vụ của
 * bên thứ ba và phải TẢI FILE LÊN mới xem được — tức mỗi lần liếc bản nháp là gửi trọn biên
 * bản nội bộ ra ngoài. Với văn bản có hiệu lực pháp lý thì đó là cái giá không đáng, trong khi
 * `docx-preview` chạy hoàn toàn trong máy người dùng.
 *
 * KHÁC `MinutesPreview`: chỗ kia sửa được nhưng là bản dựng lại; chỗ này giống hệt file tải về
 * nhưng CHỈ ĐỌC. Hai cái bù nhau, nên để cạnh nhau dưới dạng tab chứ không thay thế nhau.
 */

import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";

type Props = {
  filledDocumentId: string;
  /** Đổi số này để buộc render lại sau khi người dùng sửa trường. */
  khoaLamMoi: number;
};

export function WordPreview({ filledDocumentId, khoaLamMoi }: Props) {
  const khung = useRef<HTMLDivElement>(null);
  const [dangTai, setDangTai] = useState(true);
  const [loi, setLoi] = useState<string | null>(null);

  useEffect(() => {
    let huy = false;

    async function ve() {
      setDangTai(true);
      setLoi(null);
      try {
        const blob = await api.getContractFillPreviewDocx(filledDocumentId);
        if (huy || !khung.current) return;

        /* Nạp động: `docx-preview` đụng tới `window`/`document` ngay khi import, nên bundle
           thẳng vào trang sẽ vỡ ở bước server-side render của Next. */
        const { renderAsync } = await import("docx-preview");
        if (huy || !khung.current) return;

        khung.current.innerHTML = "";
        await renderAsync(blob, khung.current, undefined, {
          className: "docx",
          inWrapper: true,
          ignoreWidth: false,
          ignoreHeight: true,
          breakPages: true,
          experimental: true,
        });
      } catch (err) {
        if (!huy) {
          setLoi(
            err instanceof Error ? err.message : "Không render được file Word",
          );
        }
      } finally {
        if (!huy) setDangTai(false);
      }
    }

    void ve();
    return function huyVe() {
      huy = true;
    };
  }, [filledDocumentId, khoaLamMoi]);

  return (
    <div className="word-preview">
      {dangTai ? <p className="word-preview-status">Đang dựng bản Word...</p> : null}
      {loi ? <p className="word-preview-status is-error">{loi}</p> : null}
      <div ref={khung} className="word-preview-canvas" />
    </div>
  );
}
