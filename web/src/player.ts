import { useSyncExternalStore } from "react";

/** One player for the whole page, so two people never talk at once. */
const audio = new Audio();
audio.preload = "none";
let playing: string | null = null;
let until = Infinity;
let frame = 0;
const listeners = new Set<() => void>();

function set(key: string | null) {
  playing = key;
  for (const listener of listeners) listener();
}

function watch() {
  // The timeupdate event only fires a few times a second, too coarse to stop between two sentences.
  if (audio.currentTime >= until) return stop();
  frame = requestAnimationFrame(watch);
}

export function stop() {
  cancelAnimationFrame(frame);
  audio.pause();
  speechSynthesis?.cancel();
  set(null);
}

/** Play a recording, or just the part between two moments. Pressing the same button again stops it. */
export async function toggle(key: string, source: string, start = 0, end = Infinity) {
  const same = playing === key;
  stop();
  if (same) return;
  set(key);
  const address = new URL(source, location.href).href;
  if (audio.src !== address) {
    audio.src = address;
    await new Promise((ready) => {
      audio.addEventListener("loadedmetadata", ready, { once: true });
      audio.addEventListener("error", ready, { once: true });
      audio.load();
    });
  }
  if (playing !== key) return;
  until = end + 0.12;
  audio.currentTime = Math.max(0, start - 0.05);
  await audio.play().catch(() => set(null));
  if (playing === key) watch();
}

/** Without Deepgram there's no recording of the brief, so let the browser read it. */
export function readAloud(key: string, text: string) {
  const same = playing === key;
  stop();
  if (same) return;
  const speech = new SpeechSynthesisUtterance(text);
  speech.rate = 0.92;
  speech.onend = speech.onerror = () => playing === key && set(null);
  set(key);
  speechSynthesis.speak(speech);
}

audio.addEventListener("ended", () => stop());

export function usePlaying(): string | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => playing,
  );
}
