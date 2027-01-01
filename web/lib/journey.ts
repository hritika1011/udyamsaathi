// The shape of GET /api/journey/{token} (backend/app/journey/api.py).

export type Lang = "kn" | "hi" | "en";
export type TaskStatus = "todo" | "in_progress" | "done" | "skipped";
export type StageStatus = "empty" | "todo" | "in_progress" | "done";

export interface Task {
  rule_id: string;
  title: string;
  summary: string | null;
  kind: "legal" | "practice" | null;
  status: TaskStatus;
  status_label: string;
  due_date: string | null;
  docs_needed: string[];
  portal_url: string | null;
  source_url: string | null;
  source_title: string | null;
  verified: boolean;
  datasheet_url?: string;
}

export interface Stage {
  key: string;
  title: string;
  status: StageStatus;
  tasks: Task[];
}

export interface Journey {
  name: string | null;
  business_name: string | null;
  product: string | null;
  location: string | null;
  language: Lang;
  ready: boolean;
  progress: { done: number; total: number; percent: number };
  progress_pct: number;
  next_step: string | null;
  stages: Stage[];
  documents: { kind: string; title: string | null; url: string; created_at: string | null }[];
  next_reminder: { rule_id: string; title: string; due_date: string } | null;
  ui: Record<string, string>;
}

export const TOKEN_RE = /^[A-Za-z0-9_-]{8,64}$/;

export function apiBase(): string {
  return (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");
}

/** null = no such journey (404). Throws if the backend is down or answers badly. */
export async function getJourney(token: string): Promise<Journey | null> {
  if (!TOKEN_RE.test(token)) return null;
  const res = await fetch(`${apiBase()}/api/journey/${encodeURIComponent(token)}`, {
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`journey API answered ${res.status}`);
  return (await res.json()) as Journey;
}

export function formatDate(iso: string, lang: Lang): string {
  try {
    return new Intl.DateTimeFormat(`${lang}-IN`, {
      day: "numeric",
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

/** The browser voice chat (scripts/web_demo.py), or null if NEXT_PUBLIC_CHAT_URL isn't set. */
export function chatLink(): string | null {
  return process.env.NEXT_PUBLIC_CHAT_URL || null;
}

/** wa.me link to the bot, or null if NEXT_PUBLIC_WA_NUMBER isn't set. */
export function whatsappLink(): string | null {
  const digits = (process.env.NEXT_PUBLIC_WA_NUMBER || "").replace(/\D/g, "");
  return digits ? `https://wa.me/${digits}` : null;
}
