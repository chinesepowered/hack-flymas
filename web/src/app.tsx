import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { type Me, api } from "./api";
import { AskPage } from "./ask";
import { HerdPage } from "./herd";
import { stop } from "./player";
import { TodayPage } from "./today";
import { AddVisitPage, VisitPage, VisitsPage } from "./visits";

export const go = (path: string) => {
  location.hash = path;
};

export function useLoad<T>(path: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(
    () =>
      api<T>("GET", path).then(
        (fresh) => (setData(fresh), setError("")),
        (problem) => setError(problem.message),
      ),
    [path],
  );
  useEffect(() => {
    load();
  }, [load]);
  return { data, error, load };
}

const usePath = () =>
  useSyncExternalStore(
    (changed) => {
      addEventListener("hashchange", changed);
      return () => removeEventListener("hashchange", changed);
    },
    () => location.hash.slice(1) || "/",
  );

const PAGES = [
  ["/", "Today"],
  ["/visits", "Visits"],
  ["/ask", "Ask"],
  ["/herd", "Herd"],
];

export function App() {
  const path = usePath();
  const [me, setMe] = useState<Me | null>(null);
  const [trouble, setTrouble] = useState("");
  const refreshMe = useCallback(async () => {
    const fresh = await api<Me>("GET", "/me");
    setMe(fresh);
    return fresh;
  }, []);
  useEffect(() => {
    refreshMe().catch((error) => setTrouble(error.message));
  }, [refreshMe]);
  useEffect(() => {
    stop();
    scrollTo(0, 0);
  }, [path]);

  if (trouble) return <main className="page"><p className="trouble">{trouble}</p></main>;
  if (!me) return null;
  if (!me.signed_in) return <FrontDoor />;

  const [, section, id] = path.split("/");
  return (
    <div className={path === "/" ? "at-home" : ""}>
      {me.guest && (
        <aside className="guest">
          <p>You're visiting Rosa, who is made up. Have a poke around.</p>
          <button type="button" className="text-button" onClick={() => api("POST", "/guest/start-over").then(() => location.assign("/"))}>
            Start over
          </button>
        </aside>
      )}
      <nav>
        <a className="wordmark" href="#/">
          Checkup Capy
        </a>
        <div>
          {PAGES.map(([to, name]) => (
            <a key={to} href={`#${to}`} aria-current={to === `/${section}` ? "page" : undefined}>
              {name}
            </a>
          ))}
        </div>
      </nav>
      {section === "visits" ? (
        id === "new" && me.owner && !me.guest ? (
          <AddVisitPage />
        ) : id ? (
          <VisitPage key={id} id={id} me={me} />
        ) : (
          <VisitsPage me={me} />
        )
      ) : section === "ask" ? (
        <AskPage me={me} />
      ) : section === "herd" ? (
        <HerdPage me={me} />
      ) : (
        <TodayPage me={me} refreshMe={refreshMe} />
      )}
    </div>
  );
}

const DOOR: Record<string, string> = {
  "try-again": "That didn't work. Please try once more.",
  "not-in-herd": "You're signed in, but you haven't been invited to this herd yet.",
  "not-set-up": "Sign-in isn't set up yet. See the setup guide in the README.",
};

function FrontDoor() {
  const why = DOOR[new URLSearchParams(location.search).get("door") ?? ""];
  return (
    <main className="front-door">
      <img src="/art/door.webp" alt="Capy as a tiny doorman, holding a brass key" width={588} height={720} />
      <h1>Checkup Capy</h1>
      <p>The calm capybara that comes to your doctor's appointments.</p>
      {why && <p className="trouble">{why}</p>}
      <a className="button big" href="/auth/login">
        Come in
      </a>
    </main>
  );
}
