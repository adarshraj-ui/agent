# News Bot

Fetches tech + geopolitical news, formats each item into a plain, neutral
post with Claude, posts it to Telegram, and logs everything for a small
dashboard. Runs on a GitHub Actions cron — no server required.

## What's in here

```
news-bot/
├── fetch_and_post.py          # main pipeline: fetch → format → post → log
├── config.json                # topics, pause flag, posts_per_run, platforms
├── log.json                   # history of runs + posts (committed by the workflow)
├── requirements.txt
├── dashboard/
│   └── index.html             # static dashboard, reads log.json + config.json
└── .github/workflows/
    └── news-bot.yml           # scheduled job (4x/day) + manual trigger
```

## 1. Set up the repo

1. Create a new GitHub repo and push this folder's contents to it (this
   folder *is* the repo root — `config.json`, `log.json`, and
   `.github/workflows/news-bot.yml` should sit at the top level).
2. In **Settings → Actions → General → Workflow permissions**, set
   "Read and write permissions" so the workflow can commit `log.json` back.

## 2. Get your API keys

| Key | Where to get it |
|---|---|
| `NEWSAPI_KEY` | [newsapi.org](https://newsapi.org) — free tier is fine to start |
| `ANTHROPIC_API_KEY` | [console.anthropic.com](https://console.anthropic.com) |
| `TELEGRAM_BOT_TOKEN` | Message [@BotFather](https://t.me/BotFather) on Telegram, `/newbot` |
| `TELEGRAM_CHAT_ID` | The channel/chat id your bot should post to (add the bot as admin to a channel, then use a tool like `@userinfobot` or the `getUpdates` API to find the numeric id) |

## 3. Add them as repo secrets

**Settings → Secrets and variables → Actions → New repository secret**,
one for each of the four keys above, using those exact names.

## 4. Turn on the schedule

The workflow (`news-bot.yml`) is already set to run at 06:00, 11:00, 16:00,
and 21:00 UTC. Edit the `cron` line to change times or frequency
(https://crontab.guru is handy for this). You can also trigger a run by
hand from the **Actions** tab → **News Bot** → **Run workflow**.

## 5. Turn on GitHub Pages for the dashboard

**Settings → Pages** → deploy from branch `main`, folder `/ (root)`. Then
visit `https://<you>.github.io/<repo>/dashboard/` to see it. The dashboard
is a static page with no build step — it just fetches `../log.json` and
`../config.json` at load time, so it always reflects the latest commit.

## Controlling the bot

Everything is controlled by editing `config.json` (directly on GitHub, or
via a PR):

- `"paused": true` — stops the bot from posting on its next run (it still
  runs and logs a "paused" entry, so the dashboard shows it's intentionally
  quiet, not broken).
- `topics.<name>.enabled` — turn a topic on/off.
- `topics.<name>.keywords` — adjust what NewsAPI searches for.
- `posts_per_run` — how many articles to attempt per scheduled run.
- `platforms.telegram.enabled` / `platforms.twitter.enabled` — toggle
  destinations.

The dashboard's "Edit settings" link opens `config.json` directly on
GitHub for quick tweaks from a phone.

## Adding Twitter/X later

`post_to_twitter()` in `fetch_and_post.py` is a stub that always returns
"not configured." Once you have Twitter API v2 keys:

1. Add `TWITTER_BEARER_TOKEN` (or OAuth1 keys, depending on the endpoint
   you use) as a repo secret and pass it into the workflow's `env:` block.
2. Implement the actual POST to `https://api.twitter.com/2/tweets` inside
   `post_to_twitter()`, trimming `text` to fit 280 characters including the
   link.
3. Flip `platforms.twitter.enabled` to `true` in `config.json`.

No other part of the pipeline needs to change — the same Claude-formatted
text is reused, and Claude already writes a shorter variant when it's told
`Platform: twitter` (the script currently always requests the Telegram
variant; if you want distinct Telegram/Twitter copy, call
`format_with_claude(article, "twitter", claude_key)` separately).

## Local test run

```bash
pip install -r requirements.txt
export NEWSAPI_KEY=...
export ANTHROPIC_API_KEY=...
export TELEGRAM_BOT_TOKEN=...
export TELEGRAM_CHAT_ID=...
python fetch_and_post.py
```

This will actually post to your Telegram chat and modify `log.json`
locally — comment out `platforms.telegram.enabled` in `config.json` first
if you just want a dry run of fetching + formatting (posting will then be
skipped, but Claude calls and NewsAPI calls still happen and are still
logged).
