export const LIVE_CAPTIONS_PREFERENCE_KEY = "vinavoice.liveCaptionsEnabled";

export interface LiveCaptionMediaPolicy {
  streamPcm: boolean;
  prewarmStreamingStt: boolean;
  showLiveTranscript: boolean;
  recordDurably: true;
}

export function getLiveCaptionMediaPolicy(enabled: boolean): LiveCaptionMediaPolicy {
  return {
    streamPcm: enabled,
    prewarmStreamingStt: enabled,
    showLiveTranscript: enabled,
    // Recording is canonical and deliberately independent from live captions.
    recordDurably: true,
  };
}
