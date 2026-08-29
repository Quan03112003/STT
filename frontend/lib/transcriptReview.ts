import type { MeetingTranscript } from "@/types/meeting";
import type { CuratorSpan } from "@/types/voice";
import { chamTungTu } from "./hitlUi.ts";

export type TranscriptReviewWord = {
  text: string;
  start_ms: number;
  end_ms: number;
  p: number | null;
};

export type TranscriptReviewRow = {
  key: string;
  id: string;
  start_ms: number;
  end_ms: number;
  speaker_user_id: string | null;
  speaker_label: string | null;
  speaker_name: string;
  avatar_url: string | null;
  text_raw: string;
  original_text: string;
  confidence: number | null;
  needs_review: boolean;
  words: TranscriptReviewWord[] | null;
  /** Bản hiển thị (đã làm sạch nếu có) — khác `text_raw` khi Curator/người dùng đã sửa. */
  text_display: string;
  /** "curator" | "human" | null. Xem `curatorSpans.buildChuHienThi`. */
  text_cleaned_by: string | null;
  curator_spans: CuratorSpan[] | null;
  curator_unresolved: boolean;
};

export type TranscriptWarning = {
  key: string;
  row_key: string;
  row_index: number;
  word_index: number;
  text: string;
  start_ms: number;
  end_ms: number;
  probability: number;
  speaker_name: string;
  segment_start_ms: number;
};

export type TranscriptWordToken = TranscriptReviewWord & {
  key: string;
  word_index: number;
  is_warning: boolean;
  is_resolved: boolean;
};

export function formatTranscriptTimestamp(ms: number): string {
  const totalSeconds = Math.floor(Math.max(0, ms) / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return hours > 0
    ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

export function getSpeakerInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  const first = Array.from(words[0])[0] ?? "";
  const last = Array.from(words.at(-1) ?? "")[0] ?? "";
  return `${first}${words.length > 1 ? last : ""}`.toLocaleUpperCase("vi-VN");
}

export function getSpeakerColorIndex(name: string): number {
  return Array.from(name).reduce((hash, character) => hash + (character.codePointAt(0) ?? 0), 0) % 4;
}

export function prepareTranscriptReviewRows(transcript: MeetingTranscript): TranscriptReviewRow[] {
  const speakers = transcript.speakers ?? [];
  const speakersByUserId = new Map(speakers.map((speaker) => [speaker.speaker_user_id, speaker]));
  const speakersByLabel = new Map(speakers.map((speaker) => [speaker.speaker_label.trim(), speaker]));
  const fallbackNames = new Map<string, string>();
  let fallbackNumber = 0;

  return (transcript.blocks ?? [])
    .flatMap((block) => block.segments ?? [])
    .map((segment, sourceIndex) => ({ segment, sourceIndex }))
    .sort((left, right) => (
      left.segment.start_ms - right.segment.start_ms
      || left.segment.id.localeCompare(right.segment.id, undefined, { numeric: true })
      || left.sourceIndex - right.sourceIndex
    ))
    .map(({ segment, sourceIndex }) => {
      const segmentLabel = segment.speaker_label?.trim() || "";
      const speaker = (segment.speaker_user_id ? speakersByUserId.get(segment.speaker_user_id) : undefined)
        || (segmentLabel ? speakersByLabel.get(segmentLabel) : undefined)
        || (speakers.length === 1 ? speakers[0] : undefined);
      const existingLabel = segment.speaker_label?.trim() || speaker?.speaker_label?.trim() || "";
      const fallbackKey = segment.speaker_user_id || existingLabel || "unknown";
      let fallbackName = existingLabel || fallbackNames.get(fallbackKey);
      if (!speaker?.display_name?.trim() && !fallbackName) {
        fallbackNumber += 1;
        fallbackName = `Người nói ${fallbackNumber}`;
        fallbackNames.set(fallbackKey, fallbackName);
      }
      const speakerName = speaker?.display_name?.trim() || fallbackName || "Người nói";
      const text = segment.text_raw ?? "";
      return {
        key: `${segment.id || "segment"}-${sourceIndex}`,
        id: segment.id,
        start_ms: segment.start_ms,
        end_ms: segment.end_ms,
        speaker_user_id: segment.speaker_user_id,
        speaker_label: segment.speaker_label,
        speaker_name: speakerName,
        avatar_url: speaker?.avatar_url ?? null,
        text_raw: text,
        original_text: text,
        confidence: segment.confidence ?? null,
        needs_review: segment.needs_review ?? false,
        words: segment.words?.map((word) => ({ ...word })) ?? null,
        text_display: (segment.text_cleaned || segment.text_raw) ?? "",
        text_cleaned_by: segment.text_cleaned_by ?? null,
        curator_spans: segment.curator_spans ?? null,
        curator_unresolved: segment.curator_unresolved === true,
      };
    });
}

export function transcriptWarningKey(rowKey: string, wordIndex: number): string {
  return `${rowKey}:word:${wordIndex}`;
}

export function buildTranscriptWordTokens(
  row: TranscriptReviewRow,
  threshold: number,
  resolvedKeys: ReadonlySet<string> = new Set(),
): TranscriptWordToken[] {
  return chamTungTu(row.words, threshold).map((word, wordIndex) => {
    const key = transcriptWarningKey(row.key, wordIndex);
    return {
      text: word.text,
      start_ms: word.start_ms,
      end_ms: word.end_ms,
      p: word.p,
      key,
      word_index: wordIndex,
      is_warning: row.needs_review && word.te && !resolvedKeys.has(key),
      is_resolved: word.te && (!row.needs_review || resolvedKeys.has(key)),
    };
  });
}

export function buildTranscriptWarnings(
  rows: TranscriptReviewRow[],
  threshold: number,
): TranscriptWarning[] {
  return rows.flatMap((row, rowIndex) => (
    buildTranscriptWordTokens(row, threshold)
      .filter((word) => word.is_warning && word.p !== null)
      .map((word) => ({
        key: word.key,
        row_key: row.key,
        row_index: rowIndex,
        word_index: word.word_index,
        text: word.text,
        start_ms: word.start_ms,
        end_ms: word.end_ms,
        probability: word.p as number,
        speaker_name: row.speaker_name,
        segment_start_ms: row.start_ms,
      }))
  ));
}

function replaceWhitespaceToken(text: string, wordIndex: number, replacement: string): string {
  const matches = Array.from(text.matchAll(/\S+/gu));
  const match = matches[wordIndex];
  if (!match || match.index === undefined) return text;
  return `${text.slice(0, match.index)}${replacement.trim()}${text.slice(match.index + match[0].length)}`;
}

export function applyTranscriptWarningCorrection(
  rows: TranscriptReviewRow[],
  warning: TranscriptWarning,
  replacement: string,
): TranscriptReviewRow[] {
  return rows.map((row) => {
    if (row.key !== warning.row_key) return row;
    const words = row.words?.map((word, index) => (
      index === warning.word_index ? { ...word, text: replacement.trim() } : word
    )) ?? null;
    return {
      ...row,
      text_raw: replaceWhitespaceToken(row.text_raw, warning.word_index, replacement),
      words,
    };
  });
}

export function warningContextText(
  row: TranscriptReviewRow,
  wordIndex: number,
  radius: number = 5,
): string {
  if (!row.words?.length) return row.text_raw;
  const start = Math.max(0, wordIndex - radius);
  const end = Math.min(row.words.length, wordIndex + radius + 1);
  const before = start > 0 ? "…" : "";
  const after = end < row.words.length ? "…" : "";
  return `${before}${row.words.slice(start, end).map((word) => word.text).join(" ")}${after}`;
}

export function adjacentUnresolvedWarning(
  warnings: TranscriptWarning[],
  resolvedKeys: ReadonlySet<string>,
  currentKey: string | null,
  direction: 1 | -1,
): TranscriptWarning | null {
  const unresolved = warnings.filter((warning) => !resolvedKeys.has(warning.key));
  if (unresolved.length === 0) return null;
  const currentIndex = unresolved.findIndex((warning) => warning.key === currentKey);
  if (currentIndex < 0) return direction > 0 ? unresolved[0] : unresolved.at(-1) ?? null;
  return unresolved[(currentIndex + direction + unresolved.length) % unresolved.length];
}

export function resolveTranscriptWarning(
  resolvedKeys: ReadonlySet<string>,
  warningKey: string,
): Set<string> {
  const next = new Set(resolvedKeys);
  next.add(warningKey);
  return next;
}

export function transcriptWordsMatchText(row: TranscriptReviewRow): boolean {
  if (!row.words?.length) return false;
  const normalize = (value: string) => value.trim().replace(/\s+/gu, " ");
  return normalize(row.words.map((word) => word.text).join(" ")) === normalize(row.text_raw);
}

export function updateTranscriptReviewRow(
  rows: TranscriptReviewRow[],
  key: string,
  text: string,
): TranscriptReviewRow[] {
  return rows.map((row) => (row.key === key ? { ...row, text_raw: text } : row));
}

export function buildTranscriptReviewPayload(rows: TranscriptReviewRow[]) {
  return {
    segments: rows.map((row) => ({
      start_ms: row.start_ms,
      speaker_user_id: row.speaker_user_id,
      text_raw: row.text_raw,
    })),
  };
}
