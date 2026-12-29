import { type FormEvent, useEffect, useRef, useState } from "react";
import { type Note, type SignedIn, type Step, type Visit, type VisitCard, api, clock, longDay, recordingOf, weekday } from "./api";
import { go, useLoad } from "./app";
import { Hear, Icon, MixedMessage, Quote } from "./parts";
import { toggle, usePlaying } from "./player";

export function VisitsPage({ me }: { me: SignedIn }) {
  const { data: visits, error } = useLoad<VisitCard[]>("/visits");
  return (
    <main className="page">
      <div className="page-head">
        <h1>Visits</h1>
        {me.owner && !me.guest && (
          <a className="button" href="#/visits/new">
            Add a visit
          </a>
        )}
      </div>
      {error && <p className="trouble">{error}</p>}
      {visits?.length === 0 && (
        <div className="empty">
          <img src="/art/asleep.webp" alt="" width={720} height={460} />
          <p>No visits yet. Capy's napping until your next appointment.</p>
        </div>
      )}
      <ul className="visit-list">
        {visits?.map((visit) => (
          <li key={visit.id}>
            <a href={`#/visits/${visit.id}`}>
              <time dateTime={visit.day}>{weekday(visit.day)}</time>
              <div>
                <b>{visit.title ?? "Capy's still listening"}</b>
                {visit.clinician && <span>{visit.clinician}</span>}
                <p>{visit.step === "stuck" ? visit.problem : visit.summary}</p>
              </div>
            </a>
          </li>
        ))}
      </ul>
    </main>
  );
}

const STEPS: { step: Step; says: string; art: string; by: string }[] = [
  { step: "listening", says: "Listening to every word", art: "ears", by: "Deepgram" },
  { step: "writing", says: "Writing it down in plain words", art: "writing", by: "OpenRouter" },
  { step: "checking", says: "Checking each note against the recording", art: "checking", by: "Capy" },
  { step: "comparing", says: "Comparing it with your other visits", art: "memory", by: "Pinecone" },
  { step: "filing", says: "Filing it away for you", art: "binder", by: "Box" },
];
const SHOW_EACH_STEP_FOR = 1500;

export function VisitPage({ id, me }: { id: string; me: SignedIn }) {
  const { data: visit, error, load } = useLoad<Visit>(`/visits/${id}`);
  const [watched, setWatched] = useState<boolean | null>(null);
  const working = visit && visit.step !== "ready" && visit.step !== "stuck";

  useEffect(() => {
    // Follow along if Capy is busy, or has only just finished, so you can see what it did.
    if (visit && watched === null) setWatched(!working && !justAdded.has(id));
  }, [visit, watched, working, id]);
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(load, 1000);
    return () => clearInterval(timer);
  }, [working, load]);

  if (error) return <main className="page"><p className="trouble">{error}</p></main>;
  if (!visit || watched === null) return <main className="page" />;
  if (!watched && visit.step !== "stuck") return <Working visit={visit} onDone={() => (justAdded.delete(id), setWatched(true))} />;
  return visit.step === "stuck" ? <Stuck visit={visit} me={me} onRetry={load} /> : <Notes visit={visit} me={me} />;
}

/** Visits added in this tab, so their first view shows Capy at work. */
export const justAdded = new Set<string>();

function Working({ visit: { step, stand_ins }, onDone }: { visit: Visit; onDone: () => void }) {
  const [shown, setShown] = useState(0);
  const since = useRef(performance.now());
  const reached = step === "ready" ? STEPS.length : STEPS.findIndex((s) => s.step === step);
  useEffect(() => {
    if (shown >= reached) return;
    const left = since.current + SHOW_EACH_STEP_FOR - performance.now(); // a slow step has been up long enough already
    const timer = setTimeout(() => {
      since.current = performance.now();
      if (shown + 1 >= STEPS.length) onDone();
      else setShown(shown + 1);
    }, Math.max(0, left));
    return () => clearTimeout(timer);
  }, [shown, reached, onDone]);
  return (
    <main className="page working">
      <div className="working-art">
        {STEPS.map((s, i) => (
          <img key={s.step} src={`/art/${s.art}.webp`} alt="" className={i === shown ? "shown" : ""} />
        ))}
      </div>
      <ol aria-live="polite">
        {STEPS.map((s, i) => (
          <li key={s.step} className={i < shown ? "past" : i === shown ? "now" : ""}>
            {s.says} <small>{s.by}</small>
          </li>
        ))}
      </ol>
      <p className="quiet">
        {stand_ins.length > 0
          ? `Sample visit. ${stand_ins.length > 1 ? "Stand-ins are" : "A stand-in is"} playing ${list(stand_ins)}.`
          : "You can close this. Capy will keep going."}
      </p>
    </main>
  );
}

const list = (names: string[]) => names.join(", ").replace(/, ([^,]+)$/, " and $1");

function Stuck({ visit, me, onRetry }: { visit: Visit; me: SignedIn; onRetry: () => void }) {
  return (
    <main className="page empty">
      <img src="/art/mixed.webp" alt="" width={720} height={567} />
      <h1>Capy got stuck on this one</h1>
      <p>{visit.problem}</p>
      <p className="quiet">The recording is safe.</p>
      {me.owner && (
        <button type="button" className="button" onClick={() => api("POST", `/visits/${visit.id}/again`).then(onRetry)}>
          Try again
        </button>
      )}
    </main>
  );
}

const GROUPS: { kind: Note["kind"]; heading: string }[] = [
  { kind: "do", heading: "To do" },
  { kind: "avoid", heading: "Avoid" },
  { kind: "watch", heading: "Watch for" },
  { kind: "return", heading: "Come back" },
];

function Notes({ visit, me }: { visit: Visit; me: SignedIn }) {
  const on = usePlaying() === `whole-${visit.id}`;
  const length = visit.transcript.at(-1)?.end ?? 0;
  async function forget() {
    if (!confirm("Forget this visit? Capy will delete the recording and everything it noted. Your Box folder stays.")) return;
    await api("DELETE", `/visits/${visit.id}`);
    go("/visits");
  }
  return (
    <main className="page">
      <a className="back" href="#/visits">
        <Icon name="back" /> Visits
      </a>
      <div className="visit-head">
        <div>
          <p className="when">
            {visit.clinician}, {longDay(visit.day)}
          </p>
          <h1>{visit.title}</h1>
          <p className="summary">{visit.summary}</p>
        </div>
        <button type="button" className="button plain" onClick={() => toggle(`whole-${visit.id}`, recordingOf(visit.id))}>
          <Icon name={on ? "stop" : "play"} />
          {on ? "Stop" : `The whole visit, ${clock(length)}`}
        </button>
      </div>
      {visit.problem && <p className="trouble">{visit.problem}</p>}

      {visit.mixed.map((mix) => (
        <MixedMessage key={mix.id} mix={mix} />
      ))}

      <div className="groups">
        {GROUPS.map(({ kind, heading }) => {
          const notes = visit.notes.filter((note) => note.kind === kind);
          return (
            notes.length > 0 && (
              <section key={kind} className={`group group-${kind}`} aria-labelledby={kind}>
                <h2 id={kind}>{heading}</h2>
                <ul>
                  {notes.map((note) => (
                    <li key={note.id}>
                      <h3>
                        {note.title}
                        {note.due && <small>{weekday(note.due)}</small>}
                      </h3>
                      {note.detail && <p>{note.detail}</p>}
                      <Quote said={note} />
                    </li>
                  ))}
                </ul>
              </section>
            )
          );
        })}
      </div>

      {visit.set_aside.length > 0 && (
        <section className="set-aside" aria-labelledby="set-aside">
          <img src="/art/checking.webp" alt="" width={540} height={720} />
          <div>
            <h2 id="set-aside">Set aside</h2>
            {visit.set_aside.map((note) => (
              <p key={note.title}>
                <s>{note.title}</s> {note.why}
              </p>
            ))}
            <p className="quiet">If the words aren't in the recording, they don't go on your list.</p>
          </div>
        </section>
      )}

      <details className="transcript">
        <summary>Everything that was said</summary>
        {visit.transcript.map((line) => (
          <p key={line.n} className={line.clinician ? "clinician" : ""}>
            <Hear said={{ visit: visit.id, start: line.start, end: line.end, quote: line.text }} />
            <span>
              <b>{line.who === "You" ? (me.for ?? "You") : line.who}</b> {line.text}
            </span>
          </p>
        ))}
      </details>

      <footer className="visit-foot">
        {visit.box_link ? (
          <a className="button plain" href={visit.box_link} target="_blank" rel="noreferrer">
            Open in your Box
          </a>
        ) : (
          <p>
            {me.guest ? "In your own copy, Capy files these in your Box: " : "Take a copy: "}
            <a href={`/api/visits/${visit.id}/notes.md`} target="_blank">notes</a>,{" "}
            <a href={`/api/visits/${visit.id}/transcript.txt`} target="_blank">transcript</a> and{" "}
            <a href={recordingOf(visit.id)} target="_blank">recording</a>.
          </p>
        )}
        {me.owner && !me.guest && (
          <button type="button" className="text-button" onClick={forget}>
            Forget this visit
          </button>
        )}
      </footer>
    </main>
  );
}

export function AddVisitPage() {
  const [audio, setAudio] = useState<File | null>(null);
  const [trouble, setTrouble] = useState("");
  const [sending, setSending] = useState(false);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!audio) return setTrouble("Record the visit or choose a recording first.");
    const form = new FormData(event.currentTarget);
    form.set("audio", audio);
    setSending(true);
    try {
      const { id } = await api<{ id: string }>("POST", "/visits", form);
      justAdded.add(id);
      go(`/visits/${id}`);
    } catch (error) {
      setTrouble((error as Error).message);
      setSending(false);
    }
  }

  async function checkInbox() {
    setTrouble("");
    const { found } = await api<{ found: number }>("POST", "/inbox").catch((error) => {
      setTrouble(error.message);
      return { found: -1 };
    });
    if (found > 0) go("/visits");
    if (found === 0) setTrouble("Nothing new in your Box inbox.");
  }

  return (
    <main className="page add">
      <a className="back" href="#/visits">
        <Icon name="back" /> Visits
      </a>
      <h1>Add a visit</h1>
      <form onSubmit={send}>
        <Recorder onReady={setAudio} />
        <label className="field">
          Or choose a recording
          <input type="file" accept="audio/*,video/mp4,video/webm" onChange={(e) => setAudio(e.target.files?.[0] ?? null)} />
        </label>
        <label className="field">
          When was it?
          <input type="date" name="day" required defaultValue={new Date().toLocaleDateString("en-CA")} />
        </label>
        <label className="check">
          <input type="checkbox" name="agreed" value="true" required />
          <span>Everyone in the room said yes to being recorded.</span>
        </label>
        {trouble && <p className="trouble">{trouble}</p>}
        <button type="submit" className="button big" disabled={sending}>
          {sending ? "Handing it over" : "Give it to Capy"}
        </button>
      </form>
      <p className="quiet">
        On your phone? Save a recording to the Inbox folder in Box and Capy picks it up each morning.{" "}
        <button type="button" className="text-button" onClick={checkInbox}>
          Check it now
        </button>
      </p>
    </main>
  );
}

function Recorder({ onReady }: { onReady: (file: File | null) => void }) {
  const recorder = useRef<MediaRecorder | null>(null);
  const [seconds, setSeconds] = useState<number | null>(null);
  const [took, setTook] = useState(0);
  const [trouble, setTrouble] = useState("");

  useEffect(() => {
    if (seconds === null) return;
    const timer = setTimeout(() => setSeconds(seconds + 1), 1000);
    return () => clearTimeout(timer);
  }, [seconds]);
  useEffect(() => () => recorder.current?.stream.getTracks().forEach((track) => track.stop()), []);

  async function start() {
    onReady(null);
    setTrouble("");
    const stream = await navigator.mediaDevices?.getUserMedia({ audio: true }).catch(() => null);
    if (!stream) return setTrouble("Capy needs your microphone for this. You can also choose a recording below.");
    const pieces: Blob[] = [];
    const machine = new MediaRecorder(stream, { audioBitsPerSecond: 48000 });
    machine.ondataavailable = (event) => pieces.push(event.data);
    machine.onstop = () => {
      for (const track of stream.getTracks()) track.stop();
      onReady(new File(pieces, "visit", { type: machine.mimeType }));
    };
    machine.start(1000);
    recorder.current = machine;
    setSeconds(0);
  }

  function finish() {
    recorder.current?.stop();
    setTook(seconds ?? 0);
    setSeconds(null);
  }

  const recording = seconds !== null;
  return (
    <div className={recording ? "recorder on" : "recorder"}>
      <img src="/art/ears.webp" alt="" width={553} height={720} />
      <div>
        <button type="button" className="button big" onClick={recording ? finish : start}>
          <Icon name={recording ? "stop" : "mic"} />
          {recording ? `Finish, ${clock(seconds)}` : took ? "Record again" : "Start recording"}
        </button>
        <p className="quiet">{recording ? "Capy's all ears." : took ? `Got it, ${clock(took)}.` : "Ask first. Most clinicians say yes."}</p>
        {trouble && <p className="trouble">{trouble}</p>}
      </div>
    </div>
  );
}
