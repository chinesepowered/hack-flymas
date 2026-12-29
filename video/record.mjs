// Records the demo video. Linux only, because it films a virtual screen:
//
//   xvfb-run -s "-screen 0 1920x1080x24" node video/record.mjs [address of a guest copy of Capy]
//
// It drives the real app in a full-screen browser, films it with ffmpeg, then lays in the narration and
// the visit recordings at the moment each one is tapped.
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";

const { chromium } = createRequire(import.meta.url)("playwright");
const here = (path) => new URL(path, import.meta.url).pathname;
const address = process.argv[2] ?? "http://127.0.0.1:8080";
const script = JSON.parse(readFileSync(here("script.json")));
const timing = JSON.parse(readFileSync(here("voice/timing.json")));
const rehearsal = process.env.REHEARSE === "1"; // run through every step without waiting or filming
const work = mkdtempSync(join(tmpdir(), "capy-film-"));

const browser = await chromium.launchPersistentContext(join(work, "profile"), {
  headless: false,
  viewport: null,
  channel: "chromium",
  ignoreDefaultArgs: ["--enable-automation"],
  args: ["--kiosk", "--window-size=1440,810", "--window-position=0,0", "--force-device-scale-factor=1.33333",
    "--hide-scrollbars", "--autoplay-policy=no-user-gesture-required", "--no-first-run"],
});
let camera;
process.on("uncaughtException", async (problem) => {
  console.error(problem);
  camera?.kill();
  await browser.close();
  process.exit(1);
});
const page = browser.pages()[0];
page.setDefaultTimeout(8000);
await page.goto(address);
await page.waitForSelector(".jobs");
await page.addStyleTag({ content: readFileSync(here("film.css"), "utf8") });
await page.evaluate(buildSet);
await page.waitForTimeout(800);

// ---- Film it ----

const raw = join(work, "raw.mkv");
if (!rehearsal) camera = spawn("ffmpeg", ["-y", "-v", "error", "-f", "x11grab", "-draw_mouse", "0", "-framerate", "30", "-video_size", "1920x1080",
  "-i", process.env.DISPLAY, "-c:v", "libx264", "-preset", "ultrafast", "-qp", "14", raw], { stdio: ["pipe", "inherit", "inherit"] });
await page.waitForTimeout(900);

const sounds = [];
let clock = 0.35;
await page.evaluate(() => document.getElementById("sync").remove());
const began = performance.now();
const now = () => (performance.now() - began) / 1000;
async function until(time) {
  if (rehearsal) return;
  const left = time - now();
  if (left < -0.25) console.warn(`running ${(-left).toFixed(2)}s late at ${time.toFixed(1)}s`);
  if (left > 0) await page.waitForTimeout(left * 1000);
}

/** Say one part of the script while `act` happens. `act` gets a function that waits for a given line. */
async function say(id, act, { gap = 0.4, captions = true, raise = 0 } = {}) {
  const start = clock;
  const { seconds, at } = timing[id];
  sounds.push({ file: here(`voice/${id}.mp3`), at: start, length: seconds, voice: true });
  await until(start);
  if (captions) await page.evaluate(caption, { lines: script.find((part) => part.id === id).lines, at, seconds, raise });
  await act?.((line, extra = 0) => until(start + at[line] + extra));
  clock = Math.max(start + seconds + gap, now());
}

/** Tap a play button and put the same stretch of the recording in the soundtrack. */
async function hear(button, clip) {
  await point(button);
  await until(clock); // let the narrator finish first
  await click(button);
  sounds.push({ file: here(`../agent/capy/sample/${clip.visit}.mp3`), at: now() + 0.05, from: clip.start - 0.05, to: clip.end + 0.12, length: clip.end - clip.start, voice: true });
  await page.waitForTimeout((clip.end - clip.start) * 1000 + 350);
  clock = now() + 0.1;
}

async function point(target) {
  const box = await target.boundingBox();
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.evaluate(([x, y]) => (document.getElementById("pointer").style.transform = `translate(${x - 8}px, ${y - 4}px)`), [x, y]);
  const there = page.mouse.at?.join() === [x, y].join();
  if (!there) await page.waitForTimeout(700);
  await page.mouse.move(x, y);
  page.mouse.at = [x, y];
  return [x, y];
}
async function click(target, dwell = 0) {
  const [x, y] = await point(target);
  await page.waitForTimeout(dwell);
  await page.evaluate(([x, y]) => {
    const ring = document.getElementById("ring");
    ring.style.left = `${x}px`; ring.style.top = `${y}px`;
    ring.classList.remove("go"); void ring.offsetWidth; ring.classList.add("go");
  }, [x, y]);
  await page.mouse.click(x, y);
}
/** Scroll so the target sits `from` pixels below the top of the screen. */
async function glide(target, from, ms = 900) {
  await target.evaluate((element, { from, ms }) => new Promise((done) => {
    const start = scrollY, end = Math.max(0, start + element.getBoundingClientRect().top - from), t0 = performance.now();
    if (Math.abs(end - start) < 2) return done();
    const step = (t) => {
      const p = Math.min(1, (t - t0) / ms), eased = p < 0.5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2;
      scrollTo(0, start + (end - start) * eased);
      p < 1 ? requestAnimationFrame(step) : done();
    };
    requestAnimationFrame(step);
  }), { from, ms });
}
const scene = (id, on) => page.evaluate(([id, on]) => document.getElementById(id).classList.toggle("on", on), [id, on]);
const cls = (selector, name, on = true) => page.evaluate(([s, n, on]) => document.querySelectorAll(s).forEach((e) => e.classList.toggle(n, on)), [selector, name, on]);
const get = (path) => page.evaluate((path) => fetch(path).then((r) => r.json()), path);
async function rest(x, y) {
  await page.evaluate(([x, y]) => (document.getElementById("pointer").style.transform = `translate(${x}px, ${y}px)`), [x, y]);
  await page.mouse.move(x, y);
  page.mouse.at = null;
}
async function visit(name) {
  await glide(page.locator("nav"), 45, 700);
  await click(page.locator("nav div a", { hasText: name }));
}

await say("hook", async (line) => {
  await line(1);
  await headline("What did your doctor tell you last time?");
  await line(2, 0.1);
  await headline("40 to 80% is forgotten right away");
  for (const i of [7, 2, 5, 9, 0, 4]) {
    await cls(`#hook img:nth-child(${i + 1})`, "gone");
    await page.waitForTimeout(190);
  }
  await cls("#hook small", "on");
  await line(3, 0.1);
  await headline("Almost half of the rest is wrong");
  await line(3, 1.5);
  await cls("#hook img:nth-child(4), #hook img:nth-child(9)", "wrong");
}, { captions: false, gap: 0.5 });

await say("title", async () => {
  await scene("title", true);
  await scene("hook", false);
});

await say("rosa", async (line) => {
  await scene("title", false);
  await cls("html", "opening", false);
  await line(2);
  await glide(page.locator(".waiting"), 330, 1100);
  await line(3);
  await point(page.getByText("Let Capy listen"));
}, { gap: 0.1 });

await until(clock);
await click(page.getByText("Let Capy listen"));
const working = now();
await rest(1190, 560);
clock = working + 1.1; // so the words land on the steps they describe
await say("work");
await until(working + 7.7);
await page.waitForSelector(".visit-head", { timeout: 60000 }); // a real transcription takes longer than the sample
clock = now() + 0.35;

const { mixed: [mix], notes } = await get("/api/visits/pressure");
await say("clash", async (line) => {
  await line(0, 0.3);
  await glide(page.locator(".mixed"), 120, 900);
}, { gap: 0.05 });
await hear(page.locator(".bubble-orange .hear"), mix.earlier);
await say("clash2", null, { gap: 0 });
await hear(page.locator(".bubble-teal .hear"), mix.newer);
await say("clash3");

const pill = notes.find((note) => note.kind === "do");
await say("note", async (line) => {
  await glide(page.locator(".group").first(), 90, 1000);
  await line(1, 0.4);
  await point(page.locator(".group-do .hear").first());
}, { gap: 0.05 });
await hear(page.locator(".group-do .hear").first(), pill);
await say("aside", async () => glide(page.locator(".set-aside"), 250, 1300), { gap: 0.6 });

await say("today", async (line) => {
  await visit("Today");
  await page.waitForSelector(".yuzu");
  await line(1, -0.5);
  for (let i = 0; i < 4; i++) {
    await click(page.locator(".yuzu:not(.on-head)").first(), 420);
    sounds.push({ file: here("voice/plop.mp3"), at: now() + 0.72, volume: 0.5 });
  }
  await rest(700, 640);
  await page.waitForTimeout(1500);
}, { gap: 0.2 });

await say("ask", async (line) => {
  await visit("Ask");
  await click(page.locator(".tries button", { hasText: "dizziness" }));
  await line(1, -1.1);
  await page.locator(".ask-box input").click();
  await page.keyboard.type("How much will the blood test cost?", { delay: 24 });
  await page.keyboard.press("Enter");
  await line(2);
  await click(page.getByText("Save it for next time"));
}, { raise: 92, gap: 0.6 });

await say("herd", async () => visit("Herd"), { gap: 1.4 });

await say("sprite", async (line) => {
  await page.evaluate(() => (document.getElementById("pointer").style.opacity = 0));
  await scene("home", true);
  await line(2, 0.2);
  await cls("#home .house", "morning");
});
await say("partners", async (line) => {
  await cls("#home .gate", "on");
  for (let i = 0; i < 4; i++) {
    await line(i, 0.05);
    await cls(`#home li:nth-of-type(${i + 1}), #home .lines path:nth-child(${i + 1})`, "on");
  }
});
await say("keys", async () => {
  for (let i = 1; i <= 4; i++) {
    await cls(`#home .key-${i}`, "on");
    await page.waitForTimeout(160);
  }
}, { gap: 0.6 });

await until(clock);
await page.evaluate(() => (location.hash = "/"));
await page.waitForSelector(".yuzu.on-head");
await cls("html", "opening");
await page.waitForTimeout(700);
clock = now() + 0.1;
await say("end", async (line) => {
  await scene("home", false);
  await scene("title", true);
  await line(1);
  await cls("#title h2", "on");
}, { captions: false, gap: 0.7 });
await say("sweater", async (line) => {
  await line(1, -0.1);
  await page.locator("button.sweater").evaluate((button) => button.click());
}, { captions: false });
await page.waitForTimeout(2600);
const length = now();

if (rehearsal) {
  await browser.close();
  rmSync(work, { recursive: true, force: true });
  console.log("Every step works.");
  process.exit();
}
camera.stdin.write("q");
await new Promise((done) => camera.on("close", done));
await browser.close();

// ---- Put it together ----

// The set opens on a magenta card. The film starts on the first frame after it.
const tiny = execFileSync("ffmpeg", ["-v", "error", "-t", "8", "-i", raw, "-vf", "scale=2:2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]);
let first = 0;
for (let i = 0; i * 12 < tiny.length; i++) if (tiny[i * 12] > 200 && tiny[i * 12 + 1] < 60 && tiny[i * 12 + 2] > 200) first = i + 1;

const spoken = sounds.filter((sound) => sound.voice).sort((a, b) => a.at - b.at);
spoken.forEach((sound, i) => {
  const over = i && spoken[i - 1].at + spoken[i - 1].length - sound.at;
  if (over > 0.05) console.warn(`${sound.file} starts ${over.toFixed(2)}s before ${spoken[i - 1].file} has finished`);
});

const inputs = [], parts = [], voices = [], extras = [];
sounds.forEach((sound, i) => {
  if (sound.from !== undefined) inputs.push("-ss", sound.from, "-to", sound.to);
  inputs.push("-i", sound.file);
  parts.push(`[${i + 1}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=${sound.volume ?? 1},adelay=${Math.round(sound.at * 1000)}:all=1[s${i}]`);
  (sound.voice ? voices : extras).push(`[s${i}]`);
});
const music = sounds.length + 1;
inputs.push("-i", here("voice/music.mp3"));
const filter = [
  ...parts,
  `${voices.join("")}amix=inputs=${voices.length}:normalize=0,apad=whole_dur=${length},asplit[talk][duck]`,
  `[${music}:a]volume=0.32,atrim=0:${length},afade=t=out:st=${length - 2}:d=2[tune]`,
  "[tune][duck]sidechaincompress=threshold=0.03:ratio=5:attack=120:release=900[bed]",
  `[talk][bed]${extras.join("")}amix=inputs=${2 + extras.length}:normalize=0,loudnorm=I=-15:TP=-1.5:LRA=9[out]`,
].join(";");
execFileSync("ffmpeg", ["-y", "-v", "error", "-ss", first / 30, "-i", raw, ...inputs.map(String), "-filter_complex", filter, "-map", "0:v", "-map", "[out]",
  "-t", String(length), "-vf", "crop=1918:1078:0:0,scale=1920:1080", "-c:v", "libx264", "-preset", "slow", "-crf", "22", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "160k",
  "-movflags", "+faststart", here("checkup-capy.mp4")], { stdio: "inherit" });
rmSync(work, { recursive: true, force: true });
console.log(`video/checkup-capy.mp4, ${length.toFixed(1)} seconds`);

async function headline(text) {
  await page.evaluate((text) => {
    const h = document.querySelector("#hook h1");
    h.style.opacity = 0;
    setTimeout(() => ((h.textContent = text), (h.style.opacity = 1)), 180);
  }, text);
}

// ---- These run inside the page ----

function caption({ lines, at, seconds, raise }) {
  const box = document.getElementById("caption");
  box.style.bottom = `${26 + raise}px`;
  window.captionTimers?.forEach(clearTimeout);
  window.captionTimers = [
    ...lines.map((line, i) => setTimeout(() => ((box.textContent = line), box.classList.add("on")), at[i] * 1000)),
    setTimeout(() => box.classList.remove("on"), seconds * 1000 + 120),
  ];
}

function buildSet() {
  document.documentElement.classList.add("film", "opening");
  const rows = [
    ["ears", "Deepgram", "Its ears and voice"],
    ["memory", "Pinecone", "Its memory"],
    ["binder", "Box", "Its filing cabinet"],
    ["door", "WorkOS", "The front door"],
  ];
  const y = (i) => 172 + i * 146;
  const key = `<svg viewBox="0 0 48 24"><path fill="#c8931f" fill-rule="evenodd" d="M12 1a11 11 0 1 0 10.4 14.6H31V20h5v-4.4h4V21h5V9.4H22.4A11 11 0 0 0 12 1Zm0 6.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9Z"/></svg>`;
  const film = document.createElement("div");
  film.id = "film";
  film.innerHTML = `
    <section class="scene" id="title"><h1>Checkup<br>Capy</h1><h2>Soak it all in.</h2></section>
    <section class="scene on" id="hook"><h1></h1><div>${'<img src="/art/yuzu.webp" alt="">'.repeat(10)}</div>
      <small>Kessels, Journal of the Royal Society of Medicine, 2003</small></section>
    <section class="scene" id="home">
      <svg class="lines" viewBox="0 0 1440 810">${rows.map((_, i) => `<path d="M530 ${384 + (i - 1.5) * 60} C 600 ${384 + (i - 1.5) * 60}, 600 ${y(i)}, 700 ${y(i)} L 905 ${y(i)}"/>`).join("")}</svg>
      <div class="house"><h1>Fly.io Sprite</h1><img class="asleep" src="/art/asleep.webp" alt=""><img class="awake" src="/art/writing.webp" alt="">
        <p class="night">Asleep between visits</p><p class="day">8:00, writing your day</p></div>
      <div class="gate"><b>Sprites connectors</b></div>
      ${rows.map((_, i) => `<span class="key key-${i + 1}" style="top:${y(i)}px">${key}</span>`).join("")}
      <ul>${rows.map(([art, name, job], i) => `<li style="top:${y(i)}px"><img src="/art/${art}.webp" alt=""><div><b>${name}</b><span>${job}</span></div></li>`).join("")}</ul>
    </section>
    <div id="caption"></div><div id="ring"></div>
    <svg id="pointer" viewBox="0 0 24 24"><path d="M5 2.5v17l4.6-4.2 3 6.6 3-1.4-3-6.4h6.2Z" fill="#fff" stroke="#1d2b2d" stroke-width="1.4" stroke-linejoin="round"/></svg>
    <div id="sync" style="position:absolute;inset:0;background:#f0f;z-index:99"></div>`;
  document.documentElement.append(film);
  film.querySelectorAll("#hook img").forEach((img, i) => setTimeout(() => img.classList.add("in"), 1750 + i * 70));
}
