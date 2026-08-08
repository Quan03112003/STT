"use client";

import {
  useCallback,
  useEffect,
  useState,
} from "react";

import {
  ApiError,
  api,
} from "@/lib/api";

import type {
  DashboardOverview,
} from "@/types/dashboard";


export function useDashboard() {
  const [
    data,
    setData,
  ] = useState<DashboardOverview | null>(
    null,
  );

  const [
    loading,
    setLoading,
  ] = useState(true);

  const [
    error,
    setError,
  ] = useState<string | null>(
    null,
  );


  const load = useCallback(
    async () => {
      setLoading(true);
      setError(null);

      try {
        const result =
          await api
            .getDashboardOverview();

        setData(result);
      } catch (err) {
        setError(
          err instanceof ApiError
            ? err.message
            : "Không thể tải dữ liệu Dashboard",
        );
      } finally {
        setLoading(false);
      }
    },
    [],
  );


  useEffect(() => {
    void load();
  }, [load]);


  return {
    data,
    loading,
    error,
    reload: load,
  };
}