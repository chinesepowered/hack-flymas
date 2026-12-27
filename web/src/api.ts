export type Note = {
  id: string;
  visit: string;
  kind: "do" | "avoid" | "watch" | "return";
  title: string;
  detail: string;
  repeats: "every_day" | "once" | "as_needed";
  due: string | null;
  quote: string;
  start: number;
  end: number;
  urgent: boolean;
};
export type ListedNote = Note & { clinician: string; done: boolean; in_days?: number };
export type Said = { visit: string; clinician: string; day: string; quote: string; start: number; end: number };
export type Mixed = { id: string; topic: string; why: string; question: string; newer: Said; earlier: Said };
export type SavedQuestion = { id: string; text: string; who: string };
export type Brief = { text: string; audio: boolean; made_at: string };
export type Today = {
  day: string;
  list: ListedNote[];
  coming: ListedNote[];
  mind: ListedNote[];
  mixed: Mixed[];
  questions: SavedQuestion[];
  brief: Brief | null;
};
export type Step = "listening" | "writing" | "checking" | "comparing" | "filing" | "ready" | "stuck";
export type VisitCard = {
  id: string;
  day: string;
  title: string | null;
  clinician: string | null;
  summary: string | null;
  step: Step;
  problem: string | null;
  box_link: string | null;
};
export type Line = { n: number; who: string; clinician: number; start: number; end: number; text: string };
export type Visit = VisitCard & {
  notes: Note[];
  set_aside: { title: string; why: string }[];
  mixed: Mixed[];
  transcript: Line[];
};
export type Me =
  | { signed_in: false; guest: false; why: string }
  | {
      signed_in: true;
      guest: boolean;
      name: string;
      owner: boolean;
      for: string | null;
      hour: number;
      hears: boolean;
      waiting: boolean;
      stand_ins: boolean;
    };
export type SignedIn = Extract<Me, { signed_in: true }>;
export type Reply = { answer: string; quotes: Said[]; heard: boolean; did: { action: string }[] };
export type Herd = {
  people: { name: string; owner: boolean }[];
  looks: { id: string; at: string; who: string; action: string; visit: string | null }[];
  partners: { name: string; job: string; state: "connected" | "restricted" | "missing" | "stand-in" }[];
};

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  const response = await fetch(`/api${path}`, {
    method,
    headers: body && !form ? { "Content-Type": "application/json" } : undefined,
    body: form ? body : body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => {
    throw new Error("Capy can't be reached. Check your connection and try again.");
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail : "Something went wrong. Please try again.");
  }
  return data as T;
}

export const recordingOf = (visit: string) => `/api/visits/${visit}/audio`;

export function longDay(day: string): string {
  return new Date(`${day}T12:00`).toLocaleDateString("en-US", { month: "long", day: "numeric" });
}

export function weekday(day: string): string {
  return new Date(`${day}T12:00`).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

export function inDays(days: number): string {
  if (days === 1) return "tomorrow";
  return days < 14 ? `in ${days} days` : `in ${Math.round(days / 7)} weeks`;
}

export function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}
