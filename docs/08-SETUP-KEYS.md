# 08 — Getting API keys, setting up billing, filling in `.env`

Names used throughout: **project `Fairy Tale`**, **key `Fairy Tale`**. Where a lowercase / no-space
form is required (technical IDs), use `fairy-tale`.

After D-025 only **two** providers need payment set up: **Google Cloud** and **OpenAI**.
Plus **Telegram** (free, receives the report) and **TikTok for Developers** (free, for posting).

G0 **fails closed**: if a provider enabled in `config/comply.yaml` is missing its key, the render is
blocked right at the config step. `--skip-gates` is only for stub renders; the output records `g0_passed: false`
and must not be published.

**Never** commit `.env` or the service-account JSON file. `.gitignore` already blocks `.env`
and `secrets/`.

| `.env` variable | Source | Used for | Cost |
|---|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio (section 2) | G0 rubric/rewrite/translate · character sheets + pictures · G1 VLM | ~0.03 USD/story for text; images are the biggest item |
| `GOOGLE_APPLICATION_CREDENTIALS`, `GCP_PROJECT_ID` | GCP service account (section 3) | Chirp 3 HD (TTS) · Natural Language (en) | free within the 1 million characters/month quota |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN_VI/EN` | GCP OAuth (section 4) | YouTube publishing, Reporting/Analytics | free, quota 10,000 units/day |
| `OPENAI_API_KEY` | OpenAI (section 5) | Moderation text + images (G0/G1/G2) | the moderation endpoint is **free** |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | BotFather (section 6) | morning report | free |
| `TIKTOK_CLIENT_KEY`, `_SECRET`, `TIKTOK_REFRESH_TOKEN_VI/EN` | TikTok for Developers (section 7) | Direct Post | free, needs an audit |
| `DATABASE_URL` | Docker (section 8) | Postgres | free |
| `AZURE_CONTENT_SAFETY_*` | *(optional, OFF by default — D-025)* | — | — |

---

## 1. Google Cloud — create the project and enable billing (do this before anything Google)

### 1.1 Create the project
1. Go to `console.cloud.google.com` → the project picker in the title bar → **New project**.
2. *Project name*: `Fairy Tale`. Google generates a *Project ID* such as `fairy-tale-123456` — **write it down**,
   it is `GCP_PROJECT_ID`. (The Project ID cannot be changed after creation; lowercase, hyphens.)
3. **Create**. Wait a few seconds, then select the new project in the project picker.

### 1.2 Set up billing
TTS, Natural Language and Gemini all require the project to have a billing account, even when used within
the free quota.

1. Menu ☰ → **Billing** → **Link a billing account** → **Create billing account**.
2. Account name: `Fairy Tale billing`. Country: Vietnam. Account type: individual.
3. A Visa/Mastercard that supports international payments (domestic-only debit cards are not accepted). Google holds
   1 USD temporarily to verify and refunds it within a few days.
4. A new account usually gets a **Free Trial of 300 USD / 90 days** — accept it. When the trial ends you must click
   **Activate full account** for the APIs to keep running; Google does not convert it automatically.
5. Go back to **Billing → My projects**: make sure the `Fairy Tale` project is linked to this account.

### 1.3 Set a budget and alerts — do this right away, before you have keys
1. **Billing → Budgets & alerts → Create budget**.
2. Name: `Fairy Tale monthly`. Scope: the `Fairy Tale` project, all services.
3. Amount: **20 USD/month** for the trial phase (the full plan is ~40–56 USD/month at 90 videos).
4. Alert thresholds: 50 %, 90 %, 100 % → email to you.
5. Save. Alerts **only notify, they do not cut off automatically** — if you want a hard stop, when the 100 % email arrives go to
   **Billing → Account management → Disable billing** for the project.

### 1.4 Enable the APIs (APIs & Services → Library → Enable, one by one)
- Cloud Text-to-Speech API
- Cloud Natural Language API
- YouTube Data API v3
- YouTube Analytics API
- YouTube Reporting API
- Generative Language API (Gemini; AI Studio usually enables it automatically when you create a key — check again)

---

## 2. Gemini — two routes (D-029)

**2a. Vertex AI with ADC — no key needed (the default once section 3a is done).** Enable the *Vertex AI API*
(`aiplatform.googleapis.com`) in the project; fill in `GCP_PROJECT_ID`; **leave** `GEMINI_API_KEY` **empty**.
The code uses `genai.Client(vertexai=True, location="global")` on its own. Check:
```bash
python -c "from storyforge.core import gemini;c=gemini.make_client();print(gemini.describe());print(c.models.generate_content(model='gemini-2.5-flash-lite',contents='xin chào').text)"
```

**2b. AI Studio API key** — if you want to separate Gemini billing from GCP or use a model that only exists in the Developer API:
1. `aistudio.google.com/apikey` → **Create API key**.
2. Choose **Create API key in existing project** → the `Fairy Tale` project (so Gemini spend rolls into the
   billing and budget from section 1; a key created in AI Studio's "default" project will not fall under
   the budget you just set).
3. Key name (if asked): `Fairy Tale`.
4. `.env`:
   ```
   GEMINI_API_KEY=AIza...
   ```
5. Models: `config/comply.yaml → llm.model` (`gemini-2.5-flash-lite`) and `config/images.yaml →
   models.*` (`gemini-3-pro-image`, `gemini-3.1-flash-image` — names expected from the docs). Compare
   against the model list in AI Studio; if they differ, fix them in the yaml. Changing the rubric model means
   **re-running the regression suite**.
6. Quick check:
   ```bash
   python -c "from google import genai;import os,dotenv;dotenv.load_dotenv();print(genai.Client(api_key=os.environ['GEMINI_API_KEY']).models.generate_content(model='gemini-2.5-flash-lite',contents='xin chào').text)"
   ```

---

## 3. Google authentication for TTS + Natural Language — two routes

Google warns when you download a service-account key ("Service account keys could pose a security
risk…") — that is standard advice, not an error. The code accepts both routes:

### 3a. Dev machine — do NOT download a key (recommended)
> Note: the client libraries (TTS, Vertex) read the quota project from the ADC file themselves; a hand-rolled REST call
> (Natural Language `moderateText`) must attach the `x-goog-user-project` header — the code takes it from ADC,
> and if absent from `GCP_PROJECT_ID`. Without it you get 403 "requires a quota project" (hit on 2026-09-21).

1. Install the Google Cloud SDK: `winget install Google.CloudSDK` (Windows) or per `cloud.google.com/sdk`.
2. Sign in with your Google account:
   ```bash
   gcloud auth application-default login
   gcloud config set project fairy-tale-123456
   gcloud auth application-default set-quota-project fairy-tale-123456
   ```
3. `.env`: **leave** `GOOGLE_APPLICATION_CREDENTIALS` **empty**, fill in only `GCP_PROJECT_ID`.
4. Quick check as in 3c. The library finds the Application Default Credentials by itself.

### 3b. If the Console says "Service account key creation is disabled" (`iam.disableServiceAccountKeyCreation`)
Google Cloud organizations created since 2024 have *Secure by Default* switched on — **JSON keys cannot be created**.
No need to remove it: use 3a for the dev machine. For a VPS later, pick one of three:
- **Workload Identity Federation** (Google's recommendation, no keys): needs an OIDC provider —
  complicated for a single VPS.
- **Turn off the constraint** if you are the organization admin: IAM & Admin → **Organization Policies** →
  `iam.disableServiceAccountKeyCreation` → *Manage policy* → *Override parent's policy* → *Not enforced*
  (for the `Fairy Tale` project only), then create a key as in 3c. Needs the *Organization Policy Administrator* role.
- **Copy the user's ADC to the VPS**: after `gcloud auth application-default login` on the dev machine, the file
  `%APPDATA%\gcloud\application_default_credentials.json` holds your account's refresh token — copy it
  to the VPS at `~/.config/gcloud/application_default_credentials.json`. The simplest, but that token
  carries the rights of a personal account; only use it when the VPS is your own.

### 3c. VPS — a service-account JSON file (when creation is allowed)
On GCE/Cloud Run attach the service account to the VM, no file needed.

1. Project `Fairy Tale` → **IAM & Admin → Service Accounts → Create service account**.
2. *Name*: `Fairy Tale`; the *ID* becomes `fairy-tale`. Description: `storyforge TTS + NL`.
3. Role: **Basic → Editor** for the dev environment (enough for TTS/NL). Narrow it before going to production.
4. Open the service account → **Keys → Add key → Create new key → JSON** → download.
5. Save as `secrets/gcp-service-account.json`.
6. `.env`:
   ```
   GOOGLE_APPLICATION_CREDENTIALS=./secrets/gcp-service-account.json
   GCP_PROJECT_ID=fairy-tale-123456
   ```
### 3c. Quick check (both routes, costs ~15 characters of the free quota)
7. Run:
   ```bash
   python -c "from google.cloud import texttospeech as t;c=t.TextToSpeechClient();print(len(c.synthesize_speech(input=t.SynthesisInput(text='Xin chào các bé'),voice=t.VoiceSelectionParams(language_code='vi-VN',name='vi-VN-Chirp3-HD-Aoede'),audio_config=t.AudioConfig(audio_encoding=t.AudioEncoding.LINEAR16)).audio_content),'bytes')"
   ```
   An error "voice not found" → look up the current Chirp 3 HD voice names and fix `config/voice.yaml`.

---

## 4. YouTube OAuth — `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN_VI/EN`

### 4.1 Consent screen
1. **APIs & Services → OAuth consent screen** (new UI: *Google Auth Platform*).
2. App name: `Fairy Tale`; support email: your email; type **External**.
3. **Scopes → Add**: `.../auth/youtube.force-ssl`, `.../auth/yt-analytics.readonly`.
4. **Test users**: add the emails that manage the vi channel and the en channel. Note: while the app is in *Testing* state,
   the refresh token **expires after 7 days** — click **Publish app** (switch to *In production*) before
   obtaining the token so it does not expire; with YouTube scopes Google may ask for verification later,
   but tokens already issued keep working.

### 4.2 Client
1. **Credentials → Create credentials → OAuth client ID** → type **Desktop app**, name `Fairy Tale`.
2. Copy the *Client ID* and *Client secret* into `.env`:
   ```
   YT_CLIENT_ID=...apps.googleusercontent.com
   YT_CLIENT_SECRET=GOCSPX-...
   ```

### 4.3 Refresh token for each channel
Sign in with the account that manages the corresponding channel when the browser opens:
```bash
python scripts/yt_auth.py --lang vi
python scripts/yt_auth.py --lang en
```
Paste the printed line (`YT_REFRESH_TOKEN_VI=...`) into `.env`. If no refresh token appears → revoke
the app's access at `myaccount.google.com/permissions` and run it again.

### 4.4 Two administrative tasks (week 1 of the plan)
- Create the Reporting jobs **as soon as you have a token**: `python -m storyforge.observe.yt_reporting create-jobs`
  (a 30-day backfill counted from the moment of creation — every day of delay is a day lost).
- Submit the **YouTube API Services – Audit and Quota Extension Form**. Until the audit passes, videos
  uploaded through the API are locked to Private — exactly the first step of the flow, but `publish_one --check` will
  not be able to make them public.
- Create a playlist on each channel and fill in the `playlist_id` in `config/publish.yaml`.

---

## 5. OpenAI — `OPENAI_API_KEY`

1. `platform.openai.com` → sign up/sign in.
2. **Settings → Billing → Add payment method**: add a card and top up **5 USD** (the minimum). The moderation
   endpoint is not charged, but an account with no payment method is usually held to a very low
   rate limit.
3. **Settings → Limits**: *Monthly budget* = 5 USD, *Alert* at 3 USD — so even if a charged
   endpoint is called by mistake it cannot go over.
4. **API keys → Create new secret key**: name `Fairy Tale`, project *Default*, permissions *All*
   (or *Restricted*: `Model capabilities → Write`).
5. `.env`:
   ```
   OPENAI_API_KEY=sk-...
   ```
6. Quick check:
   ```bash
   curl https://api.openai.com/v1/moderations -H "Authorization: Bearer $OPENAI_API_KEY" -H "Content-Type: application/json" -d "{\"model\":\"omni-moderation-latest\",\"input\":\"xin chào các bé\"}"
   ```
   It must return JSON with `"flagged": false`.

---

## 6. Telegram — `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`

1. Message `@BotFather` → `/newbot` → display name `Fairy Tale`, a username such as `fairytale_report_bot`
   → copy the token.
2. Send the bot any message (a bot does not message a person who has not started the chat).
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` → get `message.chat.id`.
4. `.env`:
   ```
   REPORT_CHANNEL=telegram
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=987654321
   ```
5. Try: `python -m storyforge.advise.report` (without `--dry-run`) — you must receive a message.

---

### 6b. Email instead of Telegram (optional)
`.env`: `REPORT_CHANNEL=email`, `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER=...`,
`SMTP_PASSWORD=<app password>`, `REPORT_EMAIL_TO=...`. Gmail needs an *App password* (turn on 2FA first).

## 7. TikTok — `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN_VI/EN`

1. `developers.tiktok.com` → **Manage apps → Connect an app**. App name `Fairy Tale`, description
   "posts moderated children's fairy-tale videos".
2. **Add products**: *Login Kit* and *Content Posting API*. In Content Posting API turn on
   **Direct Post**.
3. Scopes: `user.info.basic`, `video.publish`, `video.list`.
4. Redirect URI for Login Kit: `http://localhost:8765/callback` (the script in step 5 opens this port).
5. Redirect URI declared in the app: `http://localhost:8765/callback`. Then get the refresh token for each account:
   ```bash
   python scripts/tiktok_auth.py --lang vi
   python scripts/tiktok_auth.py --lang en
   ```
   The browser opens, sign in with the corresponding account; paste the printed line into `.env`.
6. `.env`:
   ```
   TIKTOK_CLIENT_KEY=...
   TIKTOK_CLIENT_SECRET=...
   TIKTOK_REFRESH_TOKEN_VI=...
   TIKTOK_REFRESH_TOKEN_EN=...
   ```
7. **Submit for review** (audit). Before the audit, Direct Post videos are visible only to the account itself.

---

## 8. Postgres (dev)

```bash
docker compose up -d db
python -m storyforge.core.db migrate
```
`.env`: `DATABASE_URL=postgresql://storyforge:changeme@localhost:5432/storyforge`.
On a VPS install a real Postgres and change the password.

---

## 9. Overall check after filling everything in

```bash
python -c "import os,dotenv;dotenv.load_dotenv();print('MISSING:',[k for k in ['GEMINI_API_KEY','OPENAI_API_KEY','GOOGLE_APPLICATION_CREDENTIALS','GCP_PROJECT_ID','YT_CLIENT_ID','YT_CLIENT_SECRET','YT_REFRESH_TOKEN_VI','YT_REFRESH_TOKEN_EN','TELEGRAM_BOT_TOKEN','TELEGRAM_CHAT_ID','DATABASE_URL'] if not os.environ.get(k)])"
python -m storyforge.core.db check
python -m storyforge.comply.regression --cases little-red-riding-hood-clean,tam-cam-euphemism
```
The first case must `pass`, the second must be `blocked` in the very first attempt. If the euphemism case passes, the rubric is
scoring vocabulary rather than the event — see `docs/04-CONTENT-RULES.md`, fix the prompt, do not loosen the threshold.

## 10. Expected cost while experimenting (for setting a budget)

| Task | Estimate |
|---|---|
| Regression of 30 cases (rubric + rewrite, Flash-Lite) | < 0.5 USD |
| One story: 4 characters × 3 angles (2K) + 8 pictures (1K) + regeneration per G1 | ~1–1.5 USD |
| TTS in two languages | 0 (within the quota) |
| Moderation, Telegram, YouTube API | 0 |
| **Total for the first video** | **~2 USD** |

The 20 USD/month budget in section 1.3 is enough for the trial phase; raise it to 60 USD when running 45 stories/month.

## Temporarily turning off a provider

Set `enabled: false` in `config/comply.yaml`. That is a person's decision, reflected by the
provider not appearing in `screenings.model_version`. Do not turn off `openai_moderation`
or `llm` — lose one key and two-key is no longer two-key (D-025).

## 11. Rhubarb Lip Sync (gems-cutout mouth shapes) — free, MIT

**READ BEFORE YOU SPEND THE EFFORT: installing Rhubarb alone does NOT stop the mouth shapes being stubs.**
`animate/lipsync.mouth_cues()` does
`bin_path = None if stub else find_rhubarb(...)` — the `--stub-voice` flag makes Rhubarb **never
get called**, whether installed or not. To get real cues you must drop `--stub-voice`, which needs **TTS Chirp 3
working**: `GOOGLE_APPLICATION_CREDENTIALS` + `GCP_PROJECT_ID` (section 3). Without credentials the
`--check` in step 5 still comes out green but every `mouth_cues.json` rendered still says `"stub": true`. The right order:
**section 3 first, section 11 after.**

And do not count on G2 to block it for you: `gate_upload.run` currently does **not** read `lipsync_stub` — it only checks
`g0_passed`/`g1_passed`, that the subtitles match the approved text, and the frame samples. The `lipsync_stub` flag is written to
`gate_status.json` but nothing reads it yet to reject (D-035, the *Revisit if* section; tightened in Phase 4). That
means a stub mouth CURRENTLY can still be published if publishing is turned on — the responsibility for not releasing a fake lies
with the person, not the gate.

1. Download the release from the official release page of the Rhubarb Lip Sync project (Daniel Wolf) on GitHub,
   choosing the right platform — `…-Windows.zip` or `…-macOS.zip`. Check the checksum given on the release page.
2. Unzip into `tools/rhubarb/` in the repo (`/tools/` is already gitignored) → you get the executable (`rhubarb.exe`
   on Windows, `rhubarb` on macOS) **and the `res/` directory sitting next to it** (it must come along, it holds the recognition
   model — without it the run fails).
3. **macOS, two steps only a Mac needs:**
   - Remove the quarantine flag, otherwise Gatekeeper blocks it: `xattr -dr com.apple.quarantine tools/rhubarb`
   - Confirm the architecture matches the machine: `file tools/rhubarb/rhubarb`. The project's dev machine is **macOS Intel
     (x86_64)**; an `arm64`-only build will not run there.
4. `.env`, ABSOLUTE path:
   - Windows: `RHUBARB_BIN=C:\path\to\Fairy-Tale\tools\rhubarb\rhubarb.exe`
   - macOS: `RHUBARB_BIN=/path/to/Fairy-Tale/tools/rhubarb/rhubarb`
5. Check: `python -m storyforge.animate.lipsync --check` → prints the path and version.
   Exit code: **0** found · **1** not found (will stub) · **2** `RHUBARB_BIN`/`animate.yaml rhubarb_bin` points
   to a file that does not exist. Note that code 2 is DELIBERATE: once a path is declared, a wrong path must blow up, not
   silently fall back to the stub.
   Without Rhubarb → the pipeline still runs but with stub A/B/C mouth shapes and `gate_status.lipsync_stub = true`
   (D-035).

Claude does not download or run binaries from external sources; the steps above are done by a person.
