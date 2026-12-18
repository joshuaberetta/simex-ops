# SimexOS (Django)

The Django version of SimexOS, **the app in production at https://ops.humex.org** (spec `../.do/app.yaml`). It keeps every feature of the first, FastAPI app (`../app/`) and adds **in-app team mailboxes (SimexOS Mail)**. Settings → Delivery channel chooses email (Resend, the main flow, and the default), SimexOS Mail (the backup if email has problems) or per inject. Operator manual: [`docs/MANUAL.md`](docs/MANUAL.md) (served at `/help/`); participant guide: [`docs/PARTICIPANT_GUIDE.md`](docs/PARTICIPANT_GUIDE.md) (at `/inbox/help/`).

## What is different from the FastAPI app

| | FastAPI app | Django app |
|---|---|---|
| Delivery | Email via Resend | Email via Resend (default) or **in-app** (SimexOS Mail), for all injects or per inject (Settings → Delivery channel); follow-ups in the same thread |
| Participants | Email addresses only | Logins (one per person, also as a QR code on the login slip), each in a team; a shared **team mailbox** ("SimexOS Mail", a familiar webmail layout) and, with Settings → Personal mailboxes (on by default), each member's own mailbox (My mail) with a copy of all team mail, or with Settings → One mailbox per member only My mail; who in the team answered each conversation, and who is writing (`ops/answered.py`); optional team roles (e.g. Deputy Team Leader) for the figures |
| Replies | Resend inbound webhook, matched by reply token or a guess | In-app replies matched **exactly**; email as before |
| ExCon view of teams | — | **View as team** (read-only, nothing marked read) |
| Team leaders | — | One per team, from ExCon (role `tl`, never a participant): in SimexOS Mail, their own mailbox as the team leader persona, their team's inbox read-only with Claude's reading of each reply, and the team's Dashboard (`ops/views_leader.py`); guide [`docs/LEADER_GUIDE.md`](docs/LEADER_GUIDE.md) |
| Persona desk | — | ExCon role-players (role `desk`, no team, SimexOS Mail only): one shared mailbox at `/inbox/desk/` with every team message to a persona and every persona delivery, colour-tagged per persona and team; they answer or write as any persona but the team leader one, and read every team's and team leader's mailbox read-only (`ops/desk.py`); a Dashboard tab of how the desk is keeping up and what the teams ask each persona (`ops/desk_stats.py`); the Inbox puts what still needs an answer first (waiting, follow-ups, taken by whom, Claude's reading of what needs a reply: `ops/desk_ai.py`); conversations assigned to someone on the desk (Assigned to me, Following, who has what on the Dashboard) and each person's own notifications (a bell: assigned, follow-up due, team wrote again, someone answered); an Assign tab: a board to drag conversations onto people, and default assignments of each persona to someone on the desk, per team or for all teams (`ops/desk_board.py`); an Injects tab, read-only: what is coming up, what each inject says per team and where it went (`ops/views_desk_injects.py`); guide [`docs/DESK_GUIDE.md`](docs/DESK_GUIDE.md) |
| Calendar | — | **SimexOS Calendar** in SimexOS Mail, opened from an app drawer (the nine dots at the top right, every login's apps): a calendar per mailbox (the team's, each member's and leader's own, one per persona on the desk; read-only where the mailbox is), Day / Week / Month / Schedule, drag to create, move and resize; a Calendar tab; guests from the mailbox's address book (personas with the organisation they speak for, `Sender.organisation`), invited by mail (an invitation card with Yes / Maybe / No in SimexOS Mail, answers back to the organiser, updates and cancellations; personas answer from the desk, never AI personas; who plays a persona's meeting is its desk conversation's owner, taken or given on the event; Compose → Invite to a meeting); times real, shown to members in the scenario's time (`ops/calendar.py`, `views_calendar.py`, `static/ops/calendar.js`); ExCon's **Meetings in the mail** (Team inboxes): SimexOS AI finds meetings already arranged by email, ExCon checks and applies them quietly (`ops/cal_seed.py`, `views_cal_seed.py`), and **Meetings**: every meeting across teams and personas, who plays each, filters, CSV / XLSX, Make a role play (`ops/meetings.py`, `views_meetings.py`, `roleplay.from_event`), meeting figures in the reports; by email, invitations carry an iCalendar part (`ops/ics.py`: REQUEST / CANCEL, the event's UID and SEQUENCE, UTC) and guests' iMIP REPLYs set their answers; reminders before each event pushed to the calendar's people (the desk for a persona's; ExCon told of one nobody plays), a toast and the drawer's badge in SimexOS Mail, Upcoming in the side bar ([`docs/CALENDAR_PLAN.md`](docs/CALENDAR_PLAN.md)) |
| Engagement | Resend opens/clicks | In-app **read** (first read, times opened) and attachment downloads; email opens/clicks/bounces as before |
| Users | One shared login | Django auth: ExCon = staff or group `excon`; participants see only `/inbox/` for their team, on its own host (`MAIL_URL`, https://mail.humex.org, with a webmail-style sign-in), installable on a phone's home screen with push notifications for new mail (`ops/push.py`, `VAPID_PRIVATE_KEY` from `manage.py vapid_keys`), and usable offline: what is opened (and the newest conversations of each list, saved ahead) is kept on the device per login, and what is written offline waits in an Outbox until the connection is back (`templates/ops/mail/sw.js`, `static/ops/mail_offline.js`; Settings → SimexOS Mail works offline) |
| Comms network | — | Dashboard → Network: a live map of who writes to whom (teams, members, leaders, personas; a line per direction, new messages travelling along it; filters by team, kind of message and persona), also as a wall screen (`ops/network.py`, `static/ops/network.js`) |
| AI | — | Claude's reading of each reply (tags, rubric suggestions, exercise summary; Dashboard), a review of each unsent inject, Draft with AI (injects, follow-ups, answers), **Suggest a reply** for the persona desk and ExCon (from the participants' documents, the injects and the role plays, keeping to what each team has had so far, in the voice of the persona's role-play character), **AI chat**, the persona desk's chat with SimexOS AI (what has been said already, who a persona is, how to answer a team; from the desk's and the teams' mail, the injects, the role plays and the Library; each login's chats its own), **AI personas** that answer the teams in character (off by default); never written to grades |
| Reports | CSV export | End-of-exercise report per team and one for ExCon (Dashboard → Reports): figures from the app, sections written by Claude and edited by ExCon, printed to PDF |
| Debrief | — | Offline, from a local copy of the database: `manage.py debrief` reads every mailbox and writes team, team leader, member and ExCon reports as Typst PDFs (`docs/DEBRIEF.md`) |
| ExCon alerts | — | Notifications panel (new replies, AI flags, delivery problems, finished jobs, scheduler stopped) |
| Scheduler | Thread in the web process | Separate worker (`manage.py run_scheduler`) |
| Schema | `create_all` | Django migrations |

## Decisions made (the user can overturn them)

- **Accounts:** one login per participant; one shared mailbox per team; every sent message records who wrote it. ExCon creates logins on **People & logins** (single, or bulk CSV `name,email,team code,role`), sees generated passwords once, can print a credential sheet, reset passwords, disable logins. Each person also has a **personal email**: **Email logins** sends them a new password with their QR code and how to start, and marks the login shared (also "by hand" for printed slips); **Import a roster** (.xlsx / CSV, planned before applied) sets personal emails and teams and adds the people missing. Django admin is a secondary tool only.
- **Who participants can write to:** the active Senders (personas) as an address book, their own team leader among them (the team leader persona). **Team-to-team** messages are a setting, off by default. A team leader writes only to their own team.
- **Channel:** Settings → Delivery channel (`email` by default, `inapp`, or `per_inject` to use each inject's own); always read through `Inject.effective_channel`. `email` keeps the Resend path with idempotency keys, placeholder stripping, reply tokens and the Svix-verified webhook.
- **In-app delivery:** each_team → that team's mailbox; each_person → the person's team mailbox, addressed to them; everyone → a copy in every team's mailbox. "Only these addresses" is email-only. An inject marked **also by email** is, in-app, emailed too (Resend) to each recipient's personal email.
- **Tests:** in-app test sends and test runs go to the **Test team** mailbox with a banner naming the real team; email tests keep the address redirect.
- **Scheduler as a worker component** rather than a thread: the web runs several gunicorn workers, and a separate process keeps deliveries going during web redeploys. Rows are claimed with conditional UPDATEs and `SELECT … FOR UPDATE SKIP LOCKED` on Postgres; in-app items are created in the same transaction that marks the delivery sent.
- **Participant client styling:** the layout follows the webmail clients participants know (top search bar, Compose button and folders on the left, conversation list, threaded view, floating compose window, keyboard shortcuts), built with system fonts and inline Material Design icons (Apache 2.0). It is branded **SimexOS Mail** with its own logo; it uses no Google logo, name, fonts or assets, and must not be presented as Gmail.

## Run locally

```
cd web
uv venv -p 3.12 .venv && uv pip install -p .venv -r requirements.txt pytest pytest-django
.venv/bin/python manage.py migrate && .venv/bin/python manage.py seed_simex      # ExCon login undac / nairobi2026 (APP_PASSWORD: only its first password), teams A-D, Test team
.venv/bin/python manage.py runserver                                            # http://127.0.0.1:8000
.venv/bin/python manage.py run_scheduler                                        # in a second terminal
.venv/bin/python -m pytest -q                                                   # tests (SQLite, log mailer)
```

Environment: `DATABASE_URL` (default SQLite), `SECRET_KEY`, `APP_USERNAME`, `APP_PASSWORD`, `PUBLIC_URL` (an `https://` URL switches on production settings), `MAIL_URL` (SimexOS Mail's own host; unset, it is served on `PUBLIC_URL`), `RESEND_API_KEY` (absent: log-only mailer), `RESEND_WEBHOOK_SECRET`, `MAIL_DOMAIN`, `MAILER` (`resend` | `log`), `RESEND_MIN_INTERVAL`, `EXERCISE_TZ`, `TICK_SECONDS`, `VAPID_PRIVATE_KEY` (push notifications, from `manage.py vapid_keys`), `SOURCE_URL` (the source code linked in the footers, default the GitHub repo), `BLOB_STORE` (`db` | `s3` | `local`: where files' bytes live, `ops/blobstore.py`), `SPACES_KEY`, `SPACES_SECRET`, `SPACES_BUCKET`, `SPACES_REGION`, `SPACES_ENDPOINT` (DigitalOcean Spaces, for `s3`), `BLOB_ROOT` (for `local`), `BLOB_REDIRECT` (`1`: downloads straight from Spaces).

AI analysis (`ops/ai.py`, Dashboard tab, manual 5.7): `AI_PROVIDER` = `anthropic` (with `ANTHROPIC_API_KEY`), `bedrock` (AWS credentials: `AWS_BEARER_TOKEN_BEDROCK`, or a profile / SSO session locally; `AWS_REGION`, default us-east-1) or `off`; when unset it is `anthropic` if `ANTHROPIC_API_KEY` is set, else `bedrock` if `AWS_BEARER_TOKEN_BEDROCK` is, else off. `AI_MODEL_FAST` / `AI_MODEL_DEEP` override the models (default Claude Haiku 5.5 for each reply, each document a team sends (`ops/ai_docs.py`, `ops/docscan.py`; Settings can switch it to the deep model) and the review of unsent injects, Claude Sonnet 5.5 for rubric suggestions and the summary; on Bedrock the `us.anthropic.` inference profiles). It runs in a thread of `run_scheduler` (`--no-ai` to skip). Locally with AWS SSO: `aws sso login`, then `AI_PROVIDER=bedrock .venv/bin/python manage.py run_scheduler`, and turn it on in Settings → AI analysis. Tests use a fake client and never call a model.

Transcripts of recorded calls, VTCs and meetings (`ops/recordings.py`, `ops/transcribe.py`, manual 5.11): `TRANSCRIBE_KEY` (OpenAI's audio transcription API) or `TRANSCRIBE_URL` (any service with the same API, e.g. a Whisper server at the venue, with an optional key), `TRANSCRIBE_MODEL` (default `whisper-1`) and `TRANSCRIBE_LANGUAGE`; they run in a thread of `run_scheduler`. Unset: ExCon types the transcripts. Tests use `transcribe.set_client(fake)`.

## Deploy

`../.do/app.yaml` (app `simex-ops`, components `web` and `scheduler`, both built from this directory). A push to `main` deploys, so run the tests first. Secrets are not in the spec: `.venv/bin/python .do/render_spec.py <app-id>` (from the repo root) renders a copy with them for `doctl apps update <app-id> --spec .do/app.rendered.yaml`; delete it afterwards. The database is its own database and user on an existing cluster, with the app in the cluster's trusted sources.

Before a live exercise: `python manage.py preflight` (on the web component's console) is a read-only check of settings, teams and logins, the scheduler and every unsent inject, as OK / CHECK / ERROR lines.

## One exercise after another

One instance runs one exercise at a time: settings, teams, personas, injects, the clock and the scheduler are all global. Between two exercises, reuse it:

1. After the exercise: Settings → **Download backup** and **Database dump**, and run the debrief on a local copy (`docs/DEBRIEF.md`). Keep both files somewhere private.
2. Settings → **New exercise** (or `python manage.py new_exercise`): everything goes but ExCon's own logins, and the Settings unless you tick the box. Participants' names, personal emails and sign-ins go with it. Files' bytes leave the store with the sweep a week later.
3. Load the next exercise from the private exercise repository: MEL, personas, roster, role plays, Library, websites.

## The public demo

A separate deployment where anyone can try SimexOS without signing up: each visitor gets a
private copy (a Postgres schema) of a made-up exercise under way, Cyclone Ilse, and can be every
role in turn. Plan and progress in `docs/DEMO_PLAN.md`; the instance (one droplet, Docker
Compose) in `../deploy/demo/` with its `RUNBOOK.md` and `.env.example`; the operator's page at
`/demo/admin/`. Everything for it is switched on by `DEMO_MODE=1` only.

- The made-up exercise: `ops/demo/content/` and `manage.py demo_seed`. To look at it locally on
  SQLite (one exercise, no sandboxes): `DEMO_MODE=1 DATABASE_URL=sqlite:////tmp/demo.db
  python manage.py migrate`, then `... demo_seed`, `runserver`, and open `/demo/`.
- SimexOS AI's readings of it are frozen in `ops/demo/content/ai.json`: after changing the story,
  on a fresh database, `DEMO_MODE=1 DEMO_AI_CALLS=100000 DEMO_AI_DAILY_USD=50 python manage.py
  demo_seed --with-ai` (a real key, or `AI_PROVIDER=bedrock` with an AWS SSO session; about 150
  calls), then `demo_freeze`. Bump `ops/demo/seed.py` `VERSION` before that run if at all: it is
  part of the fingerprint ai.json is matched by (the template's version already follows the files).
- The landing page's and the manual's pictures come from the seed: `python manage.py screenshots`
  (all, or some by name; `--into /tmp/shots` to look first), listed in `ops/demo/shots.py`. It needs
  Playwright, a dev dependency: `uv pip install --python .venv/bin/python playwright`, then
  `.venv/bin/python -m playwright install chromium`.
- The sandboxes' tests need Postgres: `DATABASE_URL=postgres://... python -m pytest -q
  ops/tests/test_demo_pg.py` before each deploy of the demo.

## Another exercise at the same time

Two exercises on the same days, or one that must be kept apart: deploy a second instance of the same code, never two exercises in one.

- **App:** a copy of `../.do/app.yaml` with its own `name` (e.g. `simex-ops-nbo27`) and domains (e.g. `ops.nbo27.simex.kobolabs.dev` as PRIMARY, `mail.nbo27...` and `web.nbo27...` as ALIAS), and `PUBLIC_URL`, `MAIL_URL`, `WEB_HOSTS` and `MAIL_DOMAIN` to match. Keep the mail host under the same parent as the ops host so the session is shared. Personas receive replies at `MAIL_DOMAIN`: give the instance its own (a Resend domain with its own MX record and webhook), or replies go to the first instance.
- **Database:** a new database and user on the existing cluster (`doctl databases db create`, `doctl databases user create`), its URL as the new app's `DATABASE_URL`, and the new app in the cluster's trusted sources.
- **Files:** the same Spaces bucket is fine with **its own `BLOB_PREFIX`** (e.g. `blobs-nbo27`). Never share a prefix: each instance's sweep deletes whatever its own database doesn't hold.
- **Secrets:** `render_spec.py --new` asks for them (a new `SECRET_KEY`, `APP_PASSWORD` and `VAPID_PRIVATE_KEY`; the Resend, Anthropic and Spaces keys can be the same). `doctl apps create --spec .do/app.rendered.yaml`, then delete the rendered file.

## Corporate networks (UN and others)

Some organisations' web filters block new or unrated domains, and score webmail-style sign-ins and sites that look like real ones (the scenario websites) as phishing. What the app does about it (`ops/middleware.Crawlers`): only the landing page is indexable (`robots.txt` disallows everything elsewhere and every other page carries `X-Robots-Tag: noindex`), `/.well-known/security.txt` on every host (`SECURITY_CONTACT`, by default the repository's private security advisories: switch on private vulnerability reporting on GitHub, or set it to a `mailto:`), a privacy page (`/privacy/`, `settings.PRIVACY_URL`, where the data is kept from `PRIVACY_HOSTING`, linked from every sign-in page), HSTS (`HSTS_SECONDS`, `HSTS_SUBDOMAINS`), and the sign-in pages and scenario websites say they belong to a training exercise.

What only you can do:

- Ask the filter vendors to categorise `humex.org` (Education or Business): Zscaler (sitereview.zscaler.com), Palo Alto (urlfiltering.paloaltonetworks.com), Cisco Talos / Umbrella (talosintelligence.com), Fortinet (fortiguard.com/webfilter), Symantec (sitereview.bluecoat.com), Trellix (trustedsource.org), Forcepoint (csi.forcepoint.com), Microsoft (Defender / SmartScreen submission). Verify the domain in Google Search Console to see and clear any Safe Browsing flag.
- Before an exercise, ask the participants' IT to allow `humex.org`, `*.humex.org` and mail from `simex.kobolabs.dev`, with a line on the exercise and its dates.
- Give personas made-up domains rather than real outlets' (`Sender.domain`).

## Layout

`simex/` settings and URLs · `ops/models.py` · `ops/conf.py` settings kept in the database · `ops/importer.py`, `render.py`, `mailer.py` (ported) · `ops/documents.py` zip of inject documents · `ops/legacy_import.py` backup from the first app · `ops/delivery.py` scheduler and delivery for both channels · `ops/inbound.py` email webhook, in-app responses, engagement · `ops/views_excon.py` ExCon tabs (`ops/excon_nav.py`: the side menu and its groups) · `ops/views_inbox.py` the participant mail client (also mounted read-only at `/inbox/as/<team>/`) · `ops/mail_filters.py` the lists' filter views (unread, starred, files, not replied; the persona desk's personas, teams, state, owner, wait), in the URL only · `ops/views_leader.py` team leaders' views · `ops/desk.py` the persona desk (`desk_ai.py`: what needs an answer; `desk_board.py`, `views_desk_board.py`: the Assign tab; `views_desk_injects.py`: the Injects tab) · `ops/signin.py` QR sign-in · `ops/push.py` Web Push · `ops/ai.py`, `views_ai.py`, `checks.py` Claude analysis, drafts and inject checks · `ops/ai_docs.py`, `docscan.py` reading the documents teams send · `ops/npc.py`, `views_npc.py` AI personas · `ops/suggest.py`, `kb.py`, `views_suggest.py` Suggest a reply and the Library (`suggest_leader.py`: the team leaders' own) · `ops/desk_chat.py`, `views_desk_chat.py` AI chat · `ops/calendar.py`, `views_calendar.py` SimexOS Calendar (`cal_seed.py`, `views_cal_seed.py`: Meetings in the mail) · `ops/report.py`, `views_report.py` reports · `ops/website.py`, `views_website.py` the exercise's simulated websites (content from site bundles of the private exercise repo, never here) · `ops/notices.py` ExCon notifications · `ops/templates/ops/mail/` participant templates, `ops/static/ops/mail.{css,js}` · `ops/tests/`.

## Licence

GNU Affero General Public License v3.0: see [`../LICENSE`](../LICENSE). Every page of ops and SimexOS Mail links to the source code (`SOURCE_URL`), as the AGPL asks of software used over a network.
