# Put Capy on a Sprite

About 20 minutes, most of it making accounts. You need the [Fly CLI](https://fly.io/docs/flyctl/install/) (0.5.39 or later, signed in with `fly auth login`), [pnpm](https://pnpm.io/installation) and git.

There are two ways to run Capy, and you can run both.

| | `guest` | `mine` |
|---|---|---|
| Who it's for | Anyone with the link | You, and the people you invite |
| Whose visits | Rosa's, who is made up | Yours |
| Sign-in | None | WorkOS AuthKit |
| Real recordings | Refused | Yes |

## What it costs

The public demo costs nothing beyond the Sprite itself. Everything except the language model has a free tier that's big enough for this, and the demo never uses the language model.

| | Free tier | Worth knowing |
|---|---|---|
| **Fly.io** | [Free plan](https://docs.fly.io/about/free-plan): up to 3 Sprites, and $5 of usage a month once you add a card | Without a card you get $1 that expires after 7 days. Going over $5 moves you to the paid plan and bills the whole month |
| **Deepgram** | $200 of credit, no card, no expiry | |
| **Pinecone** | Starter plan | |
| **WorkOS** | Sign-in for a million people, and everything in the Staging environment | Use Staging. In Production, keeping audit logs is a paid feature |
| **Box** | 10 GB on the Individual plan | |
| **OpenRouter** (`mine` only) | None for Qwen 4 Max. Pay as you go | Roughly 2 to 4 cents a visit and 1 to 2 cents a question, by our estimate |

The public demo is open to anyone, so it never runs the language model, even when OpenRouter is connected. A stand-in replays Rosa's notes instead. Deepgram and Pinecone are real there once they're connected, up to a daily limit shared by all guests. After that, or if one of them can't be reached, stand-ins take over and the page says so.

## 1. Add the connectors

If your organization has used Sprites before, first open its **Settings** page and click **Turn on Sprites 2**. Capy's alarm and closed network need it.

In the [Fly.io dashboard](https://fly.io/dashboard), open your organization, then **Sprites → Connectors → Add connector**. The keys stay there. They never go on the Sprite, in this repository or in a settings file.

| Connector | What to give it | Without it |
|---|---|---|
| **Deepgram** | A project key from [console.deepgram.com](https://console.deepgram.com) | Capy can't hear (needed for `mine`) |
| **OpenRouter** | An API key from [openrouter.ai](https://openrouter.ai/settings/keys) with a few dollars of credit, or Fly.io's managed connection | Capy can't write notes (needed for `mine`, never used by `guest`) |
| **Custom API**, named `workos` | Base URL `https://api.workos.com`, your WorkOS API key as the token, sent as `Authorization: Bearer`. For the test URL, use `https://api.workos.com/user_management/users?limit=1` | Nobody can sign in (needed for `mine`) |
| **Pinecone** | An API key. The free Starter plan is enough | Capy falls back to keyword search on the Sprite, so it won't know Advil is ibuprofen |
| **Box** | Sign in and approve | Visits stay on the Sprite only |

Fly.io is still rolling some of these out. If Deepgram isn't in your list yet, add it as a **Custom API** named `deepgram`, with the base URL `https://api.deepgram.com` and the header `Authorization: Token <your key>`. Capy will find it.

For each one, open its access settings, turn off **Allow all sprites** and add the label `capy`. The deploy script puts that label on the Sprites it makes.

`guest` only needs Deepgram and Pinecone.

## 2. Set up the front door (`mine` only)

In the [WorkOS dashboard](https://dashboard.workos.com), in the Staging environment, which is free:

1. Turn on AuthKit.
2. Create an organization. This is your herd.
3. Add yourself to it with the `admin` role. Admins add and forget visits. Everyone else you invite is a helper, who can read, listen and tick things off.
4. Copy the client ID and the organization ID into your settings file. They aren't secrets.

```bash
cp deploy/settings.example.env deploy/settings.env
```

## 3. Send Capy over

```bash
deploy/sprite.sh guest
```

```bash
deploy/sprite.sh mine
```

The script finishes by printing Capy's address. For `mine`, add `<that address>/auth/callback` as a redirect URI in WorkOS, then open the address and sign in.

Run the same command again after you change the code or add a connector. It takes a checkpoint first, so you can go back with `fly sprites restore`.

## What the script sets up

- A small Sprite (2 CPUs, 2 GB) that sleeps 30 seconds after the last request.
- The web app, as the Sprite's `http` service, which starts again on every wake.
- For `mine`, an automation that wakes the Sprite at 8 each morning, collects new recordings from Box, records the day's brief, and lets it go back to sleep.
- A network policy that blocks every outside address. Connector calls stay inside Fly.io. The script checks they still work with the network closed, and reopens it if they don't.

## If something isn't right

See which connectors the Sprite can use:

```bash
fly sprites exec -s checkup-capy -- /home/sprite/capy/agent/.venv/bin/capy check
```

Run the morning job now instead of waiting for 8:

```bash
fly sprites automations run -s checkup-capy morning
```

Read the log:

```bash
fly sprites logs -s checkup-capy
```
