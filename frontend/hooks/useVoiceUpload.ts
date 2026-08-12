"use client";

import { useState } from "react";

import {
  ApiError,
  api,
} from "@/lib/api";

import type {
  AudioJob,
} from "@/types/voice";


type UploadStatus =
  | "idle"
  | "uploading"
  | "success";


export function useVoiceUpload() {
  const [
    status,
    setStatus,
  ] = useState<UploadStatus>("idle");

  const [
    job,
    setJob,
  ] = useState<AudioJob | null>(null);

  const [
    error,
    setError,
  ] = useState<string | null>(null);


  async function upload(
    file: File,
    title?: string,
  ) {
    setStatus("uploading");
    setError(null);
    setJob(null);

    try {
      const result =
        await api.uploadVoiceJob(
          file,
          title,
        );

      setJob(result);
      setStatus("success");

      return result;
    } catch (err) {
      setStatus("idle");

      setError(
        err instanceof ApiError
          ? err.message
          : "Tải file thất bại",
      );

      return null;
    }
  }


  function reset() {
    setStatus("idle");
    setJob(null);
    setError(null);
  }


  return {
    status,
    job,
    error,
    upload,
    reset,
  };
}