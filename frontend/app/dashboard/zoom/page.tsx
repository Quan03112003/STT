import { Suspense } from "react";
import { MeetingWorkspace } from "@/components/meetings/MeetingWorkspace";

export default function ZoomPage() {
  return (
    <Suspense fallback={<div style={{ padding: "2rem", color: "#6b7385" }}>Đang tải phòng họp...</div>}>
      <MeetingWorkspace />
    </Suspense>
  );
}
