import { type FormEvent, useState } from "react";
import { type Herd, type SignedIn, api } from "./api";
import { useLoad } from "./app";

const DID: Record<string, string> = {
  "visit.added": "added",
  "visit.opened": "read",
  "visit.forgotten": "forgot a visit",
  "recording.played": "listened to",
  "note.ticked": "ticked something off",
  "question.asked": "asked Capy a question",
};
const STATE = { connected: "Connected", "stand-in": "Stand-in", restricted: "Not shared with this Sprite", missing: "Not connected" };

export function HerdPage({ me }: { me: SignedIn }) {
  const { data: herd, error } = useLoad<Herd>("/herd");
  return (
    <main className="page">
      <div className="herd-head">
        <div>
          <h1>{me.guest ? "Rosa's herd" : "Your herd"}</h1>
          <p>The people who can read these visits, hear the recordings and tick things off. Capybaras are better in groups.</p>
        </div>
        <img src="/art/herd.webp" alt="Capy with a duckling and a bird on its back and a small monkey leaning on its side" width={720} height={523} />
      </div>
      {error && <p className="trouble">{error}</p>}
      {herd && (
        <>
          <ul className="people">
            {herd.people.map((person) => (
              <li key={person.name}>
                <b>{person.name}</b> <span>{person.owner ? "Whose visits these are" : "Helper"}</span>
              </li>
            ))}
          </ul>
          {me.owner && !me.guest && <Invite />}
          <div className="columns even">
            <section aria-labelledby="looks">
              <h2 id="looks">Who's been looking</h2>
              {herd.looks.length === 0 && <p className="quiet">Nobody yet.</p>}
              <ul className="looks">
                {herd.looks.slice(0, 10).map((look) => (
                  <li key={look.id}>
                    <span>
                      <b>{look.who}</b> {DID[look.action]} {look.visit}
                    </span>
                    <time dateTime={look.at}>
                      {new Date(look.at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
                    </time>
                  </li>
                ))}
              </ul>
            </section>
            <section aria-labelledby="partners">
              <h2 id="partners">Who helps Capy</h2>
              <ul className="partners">
                {herd.partners.map((partner) => (
                  <li key={partner.name}>
                    <div>
                      <b>{partner.name}</b>
                      <span>{partner.job}</span>
                    </div>
                    <small className={partner.state}>{STATE[partner.state]}</small>
                  </li>
                ))}
              </ul>
              {herd.partners.some((partner) => partner.state === "stand-in") && (
                <p className="quiet">Stand-ins replay sample results. Guests never sign in, touch a real Box or run up a model bill.</p>
              )}
            </section>
          </div>
        </>
      )}
    </main>
  );
}

function Invite() {
  const [told, setTold] = useState("");
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const email = String(new FormData(form).get("email"));
    await api("POST", "/herd", { email }).then(
      () => (setTold(`WorkOS is emailing ${email} a way in.`), form.reset()),
      (error) => setTold(error.message),
    );
  }
  return (
    <form className="invite" onSubmit={send}>
      <label className="field">
        Invite someone who helps you
        <input type="email" name="email" required placeholder="their email" />
      </label>
      <button type="submit" className="button">
        Send invitation
      </button>
      {told && <p role="status">{told}</p>}
    </form>
  );
}
