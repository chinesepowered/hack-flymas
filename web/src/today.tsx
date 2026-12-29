import { useEffect, useState } from "react";
import { type ListedNote, type Me, type SignedIn, type Today, api, inDays, weekday } from "./api";
import { go, useLoad } from "./app";
import { Hear, Icon, MixedMessage } from "./parts";
import { readAloud, toggle, usePlaying } from "./player";
import { Spring } from "./spring";
import { justAdded } from "./visits";

const COUNT = ["Nothing", "One thing", "Two things", "Three things", "Four things", "Five things", "Six things"];

export function TodayPage({ me, refreshMe }: { me: SignedIn; refreshMe: () => Promise<Me> }) {
  const { data: today, error, load } = useLoad<Today>("/today");
  const [list, setList] = useState<ListedNote[]>([]);
  useEffect(() => setList(today?.list ?? []), [today]);

  const left = list.filter((note) => !note.done).length;

  async function tick(note: ListedNote) {
    const done = !note.done;
    setList((now) => now.map((n) => (n.id === note.id ? { ...n, done } : n)));
    await api("POST", `/notes/${note.id}/tick`, { done }).catch(load);
  }

  return (
    <>
      <Spring jobs={list} onTick={tick}>
        <h1>{greeting(me)}</h1>
        {today && (
          <>
            <p className="tally" aria-live="polite">
              {list.length > 0 && left === 0 ? "All done for today. Soak it in." : `${COUNT[left] ?? `${left} things`} for today.`}
            </p>
            {list.length > 0 && <HearTheDay today={today} onWritten={load} />}
          </>
        )}
      </Spring>

      <main>
        {error && <p className="trouble">{error}</p>}
        {me.waiting && <Waiting refreshMe={refreshMe} />}

        {today && (
          <>
            <div className="columns">
              <section className="patch" aria-labelledby="list">
                <h2 id="list">Today</h2>
                {list.length === 0 && <p className="quiet">Nothing to do. Capy recommends a bath.</p>}
                <ul className="jobs">
                  {list.map((note) => (
                    <li key={note.id} className={note.done ? "job done" : "job"}>
                      <button
                        type="button"
                        className="tick"
                        aria-pressed={note.done}
                        aria-label={`${note.title}: ${note.done ? "done" : "not done"}`}
                        onClick={() => tick(note)}
                      >
                        <img src="/art/yuzu.webp" alt="" />
                      </button>
                      <div>
                        <b>{note.title}</b>
                        {note.detail && <span>{note.detail}</span>}
                      </div>
                      <Hear said={note} label={note.clinician} />
                    </li>
                  ))}
                </ul>
              </section>

              {today.mind.length > 0 && (
                <section className="mind" aria-labelledby="mind">
                  <h2 id="mind">Keep in mind</h2>
                  <ul>
                    {today.mind.map((note) => (
                      <li key={note.id} className={note.urgent ? "urgent" : note.kind}>
                        <div>
                          <b>{note.title}</b>
                          {note.detail && <span>{note.detail}</span>}
                        </div>
                        <Hear said={note} />
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </div>

            {today.mixed.map((mix) => (
              <MixedMessage
                key={mix.id}
                mix={mix}
                actions={
                  <div className="row">
                    <button
                      type="button"
                      className="button"
                      disabled={today.questions.some((q) => q.text === mix.question)}
                      onClick={() => api("POST", "/questions", { text: mix.question }).then(load)}
                    >
                      {today.questions.some((q) => q.text === mix.question) ? "Saved for next time" : "Save this question"}
                    </button>
                    <button
                      type="button"
                      className="button plain"
                      onClick={() => api("POST", `/mixed/${mix.id}/sorted`).then(load)}
                    >
                      It's sorted out
                    </button>
                  </div>
                }
              />
            ))}

            {today.coming.length > 0 && (
                <section aria-labelledby="coming">
                  <h2 id="coming">Coming up</h2>
                  <ol className="coming">
                    {today.coming.map((note) => (
                      <li key={note.id}>
                        <b>{note.title}</b>
                        <span>
                          {note.kind === "return" ? "Around" : "By"} {weekday(note.due!)}, {inDays(note.in_days!)}
                        </span>
                      </li>
                    ))}
                  </ol>
                </section>
              )}
              {today.questions.length > 0 && (
                <section aria-labelledby="questions">
                  <h2 id="questions">Ask next time</h2>
                  <ul className="questions">
                    {today.questions.map((question) => (
                      <li key={question.id}>
                        <span>{question.text}</span>
                        <button type="button" onClick={() => api("DELETE", `/questions/${question.id}`).then(load)}>
                          Remove
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
          </>
        )}
      </main>
    </>
  );
}

function greeting({ hour, name, for: whose }: SignedIn): string {
  if (whose && !name.startsWith(whose)) return `${whose}'s day`;
  const first = name.split(" ")[0];
  if (hour < 5) return `Still up, ${first}?`;
  return `Good ${hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening"}, ${first}`;
}

function HearTheDay({ today, onWritten }: { today: Today; onWritten: () => void }) {
  const on = usePlaying() === "brief";
  const [making, setMaking] = useState(false);
  async function press() {
    setMaking(!today.brief);
    const brief = today.brief ?? (await api<NonNullable<Today["brief"]>>("POST", "/brief").finally(() => setMaking(false)));
    if (!today.brief) onWritten();
    if (brief.audio) await toggle("brief", "/api/brief/audio");
    else readAloud("brief", brief.text);
  }
  return (
    <button type="button" className="button light" onClick={press} disabled={making}>
      <Icon name={on ? "stop" : "play"} />
      {making ? "Warming up" : on ? "Stop" : "Hear your day"}
    </button>
  );
}

function Waiting({ refreshMe }: { refreshMe: () => Promise<Me> }) {
  const [trouble, setTrouble] = useState("");
  async function listen() {
    try {
      const { id } = await api<{ id: string }>("POST", "/visits/sample");
      justAdded.add(id);
      go(`/visits/${id}`);
      await refreshMe();
    } catch (error) {
      setTrouble((error as Error).message);
    }
  }
  return (
    <section className="waiting">
      <img src="/art/ears.webp" alt="" width={553} height={720} />
      <div>
        <h2>Rosa's just back from Dr. Okafor</h2>
        <p>She recorded the visit, and he was happy for her to. Give it to Capy and see what comes back.</p>
        <button type="button" className="button big" onClick={listen}>
          Let Capy listen
        </button>
        {trouble && <p className="trouble">{trouble}</p>}
      </div>
    </section>
  );
}
