![Checkup Capy, a felt capybara soaking in a snowy hot spring with three yuzu stacked on its head](docs/banner.webp)

# Checkup Capy

Checkup Capy is a personal agent, in the shape of a very calm capybara, that comes to your doctor's appointments. It listens to a recording of the visit, writes down what you were asked to do in plain words, and lets you tap any note to hear the moment it was said. It remembers every visit, so when your physio says Advil is fine and your doctor says no ibuprofen, Capy notices that they're the same medicine and tells you to ask. Between visits it sleeps on a Fly.io Sprite, and at eight each morning it wakes itself up to get your day ready.

[![Watch the two-minute demo](docs/poster.webp)](video/checkup-capy.mp4)

**[Try it live](https://checkup-capy-guest-bnrvl.sprites.app)**, running on a Fly.io Sprite with no sign-in, or **[watch the two-minute demo](video/checkup-capy.mp4)**.

## The problem

We forget **40 to 80%** of what a clinician tells us straight away, and **almost half** of what we do remember is wrong ([Kessels, 2003](https://pmc.ncbi.nlm.nih.gov/articles/PMC539473/)). The parts that matter most, like a dose or what to avoid, arrive in the same few minutes as the news you're still taking in.

It gets harder when you see more than one person. Your physio, your family doctor and your specialist rarely talk to each other. The only one who was in every room is you.

Recording the visit helps. Across 33 studies, 72% of patients on average listened back, and in 60% of the studies they shared the recording with someone else ([Tsulukidze and others, 2014](https://pubmed.ncbi.nlm.nih.gov/24630697/)). But nobody wants to hunt through twenty minutes of audio to check one dose.

## Our solution

Give Capy the recording. You get back:

- **Notes you can check.** What to do, what to avoid, what to watch for and when to come back. Each one keeps the clinician's exact words, and a tap plays them.
- **A warning when advice clashes.** Capy compares each visit with every other clinician you've seen, shows both quotes side by side, and gives you a question to ask. It never picks a side.
- **A short list for today.** Each job is a yuzu floating in the hot spring. When it's done, it hops onto Capy's head.
- **Honest answers.** Ask about anything that was said. If nobody said it, Capy tells you so and offers to save it as a question for next time.
- **Help from your herd.** Family can sign in to read, listen and tick things off, and you can see who looked.

### Capy doesn't take the AI's word for it

Language models write good notes, and sometimes they write a good note about something nobody said. With a dose, that's dangerous. So before you see a note, ordinary code checks four things:

1. Its quote is in the recording, word for word, from one speaker.
2. That speaker is the clinician, not you.
3. Every number in the note is in the quote.
4. The medicine in the note is in the quote.

A note that fails is set aside, with the reason. Clash warnings get the same treatment, and both sides have to be on tape. So do answers: a quote or a number nobody said never reaches you. It lives in [`transcript.py`](agent/capy/transcript.py), which is under 100 lines long and the most important file here.

## Sponsors at a glance

| Sponsor | Its job | What it does for Capy | In the code |
|---|---|---|---|
| **Fly.io Sprites** | Home | Runs the agent, holds its keys, closes its network, puts it to sleep and wakes it at 8 | [`gateway.py`](agent/capy/gateway.py), [`sprite.sh`](deploy/sprite.sh) |
| **Deepgram** | Ears and voice | Turns a visit into words, speakers and timings, and reads your day aloud | [`deepgram.py`](agent/capy/deepgram.py) |
| **Pinecone** | Memory | Finds what any clinician ever said, by exact word and by meaning | [`pinecone.py`](agent/capy/pinecone.py) |
| **Box** | Filing cabinet | Keeps each visit in a folder you own, and collects recordings from your phone | [`box.py`](agent/capy/box.py) |
| **WorkOS** | Front door | Signs people in, decides who's in the herd, and logs every look | [`workos.py`](agent/capy/workos.py) |

Capy reaches the other four only through Fly.io's Sprites connectors. The notes and answers are written by Qwen 4 Max, through the OpenRouter connector.

![How it fits together. You and your herd, and an 8 AM alarm, reach one Fly.io Sprite. It listens, writes, checks, compares and files each visit, and answers questions. It reaches Deepgram, OpenRouter, Pinecone, Box and WorkOS only through Sprites connectors, where Fly.io holds the keys.](docs/architecture.webp)

## Fly.io Sprites: home

<img src="web/public/art/asleep.webp" align="right" width="210" alt="Capy asleep under a yellow knitted blanket">

A personal agent needs a home of its own. Capy is a single small app on a single Sprite, and it leans on nearly everything a Sprite can do.

- **It sleeps.** Doctor's visits are rare, so Capy spends most of its life suspended. The recordings and the SQLite database sit on the Sprite's durable disk and are there when it wakes. While it works on a visit it holds itself awake, so you can close the tab.
- **It wakes itself.** An [automation](https://docs.fly.io/sprites/sprites-2/automations.md) runs at 8 AM in your time zone. Capy collects new recordings from Box, finishes anything that got interrupted, records your day, and goes back to sleep.
- **It never holds an API key.** Capy asks the Sprite which connectors it can use and calls them through the gateway. There is no key in the code, the settings or the environment, so there's nothing for a clever prompt to steal. Our test gateway refuses any request that arrives with a credential.
- **It can't phone home.** The deploy script blocks every outside address with a [network policy](https://docs.fly.io/sprites/sprites-2/egress-policies.md), then checks that the connectors still answer. Your health notes live on a computer that can only talk to five services.
- **It can go back.** Every update takes a checkpoint first.

## Deepgram: ears and voice

<img src="web/public/art/ears.webp" align="right" width="150" alt="Capy wearing big cozy headphones">

Everything Capy knows starts with what Deepgram hears, and three things it returns shape the whole product.

- **Words that are hard to spell.** `nova-3-medical` is built for medical vocabulary. Capy also passes the medicines from your earlier visits as key terms, so it gets better at hearing yours.
- **Who said it.** Speaker labels are a safety feature here. "Ten milligrams" from your doctor is an instruction. From you, it's a question. Notes that quote the patient are set aside.
- **When they said it.** Word timings make every note playable, and they let the check point to the exact moment.

Deepgram is also Capy's voice. Your morning brief uses Flux text to speech with `expressivity` turned towards the calm end, because it's 8 AM and Capy is a capybara. You can ask questions out loud too. Every request opts out of Deepgram's model improvement program.

## Pinecone: memory

<img src="web/public/art/memory.webp" align="right" width="150" alt="Capy hugging a pine cone">

Medical memory has to be good at two opposite things. A medicine's name must match exactly, because a similar name is a different drug. But people mix brand names and generic names all the time, and no keyword search knows that Advil is ibuprofen.

Capy uses Pinecone's new Documents API so that one field does both. `text` is declared with `full_text_search` and with `embed`, and each search sends a keyword clause and a meaning clause that Pinecone merges with rank fusion. It's one request, with no second index and no embedding service to run.

- **Noticing clashes.** For each new piece of advice, Capy searches your *other* visits. That's how "No ibuprofen while you're on this" finds "Advil is fine" from a month earlier.
- **Answering questions.** The agent searches, reads and quotes. Passages are stored as short exchanges, because "that's fine" only means something next to its question.
- **Not missing the last one.** A new visit takes up to a minute to become searchable, so Capy checks the Sprite's own copy too. Two visits added back to back still get compared.
- **Forgetting properly.** Every search names the visits you still have, and forgetting a visit deletes it from the index and the Sprite.

## Box: filing cabinet

<img src="web/public/art/binder.webp" align="right" width="140" alt="Capy sitting snugly in a cardboard box">

Your medical history shouldn't be locked inside our app. Each visit becomes a normal Box folder with three normal files: the notes, the transcript and the recording. If Capy disappeared tomorrow, you'd still have all of it.

- **Made for sharing.** The notes read well on their own, with every quote and its time, so you can hand the folder to your daughter or your next doctor using Box's own sharing.
- **An inbox for your phone.** Record with whatever app you like and save it to `Checkup Capy/Inbox`. Capy picks it up in the morning, and uses the date the recording was made to work out dates like "in two weeks".
- **Nothing gets lost.** If Box can't be reached, the visit stays safe on the Sprite and Capy files it the next morning.

## WorkOS: front door

<img src="web/public/art/door.webp" align="right" width="165" alt="Capy as a tiny doorman with a brass key">

A Sprite's public URL doesn't sign anyone in, and these are health notes. Without WorkOS, Capy won't show anyone anything.

- **AuthKit signs people in**, using PKCE, so there's no client secret to keep.
- **An organization is your herd.** You're the admin. The people you invite from the Herd page are helpers, who can read, listen and tick things off but can't add or forget visits. Capy checks membership again every ten minutes, so removing someone really removes them.
- **Audit Logs answer "who looked?"** Every opened visit, played recording and question is recorded. WorkOS learns who, what kind of action and when. It never sees the name of a visit or a medicine.

WorkOS doesn't have its own Sprites connector yet, so its API key sits in a Custom API connector, and Capy never sees that one either.

## Try it

The quickest way is [the live demo](https://checkup-capy-guest-bnrvl.sprites.app). To run Capy on your own computer, you need [uv](https://docs.astral.sh/uv/) and [pnpm](https://pnpm.io).

```bash
(cd web && pnpm install && pnpm build) && cd agent && CAPY_GUEST=1 uv run capy serve
```

Open http://localhost:8080. Either way, press **Let Capy listen**. You'll be visiting Rosa, who sees a physio and a doctor. Rosa and her clinicians are made up, and their voices are synthetic. One note in her visit is wrong on purpose, so you can watch the check catch it.

The live demo uses the real Deepgram and Pinecone. On your own computer, with no connectors attached, stand-ins replay what they would return for Rosa's two recordings, and the app says which ones. Box and the language model are always stand-ins for guests: the page is open to anyone, so it shouldn't write to a real Box account or run up a model bill. The checking, matching, lists and playback are the real code either way.

To put Capy on your own Sprite, with your own visits, follow [the deploy guide](deploy/README.md). It's one script.

## Tests

```bash
cd agent && uv run pytest -n 4
```

There are 91 tests and they take about fifteen seconds. They cover the whole live path, from signing in to the morning job, against a fake gateway that copies the documented behavior of all five services, including what happens when each one goes down. We also checked the requests Capy sends to Pinecone, Deepgram, Box and OpenRouter against the API definitions those companies publish.

## Please be careful with it

- Capy repeats what your clinician said. It isn't a clinician, and it will tell you to call one.
- Ask before you record. Some places require everyone's consent, and Capy won't take a visit until you confirm you have it.
- Recordings go to Deepgram, transcripts to Pinecone and OpenRouter, and a copy of everything to your own Box. Capy tells OpenRouter to use only companies that don't train on what they're sent. The one that runs Qwen 4 Max may keep it for up to 30 days.
- This was built for a hackathon and hasn't had a HIPAA review.

## Why a capybara?

They're calm, they're good company, and they're famous for getting along with everybody. That's useful when your physio and your doctor don't agree. And yes, there's a sweater.
