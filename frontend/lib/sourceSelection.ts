export type SourceSelection =
  | { kind: "audio_job"; id: string }
  | { kind: "meeting"; id: string };

type RefreshSources = {
  audioJobIds: string[] | null;
  meetingIds: string[] | null;
};

/**
 * Canonical identity for the mixed audio/meeting library.
 *
 * List refreshes may replace the object rendered for the selected source, but may not replace
 * an explicit user selection. Only first-load navigation and deleting the selected source may
 * choose a different identity.
 */
export class SourceSelectionState {
  private selected: SourceSelection | null = null;
  private refreshVersion = 0;
  private selectionVersion = 0;
  private handledInitialJobIds = new Set<string>();
  private refreshSelectionVersions = new Map<number, number>();

  get current(): SourceSelection | null {
    return this.selected;
  }

  select(next: SourceSelection): SourceSelection {
    this.selectionVersion += 1;
    this.selected = next;
    return next;
  }

  beginRefresh(): number {
    this.refreshVersion += 1;
    this.refreshSelectionVersions.set(this.refreshVersion, this.selectionVersion);
    return this.refreshVersion;
  }

  isCurrentRefresh(version: number): boolean {
    return version === this.refreshVersion;
  }

  applyRefresh(
    version: number,
    sources: RefreshSources,
    initialJobId?: string,
  ): SourceSelection | null {
    const selectionVersionAtStart = this.refreshSelectionVersions.get(version);
    this.refreshSelectionVersions.delete(version);

    if (version !== this.refreshVersion || selectionVersionAtStart === undefined) {
      return null;
    }

    if (
      initialJobId
      && !this.handledInitialJobIds.has(initialJobId)
      && this.selected === null
      && this.selectionVersion === selectionVersionAtStart
      && sources.audioJobIds?.includes(initialJobId)
    ) {
      this.handledInitialJobIds.add(initialJobId);
      this.selected = { kind: "audio_job", id: initialJobId };
      return this.selected;
    }

    if (initialJobId) {
      // A click made while the first-load request was in flight permanently outranks that default.
      this.handledInitialJobIds.add(initialJobId);
    }

    if (this.selected) {
      const knownIds = this.selected.kind === "audio_job"
        ? sources.audioJobIds
        : sources.meetingIds;
      // A failed list request is not evidence that the selected source disappeared.
      if (knownIds === null || knownIds.includes(this.selected.id)) {
        return this.selected;
      }
    }

    this.selected = fallbackSelection(sources.audioJobIds ?? [], sources.meetingIds ?? []);
    return this.selected;
  }

  delete(
    deleted: SourceSelection,
    audioJobIds: string[],
    meetingIds: string[],
  ): SourceSelection | null {
    if (!sameSelection(this.selected, deleted)) return this.selected;
    this.selectionVersion += 1;
    this.selected = fallbackSelection(audioJobIds, meetingIds);
    return this.selected;
  }
}

export function sameSelection(
  left: SourceSelection | null,
  right: SourceSelection | null,
): boolean {
  return Boolean(left && right && left.kind === right.kind && left.id === right.id);
}

export function fallbackSelection(
  audioJobIds: string[],
  meetingIds: string[],
): SourceSelection | null {
  if (audioJobIds[0]) return { kind: "audio_job", id: audioJobIds[0] };
  if (meetingIds[0]) return { kind: "meeting", id: meetingIds[0] };
  return null;
}
