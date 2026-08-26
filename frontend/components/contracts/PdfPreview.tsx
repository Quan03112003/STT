"use client";

/**
 * Bản in PDF — dàn trang THẬT bằng Word/LibreOffice ở máy chủ, hiện bằng trình xem PDF sẵn có
 * của trình duyệt.
 *
 * Đây là bản sát Word nhất trong ba tab: `docx-preview` vẽ lại OOXML bằng HTML/CSS nên lệch ở
 * ngắt dòng, giãn chữ khi căn đều, khoảng cách đoạn tự động và thay thế font; còn PDF chính là
 * kết quả dàn trang, chỉ việc hiển thị lại.
 *
 * Đổi lại: chậm hơn (lần đầu vài giây, sau đó backend đệm theo nội dung file) và CHỈ ĐỌC.
 */

import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";

type Props = {
  filledDocumentId: string;
  /** Đổi số này để dựng lại PDF sau khi người dùng sửa trường. */
  khoaLamMoi: number;
  onLuiVeWord: () => void;
};

export function PdfPreview({ filledDocumentId, khoaLamMoi, onLuiVeWord }: Props) {
  const [url, setUrl] = useState<string | null>(null);
  const [dangTai, setDangTai] = useState(true);
  const [loi, setLoi] = useState<string | null>(null);
  /* Giữ URL đang hiện để thu hồi ĐÚNG cái cũ: thu hồi theo state trong cleanup sẽ bắt phải
     nhau khi hai lần tải chồng lên nhau, và trình duyệt mất luôn blob đang xem. */
  const urlHienTai = useRef<string | null>(null);

  useEffect(() => {
    let huy = false;

    async function tai() {
      setDangTai(true);
      setLoi(null);
      try {
        const blob = await api.getContractFillPreviewPdf(filledDocumentId);
        if (huy) return;
        const moi = URL.createObjectURL(blob);
        if (urlHienTai.current) URL.revokeObjectURL(urlHienTai.current);
        urlHienTai.current = moi;
        setUrl(moi);
      } catch (err) {
        if (huy) return;
        setUrl(null);
        setLoi(
          err instanceof ApiError ? err.message : "Không dựng được bản in PDF",
        );
      } finally {
        if (!huy) setDangTai(false);
      }
    }

    void tai();
    return function huyTai() {
      huy = true;
    };
  }, [filledDocumentId, khoaLamMoi]);

  /* Thu hồi blob cuối cùng khi rời tab — không làm thì mỗi lần sửa một trường lại giữ thêm
     vài trăm KB trong bộ nhớ trình duyệt cho tới lúc tải lại trang. */
  useEffect(() => {
    return function donDep() {
      if (urlHienTai.current) URL.revokeObjectURL(urlHienTai.current);
      urlHienTai.current = null;
    };
  }, []);

  if (loi) {
    return (
      <div className="pdf-preview-loi">
        <p>{loi}</p>
        <button type="button" onClick={onLuiVeWord}>
          Xem bằng tab &quot;Bản Word&quot;
        </button>
      </div>
    );
  }

  return (
    <div className="pdf-preview">
      {dangTai ? (
        <p className="word-preview-status">
          Đang dàn trang bằng Word/LibreOffice — lần đầu mất vài giây.
        </p>
      ) : null}
      {url ? (
        <iframe src={url} title="Bản in PDF của biên bản" className="pdf-preview-frame" />
      ) : null}
    </div>
  );
}
