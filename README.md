# One-Tap Shopping: demo

The user tells an AI what they want ("black shirt, size L, up to 50₾"), gets a notification when it's found, and taps **Buy**. The app does everything else: it searches, grades, prepares the shop's checkout, holds the user's money, pays the shop and confirms the order.

This is a working demo of the design in [CLAUDE.md](CLAUDE.md) (v5). It runs entirely on your machine, with fake shops and a mock bank. **No API keys and no installs are needed.**

## Run it

You need Python 3.11 or newer. There are no other dependencies.

```powershell
python run.py
```

Open http://127.0.0.1:8000, type a name, and press **Start demo**. Each demo user starts with a 200₾ wallet.

## A 3-minute demo script

1. Click **black shirt, size L, max 50₾**. Within a second:
   - a push-style banner appears: *"Found it: Black cotton shirt… 47₾ [Buy 47₾] [See options]"*;
   - a 🛡️ note says that a listing on `mega-outlet.demo` hid instructions aimed at AI agents. They were ignored and the listing was dropped.
2. Tap **See options** to see the grade (100/100, A), the score breakdown, pros and cons, the #2 and #3 picks, the head-to-head comparisons and the rejected items with reasons.
3. Tap **Buy for 47₾**. The order is confirmed, and the **Wallet** goes from 200₾ to 153₾. The activity list shows the hold, the release and the capture.
4. Click **red shirt size L up to 55₾**. It's sold out, so the assistant shows the closest options and **keeps watching**. Click **Restock red flannel shirt (L)** in the demo panel. Within about 15 seconds the notification arrives.
5. Try the failure paths from the demo panel, then tap Buy:
   - **Change price of…** after an offer is made: the purchase stops, nothing is charged, and a new offer arrives at the new price.
   - **Make the next shop order fail**: the hold is released and the money is back in the wallet.
   - **Expire open offers**: nothing is charged and the app re-checks the shop and sends a fresh offer.
6. **Wallet → +50₾** opens a clearly labelled **mock** payment page. Pay there and you return with 50₾ more. The credit only happens after the server re-checks the payment status.
7. In chat, try **I want a hoodie** (it asks clarifying questions), **show my whitelist**, **add zoommer.ge** or **put tbilisi-wear.demo first**.

## Run the tests

```powershell
python -m unittest -v
```

43 tests, with no network access, cover the CLAUDE.md "Done means" list:
- no tap means no charge, and the pay gate denies an agent;
- an expired offer is refused and re-offered;
- a double tap charges once, and two simultaneous taps that exceed the balance can't both succeed;
- a changed total gives a new offer;
- low balance;
- a shop failure releases the hold;
- out of stock moves to the next pick;
- the client's amount is never the charge;
- a repeated tpay callback changes nothing, and a forged one is ignored;
- an injection in a listing is ignored and reported;
- the 200₾ → 153₾ flow, the bank-transfer shop, card mode (pre-auth → complete / cancel), refunds, stale-hold release, clarifying questions, watching → restock, whitelist commands, grading math, and the real tpay client against recorded response shapes;
- live search checks (invented links dropped, price cap, USD conversion, injection flagged), the spending cap, the Claude Comparer (scores never change, bad answers are ignored), the live flow with simulated checkout, the live watch limit, the fallback without Claude;
- the BIS client against recorded shapes (token, 207 responses, `transferId`/`id`, failures, status mapping), the sandbox check, and transfer polling (waiting for signature → finished, or failed → released).

## How it's built

| Part | File | Notes |
|---|---|---|
| Supervisor agent | `app/supervisor.py` | Chat, the Request Brief, clarifying questions, the whitelist, background jobs, the watcher |
| Request parsing | `app/brief.py` | Uses Claude (Haiku 5.5, structured output) if credentials are set up, otherwise built-in rules |
| Claude access | `app/ai.py` | One client, the spending cap, usage records, `pause_turn` handling |
| Live Search agent | `app/agents/live_search.py` | Sonnet 5.5 with web search/fetch, then Haiku 5.5 extraction, then code checks |
| Search agent | `app/agents/search.py` | Whitelist first, then other shops; price cap; flags injection text |
| Comparer agent | `app/agents/comparer.py` | Grading in code (40/25/20/15); Claude optionally writes the explanations |
| Buyer agent | `app/agents/buyer.py` | Prepares the checkout; `pay_shop` is the only way to pay |
| Approval gate | `app/gate.py` | Hard checks before `pay_shop`: approval, amount, expiry, hold, total |
| Offers and one tap | `app/offers.py` | Hold → re-check → pay shop → capture or release |
| User payments | `app/payments.py` | Wallet ledger (default) or saved card via tpay pre-auth; top-ups; callbacks |
| TBC clients | `app/tbc.py` | Real tpay and BIS clients plus mocks; real tpay refuses to run unless `TBC_MODE=production` |
| BIS sandbox check | `app/bis_check.py` | Replays TBC's documented sandbox requests to prove the keys and endpoints work |
| Fake shops | `app/shops.py` | 4 made-up shops, 12 listings, one with a hidden prompt injection |
| Phone UI | `web/` | Chat, Offers, Wallet, Orders, notification banner, demo panel |

Money is stored as integer tetri everywhere. Ledger entries are append-only, and each one has a unique key derived from the offer, so retries are harmless.

Without Claude, the agents are deterministic Python functions with the same inputs, outputs and rules as the CLAUDE.md agents. With Claude, Supervisor parsing, Search and the Comparer's explanations use the Claude API directly: the Supervisor's orchestration stays in code, and each sub-agent is one Claude call with only the tools it needs (Search: web search and fetch; the others: none). This is simpler and cheaper than running full Agent SDK sessions; moving to the SDK later doesn't change the gate or money code.

## Real AI agents (low-cost setup)

Without Claude, the agents are built-in Python rules and everything is free. With Claude:

| Agent | Model | What it does | Rough cost |
|---|---|---|---|
| Supervisor | Haiku 5.5 | Understands the user's message | ~$0.001 per message |
| Search (live) | Sonnet 5.5 + web search/fetch | Finds real listings on real shops (read-only) | ~$0.05–0.15 per search |
| Extractor | Haiku 5.5 | Turns the search notes into strict JSON | ~$0.002 |
| Comparer | Haiku 5.5 | Writes pros, cons, head-to-heads, "why #1" | ~$0.002 |

Scores, grades, the price cap and every money step stay in code: Claude only reads and writes text.

**Set it up:**

```powershell
pip install anthropic
```

```powershell
ant auth login
```

Or put `ANTHROPIC_API_KEY=...` in `.env` (never in chat). Restart `python run.py`, then in the demo panel pick **Search source → Real web 🌐** and ask for something, e.g. "black shirt size L up to 80 lari".

> If Claude Code warns that its own `/login` is expiring or has ended, run `/login` first. Otherwise Claude Code can switch to the `ant auth login` credentials without asking, which bills the conversation to that Console organization.

**Protecting your credit:**
- `CLAUDE_BUDGET_USD` (default **$2.00**) is a hard cap. Once the estimated spend reaches it, Claude calls stop and the app falls back to the built-in agents. The demo panel shows the meter.
- Each live search is capped at 5 web searches and 4 page reads.
- Live requests that find nothing re-check once an hour, at most 3 times, instead of every 15 seconds.
- Also set a spending limit in the Claude Console.

**What live search does and doesn't do:**
- It searches real shops, prefers Georgian ones and checks your whitelist first.
- Code drops any listing whose link didn't actually appear in the search results, so invented links are rejected.
- Size availability often isn't visible on a shop page. Such items stay in the list with "not confirmed on the listing" shown as a con.
- **The checkout is simulated for real shops.** The demo charges the mock wallet and records a `SIM-…` order, but it never places orders on real websites. A real Buyer agent needs the business setup first: TBC merchant account, legal check, company card, and handling of CAPTCHAs and logins.

## Settings (`.env`)

Copy `.env.example` to `.env`. Every setting is optional for the demo.

| Variable | Default | Meaning |
|---|---|---|
| `TBC_MODE` | `mock` | `mock` \| `sandbox` (real BIS sandbox for shop transfers) \| `production` (real money) |
| `USER_PAYMENT_MODE` | `wallet` | `wallet` (top up, then pay from the balance) \| `card` (saved card, pre-auth per purchase) |
| `TBC_API_KEY`, `TBC_ECOM_CLIENT_ID`, `TBC_ECOM_CLIENT_SECRET` | – | tpay (E-Commerce). Production only |
| `TBC_BIS_CLIENT_ID`, `TBC_BIS_CLIENT_SECRET` | – | BIS transfers: the sandbox app key and secret, or production credentials |
| `TBC_BIS_DEBIT_ACCOUNT` | `GE29TB7777777777777777` | Company IBAN that pays the shops |
| `SHOP_CARD_VAULT_REF` | `mock-vault/company-card` | A *reference* to the company card in a vault. Never the number |
| `PUBLIC_BASE_URL` | `http://127.0.0.1:8000` | Used for tpay `returnurl` and `callbackUrl`. Must be public HTTPS in production |
| `WATCH_INTERVAL_SECONDS` | `15` | How often watched requests are re-searched (use 3600 in production) |
| `OFFER_TTL_MINUTES` | `30` | How long an offer can be bought |
| `AI_ENABLED` | `auto` | `auto` \| `on` \| `off` for the Claude agents |
| `CLAUDE_BUDGET_USD` | `2.00` | Hard cap on estimated Claude spend |
| `CLAUDE_MODEL_SUPERVISOR` / `_SEARCH` / `_EXTRACT` / `_COMPARER` | Haiku / Sonnet / Haiku / Haiku | Model per agent |
| `SEARCH_MODE` | `demo` | `demo` (fake shops) \| `live` (real web via Claude); also a toggle in the demo panel |
| `SEARCH_MAX_WEB_SEARCHES`, `SEARCH_MAX_FETCHES` | `5`, `4` | Limits per live search |
| `LIVE_WATCH_INTERVAL_SECONDS`, `LIVE_MAX_SEARCHES_PER_REQUEST` | `3600`, `3` | How often and how many times a live request re-checks |

Secrets live only in `.env`, which is git-ignored. Don't paste them into chat.

## Going further with real TBC APIs

### TBC BIS sandbox (safe: mocked by TBC, no real money)

**What BIS is:** TBC's Business Integration Services API lets a company move money **from its own TBC business account** by code. In this app it's how the app pays a shop that accepts bank transfer (`tbilisi-wear.demo` here). It can't charge users; that's tpay.

1. At https://myapps.tbcbank.ge, create an app and enable **BIS - Transfers - Test** and **BIS - Accounts - Test**.
2. Put its Key and Secret in `.env` as `TBC_BIS_CLIENT_ID` and `TBC_BIS_CLIENT_SECRET`, and restart.
3. Click **Run BIS sandbox check** in the demo panel, or run:

   ```powershell
   python -m app.bis_check
   ```

   It always uses the test host and replays TBC's **documented** sandbox requests: token → TransferWithinBank 3.45 GEL → status of transfer 19806 → lookup by external ID 12345 → balance of GE48TB7873440574631292. Each step shows ✅ or ❌ with the HTTP code and TBC's `traceId`.
4. Optional: set `TBC_MODE=sandbox` so orders at the bank-transfer shop create real sandbox transfers (tpay stays mocked). TBC's sandbox only guarantees answers to its documented requests, so a transfer with the app's real amount may come back with undefined results. The app handles that safely: a rejected transfer cancels the order and releases the hold, and a transfer that isn't `Finished` keeps the money on hold while the watcher polls its status.

### First real tpay test (real money, so a person runs this)
tpay has **no sandbox**. Until go-live there is a 100 GEL test limit.
1. Register the merchant (https://tbcpayments.ge/order/ecom/3/1), get the Client ID and Secret from https://ecom.tbcpayments.ge, and get the `apikey` from https://myapps.tbcbank.ge (enable E-commerce). For `card` mode, ask TBC to enable saved cards and pre-auth.
2. Deploy behind public HTTPS. Set `PUBLIC_BASE_URL`, register the callback URL in the merchant dashboard, and allow TBC's callback IPs (the app already rejects others in production).
3. Set `TBC_MODE=production` and the three tpay variables.
4. Top up **0.10-1 GEL**, check that the wallet is credited, then cancel the transaction in the merchant dashboard (Transaction Details → Cancel).

Before real users, also replace the in-memory parts that are fine for a demo but not for production:
- encrypt `payment_methods.rec_id` at rest;
- use a real vault for the company card, and send 3-D Secure / OTP challenges to a human operator queue;
- use a real job queue and push notifications (FCM / APNs);
- use real user accounts instead of the demo sign-in;
- use Postgres instead of SQLite.

## ⚠️ Business check (not a coding task)

The app takes customers' money and buys on their behalf (an agent or merchant-of-record model). Before launch, clear this with **TBC** (merchant terms: is reselling or agent buying allowed, and are saved cards and pre-auth enabled?) and with an **accountant or lawyer** (VAT and tax treatment, consumer-protection duties, refunds). TBC's go-live also requires published terms, return, privacy and delivery policies, and contact details with an address.

The shops, listings and payment page in this demo are made up. They don't represent any real business.
