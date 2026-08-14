"use client";

/**
 * Phát một đoạn ngắn của audio gốc — dùng để nghe lại bằng chứng [F1]/[F2]... dưới câu trả
 * lời chatbot. Tải URL phát (Cloudflare R2 presigned) đúng 1 lần cho cả jobId rồi cache lại,
 * dùng chung 1 thẻ <audio> cho mọi đoạn của cùng file.
 */

import { useCallback, useRef, useState } from "react";

import { api } from "@/lib/api";

type DoanDangPhat = { startMs: number; endMs: number } | null;

export function useAudioSnippet(jobId: string) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlCacheRef = useRef<string | null>(null);
  const [doanDangPhat, setDoanDangPhat] = useState<DoanDangPhat>(null);
  const [dangTai, setDangTai] = useState(false);
  const [loi, setLoi] = useState<string | null>(null);

  const dungLai = useCallback(() => {
    audioRef.current?.pause();
    setDoanDangPhat(null);
  }, []);

  const chuanBiAudio = useCallback(async (): Promise<HTMLAudioElement> => {
    if (!urlCacheRef.current) {
      const { url } = await api.getVoiceAudioUrl(jobId);
      urlCacheRef.current = url;
    }
    if (!audioRef.current) {
      audioRef.current = new Audio(urlCacheRef.current);
    }
    const audio = audioRef.current;
    if (audio.readyState < 1) {
      // HAVE_METADATA chưa sẵn sàng — đợi trước khi seek, không thì currentTime bị bỏ qua
      await new Promise<void>((resolve, reject) => {
        audio.addEventListener("loadedmetadata", () => resolve(), { once: true });
        audio.addEventListener("error", () => reject(new Error("Không tải được audio")), { once: true });
      });
    }
    return audio;
  }, [jobId]);

  const phatDoan = useCallback(
    async (startMs: number, endMs: number) => {
      // Bấm lại đúng đoạn đang phát -> dừng (toggle play/stop)
      if (doanDangPhat && doanDangPhat.startMs === startMs && doanDangPhat.endMs === endMs) {
        dungLai();
        return;
      }

      setLoi(null);
      setDangTai(true);
      try {
        const audio = await chuanBiAudio();

        const dungKhiDuMoc = () => {
          if (audio.currentTime >= endMs / 1000) {
            audio.pause();
            audio.removeEventListener("timeupdate", dungKhiDuMoc);
            setDoanDangPhat(null);
          }
        };
        audio.removeEventListener("timeupdate", dungKhiDuMoc);
        audio.addEventListener("timeupdate", dungKhiDuMoc);
        audio.addEventListener("ended", () => setDoanDangPhat(null), { once: true });

        audio.currentTime = startMs / 1000;
        await audio.play();
        setDoanDangPhat({ startMs, endMs });
      } catch (err) {
        setLoi(err instanceof Error ? err.message : "Không phát được đoạn audio này");
        setDoanDangPhat(null);
      } finally {
        setDangTai(false);
      }
    },
    [chuanBiAudio, doanDangPhat, dungLai],
  );

  return { phatDoan, dungLai, doanDangPhat, dangTai, loi };
}
