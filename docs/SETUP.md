# Setting up Ledger online — step by step

This guide puts Ledger on the internet for free, so it runs on its own: your
bank alerts and order emails are read every 30 minutes, the WhatsApp bot
answers instantly, and you open the dashboard from any browser. Nothing needs
the Claude app or your laptop to be on.

You don't need to write code. You will copy values from one website into
another, so keep a text file open to paste them into while you work. **That
file will contain passwords: keep it private and delete it at the end.**

| Piece | What it does | Cost |
|---|---|---|
| GitHub | stores the code; runs the 30-minute timer | free |
| Supabase | database and sign-in | free tier |
| Vercel | runs the website and the API | free (Hobby) |
| Google Cloud | lets Ledger read Gmail (optional) | free |
| Twilio | the WhatsApp bot (optional) | trial credit, then pay per message |
| Groq or Gemini | AI: "Check my money" and unreadable emails (optional) | free tier |

Allow about 90 minutes. Parts 5, 6 and 7 are optional and can be done later.

---

## Part 1 — Put the code on GitHub

1. Create a free account at <https://github.com> if you don't have one.
2. Click **+** (top right) → **New repository**. Name it `ledger`, choose **Private**, click **Create repository**.
3. Upload the project. The simplest way, from a terminal in the `finance-tracker` folder:
   ```bash
   git add -A
   git commit -m "Ledger"
   git branch -M main
   git remote add origin https://github.com/<your-username>/ledger.git
   git push -u origin main
   ```
   `.gitignore` keeps your local database (`backend/*.db`) and `backend/.env` out of GitHub. Before pushing,
   run `git status` and check that neither appears in the list.

## Part 2 — Supabase (database and sign-in)

### 2a. Create the project
1. Sign up at <https://supabase.com> and click **New project**.
2. Name: `ledger`. **Database password**: click *Generate*, copy it into your text file as `DB PASSWORD`.
   Region: **Mumbai (ap-south-1)** if you are in India. Click **Create new project** and wait a minute.

### 2b. Create the tables
1. Left menu → **SQL Editor** → **New query**.
2. Open `supabase/migrations/0001_init.sql` from the project, copy all of it, paste it, click **Run**.
   You should see "Success. No rows returned".
3. Repeat, in order, for `0002_sync_state.sql`, `0003_auth_tokens_integrations.sql`,
   `0004_llm_fallback.sql` and `0005_purchase_journal.sql`.

### 2c. Copy the connection string
1. Click **Connect** (top of the project page).
2. Choose **Transaction pooler** (port **6543**). This one works from Vercel and GitHub, which can't reach the
   "Direct connection" (that one needs IPv6).
3. Copy the URI. It looks like
   `postgresql://postgres.abcd1234:[YOUR-PASSWORD]@aws-0-ap-south-1.pooler.supabase.com:6543/postgres`.
   Replace `[YOUR-PASSWORD]` with your `DB PASSWORD` (if the password has symbols like `@` or `#`, generate a new
   one with letters and numbers only — symbols break the URL). Save it as `DATABASE_URL`.

### 2d. Copy the API values
**Project Settings → API** (or **API Keys**):
- **Project URL** → save as `SUPABASE_URL` (e.g. `https://abcd1234.supabase.co`).
- **anon / publishable key** → save as `SUPABASE_ANON_KEY`. This one is meant to be public.
- Do **not** copy the `service_role` / secret key anywhere; Ledger doesn't need it.

**Project Settings → JWT Keys**: if it says your project uses the new *signing keys* (ECC / RSA), you're done —
Ledger fetches the public key from `SUPABASE_URL`. If it only shows a **Legacy JWT secret**, copy it as
`SUPABASE_JWT_SECRET`.

### 2e. Sign-in settings (finish after Part 3, when you know your website address)
**Authentication → URL Configuration**:
- **Site URL**: your website address from Part 3, e.g. `https://ledger-web.vercel.app`.
- **Redirect URLs**: add the same address, and `http://localhost:3000` for local use.

**Authentication → Sign In / Providers**: *Email* is on by default — that gives you magic-link sign-in.

**After your own first sign-in**, turn off *Allow new users to sign up* on the same page. Ledger already refuses strangers; this stops them from creating a sign-in at all.
For "Continue with Google", see Part 5c.

> Free Supabase projects pause after a week without any activity. The 30-minute timer (Part 4) normally keeps
> yours active; if it ever pauses, click **Restore** on the project page.

## Part 3 — Vercel (website and API)

You will create **two** Vercel projects from the same GitHub repository: one for the API (`backend` folder) and
one for the website (`frontend` folder).

**Region.** `backend/vercel.json` pins the API to `bom1` (Mumbai), next to the Supabase database (create the
Supabase project in *South Asia (Mumbai)*). If your database is elsewhere, change `regions` to the closest
Vercel region — every request makes several database round trips, so distance multiplies.

### 3a. Make two secrets first
Run these in a terminal (any computer with Python), and save the outputs:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"        # → CRON_SECRET
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # → TOKEN_ENCRYPTION_KEY
```
(The second needs `pip install cryptography`, or run it inside `backend/.venv`.) Keep `TOKEN_ENCRYPTION_KEY`
forever: if it changes, Gmail has to be reconnected.

### 3b. The API project
1. Sign up at <https://vercel.com> with your GitHub account.
2. **Add New → Project** → import your `ledger` repository.
3. **Project Name**: `ledger-api`. **Root Directory**: click *Edit* → choose `backend`. **Framework Preset**: *Other*.
4. Open **Environment Variables** and add (name = value):

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | from 2c |
   | `AUTH_MODE` | `supabase` |
   | `SUPABASE_URL` | from 2d |
   | `SUPABASE_JWT_SECRET` | from 2d, only if you have a legacy secret |
   | `SUPABASE_JWT_ISSUER` | only with a custom Supabase Auth domain: `https://<that domain>/auth/v1` |
   | `ALLOWED_EMAILS` | your email address (only these people can use the app). If you leave it empty, the first person to sign in owns the ledger and everyone else is turned away |
   | `CRON_SECRET` | from 3a |
   | `TOKEN_ENCRYPTION_KEY` | from 3a |
   | `TIMEZONE` | `Asia/Kolkata` |
   | `BACKEND_PUBLIC_URL` | `https://ledger-api.vercel.app` (your API address — fix it after the first deploy if Vercel picked another) |
   | `FRONTEND_URL` | `https://ledger-web.vercel.app` (your website address from 3c) |

5. Click **Deploy**. When it finishes, open `https://<your-api-address>/health` — it should say `{"ok":true}`.
   Copy the address as `BACKEND_URL`.

### 3c. The website project
1. **Add New → Project** → import the same repository again.
2. **Project Name**: `ledger-web`. **Root Directory**: `frontend`. Framework: *Next.js* (detected).
3. Environment Variables:

   | Name | Value |
   |---|---|
   | `BACKEND_URL` | the API address from 3b |
   | `NEXT_PUBLIC_SUPABASE_URL` | `SUPABASE_URL` |
   | `NEXT_PUBLIC_SUPABASE_ANON_KEY` | `SUPABASE_ANON_KEY` |

4. **Deploy**. Open the address; you should see the sign-in page.
5. Go back to Supabase step **2e** and enter this address. If it differs from what you put in `FRONTEND_URL`
   on the API project, fix it there (**Settings → Environment Variables**, then **Deployments → ⋯ → Redeploy**).

### 3d. Sign in
Enter your email on the sign-in page, open the link Supabase emails you, and you're in. The first sign-in
creates your (empty) ledger.

**Moving your existing local data instead of starting empty** — do this *before* your first sign-in:
```bash
cd backend
./.venv/bin/python -m scripts.copy_to_postgres --source sqlite:///./ledger.db \
    --target "<DATABASE_URL from 2c>" --owner-email you@example.com
```
It copies everything, never changes the local file, and refuses to run if the online database already has a
user. When you then sign in with that email, the copied ledger is yours.

## Part 4 — The 30-minute timer (GitHub Actions)

1. On GitHub, open your repository → **Settings → Secrets and variables → Actions → New repository secret**.
2. Add `BACKEND_URL` (the API address, no trailing slash) and `CRON_SECRET` (from 3a).
3. Go to the **Actions** tab. If asked, click **I understand my workflows, go ahead and enable them**.
4. Click **Ledger tick → Run workflow** to test it. A green tick means the API answered.

The tick runs at :07 and :37 past every hour. GitHub can delay it by a few minutes, and **pauses scheduled
workflows if the repository has no activity for 60 days** — you'll get an email; click *Enable workflow* (or push
any change) to resume. The **CI** workflow runs the tests on every push.

## Part 5 — Gmail (optional)

Ledger reads only bank alerts, ride receipts and shop orders, with *read-only* access. Two choices:
**5a–5b** (connect Gmail, recommended for yourself) or **Part 6** (forward emails, no Google access at all).

### 5a. Google Cloud setup
1. Go to <https://console.cloud.google.com>, create a project called `ledger`.
2. **APIs & Services → Library** → search **Gmail API** → **Enable**.
3. **Google Auth Platform** (or *OAuth consent screen*) → **Get started**:
   - App name `Ledger`, your email as support email.
   - **Audience: External**.
   - Contact email: yours. Agree and **Create**.
4. **Audience → Test users → Add users**: add the Gmail address(es) you will connect.
5. **Data Access → Add or remove scopes**: add `https://www.googleapis.com/auth/gmail.readonly`. Save.
6. **Clients → Create client** → type **Web application**, name `Ledger`.
   **Authorized redirect URIs**: add
   `https://<your-website-address>/integrations/google`
   (and `http://localhost:3000/integrations/google` for local use). **Create**.
   Google returns to the *website*, which hands the code to the API with your signed-in session — so a Gmail
   sign-in can only ever be attached to the account that started it.
7. Copy the **Client ID** and **Client secret** into the API project on Vercel as `GOOGLE_CLIENT_ID` and
   `GOOGLE_CLIENT_SECRET`, then **Redeploy**.

### 5b. Connect
In Ledger: **Settings → Gmail → Connect Gmail**, choose your account. Google will warn that the app is
unverified or in testing — that's your own app, so click **Continue**. Back in Settings, press **Check now** for
the first 30 days of mail, or wait for the next tick.

**Important limits of an unverified Google app (as of this writing — check Google's current docs):**
- While the app is in **Testing**, Google expires the connection **every 7 days**. Settings will show
  "Google stopped accepting the saved access (the grant was revoked or expired). Connect again."; click
  *Connect Gmail* again.
- To avoid the weekly reconnect, set the app to **In production** (Audience → *Publish app*). Without
  verification, sign-in shows an "unverified app" warning and at most 100 accounts can connect — fine for you
  and your family.
- `gmail.readonly` is a *restricted* scope. Opening the app to the public requires Google's verification and a
  paid third-party security assessment. For other people, use the inbound email option (Part 6) instead.

Push notifications (instant sync through Google Pub/Sub, `GMAIL_PUBSUB_TOPIC` / `GMAIL_PUSH_TOKEN`) are
supported but optional; the 30-minute timer is enough for most people.

### 5c. "Continue with Google" sign-in (optional)
The magic link works without this. To add the Google button:
1. In the same Google Cloud client (5a step 6), add the redirect URI
   `https://<your-project-ref>.supabase.co/auth/v1/callback`.
2. Supabase → **Authentication → Sign In / Providers → Google** → enable, paste the Client ID and secret, save.
3. Vercel web project → environment variable `NEXT_PUBLIC_GOOGLE_SIGNIN` = `true`, then redeploy. The button stays hidden until then.

## Part 6 — Forward emails instead of connecting Gmail (optional)

Every user has a private webhook address, shown in **Settings → Advanced → Forward emails instead of connecting Gmail**. Any
"email-to-webhook" service can post emails to it as JSON `{from, subject, text, html, date, message_id}`
(Postmark's and SendGrid's inbound formats are understood too).

One free way, if you own a domain on Cloudflare:
1. Cloudflare → your domain → **Email → Email Routing** → enable.
2. **Email Workers → Create** and paste:
   ```js
   import PostalMime from "postal-mime";
   export default {
     async email(message, env) {
       const mail = await PostalMime.parse(message.raw);
       const token = message.to.split("@")[0];       // <token>@in.example.com
       await fetch(`${env.BACKEND_URL}/api/inbound/email/${token}`, {
         method: "POST", headers: { "content-type": "application/json" },
         body: JSON.stringify({ from: message.from, subject: mail.subject, text: mail.text, html: mail.html,
                                date: mail.date, message_id: mail.messageId }),
       });
     },
   };
   ```
   (add `postal-mime` as a dependency and a `BACKEND_URL` variable on the worker).
3. **Routing rules → Catch-all** → *Send to a Worker* → this worker. Set `INBOUND_EMAIL_DOMAIN` on the API
   project to the domain so Settings shows the full address.
4. In Gmail: **Settings → Forwarding** → add the address. Gmail sends a confirmation code to it; to read the
   code, point the catch-all rule at your own inbox for a minute, confirm, then switch it back to the worker.
   Then create a **filter** (e.g. `from:(kotak.bank.in OR kotak.com OR swiggy.in OR nykaa.com)`) → *Forward to*
   that address.

Anyone who knows the address can add emails to your ledger: keep it secret, and use **Make a new address**
in Settings if it leaks.

## Part 7 — WhatsApp cash check-ins (optional)

### 7a. Twilio sandbox (free to try)
1. Sign up at <https://www.twilio.com>. On the console home, copy **Account SID** and **Auth Token**.
2. **Messaging → Try it out → Send a WhatsApp message**. From your phone, send the shown `join <two-words>`
   message to **+1 415 523 8886**.
3. Open **Sandbox settings**. In **When a message comes in**, enter
   `https://<your-api-address>/webhooks/twilio/whatsapp`, method **POST**. Save.
4. On the API project in Vercel add `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and
   `TWILIO_WHATSAPP_FROM` = `whatsapp:+14155238886`. Redeploy.
5. In Ledger: **Settings → WhatsApp check-ins** → enter your number (e.g. `+91 98200 12345`) → **Save**. Settings shows
   a one-time code: from that phone, send `LINK 123456` (your code) to the bot within 30 minutes. This proves the
   number is yours; until then messages from it are ignored. Five wrong codes cancel it; save the number
   again for a new one.
6. Send "₹80 auto, ₹150 lunch" to the sandbox number. The bot replies within seconds.

Sandbox limits: you must re-send the join message if you haven't used it for a few days, and WhatsApp only
allows the bot to start a conversation within **24 hours of your last message**. Outside that window the
check-in is skipped (Settings shows why) — just message the bot, or set up a template (7b).

### 7b. Your own WhatsApp sender (production, paid per message)
1. Twilio console → **Messaging → Senders → WhatsApp senders** → follow the self sign-up (needs a Meta
   Business account and a phone number that isn't already on WhatsApp).
2. **Messaging → Content Template Builder** → create a template, e.g. text
   "Have you made any cash payments since we last spoke? Reply with amounts, or 'none'." Category *Utility*.
   Submit it for WhatsApp approval.
3. Once approved, copy its **Content SID** (starts with `HX`) into `TWILIO_CHECKIN_CONTENT_SID`, set
   `TWILIO_WHATSAPP_FROM` to `whatsapp:+<your sender number>`, and set the sender's incoming webhook to the
   same URL as in 7a. Redeploy.

If webhooks are ever a problem, `TWILIO_MODE=poll` makes the 30-minute tick read replies from Twilio's message
log instead (slower replies, same result).

## Part 8 — AI (optional)

Without it everything works: **Check my money** on the Review page still runs Ledger's own checks, and emails no
parser understands wait in **Settings → Advanced → Emails that couldn’t be read**.
With it, **Check my money** also suggests answers for waiting payments (nothing is saved until you tap) and adds short
insights, and unreadable email formats are read by the model once and then learned.

**An open model (recommended)**
1. Go to <https://console.groq.com> → **API Keys** → create a key.
2. On the API project add `LLM_PROVIDER` = `open` and `OPEN_MODEL_KEY` = the key. Redeploy.
   The model is `openai/gpt-oss-120b` unless you set `OPEN_MODEL`; `OPEN_MODEL_URL` can point to any service that
   speaks the OpenAI chat format.

**Or Gemini**
1. Go to <https://aistudio.google.com> → **Get API key** → create a key.
2. On the API project add `LLM_PROVIDER` = `gemini` and `GEMINI_API_KEY`. Redeploy.

Settings → Advanced → **AI help** shows calls used today (max `LLM_DAILY_CALL_LIMIT`, default 50 per day).

**Ollama on your own computer** works only when Ledger's API runs there too: the online API can't reach your computer.
To see how good a model is before relying on it, run `scripts/try_model.py` (instructions at the top of the file). It
uses 15 made-up payments and also prints how often Ledger's own first button is right with no AI.

Privacy: **Check my money** sends up to a handful of waiting payments (amount, time, shop name), a few of your earlier
answers and this month's totals. People are sent as "person 1", "person 2". For emails, before anything is sent, card/account numbers, phone numbers, email addresses, the name in the
greeting ("Dear …") and the names of everyone in your **People** list (saved people and imported contacts) are
masked; masked names are put back on the server. A payee who is *not* in your People list (for example a shop or
a stranger's name in a UPI alert) can still appear in the text sent.
On Gemini's **free tier Google may use the content you send to improve its products**; if that matters to you,
use a paid Gemini key or `LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY`.

---

## Daily use

- **Home / Transactions** refresh every 30 seconds while open. The number next to *Review* is how many are
  waiting — payments Ledger isn't sure about. Open one, answer the question, done; your answer can
  become a rule.
- **Items bought** lists every item from your order emails, linked to the payment.
- **Flat**: add your flatmates once, and anyone you always pay for the flat (such as househelp). Then tap
  **For the flat** on a payment to split it. Add what a flatmate paid on the Flat page; it shows what you owe.
- **Cash**: count what is in your pocket now and then; Ledger shows what wasn't noted. ATM withdrawals and
  **Bank to cash / Cash to bank** are moves, not spending.
- **Review → Check my money**: mistakes, money owed and suggested answers, whenever you press it.
- **People**: import your phone contacts (.vcf or .csv) so UPI transfers are matched to names.
- **WhatsApp**: reply to check-ins with cash spends ("200 vegetables, 50 chai"); "none" if nothing.
- **Settings → Gmail → Check now** if you want something to show up immediately.

## If something goes wrong

| Symptom | Fix |
|---|---|
| Sign-in link opens a "localhost" page | Supabase → Authentication → URL Configuration: set the Site URL to your website |
| "This account is not allowed to use this ledger" | add it to `ALLOWED_EMAILS` on the API project, redeploy |
| Website shows "Could not load" | open `<API address>/health`; check `BACKEND_URL` on the website project |
| Gmail shows an error | click *Connect Gmail* again (weekly while the Google app is in Testing) |
| The bot doesn't answer | Twilio console → Monitor → Logs → Errors; check the webhook URL and that your number is saved in Settings |
| Nothing syncs | GitHub → Actions → *Ledger tick*: look at the last run; re-enable it if paused |

## Local development

Python 3.12 is what CI and Vercel use; any 3.12+ works locally (the tests also pass on 3.13 and 3.15).

```bash
cd backend && python3 -m venv .venv && ./.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                       # sets AUTH_MODE=dev, SQLite: no sign-in needed
# AUTH_MODE defaults to supabase. Dev mode must be set explicitly and only works with SQLite;
# an existing local .env without AUTH_MODE needs the line AUTH_MODE=dev added.
./.venv/bin/uvicorn app.main:app --port 8000
cd ../frontend && npm install && npm run dev   # http://localhost:3000
```
Cron locally: `curl -X POST -H "Authorization: Bearer $CRON_SECRET" localhost:8000/api/cron/tick`.
