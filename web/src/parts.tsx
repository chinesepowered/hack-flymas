import type { ReactNode } from "react";
import { type Mixed, type Said, clock, longDay, recordingOf } from "./api";
import { toggle, usePlaying } from "./player";

const paths = {
  play: "M8 5.2v13.6a.8.8 0 0 0 1.2.7l11-6.8a.8.8 0 0 0 0-1.4l-11-6.8a.8.8 0 0 0-1.2.7Z",
  stop: "M7.5 6h9A1.5 1.5 0 0 1 18 7.5v9a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 16.5v-9A1.5 1.5 0 0 1 7.5 6Z",
  mic: "M12 15a3.5 3.5 0 0 0 3.5-3.5v-5a3.5 3.5 0 0 0-7 0v5A3.5 3.5 0 0 0 12 15Zm6-3.5a1 1 0 0 0-2 0 4 4 0 0 1-8 0 1 1 0 0 0-2 0 6 6 0 0 0 5 5.9V20a1 1 0 0 0 2 0v-2.6a6 6 0 0 0 5-5.9Z",
  send: "M12 4a1 1 0 0 1 .7.3l6 6a1 1 0 1 1-1.4 1.4L13 7.4V19a1 1 0 1 1-2 0V7.4l-4.3 4.3a1 1 0 0 1-1.4-1.4l6-6A1 1 0 0 1 12 4Z",
  back: "M14.7 5.3a1 1 0 0 1 0 1.4L9.4 12l5.3 5.3a1 1 0 0 1-1.4 1.4l-6-6a1 1 0 0 1 0-1.4l6-6a1 1 0 0 1 1.4 0Z",
};

export function Icon({ name }: { name: keyof typeof paths }) {
  return (
    <svg viewBox="0 0 24 24" className="icon" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  );
}

/** Hear the moment in the recording where something was said. */
export function Hear({ said, label }: { said: Pick<Said, "visit" | "start" | "end" | "quote">; label?: string }) {
  const key = `${said.visit}@${said.start}`;
  const on = usePlaying() === key;
  return (
    <button
      type="button"
      className={label ? "hear hear-wide" : "hear"}
      aria-label={label ? undefined : `${on ? "Stop" : "Hear"}: ${said.quote}`}
      aria-pressed={on}
      onClick={() => toggle(key, recordingOf(said.visit), said.start, said.end)}
    >
      <Icon name={on ? "stop" : "play"} />
      {label && <span>{on ? "Stop" : label}</span>}
    </button>
  );
}

/** What someone said, word for word, with a button to hear it. */
export function Quote({ said, by }: { said: Pick<Said, "visit" | "start" | "end" | "quote">; by?: string }) {
  return (
    <div className="quote">
      <Hear said={said} />
      <blockquote>
        {/^[a-z]/.test(said.quote) ? "\u201c\u2026" : "\u201c"}
        {said.quote}
        {"\u201d"}
        <cite>
          {by && `${by}, `}
          {clock(said.start)} into the recording
        </cite>
      </blockquote>
    </div>
  );
}

/** Two clinicians, one patient, and advice that doesn't fit together. The bubbles match the ones Capy holds up. */
export function MixedMessage({ mix, actions }: { mix: Mixed; actions?: ReactNode }) {
  return (
    <section className="mixed" aria-labelledby={`mixed-${mix.id}`}>
      <h2 id={`mixed-${mix.id}`}>These two don't match</h2>
      <p className="mixed-why">{mix.why}</p>
      <div className="mixed-sides">
        <Bubble said={mix.earlier} tone="orange" />
        <img src="/art/mixed.webp" alt="" width={720} height={567} />
        <Bubble said={mix.newer} tone="teal" />
      </div>
      <div className="mixed-ask">
        <p>
          <span>Ask before you decide:</span> {"\u201c"}
          {mix.question}
          {"\u201d"}
        </p>
        {actions}
      </div>
    </section>
  );
}

function Bubble({ said, tone }: { said: Said; tone: "orange" | "teal" }) {
  return (
    <figure className={`bubble bubble-${tone}`}>
      <figcaption>
        <b>{said.clinician}</b>
        {longDay(said.day)}
      </figcaption>
      <blockquote>
        {"\u201c"}
        {said.quote}
        {"\u201d"}
      </blockquote>
      <Hear said={said} label="Hear it" />
    </figure>
  );
}
