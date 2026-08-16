"use client";

/**
 * Điểm vào của `/dashboard/contracts` — đọc `?filledId=` từ URL (cùng quy ước với
 * `MeetingWorkspace` dùng `useSearchParams` thay vì dynamic route segment) rồi render
 * màn HITL #2 (`FilledDocumentReview`). Điều hướng tới đây sau khi tạo fill thành công
 * ở `VoiceAiPanel.handleDienTuDong`.
 */

import { useSearchParams } from "next/navigation";

import { FilledDocumentReview } from "@/components/contracts/FilledDocumentReview";

export function ContractsPageContent() {
  const searchParams = useSearchParams();
  const filledId = searchParams.get("filledId");

  if (!filledId) {
    return (
      <div className="panel" style={{ padding: "2rem", color: "#6b7385" }}>
        Không tìm thấy tài liệu để xem lại. Hãy quay lại màn Tóm tắt cuộc họp
        và bấm "Điền tự động bằng AI".
      </div>
    );
  }

  return <FilledDocumentReview filledDocumentId={filledId} />;
}
