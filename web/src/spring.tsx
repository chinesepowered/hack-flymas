import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";

/** Where fruit floats, as percentages of the picture: [x, y] on wide screens, then [x, y] on phones. */
const WATER = [
  [12, 83, 50, 88],
  [25, 91, 61, 94],
  [37, 82, 73, 90],
  [48, 92, 82, 87],
  [6, 95, 55, 96],
  [31, 97, 67, 97],
  [18, 99, 79, 96],
  [43, 99, 46, 93],
];
const HEAD = { x: 68.4, y: 35.6 };
const PICTURE_RATIO = 1920 / 818;

/**
 * Capy's hot spring. Every job for today is a yuzu floating in the water. Tick one off, here or on the
 * list, and it hops onto Capy's head.
 */
export function Spring<Job extends { id: string; title: string; done: boolean }>({
  jobs,
  onTick,
  children,
}: {
  jobs: Job[];
  onTick: (job: Job) => void;
  children: ReactNode;
}) {
  const [sweater, setSweater] = useState(false);
  const stacked = useRef<string[]>([]);
  const done = jobs.filter((job) => job.done).map((job) => job.id);
  stacked.current = [
    ...stacked.current.filter((id) => done.includes(id)),
    ...done.filter((id) => !stacked.current.includes(id)),
  ];
  const size = Math.min(4.1, 27 / (0.8 * PICTURE_RATIO * Math.max(4, jobs.length)));

  return (
    <header className="spring">
      <div className="picture">
        <Scene sweater={sweater} />
        {jobs.map((job, i) => {
          const level = stacked.current.indexOf(job.id);
          const [x, y, phoneX, phoneY] = WATER[i % WATER.length];
          const place: Record<string, string | number> = {
            ...(level < 0 ? { "--x": x, "--y": y, "--phone-x": phoneX, "--phone-y": phoneY } : perch(level, size)),
            "--size": size,
            "--beat": i * -1.3,
            zIndex: level < 0 ? 1 : 2 + level,
          };
          return (
            // The list below has the same jobs as proper buttons, so keyboards and screen readers use those.
            <button
              type="button"
              key={job.id}
              tabIndex={-1}
              aria-hidden="true"
              className={level < 0 ? "yuzu" : "yuzu on-head"}
              style={place as CSSProperties}
              onClick={() => onTick(job)}
            >
              <span>{job.title}</span>
              <img src="/art/yuzu.webp" alt="" />
            </button>
          );
        })}
      </div>
      <div className="spring-words">{children}</div>
      <button type="button" className="sweater" onClick={() => setSweater(!sweater)}>
        {sweater ? "That's enough sweater" : "Ugly sweater, please"}
      </button>
    </header>
  );
}

function perch(level: number, size: number) {
  const lean = [0, 0.35, -0.3, 0.2, -0.15][level % 5];
  const x = HEAD.x + lean;
  const y = HEAD.y - level * size * PICTURE_RATIO * 0.8;
  return { "--x": x, "--y": y, "--phone-x": x, "--phone-y": y, "--tilt": `${lean * 16}deg` };
}

function Scene({ sweater }: { sweater: boolean }) {
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const calm = matchMedia("(prefers-reduced-motion: reduce)");
    const settle = () => (calm.matches ? video.current?.pause() : video.current?.play().catch(() => {}));
    settle();
    calm.addEventListener("change", settle);
    return () => calm.removeEventListener("change", settle);
  }, []);
  return (
    <>
      <video ref={video} src="/art/spring.mp4" poster="/art/spring.webp" muted loop playsInline aria-hidden="true" />
      <img
        className={sweater ? "in-sweater shown" : "in-sweater"}
        src="/art/spring-sweater.webp"
        alt={sweater ? "Capy in the hot spring, wearing a soggy and very ugly Christmas sweater" : ""}
      />
    </>
  );
}
