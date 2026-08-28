export type SpeakerIdentityDefault = {
  canonical: string;
  suggestedName: string | null;
  matchStatus: "high_confidence" | "review" | null;
};

/** Add defaults only for untouched fields; typed/manual values always win later refreshes. */
export function mergeSpeakerNameDefaults(
  current: Record<string, string>,
  roles: SpeakerIdentityDefault[],
): Record<string, string> {
  const next = { ...current };
  for (const role of roles) {
    if (next[role.canonical] !== undefined) continue;
    const isRealName = !/^SPEAKER_\d+$/i.test(role.canonical);
    next[role.canonical] = isRealName
      ? role.canonical
      : role.matchStatus === "high_confidence"
        ? role.suggestedName ?? ""
        : "";
  }
  return next;
}
