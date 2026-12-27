#!/usr/bin/env bash
# Put Checkup Capy on a Fly.io Sprite. Run it again to update.
#
#   deploy/sprite.sh guest    the public demo: Rosa's made-up household, no sign-in
#   deploy/sprite.sh mine     your own: WorkOS sign-in, your Box, a brief every morning
#
# Needs the Fly CLI (0.5.39 or later, signed in), pnpm and git. Set FLY_ORG to use a particular organization.
set -euo pipefail
cd "$(dirname "$0")/.."

mode=${1:-}
case $mode in
  guest) sprite=${SPRITE:-checkup-capy-guest} ;;
  mine) sprite=${SPRITE:-checkup-capy} ;;
  *) sed -n '2,7s/^# \{0,1\}//p' "$0"; exit 1 ;;
esac
settings=deploy/settings.env
if [[ $mode == mine && ! -f $settings ]]; then
  echo "Copy deploy/settings.example.env to $settings and fill it in first. deploy/README.md explains each line."
  exit 1
fi

fly=$(command -v fly || command -v flyctl) || { echo "Install the Fly CLI first: https://fly.io/docs/flyctl/install/"; exit 1; }
on=(-s "$sprite" ${FLY_ORG:+-o "$FLY_ORG"})
app=/home/sprite/capy/agent
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
inside() { "$fly" sprites exec "${on[@]}" --timeout 10m -- "$@"; }
capy() { inside "$app/.venv/bin/capy" "$@"; }

say "Building the web app"
(cd web && pnpm install --frozen-lockfile && pnpm build)

if "$fly" sprites info "${on[@]}" >/dev/null 2>&1; then
  say "Saving a checkpoint of $sprite, in case this update goes wrong"
  "$fly" sprites checkpoint create "${on[@]}" --comment "before update"
  "$fly" sprites network-policy reset "${on[@]}" --yes >/dev/null # the update needs to download packages
else
  say "Creating $sprite"
  # Connectors are shared with Sprites that carry the "capy" label.
  "$fly" sprites create ${FLY_ORG:+-o "$FLY_ORG"} --skip-console --max-cpus 2 --max-ram-gb 2 --label capy "$sprite"
fi
url=$("$fly" sprites url "${on[@]}" | grep -Eo 'https?://[^[:space:]]+' | head -1)
url=${url%/}

say "Copying Capy over"
pack=$(mktemp -d)
trap 'rm -rf "$pack"' EXIT
export COPYFILE_DISABLE=1 # stops tar on a Mac from adding ._ files
{ git ls-files -z agent; find web/dist -type f -print0; } | tar --null -czf "$pack/capy.tgz" -T -
{
  [[ $mode == mine ]] && cat "$settings"
  [[ $mode == guest ]] && echo "CAPY_GUEST=1"
  echo "CAPY_PUBLIC_URL=$url"
} > "$pack/capy.env"
chmod 644 "$pack"/* # pushed files belong to root, and Capy runs as the sprite user
"$fly" sprites file push "${on[@]}" "$pack/capy.tgz" "$pack/capy.env" /tmp/

say "Settling in"
inside bash -c '
  set -e
  mkdir -p ~/capy && rm -rf ~/capy/web/dist && tar -xzf /tmp/capy.tgz -C ~/capy
  mkdir -p -m 700 ~/.capy && install -m 600 /tmp/capy.env ~/.capy/settings.env
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  cd ~/capy/agent && uv sync --frozen --no-dev
'
"$fly" sprites services register "${on[@]}" http --port 8080 --cwd "$app" -- "$app/.venv/bin/capy" serve --port 8080
"$fly" sprites services restart "${on[@]}" http

say "Checking connectors"
before=$(capy check || true)
echo "$before"

if [[ $mode == mine ]]; then
  if capy setup; then
    timezone=$(sed -n 's/^CAPY_TIMEZONE=//p' "$settings")
    say "Setting the alarm for 8 every morning, ${timezone:=America/New_York}"
    "$fly" sprites automations delete "${on[@]}" morning --yes >/dev/null 2>&1 || true # a time zone can't be changed in place
    "$fly" sprites automations create "${on[@]}" morning --cron '0 8 * * *' --timezone "$timezone" \
      --exec --after sleep_if_woken --timeout 10m -- "$app/.venv/bin/capy" morning
  else
    say "Some connectors aren't ready. Finish deploy/README.md step 2, then run this again."
  fi
fi

# Connector calls stay inside Fly.io, so the Sprite has no reason to reach the internet at all. Fly's docs
# don't say outright that connectors work with everything blocked, so check, and undo it if they don't.
say "Closing the door to the internet"
"$fly" sprites network-policy set "${on[@]}" --yes --file deploy/network-policy.json >/dev/null
if [[ $(capy check || true) == "$before" ]]; then
  echo "Capy can only reach its connectors now."
else
  "$fly" sprites network-policy reset "${on[@]}" --yes >/dev/null
  echo "Connectors stopped answering with the network closed, so it is open again."
fi

"$fly" sprites config update "${on[@]}" --url-auth public >/dev/null # Capy checks who you are by itself
say "Capy is at $url"
[[ $mode == guest ]] || echo "In WorkOS, the redirect URI needs to be $url/auth/callback"
