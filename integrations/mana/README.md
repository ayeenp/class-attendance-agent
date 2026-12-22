# Notifications as an iMessage from your Mana (optional)

For [Mana](https://mana.space) users: get caa's notifications ("the teacher called you", "a poll is open", the
end-of-class report) as an iMessage from your own Mana, on the phone you connected to Mana. caa itself does not know
about Mana: it sends a normal [Apprise](https://github.com/caronc/apprise) JSON notification, and a small relay in your
Mana turns it into one plain-text message (the title, then the body). Everyone else keeps using any Apprise URL.

```
caa on your laptop ──jsons://… (+ shared secret)──▶ Mana webhook URL ──▶ relay in your Mana sandbox ──▶ your iMessage
```

## Set it up (once)
You need a Mana account with your phone connected (Settings > Integrations > Connectors > iMessage / SMS).

1. **In Mana**, ask your Mana:
   > Clone https://github.com/ayeenp/class-attendance-agent and run `python integrations/mana/install.py`. Give me the
   > notify URL it prints.

   The installer, run inside your Mana sandbox, sets up:
   - the relay (`relay.py`) as a supervised Mana service `caa-notify`: it restarts after a crash and on every sandbox
     start, and keeps working when the repo checkout is deleted (it runs from a copy in `/workspace/.caa-mana-relay/`);
   - a public Mana webhook URL for it that does not expire;
   - a random shared secret in `/workspace/.caa-mana-relay/secret` (mode 600, outside any git checkout). The relay
     checks it on every request and never logs it, nor the text of your messages.

   It prints one line like `jsons://server-prod.mana.space/api/hooks/whk_…?+X-Caa-Token=…` (an Apprise JSON URL; the
   `+X-Caa-Token` part is sent as a header). Treat it like a password: anyone with it can text you.
2. **On your laptop:**
   ```
   caa setup --notify "jsons://server-prod.mana.space/api/hooks/whk_…?+X-Caa-Token=…"
   caa --json doctor --send-test
   ```
   A test message arrives on your phone. `--notify` replaces the notification list; repeat it to keep others too
   (`--notify "jsons://…" --notify dbus://`). The URL lives only in your caa config (`~/.class-attendance-agent/config.yaml`,
   never in the repo).

## Later
- `python integrations/mana/install.py --url` prints the URL again; `--test` sends one test message from Mana itself.
- `--rotate` makes a new secret (the old URL stops working; put the new one in caa's config).
- `--remove` stops the relay and deletes its folder and webhook.
- Running `install.py` again updates the relay code and keeps the same URL and secret.

## How it behaves
- One short plain-text message per notification: title on the first line, then the body; Markdown (`##`, `**`,
  lists) is turned into plain text; long reports are cut at 1500 characters.
- A redelivery of the same notification is sent once; at most 60 messages an hour (a stuck loop cannot flood your
  phone).
- `GET …/healthz` answers `ok` without the secret (to check the service is up); every other request needs it.
- Mana sends the message through its own phone connection (`mana_router.provider('linq')`, your own chat only): no
  provider keys to manage, no Mana credits per message.
