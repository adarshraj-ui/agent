#!/usr/bin/env python3
"""
Automated News Bot — fetch, format, post, log.

Pipeline:
  1. Load config.json (topics, pause flag, posts_per_run, platforms).
  2. If paused, exit immediately.
  3. Fetch candidate articles from NewsAPI for each enabled topic.
  4. Drop articles already posted (tracked by URL hash in log.json).
  5. For each remaining candidate (up to posts_per_run), ask Claude to
     format it into a clean, neutral post. Claude may return SKIP.
  6. Post accepted items to Telegram (and Twitter, once enabled).
  7. Append every attempt (success, skip, or failure) to log.json.

Required environment variables (set as GitHub Actions secrets):
  NEWSAPI_KEY          - https://newsapi.org api key
  ANTHROPIC_API_KEY    - Claude API key
  TELEGRAM_BOT_TOKEN   - Telegram bot token
  TELEGRAM_CHAT_ID     - Telegram channel/chat id to post to

Optional (for the Twitter stub, unused until enabled in config.json):
  TWITTER_BEARER_TOKEN
"""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
LOG_PATH = ROOT / "log.json"

NEWSAPI_URL = "https://newsapi.org/v2/everything"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_MODEL = "claude-sonnet-4-6"

CLAUDE_SYSTEM_PROMPT = """You are a news formatting assistant for an automated posting bot.
Your only job is to turn a raw news article into a short, neutral,
factual post — no analysis, no opinion, no commentary, no bias notes.

Rules:
- Output ONLY the post text, nothing else (no preamble, no labels).
- Keep it factual and concise: 1-2 sentences summarizing the core news.
- Include the most newsworthy fact first (who/what/when).
- End with the source name in parentheses, e.g. (Reuters).
- Do not editorialize, speculate, or add context beyond the article.
- Do not use hashtags or emojis unless the platform is Twitter/X,
  in which case you may add up to 2 relevant hashtags at the end.
- Max length: 500 characters for Telegram, 260 characters for Twitter/X
  (leave room for a link).
- If the article is unclear, incomplete, or looks like an ad/opinion
  piece rather than news, output exactly: SKIP

Input format you'll receive: article title, source name, and article text/snippet.
Output format: the finished post text only."""


# --------------------------------------------------------------------------
# Config / log helpers
# --------------------------------------------------------------------------

def load_json(path, default):
    if not path.exists():
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def article_id(article):
    """Stable dedup key: hash of the article URL."""
    url = article.get("url", "") or article.get("title", "")
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------

def fetch_articles(topic_name, keywords, api_key, page_size=10):
    query = " OR ".join(keywords)
    params = {
        "q": query,
        "language": "en",
        "sortBy": "publishedAt",
        "pageSize": page_size,
        "apiKey": api_key,
    }
    resp = requests.get(NEWSAPI_URL, params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    articles = data.get("articles", [])
    for a in articles:
        a["_topic"] = topic_name
    return articles


# --------------------------------------------------------------------------
# Claude formatting
# --------------------------------------------------------------------------

def format_with_claude(article, platform, api_key):
    title = article.get("title", "")
    source = (article.get("source") or {}).get("name", "Unknown")
    text = article.get("description") or article.get("content") or ""

    user_msg = (
        f"Title: {title}\n"
        f"Source: {source}\n"
        f"Text: {text}\n"
        f"Platform: {platform}"
    )

    resp = requests.post(
        ANTHROPIC_URL,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": ANTHROPIC_MODEL,
            "max_tokens": 300,
            "system": CLAUDE_SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_msg}],
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    blocks = data.get("content", [])
    out = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    return out


# --------------------------------------------------------------------------
# Posting
# --------------------------------------------------------------------------

def post_to_telegram(text, url, bot_token, chat_id):
    api = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body = f"{text}\n{url}" if url else text
    resp = requests.post(
        api,
        json={"chat_id": chat_id, "text": body, "disable_web_page_preview": False},
        timeout=20,
    )
    ok = resp.status_code == 200 and resp.json().get("ok", False)
    return ok, resp.text


def post_to_twitter(text, url):
    """Stub. Wire up Twitter API v2 here once you have keys.

    Expected env vars once enabled: TWITTER_BEARER_TOKEN (or OAuth1 keys
    depending on which endpoint you use). Trim `text` to fit 280 chars
    including the link before posting.
    """
    return False, "Twitter posting not yet configured (stub)."


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    config = load_json(CONFIG_PATH, {})
    log = load_json(LOG_PATH, {"posts": [], "runs": []})

    run_record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "posted": 0,
        "skipped": 0,
        "failed": 0,
        "paused": False,
    }

    if config.get("paused", False):
        run_record["paused"] = True
        log["runs"].append(run_record)
        save_json(LOG_PATH, log)
        print("Bot is paused (config.json). Exiting without posting.")
        return

    newsapi_key = os.environ.get("NEWSAPI_KEY")
    claude_key = os.environ.get("ANTHROPIC_API_KEY")
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID")

    missing = [
        name
        for name, val in [
            ("NEWSAPI_KEY", newsapi_key),
            ("ANTHROPIC_API_KEY", claude_key),
            ("TELEGRAM_BOT_TOKEN", tg_token),
            ("TELEGRAM_CHAT_ID", tg_chat),
        ]
        if not val
    ]
    if missing:
        print(f"Missing required environment variables: {', '.join(missing)}")
        sys.exit(1)

    already_posted = {p["id"] for p in log["posts"]}

    # 1. Gather candidates from all enabled topics.
    candidates = []
    for topic_name, topic_cfg in config.get("topics", {}).items():
        if not topic_cfg.get("enabled", False):
            continue
        try:
            articles = fetch_articles(topic_name, topic_cfg.get("keywords", []), newsapi_key)
        except requests.RequestException as e:
            print(f"Fetch failed for topic '{topic_name}': {e}")
            continue
        for a in articles:
            aid = article_id(a)
            if aid not in already_posted:
                candidates.append((aid, a))

    # Newest first, then cap to posts_per_run.
    candidates.sort(key=lambda pair: pair[1].get("publishedAt", ""), reverse=True)
    posts_per_run = config.get("posts_per_run", 2)
    candidates = candidates[:posts_per_run]

    telegram_cfg = config.get("platforms", {}).get("telegram", {})
    twitter_cfg = config.get("platforms", {}).get("twitter", {})

    for aid, article in candidates:
        entry = {
            "id": aid,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "title": article.get("title", ""),
            "url": article.get("url", ""),
            "topic": article.get("_topic", ""),
            "platform_results": {},
        }

        try:
            formatted = format_with_claude(article, "telegram", claude_key)
        except requests.RequestException as e:
            entry["status"] = "failed"
            entry["error"] = f"Claude formatting error: {e}"
            log["posts"].append(entry)
            run_record["failed"] += 1
            continue

        if formatted.strip().upper() == "SKIP" or not formatted.strip():
            entry["status"] = "skipped"
            log["posts"].append(entry)
            run_record["skipped"] += 1
            continue

        entry["formatted_text"] = formatted

        any_success = False

        if telegram_cfg.get("enabled", False):
            ok, detail = post_to_telegram(formatted, article.get("url", ""), tg_token, tg_chat)
            entry["platform_results"]["telegram"] = {"success": ok, "detail": detail if not ok else "sent"}
            any_success = any_success or ok

        if twitter_cfg.get("enabled", False):
            ok, detail = post_to_twitter(formatted, article.get("url", ""))
            entry["platform_results"]["twitter"] = {"success": ok, "detail": detail}
            any_success = any_success or ok

        entry["status"] = "success" if any_success else "failed"
        log["posts"].append(entry)
        if any_success:
            run_record["posted"] += 1
        else:
            run_record["failed"] += 1

    log["runs"].append(run_record)
    # Keep the log from growing unbounded; keep the most recent 500 posts / 200 runs.
    log["posts"] = log["posts"][-500:]
    log["runs"] = log["runs"][-200:]
    save_json(LOG_PATH, log)

    print(
        f"Run complete: {run_record['posted']} posted, "
        f"{run_record['skipped']} skipped, {run_record['failed']} failed."
    )


if __name__ == "__main__":
    main()
