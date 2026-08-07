"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "@/lib/api";
import { authStore } from "@/lib/authStore";

const ICE_SERVERS: RTCIceServer[] = [{ urls: "stun:stun.l.google.com:19302" }];

type SignalData =
  | { sdp: RTCSessionDescriptionInit }
  | { candidate: RTCIceCandidateInit };

type Props = {
  meetingId: string | null;
  userId: string | null;
  localStream: MediaStream | null;
  enabled: boolean;
  onMeetingEnded?: () => void;
  onPeerLeft?: (userId: string, fullName?: string) => void;
  onPeerMedia?: (userId: string, state: { isMuted: boolean; isCameraOff: boolean }) => void;
};

/**
 * WebRTC mesh: mỗi user kết nối peer-to-peer với mọi người còn lại trong phòng.
 * Signaling đi qua FastAPI WebSocket `/api/v1/meetings/{id}/ws`.
 */
export function useMeetingRtc({
  meetingId,
  userId,
  localStream,
  enabled,
  onMeetingEnded,
  onPeerLeft,
  onPeerMedia,
}: Props) {
  const [remoteStreams, setRemoteStreams] = useState<Record<string, MediaStream>>({});
  const pcRef = useRef<Map<string, RTCPeerConnection>>(new Map());
  const wsRef = useRef<WebSocket | null>(null);
  const localStreamRef = useRef<MediaStream | null>(localStream);
  const endedRef = useRef(onMeetingEnded);
  const peerLeftRef = useRef(onPeerLeft);
  const peerMediaRef = useRef(onPeerMedia);

  useEffect(() => {
    localStreamRef.current = localStream;
  }, [localStream]);

  useEffect(() => {
    endedRef.current = onMeetingEnded;
  }, [onMeetingEnded]);

  useEffect(() => {
    peerLeftRef.current = onPeerLeft;
  }, [onPeerLeft]);

  useEffect(() => {
    peerMediaRef.current = onPeerMedia;
  }, [onPeerMedia]);

  /** Đồng bộ mic/cam lên MediaStream + mọi RTCRtpSender (bên kia nhận ngay). */
  const applyLocalMedia = useCallback((state: { muted?: boolean; camOff?: boolean }) => {
    const stream = localStreamRef.current;
    if (state.muted !== undefined) {
      stream?.getAudioTracks().forEach((track) => {
        track.enabled = !state.muted;
      });
    }
    if (state.camOff !== undefined) {
      stream?.getVideoTracks().forEach((track) => {
        track.enabled = !state.camOff;
      });
    }
    for (const pc of pcRef.current.values()) {
      for (const sender of pc.getSenders()) {
        if (!sender.track) continue;
        if (state.muted !== undefined && sender.track.kind === "audio") {
          sender.track.enabled = !state.muted;
        }
        if (state.camOff !== undefined && sender.track.kind === "video") {
          sender.track.enabled = !state.camOff;
        }
      }
    }
  }, []);

  useEffect(() => {
    if (!enabled || !meetingId || !userId || !localStream) return;

    let cancelled = false;
    const peers = pcRef.current;
    const myId = String(userId);

    function setRemote(peerId: string, stream: MediaStream | null) {
      const key = String(peerId);
      setRemoteStreams((prev) => {
        const next = { ...prev };
        if (!stream) delete next[key];
        else next[key] = stream;
        return next;
      });
    }

    function closePeer(peerId: string) {
      const key = String(peerId);
      const pc = peers.get(key);
      if (pc) {
        pc.onicecandidate = null;
        pc.ontrack = null;
        pc.close();
        peers.delete(key);
      }
      setRemote(key, null);
    }

    function ensurePeer(peerId: string): RTCPeerConnection {
      const key = String(peerId);
      let pc = peers.get(key);
      if (pc) return pc;

      pc = new RTCPeerConnection({ iceServers: ICE_SERVERS });
      peers.set(key, pc);

      const stream = localStreamRef.current;
      stream?.getTracks().forEach((track) => pc!.addTrack(track, stream));

      pc.onicecandidate = (event) => {
        if (!event.candidate || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
        wsRef.current.send(
          JSON.stringify({
            type: "signal",
            to: key,
            data: { candidate: event.candidate.toJSON() },
          }),
        );
      };

      pc.ontrack = (event) => {
        const [inbound] = event.streams;
        if (inbound) setRemote(key, inbound);
        else if (event.track) {
          const ms = new MediaStream([event.track]);
          setRemote(key, ms);
        }
      };

      return pc;
    }

    async function callPeer(peerId: string) {
      const key = String(peerId);
      if (key === myId) return;
      // Tránh glare: chỉ 1 phía tạo offer (userId nhỏ hơn)
      if (myId > key) return;
      const pc = ensurePeer(key);
      if (pc.signalingState !== "stable") return;
      try {
        const offer = await pc.createOffer({ offerToReceiveAudio: true, offerToReceiveVideo: true });
        await pc.setLocalDescription(offer);
        wsRef.current?.send(
          JSON.stringify({
            type: "signal",
            to: key,
            data: { sdp: pc.localDescription },
          }),
        );
      } catch {
        /* ignore renegotiation races */
      }
    }

    async function handleSignal(from: string, data: SignalData) {
      const key = String(from);
      const pc = ensurePeer(key);
      try {
        if ("sdp" in data && data.sdp) {
          const desc = data.sdp;
          await pc.setRemoteDescription(desc);
          if (desc.type === "offer") {
            const answer = await pc.createAnswer();
            await pc.setLocalDescription(answer);
            wsRef.current?.send(
              JSON.stringify({
                type: "signal",
                to: key,
                data: { sdp: pc.localDescription },
              }),
            );
          }
        } else if ("candidate" in data && data.candidate) {
          try {
            await pc.addIceCandidate(data.candidate);
          } catch {
            /* ignore late candidates */
          }
        }
      } catch {
        /* ignore SDP races */
      }
    }

    const token = authStore.getToken();
    if (!token) return;

    const wsBase = API_BASE_URL.replace(/^http/, "ws");
    const ws = new WebSocket(`${wsBase}/api/v1/meetings/${meetingId}/ws?token=${encodeURIComponent(token)}`);
    wsRef.current = ws;

    ws.onmessage = (event) => {
      if (cancelled) return;
      let message: {
        type: string;
        peers?: string[];
        userId?: string;
        fullName?: string;
        from?: string;
        data?: SignalData;
        isMuted?: boolean;
        isCameraOff?: boolean;
      };
      try {
        message = JSON.parse(String(event.data));
      } catch {
        return;
      }

      if (message.type === "peers" && Array.isArray(message.peers)) {
        message.peers.forEach((peerId) => {
          void callPeer(peerId);
        });
      } else if (message.type === "peer-joined" && message.userId) {
        void callPeer(message.userId);
      } else if (message.type === "peer-left" && message.userId) {
        closePeer(message.userId);
        peerLeftRef.current?.(String(message.userId), message.fullName);
      } else if (message.type === "media-state" && message.userId) {
        const peerId = String(message.userId);
        if (peerId === myId) return;
        peerMediaRef.current?.(peerId, {
          isMuted: Boolean(message.isMuted),
          isCameraOff: Boolean(message.isCameraOff),
        });
      } else if (message.type === "signal" && message.from && message.data) {
        void handleSignal(message.from, message.data);
      } else if (message.type === "meeting-ended") {
        endedRef.current?.();
      }
    };

    return () => {
      cancelled = true;
      try {
        ws.close();
      } catch { /* ignore */ }
      if (wsRef.current === ws) wsRef.current = null;
      [...peers.keys()].forEach(closePeer);
      setRemoteStreams({});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, meetingId, userId]);

  return { remoteStreams, applyLocalMedia };
}
