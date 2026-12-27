import { type FormEvent, useEffect, useRef, useState } from "react";
import { type Reply, type SignedIn, api, longDay } from "./api";
import { Icon, Quote } from "./parts";

type Turn = { who: "You"; text: string } | { who: "Capy"; text: string; reply?: Reply };

const TRY = ["Can I take Advil for my knee?", "What did Dr. Okafor say about dizziness?", "How much will the blood test cost?"];
const TRY_YOURS = ["What do I need to do this week?", "What did they say about my medicines?", "When do I go back?"];

export function AskPage({ me }: { me: SignedIn }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [thinking, setThinking] = useState(false);
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns, thinking]);

  async function ask(question: string) {
    if (!question.trim() || thinking) return;
    const so_far = turns.map(({ who, text }) => ({ who, text }));
    setTurns([...turns, { who: "You", text: question }]);
    setText("");
    setThinking(true);
    const answer = await api<Reply>("POST", "/ask", { text: question, so_far }).then(
      (reply): Turn => ({ who: "Capy", text: reply.answer, reply }),
      (error): Turn => ({ who: "Capy", text: error.message }),
    );
    setTurns((now) => [...now, answer]);
    setThinking(false);
  }

  return (
    <main className="page ask">
      {turns.length === 0 && (
        <div className="ask-start">
          <img src="/art/memory.webp" alt="" width={542} height={720} />
          <h1>Ask Capy</h1>
          <p>Capy only answers with things that were said at your visits, and plays you the moment they were said.</p>
          <div className="tries">
            {(me.guest ? TRY : TRY_YOURS).map((question) => (
              <button type="button" key={question} onClick={() => ask(question)}>
                {question}
              </button>
            ))}
          </div>
        </div>
      )}
      <ol className="chat" aria-live="polite">
        {turns.map((turn, i) => (
          <li key={i} className={turn.who === "You" ? "mine" : "capys"}>
            <p>{turn.text}</p>
            {turn.who === "Capy" &&
              turn.reply?.quotes.map((said) => (
                <Quote key={`${said.visit}${said.start}`} said={said} by={`${said.clinician}, ${longDay(said.day)}`} />
              ))}
            {turn.who === "Capy" && turn.reply && !turn.reply.heard && i === turns.length - 1 && !thinking && (
              <button type="button" className="button plain" onClick={() => ask("Save it for next time")}>
                Save it for next time
              </button>
            )}
          </li>
        ))}
        {thinking && <li className="capys thinking">Capy's thinking back</li>}
      </ol>
      <div ref={end} className="chat-end" />
      <form
        className="ask-box"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          ask(text);
        }}
      >
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="What did they say about..."
          aria-label="Your question"
          maxLength={600}
        />
        {me.hears && !text && <Speak onHeard={ask} />}
        <button type="submit" className="round" aria-label="Ask" disabled={!text.trim() || thinking}>
          <Icon name="send" />
        </button>
      </form>
    </main>
  );
}

function Speak({ onHeard }: { onHeard: (question: string) => void }) {
  const recorder = useRef<MediaRecorder | null>(null);
  const [on, setOn] = useState(false);

  async function start() {
    const stream = await navigator.mediaDevices?.getUserMedia({ audio: true }).catch(() => null);
    if (!stream) return;
    const pieces: Blob[] = [];
    const machine = new MediaRecorder(stream);
    machine.ondataavailable = (event) => pieces.push(event.data);
    machine.onstop = async () => {
      for (const track of stream.getTracks()) track.stop();
      const form = new FormData();
      form.set("audio", new File(pieces, "question", { type: machine.mimeType }));
      const { text } = await api<{ text: string }>("POST", "/hear", form).catch(() => ({ text: "" }));
      if (text) onHeard(text);
    };
    machine.start();
    recorder.current = machine;
    setOn(true);
  }

  return (
    <button
      type="button"
      className={on ? "round live" : "round plain"}
      aria-label={on ? "Stop and ask" : "Ask out loud"}
      onClick={() => {
        if (!on) return start();
        recorder.current?.stop();
        setOn(false);
      }}
    >
      <Icon name={on ? "stop" : "mic"} />
    </button>
  );
}
