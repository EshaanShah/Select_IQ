/** Brief rules mirrored from backend/src/selectiq/application/project_service.py. */
export const minBriefLength = 3;
// About 60-70 CLIP tokens of ordinary English: short enough to be encoded in one sharp piece.
export const maxBriefLength = 300;

/** Length in characters as the server counts them (code points, so an emoji counts once). */
export function characterCount(text: string): number {
  return Array.from(text).length;
}

export function briefProblem(prompt: string): string | null {
  const text = prompt.trim();
  const length = characterCount(text);
  if (!text) return "Enter a creative brief; the brief cannot be blank.";
  if (length < minBriefLength) {
    return `The brief is too short. Use at least ${minBriefLength} characters.`;
  }
  if (length > maxBriefLength) {
    return `The brief is too long (${length} characters). Keep it to ${maxBriefLength} characters so the image model reads all of it.`;
  }
  if (!/\p{L}/u.test(text)) return "The brief must contain words, not only numbers or punctuation.";
  const characters = new Set(Array.from(text.replace(/\s/gu, "").toLocaleLowerCase()));
  if (characters.size === 1) {
    return "The brief repeats a single character. Describe the subjects, mood, or moments you want.";
  }
  return null;
}

const jpegName = /\.jpe?g$/i;

export type FileSelection = {
  files: File[];
  skippedNonJpeg: number;
  skippedNames: string[];
  skippedOverCapacity: number;
};

/**
 * Keep only visible JPEGs (folder picks include .DS_Store, RAW files, and macOS "._" resource
 * forks) and trim the batch to the project's remaining capacity before anything is uploaded.
 */
export function selectUploadableFiles(chosen: File[], remaining: number): FileSelection {
  const isUploadable = (file: File) => jpegName.test(file.name) && !file.name.startsWith(".");
  const jpegs = chosen.filter(isUploadable);
  const files = jpegs.slice(0, Math.max(remaining, 0));
  return {
    files,
    skippedNonJpeg: chosen.length - jpegs.length,
    skippedNames: chosen.filter((file) => !isUploadable(file)).map((file) => file.name),
    skippedOverCapacity: jpegs.length - files.length,
  };
}
