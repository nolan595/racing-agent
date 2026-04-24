# Racing Agent — Setup Guide

One-time setup. After this you just get Telegram tips.

## What you need

- A Betfair Exchange account (funded, verified)
- A free Telegram account
- A free Railway account (railway.app) — where the bot runs 24/7
- About 45 minutes for first-time setup

---

## Step 1 — Betfair API access

1. Log into betfair.com → account icon → "My Security" → find **"API"** section
2. Click **"Create App Key"**
3. Name it anything (e.g. "personal-tips")
4. You'll get a **Delayed App Key** instantly. Copy it somewhere safe.
5. Generate a login certificate (two terminal commands):

    ```bash
    openssl genrsa -out client.key 2048
    openssl req -new -x509 -days 365 -key client.key -out client.crt \
      -subj "/C=GB/CN=betfair-api"
    ```

6. Upload `client.crt` at betfair.com → My Security → Automated Login (SSL certificates).

---

## Step 2 — Telegram bot

1. Open Telegram, message **@BotFather**
2. Send `/newbot`, follow prompts, pick a name
3. BotFather gives you a **token** — save it
4. Message your new bot once (any text) to open the chat
5. Visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser
6. Find `"chat":{"id":123456789` — that number is your **chat_id**

---

## Step 3 — Deploy to Railway

1. Go to railway.app, sign up (GitHub login is easiest)
2. Click **"New Project" → "Deploy from GitHub repo"**
3. Upload this project folder to a GitHub repo first (I can walk you through
   this via GitHub's web uploader — no git commands needed)
4. In Railway project → **Variables** tab, add:

    | Name | Value |
    |---|---|
    | `BETFAIR_USERNAME` | your betfair login email |
    | `BETFAIR_PASSWORD` | your betfair password |
    | `BETFAIR_APP_KEY` | from Step 1 |
    | `TELEGRAM_BOT_TOKEN` | from Step 2 |
    | `TELEGRAM_CHAT_ID` | from Step 2 |

5. Upload `client.crt` and `client.key` via Railway's **Volumes** feature,
   mount at `/app/certs/`. (Railway docs walk through this.)

6. Hit **Deploy**. Within 2 minutes you'll get a Telegram message:
   `✅ Racing agent online`

---

## What happens next

- Paper-trade week starts immediately. Tips arrive but no real betting expected.
- Every Sunday 21:00 you get a weekly summary.
- After 7 days, bot auto-switches to `live` mode (same output, but P&L
  treats suggestions as real bets).
- To change any settings: edit `config/config.yaml` in your GitHub repo,
  Railway auto-redeploys.

---

## Tuning based on results

After 2–4 weeks of data, the weekly summary will show ROI per signal.
Rules of thumb:

- **Signal with negative ROI over 30+ bets** → raise its `min_edge_pct` by 2
- **Signal with strong positive ROI + few bets** → lower threshold slightly
- **`market_outliers` in shadow mode**: if shadow ROI is positive over 50+
  suggestions, flip `shadow_mode: false` to start getting real alerts

Don't tune after <30 bets per signal — it's just noise.

---

## Safety notes

- Bankroll is capped at €25, max daily exposure €4 — these are hard limits
- Bot only **suggests** — every bet placed is your decision
- Betfair API session refreshes automatically every ~4 hours
- If anything breaks, you stop getting Telegram messages — that's the fail-safe
