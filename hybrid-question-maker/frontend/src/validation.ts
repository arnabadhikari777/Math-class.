/** Client-side upload validation. The server re-checks everything; this only gives fast, friendly feedback. */
export interface Limits {
  maxFileBytes: number;
  maxFiles: number;
}
export const LIMITS: Limits = { maxFileBytes: 50 * 1024 * 1024, maxFiles: 20 };

export type Kind = "pdf" | "image";

/** Detect the type from the file's first bytes (not from its name or declared MIME type). */
export function detectKind(head: Uint8Array): Kind | null {
  const s = (a: number, b: number) => String.fromCharCode(...head.slice(a, b));
  if (s(0, 1024).includes("%PDF-")) return "pdf";
  if (head[0] === 0x89 && s(1, 4) === "PNG") return "image";
  if (head[0] === 0xff && head[1] === 0xd8 && head[2] === 0xff) return "image";
  if (s(0, 2) === "BM" && head.length > 14) return "image";
  if ((s(0, 2) === "II" && head[2] === 42 && head[3] === 0) || (s(0, 2) === "MM" && head[2] === 0 && head[3] === 42)) return "image";
  if (s(0, 4) === "RIFF" && s(8, 12) === "WEBP") return "image";
  return null;
}

export interface Rejected {
  name: string;
  reason: string;
}
export interface Checked {
  accepted: { file: File; kind: Kind }[];
  rejected: Rejected[];
}

async function head(file: File): Promise<Uint8Array> {
  return new Uint8Array(await file.slice(0, 1100).arrayBuffer());
}

export async function validateFiles(existing: { file: File }[], incoming: File[], limits: Limits = LIMITS): Promise<Checked> {
  const out: Checked = { accepted: [], rejected: [] };
  const seen = new Set(existing.map((e) => `${e.file.name}|${e.file.size}|${e.file.lastModified}`));
  let count = existing.length;
  for (const file of incoming) {
    const id = `${file.name}|${file.size}|${file.lastModified}`;
    if (seen.has(id)) out.rejected.push({ name: file.name, reason: "already added" });
    else if (file.size === 0) out.rejected.push({ name: file.name, reason: "the file is empty" });
    else if (file.size > limits.maxFileBytes) out.rejected.push({ name: file.name, reason: `larger than ${Math.round(limits.maxFileBytes / 1048576)} MB` });
    else if (count >= limits.maxFiles) out.rejected.push({ name: file.name, reason: `more than ${limits.maxFiles} files` });
    else {
      const kind = detectKind(await head(file));
      if (!kind) out.rejected.push({ name: file.name, reason: "not a PDF or image (PNG, JPEG, TIFF, BMP, WebP)" });
      else {
        out.accepted.push({ file, kind });
        seen.add(id);
        count++;
      }
    }
  }
  return out;
}

/** "1,3-5" -> [1,3,4,5]; empty -> []; invalid -> error message. */
export function parsePageSpec(spec: string): { pages: number[] } | { error: string } {
  const text = spec.trim();
  if (!text) return { pages: [] };
  const set = new Set<number>();
  for (const part of text.split(",")) {
    const m = /^\s*(\d{1,6})\s*(?:-\s*(\d{1,6}))?\s*$/.exec(part);
    if (!m) return { error: `"${part.trim()}" is not a page or range (use e.g. 1,3-5)` };
    const a = Number(m[1]);
    const b = m[2] ? Number(m[2]) : a;
    if (a < 1 || b < a) return { error: `"${part.trim()}" is not a valid range` };
    if (b - a > 2000 || set.size + (b - a + 1) > 2000) return { error: "too many pages selected (max 2000)" };
    for (let n = a; n <= b; n++) set.add(n);
  }
  return { pages: [...set].sort((x, y) => x - y) };
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}
export function formatDuration(ms: number | undefined): string {
  if (ms === undefined) return "";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
export const ACTIVE: ReadonlySet<string> = new Set(["queued", "running", "retrying"]);
