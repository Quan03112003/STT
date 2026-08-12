"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Room,
  RoomEvent,
  Track,
  type RemoteParticipant,
  type RemoteTrack,
  type RemoteTrackPublication,
} from "livekit-client";
import { api } from "@/lib/api";

type Props = {
  meetingId: string | null;
  userId: string | null;
  localStream: MediaStream | null;
  enabled: boolean;
  onPeerLeft?: (userId: string, fullName?: string) => void;
  onPeerJoined?: (userId: string, fullName?: string) => void;
  onPeerMedia?: (userId: string, state: { isMuted: boolean; isCameraOff: boolean }) => void;
  onError?: (message: string) => void;
};

function participantDisplayName(p: RemoteParticipant): string {
  return p.name?.trim() || p.identity;
}

function rebuildRemoteStream(participant: RemoteParticipant): MediaStream | null {
  const stream = new MediaStream();
  for (const pub of participant.trackPublications.values()) {
    if (!pub.track || pub.isSubscribed === false) continue;
    if (pub.kind === Track.Kind.Audio || pub.kind === Track.Kind.Video) {
      stream.addTrack(pub.track.mediaStreamTrack);
    }
  }
  return stream.getTracks().length ? stream : null;
}

/**
 * LiveKit SFU: connect bằng token từ backend, publish mic/cam local, nhận remote tracks.
 * Signaling mesh WebRTC cũ không còn dùng cho media.
 */
export function useLiveKitRoom({
  meetingId,
  userId,
  localStream,
  enabled,
  onPeerLeft,
  onPeerJoined,
  onPeerMedia,
  onError,
}: Props) {
  const [remoteStreams, setRemoteStreams] = useState<Record<string, MediaStream>>({});
  const roomRef = useRef<Room | null>(null);
  const localStreamRef = useRef<MediaStream | null>(localStream);
  const peerLeftRef = useRef(onPeerLeft);
  const peerJoinedRef = useRef(onPeerJoined);
  const peerMediaRef = useRef(onPeerMedia);
  const errorRef = useRef(onError);

  useEffect(() => {
    localStreamRef.current = localStream;
  }, [localStream]);

  useEffect(() => {
    peerLeftRef.current = onPeerLeft;
  }, [onPeerLeft]);

  useEffect(() => {
    peerJoinedRef.current = onPeerJoined;
  }, [onPeerJoined]);

  useEffect(() => {
    peerMediaRef.current = onPeerMedia;
  }, [onPeerMedia]);

  useEffect(() => {
    errorRef.current = onError;
  }, [onError]);

  const setRemote = useCallback((peerId: string, stream: MediaStream | null) => {
    const key = String(peerId);
    setRemoteStreams((prev) => {
      const next = { ...prev };
      if (!stream) delete next[key];
      else next[key] = stream;
      return next;
    });
  }, []);

  const syncParticipantMedia = useCallback((participant: RemoteParticipant) => {
    const audioPub = participant.getTrackPublication(Track.Source.Microphone);
    const videoPub = participant.getTrackPublication(Track.Source.Camera);
    peerMediaRef.current?.(participant.identity, {
      isMuted: !audioPub || audioPub.isMuted || !audioPub.track,
      isCameraOff: !videoPub || videoPub.isMuted || !videoPub.track,
    });
  }, []);

  /** Đồng bộ mic/cam lên LocalParticipant + MediaStream tracks. */
  const applyLocalMedia = useCallback((state: { muted?: boolean; camOff?: boolean }) => {
    const stream = localStreamRef.current;
    const room = roomRef.current;
    if (state.muted !== undefined) {
      stream?.getAudioTracks().forEach((track) => {
        track.enabled = !state.muted;
      });
      void room?.localParticipant.setMicrophoneEnabled(!state.muted).catch(() => undefined);
    }
    if (state.camOff !== undefined) {
      stream?.getVideoTracks().forEach((track) => {
        track.enabled = !state.camOff;
      });
      void room?.localParticipant.setCameraEnabled(!state.camOff).catch(() => undefined);
    }
  }, []);

  const disconnect = useCallback(async () => {
    const room = roomRef.current;
    roomRef.current = null;
    setRemoteStreams({});
    if (!room) return;
    try {
      await room.disconnect(true);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    if (!enabled || !meetingId || !userId || !localStream) {
      return;
    }

    let cancelled = false;
    const room = new Room({
      adaptiveStream: true,
      dynacast: true,
    });
    roomRef.current = room;

    const refreshParticipant = (participant: RemoteParticipant) => {
      setRemote(participant.identity, rebuildRemoteStream(participant));
      syncParticipantMedia(participant);
    };

    room.on(RoomEvent.ParticipantConnected, (participant: RemoteParticipant) => {
      peerJoinedRef.current?.(participant.identity, participantDisplayName(participant));
      refreshParticipant(participant);
    });

    room.on(RoomEvent.ParticipantDisconnected, (participant: RemoteParticipant) => {
      setRemote(participant.identity, null);
      peerLeftRef.current?.(participant.identity, participantDisplayName(participant));
    });

    room.on(
      RoomEvent.TrackSubscribed,
      (_track: RemoteTrack, _publication: RemoteTrackPublication, participant: RemoteParticipant) => {
        refreshParticipant(participant);
      },
    );

    room.on(
      RoomEvent.TrackUnsubscribed,
      (_track: RemoteTrack, _publication: RemoteTrackPublication, participant: RemoteParticipant) => {
        refreshParticipant(participant);
      },
    );

    room.on(RoomEvent.TrackMuted, (_publication, participant) => {
      if (participant.isLocal) return;
      refreshParticipant(participant as RemoteParticipant);
    });

    room.on(RoomEvent.TrackUnmuted, (_publication, participant) => {
      if (participant.isLocal) return;
      refreshParticipant(participant as RemoteParticipant);
    });

    room.on(RoomEvent.Disconnected, () => {
      if (!cancelled) setRemoteStreams({});
    });

    (async () => {
      try {
        const creds = await api.getLiveKitToken(meetingId);
        if (cancelled) return;

        const url =
          (typeof process !== "undefined" && process.env.NEXT_PUBLIC_LIVEKIT_URL?.trim())
          || creds.url;

        await room.connect(url, creds.token);
        if (cancelled) {
          await room.disconnect(true);
          return;
        }

        const stream = localStreamRef.current;
        if (stream) {
          const audio = stream.getAudioTracks()[0];
          const video = stream.getVideoTracks()[0];
          if (audio) {
            await room.localParticipant.publishTrack(audio, {
              source: Track.Source.Microphone,
              name: "microphone",
            });
          }
          if (video) {
            await room.localParticipant.publishTrack(video, {
              source: Track.Source.Camera,
              name: "camera",
            });
          }
          // Áp trạng thái enabled hiện tại (prejoin mute/cam off)
          await room.localParticipant.setMicrophoneEnabled(Boolean(audio?.enabled));
          await room.localParticipant.setCameraEnabled(Boolean(video?.enabled));
        }

        for (const participant of room.remoteParticipants.values()) {
          peerJoinedRef.current?.(participant.identity, participantDisplayName(participant));
          refreshParticipant(participant);
        }
      } catch (err) {
        if (cancelled) return;
        const message =
          err instanceof Error ? err.message : "Không kết nối được LiveKit";
        errorRef.current?.(message);
        try {
          await room.disconnect(true);
        } catch {
          /* ignore */
        }
        if (roomRef.current === room) roomRef.current = null;
      }
    })();

    return () => {
      cancelled = true;
      if (roomRef.current === room) roomRef.current = null;
      void room.disconnect(true).catch(() => undefined);
      setRemoteStreams({});
    };
  }, [enabled, meetingId, userId, localStream, setRemote, syncParticipantMedia]);

  return { remoteStreams, applyLocalMedia, disconnect };
}
