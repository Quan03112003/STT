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
  onPeerMedia?: (
    userId: string,
    state: { isMuted: boolean; isCameraOff: boolean },
  ) => void;
  onError?: (message: string) => void;
};

function participantDisplayName(participant: RemoteParticipant): string {
  return participant.name?.trim() || participant.identity;
}

function rebuildRemoteStream(
  participant: RemoteParticipant,
): MediaStream | null {
  const stream = new MediaStream();

  for (const publication of participant.trackPublications.values()) {
    if (!publication.track || publication.isSubscribed === false) {
      continue;
    }

    if (
      publication.kind === Track.Kind.Audio ||
      publication.kind === Track.Kind.Video
    ) {
      stream.addTrack(publication.track.mediaStreamTrack);
    }
  }

  return stream.getTracks().length ? stream : null;
}

/**
 * LiveKit SFU:
 * - Connect bằng token lấy từ backend.
 * - Publish mic/camera local.
 * - Subscribe và nhận remote tracks.
 * - WebRTC mesh cũ không còn dùng cho media.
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
  const [remoteStreams, setRemoteStreams] = useState<
    Record<string, MediaStream>
  >({});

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

  const setRemote = useCallback(
    (peerId: string, stream: MediaStream | null) => {
      const key = String(peerId);

      setRemoteStreams((prev) => {
        const next = { ...prev };

        if (stream) {
          next[key] = stream;
        } else {
          delete next[key];
        }

        return next;
      });
    },
    [],
  );

  const syncParticipantMedia = useCallback(
    (participant: RemoteParticipant) => {
      const audioPublication = participant.getTrackPublication(
        Track.Source.Microphone,
      );

      const videoPublication = participant.getTrackPublication(
        Track.Source.Camera,
      );

      peerMediaRef.current?.(participant.identity, {
        isMuted:
          !audioPublication ||
          audioPublication.isMuted ||
          !audioPublication.track,

        isCameraOff:
          !videoPublication ||
          videoPublication.isMuted ||
          !videoPublication.track,
      });
    },
    [],
  );

  /**
   * Đồng bộ trạng thái mic/camera lên:
   * - MediaStream local.
   * - LiveKit LocalParticipant.
   */
  const applyLocalMedia = useCallback(
    (state: { muted?: boolean; camOff?: boolean }) => {
      const stream = localStreamRef.current;
      const room = roomRef.current;

      if (state.muted !== undefined) {
        stream?.getAudioTracks().forEach((track) => {
          track.enabled = !state.muted;
        });

        void room?.localParticipant
          .setMicrophoneEnabled(!state.muted)
          .catch(() => undefined);
      }

      if (state.camOff !== undefined) {
        stream?.getVideoTracks().forEach((track) => {
          track.enabled = !state.camOff;
        });

        void room?.localParticipant
          .setCameraEnabled(!state.camOff)
          .catch(() => undefined);
      }
    },
    [],
  );

  const disconnect = useCallback(async () => {
    const room = roomRef.current;

    roomRef.current = null;
    setRemoteStreams({});

    if (!room) {
      return;
    }

    try {
      await room.disconnect(true);
    } catch {
      // ignore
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
      setRemote(
        participant.identity,
        rebuildRemoteStream(participant),
      );

      syncParticipantMedia(participant);
    };

    room.on(
      RoomEvent.ParticipantConnected,
      (participant: RemoteParticipant) => {
        peerJoinedRef.current?.(
          participant.identity,
          participantDisplayName(participant),
        );

        refreshParticipant(participant);
      },
    );

    room.on(
      RoomEvent.ParticipantDisconnected,
      (participant: RemoteParticipant) => {
        setRemote(participant.identity, null);

        peerLeftRef.current?.(
          participant.identity,
          participantDisplayName(participant),
        );
      },
    );

    room.on(
      RoomEvent.TrackSubscribed,
      (
        _track: RemoteTrack,
        _publication: RemoteTrackPublication,
        participant: RemoteParticipant,
      ) => {
        refreshParticipant(participant);
      },
    );

    room.on(
      RoomEvent.TrackUnsubscribed,
      (
        _track: RemoteTrack,
        _publication: RemoteTrackPublication,
        participant: RemoteParticipant,
      ) => {
        refreshParticipant(participant);
      },
    );

    room.on(
      RoomEvent.TrackMuted,
      (_publication, participant) => {
        if (participant.isLocal) {
          return;
        }

        refreshParticipant(
          participant as RemoteParticipant,
        );
      },
    );

    room.on(
      RoomEvent.TrackUnmuted,
      (_publication, participant) => {
        if (participant.isLocal) {
          return;
        }

        refreshParticipant(
          participant as RemoteParticipant,
        );
      },
    );

    room.on(RoomEvent.Disconnected, () => {
      if (!cancelled) {
        setRemoteStreams({});
      }
    });

    void (async () => {
      try {
        const credentials = await api.getLiveKitToken(meetingId);

        if (cancelled) {
          return;
        }

        const envUrl =
          typeof process !== "undefined"
            ? process.env.NEXT_PUBLIC_LIVEKIT_URL?.trim()
            : undefined;

        const url = envUrl || credentials.url;

        await room.connect(url, credentials.token);

        if (cancelled) {
          await room.disconnect(true);
          return;
        }

        const stream = localStreamRef.current;

        if (stream) {
          const audioTrack = stream.getAudioTracks()[0];
          const videoTrack = stream.getVideoTracks()[0];

          if (audioTrack) {
            await room.localParticipant.publishTrack(
              audioTrack,
              {
                source: Track.Source.Microphone,
                name: "microphone",
              },
            );
          }

          if (videoTrack) {
            await room.localParticipant.publishTrack(
              videoTrack,
              {
                source: Track.Source.Camera,
                name: "camera",
              },
            );
          }

          await room.localParticipant.setMicrophoneEnabled(
            Boolean(audioTrack?.enabled),
          );

          await room.localParticipant.setCameraEnabled(
            Boolean(videoTrack?.enabled),
          );
        }

        for (const participant of room.remoteParticipants.values()) {
          peerJoinedRef.current?.(
            participant.identity,
            participantDisplayName(participant),
          );

          refreshParticipant(participant);
        }
      } catch (err) {
        if (cancelled) {
          return;
        }

        const message =
          err instanceof Error
            ? err.message
            : "Không kết nối được LiveKit";

        errorRef.current?.(message);

        try {
          await room.disconnect(true);
        } catch {
          // ignore
        }

        if (roomRef.current === room) {
          roomRef.current = null;
        }
      }
    })();

    return () => {
      cancelled = true;

      if (roomRef.current === room) {
        roomRef.current = null;
      }

      void room.disconnect(true).catch(() => undefined);

      setRemoteStreams({});
    };
  }, [
    enabled,
    meetingId,
    userId,
    localStream,
    setRemote,
    syncParticipantMedia,
  ]);

  return {
    remoteStreams,
    applyLocalMedia,
    disconnect,
  };
}