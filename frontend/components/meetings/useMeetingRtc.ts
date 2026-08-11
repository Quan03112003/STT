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
  /** Ai đó vào phòng / vào lại — clear left_at trên UI ngay */
  onPeerJoined?: (userId: string, fullName?: string) => void;
  onPeerMedia?: (userId: string, state: { isMuted: boolean; isCameraOff: boolean }) => void;
};

function isDeadPc(pc: RTCPeerConnection) {
  return (
    pc.signalingState === "closed"
    || pc.connectionState === "closed"
    || pc.connectionState === "failed"
    || pc.iceConnectionState === "closed"
    || pc.iceConnectionState === "failed"
  );
}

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
  onPeerJoined,
  onPeerMedia,
}: Props) {
  const [remoteStreams, setRemoteStreams] = useState<Record<string, MediaStream>>({});
  const pcRef = useRef<Map<string, RTCPeerConnection>>(new Map());
  const wsRef = useRef<WebSocket | null>(null);
  const localStreamRef = useRef<MediaStream | null>(localStream);
  const endedRef = useRef(onMeetingEnded);
  const peerLeftRef = useRef(onPeerLeft);
  const peerJoinedRef = useRef(onPeerJoined);
  const peerMediaRef = useRef(onPeerMedia);
  /** ICE đến trước remote SDP — xếp hàng rồi add sau. */
  const pendingIceRef = useRef<Map<string, RTCIceCandidateInit[]>>(new Map());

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
    peerJoinedRef.current = onPeerJoined;
  }, [onPeerJoined]);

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
    const pendingIce = pendingIceRef.current;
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
        pc.onconnectionstatechange = null;
        try {
          pc.close();
        } catch { /* ignore */ }
        peers.delete(key);
      }
      pendingIce.delete(key);
      setRemote(key, null);
    }

    function ensurePeer(peerId: string): RTCPeerConnection {
      const key = String(peerId);
      let pc = peers.get(key);
      if (pc && isDeadPc(pc)) {
        closePeer(key);
        pc = undefined;
      }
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
        if (inbound) {
          setRemote(key, inbound);
          return;
        }
        if (event.track) {
          // Gộp track vào stream hiện có (audio/video đến tách lượt)
          setRemoteStreams((prev) => {
            const existing = prev[key];
            if (existing) {
              const has = existing.getTracks().some((t) => t.id === event.track.id);
              if (!has) existing.addTrack(event.track);
              return { ...prev, [key]: existing };
            }
            return { ...prev, [key]: new MediaStream([event.track]) };
          });
        }
      };

      pc.onconnectionstatechange = () => {
        if (pc!.connectionState === "failed" || pc!.connectionState === "closed") {
          // PC chết — gỡ để lần peer-joined / callPeer sau tạo mới
          if (peers.get(key) === pc) closePeer(key);
        }
      };

      return pc;
    }

    /** Chỉ phía userId nhỏ hơn tạo offer (tránh glare). force=true khi ai đó vào lại. */
    async function callPeer(peerId: string, force = false) {
      const key = String(peerId);
      if (key === myId) return;
      if (myId > key) return;

      if (force) closePeer(key);

      let pc = ensurePeer(key);
      if (pc.signalingState !== "stable") {
        closePeer(key);
        pc = ensurePeer(key);
      }

      try {
        const offer = await pc.createOffer({ offerToReceiveAudio: true, offerToReceiveVideo: true });
        if (cancelled || peers.get(key) !== pc) return;
        await pc.setLocalDescription(offer);
        if (wsRef.current?.readyState === WebSocket.OPEN) {
          wsRef.current.send(
            JSON.stringify({
              type: "signal",
              to: key,
              data: { sdp: pc.localDescription },
            }),
          );
        }
      } catch {
        /* ignore renegotiation races */
      }
    }

    async function flushIce(peerId: string, pc: RTCPeerConnection) {
      const key = String(peerId);
      const queued = pendingIce.get(key);
      if (!queued?.length) return;
      pendingIce.set(key, []);
      for (const candidate of queued) {
        try {
          await pc.addIceCandidate(candidate);
        } catch { /* ignore */ }
      }
    }

    async function handleSignal(from: string, data: SignalData) {
      const key = String(from);

      if ("sdp" in data && data.sdp) {
        const desc = data.sdp;

        if (desc.type === "offer") {
          const existing = peers.get(key);
          // Glare: cả hai cùng offer — phía userId lớn hơn (polite) rollback / nhận offer mới
          if (existing && existing.signalingState === "have-local-offer") {
            if (myId < key) {
              // Impolite: giữ offer của mình, bỏ offer đối phương
              return;
            }
            closePeer(key);
          } else if (existing && isDeadPc(existing)) {
            closePeer(key);
          } else if (existing && existing.signalingState !== "stable" && existing.signalingState !== "have-remote-offer") {
            // PC kẹt sau leave/rejoin → tạo mới
            closePeer(key);
          }
        }

        const pc = ensurePeer(key);
        try {
          await pc.setRemoteDescription(desc);
          await flushIce(key, pc);
          if (desc.type === "offer") {
            const answer = await pc.createAnswer();
            if (cancelled || peers.get(key) !== pc) return;
            await pc.setLocalDescription(answer);
            wsRef.current?.send(
              JSON.stringify({
                type: "signal",
                to: key,
                data: { sdp: pc.localDescription },
              }),
            );
          }
        } catch {
          // SDP lỗi (thường do PC cũ) → đóng, lần signal/peer sau sẽ tạo lại
          closePeer(key);
        }
        return;
      }

      if ("candidate" in data && data.candidate) {
        const pc = peers.get(key);
        if (!pc || !pc.remoteDescription) {
          const list = pendingIce.get(key) ?? [];
          list.push(data.candidate);
          pendingIce.set(key, list);
          return;
        }
        try {
          await pc.addIceCandidate(data.candidate);
        } catch {
          /* ignore late candidates */
        }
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
        // Người mới vào: nối sạch tới mọi peer đang có
        message.peers.forEach((peerId) => {
          void callPeer(peerId, true);
        });
      } else if (message.type === "peer-joined" && message.userId) {
        // Ai đó vào lại / vào mới: đóng PC cũ (nếu còn) rồi offer lại
        const peerId = String(message.userId);
        closePeer(peerId);
        peerJoinedRef.current?.(peerId, message.fullName);
        void callPeer(peerId, true);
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
      pendingIce.clear();
      setRemoteStreams({});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, meetingId, userId]);

  return { remoteStreams, applyLocalMedia };
}
