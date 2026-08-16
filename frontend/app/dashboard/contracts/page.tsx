import { Suspense } from "react";

import { ContractsPageContent } from "@/components/contracts/ContractsPageContent";

export default function ContractsPage() {
  return (
    <Suspense
      fallback={
        <div style={{ padding: "2rem", color: "#6b7385" }}>
          Đang tải...
        </div>
      }
    >
      <ContractsPageContent />
    </Suspense>
  );
}
