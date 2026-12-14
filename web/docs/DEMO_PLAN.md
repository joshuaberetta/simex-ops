# The public demo: build plan

People who land on humex.org should be able to try SimexOS themselves, without signing up and
without anyone from ExCon in the room. They press **Try the demo**, get their own copy of a
made-up exercise that is already under way, and can be every role in it in turn:

- a member of Team A, replying to injects in SimexOS Mail and chatting in Messenger
- the team's leader
- the persona desk, answering as the personas
- ExCon, watching it all on the Dashboard, the Network and the reports
- optionally a role player and a team trainer

Every persona answers by itself (AI personas). The exercise has a history already, so the inboxes,
the Network, the Dashboard and the reports are full from the first click. New injects keep
arriving while the visitor looks around. Everything is deleted a few hours later.

The best way to show what SimexOS is: send a reply as a member, switch to the persona desk and see it
arrive, see the AI persona answer it, then open ExCon's Network and Dashboard and find it there.

This document is the plan for an agent to build it. It is written against the code as of
December 2026 (commit `4bfea23`). Check every module named here before relying on it.

## Decisions already taken

1. **A private sandbox per visitor** (not one shared demo reset on a timer). Nobody sees anyone
   else's typing, and nobody can wreck the demo for the next visitor.
2. **A separate deployment**, the demo instance, with its own database. Never the production
   app or database (the CLAUDE.md rule: a second exercise is a second deployment). It runs on
   **one DigitalOcean droplet** with Docker Compose, Postgres included, not on App Platform
   with a managed database: the data is thrown away within hours, so it needs no managed
   database, and a droplet costs a fraction of the three App Platform components.
3. **AI on the cheapest model** (Claude Haiku 5.5 for both `AI_MODEL_FAST` and `AI_MODEL_DEEP`),
   with a hard cap on calls per sandbox and a small daily spend cap for the whole instance.
4. **No sign-up.** A sandbox is tied to the browser by a signed cookie, and can't be reached any
   other way (one narrow exception: the phone hand-off, below).
5. **Nothing leaves the box.** No email of any kind is sent. Web Push to the visitor's own device
   is the only outbound message.

## The rules that still apply

The rules in `CLAUDE.md` all hold inside a sandbox: teams never cross, members see only simulation
time, nothing control-side reaches participants, every page links to the source code, and the AI
is "SimexOS AI". The demo adds:

- **A sandbox never sees another sandbox:** not through the database, a cache, a background
  thread, a file or a service worker's offline copy.
- **The demo's content is made-up and generic**, like the manual's screenshots and
  `practice.MESSAGES`. It is never a real exercise's content, and nothing from `../undac-simex`.
- **Demo-only code is switched on by `DEMO_MODE=1` only.** With it off (production, the tests'
  defaults) the app behaves exactly as today.

---

## 1. How it works, in one picture

```
humex.org (landing, production app)
   │  "Try the demo" → https://demo.humex.org/demo/
   ▼
demo instance (one droplet, Docker Compose: caddy + web + worker + postgres)
   │
   ├─ public schema: demo_sandbox (the registry), demo_template_version
   ├─ schema demo_tpl_<version>   the seeded template exercise (never served)
   ├─ schema sbx_<id> …           one per visitor: a full copy of every table
   │
   ├─ web: middleware DemoSandbox reads the cookie simex_demo → SET search_path TO sbx_<id>
   └─ worker: for each active sandbox, SET search_path, run the usual ticks
```

One Postgres database, one schema per sandbox. Every table the app has is in each schema, so the
app's code doesn't change: it just runs with a different `search_path`. Dropping a sandbox is
`DROP SCHEMA sbx_<id> CASCADE`.

### Why schemas, not the alternatives

- **A `sandbox` column on every model:** about 100 models and every query in the app would
  change. Too much, and one forgotten filter leaks one visitor's data to another.
- **A database per sandbox** (`CREATE DATABASE … TEMPLATE`): fast to copy, but Django would need
  a connection per sandbox, and the connections would multiply with the visitors.
- **A SQLite file per sandbox:** SQLite allows one writer at a time while the web and the worker
  both write, and the tests' SQLite would then hide Postgres-only behaviour the production app
  depends on (`SKIP LOCKED` claims in `delivery`).
- **Schemas:** one database, one connection pool, the same SQL. Copying is
  `INSERT … SELECT` per table, and deleting is a single `DROP SCHEMA`.

---

## 2. The demo instance

One DigitalOcean droplet (Ubuntu LTS, 2 GB to start; 4 GB if measuring shows it's short) running
Docker Compose. Everything for it lives in `deploy/demo/` in this repo, with no secrets in git:

- `docker-compose.yml`, four services, each `restart: unless-stopped`:
  - **caddy:** the reverse proxy on ports 80 and 443, getting and renewing TLS certificates for
    the three hosts by itself (`Caddyfile`). It passes `X-Forwarded-For` and
    `X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER` already reads the latter).
  - **web:** the existing `web/Dockerfile`, gunicorn as in production (gthread, one thread per
    worker; 3 workers to start), migrations and `demo_init` at start as the DO app does today.
  - **worker:** the same image, `python manage.py run_scheduler --demo` (§7). One only.
  - **postgres:** `postgres:17` (the Dockerfile's client is 17), data on a named volume, on the
    Compose network only: never published on a host port. `shared_buffers` and
    `max_connections` set for the droplet's size (the web's workers plus the worker's threads
    plus a margin: 40 is plenty).
- `.env.example`: every variable below, with the secrets blank. The real `.env` is on the droplet
  only (`chmod 600`).
- `Caddyfile`: the three hosts to `web:8080`; `/healthz` passed through.
- `RUNBOOK.md`: setting the droplet up, deploying, looking at the logs, rebuilding the template,
  what to do when the disk fills.

**Setting the droplet up** (in the runbook, done once by hand):

- SSH keys only, no password login; a non-root user in the `docker` group
- the DO cloud firewall (or `ufw`): 22, 80 and 443 in, nothing else
- `unattended-upgrades` for security updates, and a reboot window
- Docker's log rotation (`max-size` in `daemon.json`), so logs can't fill the disk
- DNS: the three hosts below as A records to the droplet's reserved IP
- a free uptime check on `https://demo.humex.org/healthz` and DO's disk and memory alerts

**Deploying:** a GitHub Actions workflow (`.github/workflows/demo-deploy.yml`), run by hand
(`workflow_dispatch`) or on pushes to a `demo` branch, never on `main` (production's). It SSHes
in with a deploy key kept as a repository secret and runs `git pull` and
`docker compose up -d --build` in the checkout. The worker rebuilds the template if the version
changed (§3, §7). If you'd rather not keep an SSH key in GitHub, the runbook's manual steps are the
same two commands.

**Backups:** none. The data is thrown away within hours, and the template is rebuilt from the repo.
A droplet snapshot after setting it up saves redoing the runbook.

**What the droplet changes against App Platform:** its disk is real disk, not memory, so files
on it don't eat RAM. The database is on the same machine, so copying a sandbox is quick, and
there's a superuser, so nothing in §3 is limited by what a managed database allows. In return,
updates, the firewall and the deploys are ours, and one machine means no failover: fine for a
demo.

### Hosts

| Host | What it serves |
|---|---|
| `demo.humex.org` | `PUBLIC_URL`: `/demo/` (the start page), ExCon's pages |
| `mail.demo.humex.org` | `MAIL_URL`: SimexOS Mail, Messenger, the Assistant |
| `web.demo.humex.org` | `WEB_HOSTS`: the demo's scenario websites |

The session cookie then sits on `demo.humex.org` (settings.py's parent-domain rule).

**Cookie clash with production.** Production's session cookie `simex_session` is set on
`humex.org`, so browsers send it to every `*.humex.org` host, including the demo's. The demo must use
its own cookie names or the two will fight. Make every cookie name configurable in
`settings.py` with a prefix (`COOKIE_PREFIX`, default empty) and set `COOKIE_PREFIX=demo_` on the
demo instance:

- `SESSION_COOKIE_NAME`
- `CSRF_COOKIE_NAME`
- `simex_logins` (`ops/accounts.py`)
- `simex_light`
- `simex_signed_out`
- the new `simex_demo`

Grep for `set_cookie(` and `COOKIES.get(` / `COOKIES[` to find them all. This also keeps a
visitor signed in to production as they were.

*As built (step 1):* only the cookies set on the parent domain are prefixed: the session
(`SESSION_COOKIE_NAME`), `settings.LOGINS_COOKIE` (`simex_logins`), `settings.SIGNED_OUT_COOKIE`
(`simex_signed_out`) and `settings.DEMO_COOKIE` (`simex_demo`). `csrftoken` and `simex_light` are
host-only (no `Domain`), so production's never reach a demo host: they keep their names, and
the nine scripts that read `csrftoken` don't change.

### Environment

```
DEMO_MODE=1
COOKIE_PREFIX=demo_
PUBLIC_URL=https://demo.humex.org
MAIL_URL=https://mail.demo.humex.org
WEB_HOSTS=web.demo.humex.org
LANDING_HOSTS=                      # the landing page stays on production
MAILER=log                          # and no RESEND_API_KEY at all
BLOB_STORE=db                       # files in their rows: dropped with the schema (§8)
AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=…                 # secret; a key with its own spend limit in the Console
AI_MODEL_FAST=claude-haiku-5-5
AI_MODEL_DEEP=claude-haiku-5-5
VAPID_PRIVATE_KEY=…                 # secret; its own key pair, not production's
DATABASE_URL=postgres://simex:…@postgres:5432/simex   # secret; the Compose service
POSTGRES_PASSWORD=…                 # secret; the same password, for the postgres service
DEMO_ADMIN_PASSWORD=…               # secret; /demo/admin/ (§10)
DEMO_MAX_SANDBOXES=40               # live at once
DEMO_POOL=6                         # ready, waiting for a visitor
DEMO_IDLE_MINUTES=60
DEMO_MAX_HOURS=4
DEMO_AI_CALLS=60                    # per sandbox
DEMO_AI_DAILY_USD=5                 # the whole instance, per day
DEMO_PER_IP_HOUR=4                  # new sandboxes per IP address per hour
DEMO_MAX_UPLOAD_MB=2
DEMO_SANDBOX_MB=25                  # files per sandbox, in all
TRANSCRIBE_URL=                     # off: no recordings in the demo
```

Read them in `settings.py` beside the others (`DEMO_*`, all optional, sensible defaults).

---

## 3. The sandbox registry and the template

### The registry: `public.demo_sandbox`

A table in the `public` schema, written with plain SQL in `ops/demo/registry.py`. It isn't a Django
model, because Django's tables live in each sandbox's schema and `migrate` runs there. Created at
start by `manage.py demo_init` (idempotent `CREATE TABLE IF NOT EXISTS`).

| column | |
|---|---|
| `id` | text, 16 random url-safe characters: the schema is `sbx_<id>` |
| `secret_hash` | sha256 of the cookie's secret (the cookie holds `id.secret`, signed) |
| `state` | `building` \| `ready` (in the pool) \| `live` \| `expired` |
| `template` | the template version it was copied from |
| `created_at`, `claimed_at`, `last_seen_at`, `expires_at` | |
| `ip_hash` | sha256 of the claiming IP address with a daily salt, for the per-IP limit only |
| `ai_calls`, `ai_usd` | counted as calls are made (§6) |
| `bytes` | files stored, for `DEMO_SANDBOX_MB` |
| `role` | the role last chosen, for the banner |

Also `public.demo_spend (day date primary key, usd numeric)` for the instance's daily cap.

### The template

`manage.py demo_build` (run by the worker at start, §7):

1. Work out the **template version**: a hash of the migration names in `ops/migrations/` plus the
   seed's version (`ops/demo/seed.py` `VERSION`, bumped by hand when the story changes).
2. If `demo_tpl_<version>` exists and is marked complete, stop.
3. Else `CREATE SCHEMA demo_tpl_<version>`, set `search_path` to it, run `migrate` (all apps, so
   auth, sessions and contenttypes too), then `manage.py demo_seed` (§4), then mark it complete in
   `public.demo_template_version`.
4. Drop older template schemas once no `live` sandbox uses them.

`migrate` into a fresh schema takes some seconds (65 migrations): fine here, as it runs once per
deploy that changes the migrations or the seed.

### Copying a sandbox from the template

`ops/demo/sandbox.py` `build()`:

1. `CREATE SCHEMA sbx_<id>`.
2. For each table in the template (from `pg_tables`), in one transaction:
   `CREATE TABLE sbx_<id>.<t> (LIKE demo_tpl_<v>.<t> INCLUDING ALL)` then
   `INSERT INTO sbx_<id>.<t> SELECT * FROM demo_tpl_<v>.<t>`.
3. Set each identity column's sequence past the copied rows
   (`SELECT setval(pg_get_serial_sequence(...), max(id))`).
4. `LIKE … INCLUDING ALL` doesn't copy foreign keys. Either copy them
   (read `pg_constraint` for the template, `ALTER TABLE … ADD CONSTRAINT … NOT VALID`), or leave them
   out: Django applies `on_delete` in Python, so the app doesn't depend on them. **Recommendation:**
   copy them, so a bug that would break integrity in production also breaks in the demo.
   Measure the cost; if it's slow, drop them and say so in this file.

Alternative if `LIKE` turns out awkward (identity columns, constraints): run `migrate` into each new
schema, then copy the data. That's slower (seconds per sandbox) but the schema is guaranteed
identical. The pool hides the wait either way.

### The pool

The worker keeps `DEMO_POOL` sandboxes in state `ready`, so a visitor never waits for a build.
Claiming one is an `UPDATE … SET state='live' WHERE id = (SELECT id … WHERE state='ready' …
FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id`. If the pool is empty, the visitor waits on a
"Setting up your exercise…" page that polls (the web process builds one at once in a thread
rather than waiting for the worker).

### Rebasing time when a sandbox is claimed

The seed writes its times around the moment the template was built (`T0`, kept in
`public.demo_template_version`). At claim time `T`, everything moves by `T - T0`, so the
history always reads "earlier today" and the scheduled injects fall due in the next minutes:

- every `DateTimeField` of every model (`ops/demo/rebase.py`, generic through `apps.get_models()`
  and `_meta.get_fields()`: one `UPDATE <t> SET a = a + interval, b = b + interval` per table)
- every `DateField` that is an exercise day (`ExerciseDay`)
- the `Setting` values that hold times: the simulation clock's anchor (`sim_*`), `reset_at`,
  `rp_days`, and anything else `conf` stores as a date or time (list them in `rebase.SETTINGS`, and
  have a test fail when `conf.DEFAULTS` gains a time-like key that isn't listed)
- times inside JSON fields, if any hold them (grep `JSONField` and check)

Also rebase each time the sandbox is used after a long idle? No: a sandbox lives at most
`DEMO_MAX_HOURS`. Rebasing happens once, at claim.

Simulation time (`Mail.sim_at`, `Inject.scenario_dt`) is scenario time, not real time: leave it.
The clock's anchor moves with real time, so scenario time keeps flowing from where the seed left it.

---

## 4. The seed: a made-up exercise already under way

`ops/demo/seed.py` (`manage.py demo_seed`). It refuses to run when `DEMO_MODE` is off, and on
Postgres when the `search_path` isn't a `demo_tpl_` schema; on an empty local SQLite database
(the screenshots, §12, and the tests) it runs as is. The content lives in
`ops/demo/content/` as data files (YAML or JSON) and Markdown, read by the seed. Keep it out of the
Python so a writer can edit the story without touching code.

### The story

Clearly fictional, generic, no real country, person, organisation or brand: as in the manual's
screenshots. For example: **Cyclone Ilse** has made landfall on the coast of the fictional
country of **Marrovia**. An international coordination team (Team A, the visitor's) and a
second team (Team B, played entirely by the seed and by AI) have just deployed. It's day 1,
afternoon in simulation time.

Write it once, in `ops/demo/content/story.md`: the situation, the places, who the personas are
and what each knows and wants. This is the source for the injects and the AI personas'
profiles. It is **not** control-side material in the CLAUDE.md sense (no expected outcomes, no
MEL descriptions): everything in it is something a participant could be told.

### What the seed makes

| | |
|---|---|
| Settings | exercise name, `channel_mode=inapp`, live armed, `npc_enabled=1`, `npc_scope=all`, `personal_mailboxes=1`, `chat_enabled=1` (`chat_personas`, `chat_npc`), `drive_enabled=1`, `desk_injects=1`, `assistant_*` (Team A members and leaders), `days_enabled=0`, the simulation clock on, `mail_review=0`, `ai_memory=0`, `desk_triage=0` (§6), `tl_suggest=1`, `desk_chat=1` |
| Teams | Team A and Team B, plus the Test team (`seed_simex` makes it) |
| People | each team: a leader (`tl`), four members, one with a `TeamRole` (Deputy Team Leader); a desk member; a role player (`rp`); a team trainer for Team A. All with made-up names and `.invalid` email addresses |
| Logins | one per person above, plus an ExCon login (`demo-excon`, in the `excon` group, not a superuser). Passwords random: nobody types them (§5) |
| Personas | about eight `Sender`s, each with an `NpcProfile` (fast timing, §6), a colour, a signature, an organisation. For example: the national disaster agency's director, the regional governor's office, a cluster coordinator, a local NGO, a journalist, the airport authority, a donor, the security adviser. Plus the team leader persona |
| Injects | about 30 in all. ~20 already sent (delivered to both teams, `sent_at` spread over the last 3–4 hours), with documents (made-up PDFs and spreadsheets, a few pages each); ~10 still scheduled, the first a few minutes after the claim, then every 4–6 minutes for about an hour. Two `critical`, rubrics on four, a follow-up on two |
| Mail history | for every sent inject: Team A's and Team B's answers (some members, some the leader, from the team address and from members' own), internal team mail (members to each other, to the leader, the leader to the team), persona mail between personas, desk conversations in each state (waiting, answered, no reply needed, followed up, assigned to the desk member), labels, stars, read marks, a few drafts. About 150 `Mail`s in all, plus their `Message`s and `Response`s, made through the app's own paths where possible (see below) |
| Messenger | Team A's room with a day's chatter, two direct chats, a group with a persona, reactions, a file |
| Calendar | a coordination meeting with a persona (accepted), a team briefing, an invitation waiting for an answer |
| Drive | Team A's folders: a draft situation report (a product, linked to a learning activity), a 3W spreadsheet, meeting notes, with versions and an ExCon comment |
| Websites | one made-up site: a government portal with news posts, a report and a dataset, released gradually (some pages by `release_serial` of a scheduled inject, so a page appears during the visit) |
| Library | two or three made-up background documents (release `all`), one `ref` handbook-style page |
| Role play | one face-to-face sitting with Team A in about 30 minutes, with a short script, so the role-player view and ExCon's Role play tab aren't empty |
| Learning | two thematic areas, four activities, Team A's statuses in each state |
| Grades | human grades on a few of Team A's answers |
| Network | nothing to do: computed from the above |

### Make it through the app's own code

Wherever the app has a function that sends or copies mail, use it: `delivery` for injects
(`delivery.tick` with live armed, or the function it calls), `views_inbox._send` or the
functions behind it for participants' mail, `desk.send` for the desk, `messenger` for posts,
`calendar.save` for events, `drive.upload` for files. Then the desk copies, members' copies,
`Mail.recipients`, threads, `answered.py`'s figures and the Network all come out right, and the
seed keeps working as those functions change. Set the clock (or patch `timezone.now`) per step so
each thing gets its time in the story. Write rows by hand only where there is no such function,
and say so in a comment.

### The AI output in the seed: written once, frozen

The Dashboard, the notes panel, the reports, the persona memories and the desk's readings should
be full without the demo calling the model. So:

1. `manage.py demo_seed --with-ai` (run by a developer, locally, with a real key and the
   normal models) builds the seed, then runs `ai.tick` / `mail_notes.tick` / `memory.tick` /
   `desk_ai` / `ai_docs` / `report` compile until they're done.
2. `manage.py demo_freeze` writes what they produced (`ReplyAnalysis`, `AiGrade`, `AiReport`,
   `ThreadReview`, `MailReview`, `PersonaMemory`, `DocumentAnalysis`, `DeskConversation`
   readings, `ExerciseReport` / `Report`, `InjectReview`) to `ops/demo/content/ai.json`, keyed by
   stable seed keys (an inject's serial, a mail's seed key), not ids.
3. `demo_seed` without `--with-ai` (what the template build runs) loads that file and makes no
   model call at all.

Re-run when the story changes. A test checks that every seed key in `ai.json` still exists in the
seed (§13).

### The visitor's people

The visitor plays named seed people: "Amina Okello, Team A member", say. Pick the most interesting
member to be the one the role picker signs in as. Their mailbox should have unread mail waiting,
an inject still to answer, a teammate asking them something and a meeting invitation.

---

## 5. Getting in: the start page, the role picker and the banner

### `/demo/` (`ops/demo/views.py`, `templates/ops/demo/`)

Served only with `DEMO_MODE`. No sandbox needed to see it.

- What the demo is, in three lines; what's in it; "it's all made-up"; "deleted after
  `DEMO_MAX_HOURS` hours or an hour unused"; "please don't type anything personal".
- **Start the demo** (a POST, CSRF-protected): checks the per-IP limit and
  `DEMO_MAX_SANDBOXES`, claims a sandbox (§3), sets the cookie `simex_demo` (signed with
  `SECRET_KEY`: `id.secret`; `HttpOnly`, `Secure`, `SameSite=Lax`, on the demo's parent domain so
  mail.demo… gets it too, `max_age` = the sandbox's lifetime), then sends the visitor to
  **Choose who to be**.
- If the cookie names a live sandbox already: **Continue** and **Start over** (a new sandbox; the
  old one is expired at once).
- When the demo is full or the limit is reached: a plain message, "try again in a few minutes".

### Choose who to be (`/demo/roles/`)

Cards, each with one line on what that role does and what to try first:

| Role | Signs in as | Lands on |
|---|---|---|
| Team member | Team A's chosen member | `/inbox/` on the mail host |
| Team leader | Team A's leader | the leader's mailbox |
| Persona desk | the desk member | `/inbox/desk/` |
| ExCon | `demo-excon` | ExCon's Dashboard |
| Role player | the role player | `/inbox/rp/` |
| Team trainer | Team A's trainer | `/inbox/trainer/` |

`/demo/as/<role>/` (POST) signs in as that seed person with `django.contrib.auth.login()` within
the visitor's sandbox (the session lives in the sandbox's own `django_session`), after
recording the switch the way `accounts.switch` does (a `LoginEvent` with method `demo`). It must
refuse any user who isn't one of the seed's role logins (look them up by a fixed username, not an
id from the form).

### The demo banner

A thin bar at the top of every page while `DEMO_MODE` is on, on every base template (ExCon's
`base.html`, SimexOS Mail's `mail/base.html`, Messenger's, the Assistant's, the role players' base,
the trainer's page, the scenario websites' portal; grep for the templates that include
`_whatsnew.html`, as every base must). Content (`templates/ops/demo/_bar.html`, context from
`ops.context.demo`):

- "Demo, made-up exercise"
- **You are:** the role, with a menu to switch to another (posts to `/demo/as/<role>/`)
- time left before it's deleted
- AI answers left (`DEMO_AI_CALLS` minus used)
- **Tour** (below), **Start over**, **End demo** (expires the sandbox now and clears the cookie)

Keep it light on phones (one line, a menu for the rest), and within the low-bandwidth budget
(`tests/test_bandwidth.py`: add its size to the budget knowingly).

### The tour

A short checklist in the banner's Tour menu, ticked as the visitor does each step (from
`MailAction`s and `Event`s already recorded, nothing new stored):

1. As a member: open the newest inject and reply to it.
2. Wait for the persona's answer (about a minute) or chat with a persona in Messenger.
3. As the persona desk: find your reply in Needs attention; answer it yourself, or let the AI persona.
4. As the team leader: read the team inbox with SimexOS AI's reading.
5. As ExCon: open the Network and find your message; open the Dashboard; compile a team report.
6. Ask the Assistant to draft a situation report from your mail and save it to the Drive.

### Phone hand-off

Trying SimexOS Mail on a phone (push, Add to Home Screen) is a real selling point, but the
sandbox is in a cookie on the computer. Offer **Open on your phone** in the banner: a QR code
for `/demo/join/<token>/`, a token signed with `SECRET_KEY` holding the sandbox id and the role,
**valid 10 minutes and usable once** (store its hash in the registry, cleared on use). It sets
the sandbox cookie on the phone and signs in as the role. That is the only way a URL leads into a
sandbox. The app's own QR sign-in (`/inbox/go/<token>/`) then works inside the sandbox as usual,
since the cookie is already there.

---

## 6. AI in the demo: every persona answers, cheaply and within limits

### The model

`AI_MODEL_FAST` and `AI_MODEL_DEEP` are both Claude Haiku 5.5 (set in the environment; nothing in
the code changes). Check `ai.cost` prices it: it estimates unknown models at the highest rate.
Use the Anthropic Console to give the demo's API key its own monthly spend limit as a backstop.

### What runs, what doesn't

| Feature | In the demo |
|---|---|
| AI personas' answers (`npc.tick`): mail, persona mail, Messenger | **on**: the heart of the demo. Every persona has a profile; `npc_scope=all` |
| Reply analysis (`ai.tick`: tags, rubric suggestions) | on, for the visitor's own replies (the seed's are frozen) |
| Inject reviews, document readings, file text | on (cheap; documents only the visitor's uploads) |
| Mail notes' thread reviews (`mail_review`) | off (frozen in the seed) |
| Persona memories (`ai_memory`) | off (frozen) |
| Desk triage (`desk_triage`) | off (frozen) |
| Suggest a reply (desk, ExCon), the leaders' Suggest | on, counted |
| AI chat on the desk | on, counted |
| The Assistant | on, counted; `assistant_daily` set to 5 questions per person |
| Draft with AI (injects), Meetings in the mail, exercise summary, report compile, day reports | on, counted (each a single call or a short loop) |
| Recordings and transcription | off (`recordings_enabled=0`, no `TRANSCRIBE_URL`) |
| Debrief | not on the instance at all |

### Timing

The seed's `NpcProfile`s use a fast preset: answers in 0.5–2 minutes, `no_reply_chance` 0, so the
visitor isn't left waiting. Messenger already answers in 0.3–2 minutes (`npc.CHAT_MINUTES`).
In the demo, the AI loop's idle sleep (`run_scheduler.AI_IDLE_SECONDS`, 15 s) is fine.

### Limits

Three caps, checked in one place: extend `ai.under_cap()` (today the daily-spend check, from
`spent_today()` and `cap()`) to take the purpose, and make every caller pass it; don't add a
second path:

1. **Per sandbox:** `DEMO_AI_CALLS` model calls. Count `AiCall` rows in the sandbox's schema (each
   sandbox has its own `AiCall` table, so this is a plain count), plus a mirror in the registry's
   `ai_calls` for the operator's figures. A tool loop counts each call. AI personas' answers come
   first: keep the last 10 calls for `npc` only, so a visitor who spends everything on the
   Assistant still sees personas answer.
2. **Per sandbox per purpose,** so one feature can't eat the rest: e.g. Assistant 10, AI chat 10,
   Suggest 10, the rest shared. A dict in `ops/demo/limits.py`.
3. **The instance, per day:** `DEMO_AI_DAILY_USD`, summed across sandboxes in
   `public.demo_spend` (each `AiCall`'s cost added after the call). When it's reached, the banner
   says the AI is resting for today and the personas fall back to the desk (the visitor can still
   answer as them).

Tool loops (`ai.tool_create`, `ai.tool_stream`) get fewer turns and a lower `max_tokens` in the
demo (`DEMO_TOOL_TURNS`, e.g. 4). Every place that refuses for budget must show a friendly line
("This demo's AI answers are used up: start over to get more"), not an error.

### Prompt injection and abuse

A visitor can type anything, including attempts to make a persona say something offensive or to
reveal its prompt. What they get back is shown only to them, inside their own sandbox, and the
tools read only that sandbox: there's nothing of anyone else's to reach. Keep the existing system
prompts. Add one demo rule to the AI personas' prompt: stay in the made-up scenario, and decline
anything unrelated to it in character.

---

## 7. The worker: background work per sandbox

`run_scheduler` assumes one exercise. With `--demo` it instead:

1. At start: `demo_init`, `demo_build` (§3), then fills the pool.
2. **Main loop**, every `TICK_SECONDS`: for each sandbox with `state='live'` and
   `last_seen_at` within `DEMO_IDLE_MINUTES` ("active"), set its `search_path` and run the same
   ticks as today (`delivery`, `roleplay`, `desk`, `messenger_desk`, `calendar`, `file_text`), each
   in its own try / except so one sandbox's error doesn't stop the others. Skip the blob
   migrate and sweep (`BLOB_STORE=db`). No `inbound_loop` (no email).
3. **AI loop:** the same per active sandbox, `npc.tick` first, then `ai.tick`, sharing the daily
   cap. Round robin, so one busy sandbox doesn't starve the rest.
4. **Housekeeping**, every minute:
   - expire sandboxes past `expires_at` or idle beyond `DEMO_IDLE_MINUTES`:
     `state='expired'`, then `DROP SCHEMA sbx_<id> CASCADE`, then delete the row
   - top up the pool to `DEMO_POOL` (never above `DEMO_MAX_SANDBOXES` in all)
   - drop schemas named `sbx_%` that have no registry row (a crash between steps)
   - drop old templates (§3)

40 sandboxes at a 10-second tick is fine for the main loop: most ticks find nothing and return
fast. Measure; if it lags, tick idle-but-live sandboxes less often.

`last_seen_at` is stamped by the web middleware at most once a minute (like
`middleware.LastSeen`).

### Deploys

A deploy with a new template version (new migrations or a new seed) can't migrate live sandboxes
safely in place. On start, the worker expires every live sandbox whose template isn't the current
one and whose schema lacks the new migrations. The banner then says "The demo was just updated:
start a new one". A deploy that changes neither keeps them.

---

## 8. Isolation: everything that must know which sandbox it's in

This is the part to get right. One context variable, `ops.demo.current` (a `contextvars.ContextVar`
holding the sandbox id or None), and these places that read it:

### The database connection

- **Middleware `ops.demo.middleware.DemoSandbox`**, placed right after `HealthCheck` and before
  `reqcache` and the session middleware (so the session is read from the sandbox's
  `django_session`). It reads `simex_demo`, checks the signature and the secret against the
  registry, sets `current`, and runs `SET search_path TO sbx_<id>` on the connection. With no valid
  sandbox, only `/demo/…`, `/static/`, `/healthz` and the service workers' files are served;
  everything else redirects to `/demo/`. At the end of the request it resets `search_path` to
  `public` (in a `finally`), because the connection is reused (`conn_max_age=60`).
- **`connection_created` signal:** a new connection sets `search_path` from `current` at once, so a
  connection opened mid-request is right too.
- **Never `search_path` to the template or `public` while serving a visitor.** The `public` schema
  holds no Django tables: a query that slips through fails loudly instead of reading another
  sandbox. Make sure `demo_init` never runs `migrate` in `public`.

### Threads

The web process starts threads for long work (19 `threading.Thread(` calls today in `ai.py`,
`assistant.py`, `suggest.py`, `suggest_leader.py`, `desk_chat.py`, `report.py`, `documents.py`,
`days.py`, `npc.py`, `cal_seed.py`, `inbound.py`, `push.py`, `dbdump.py`, `recordings.py`, …).
A thread starts with no context and opens its own connection. Add one helper,
`ops.threads.start(target, *args, name=…)`, that captures `current` and, in the thread, sets it and
the `search_path` before calling `target` and closes the connection after. Replace every
`threading.Thread(` in `ops/` with it (outside the scheduler's own loops). A test fails if a new
`threading.Thread(` appears anywhere else. This helps production too (nothing changes there,
`current` is None).

### Caches

`CACHES["default"]` (locmem) and `CACHES["shared"]` (files) are per process, not per sandbox.
They're used by `messenger` (room ids, the newest change), `desk` (presence), `answered`
("is writing"), `activity`, `views_inbox`, `views_network`, `website`, `views_website`, `oauth`.
Give both caches a `KEY_FUNCTION` (`ops.demo.cache_key`) that adds the current sandbox to every
key: one change, and no cache user needs to know. Also look for module-level dicts used as caches
(grep `^_[a-z_]* = {}` and `lru_cache`: `push.py`'s VAPID key and `docs.py`'s manual are the
same for everyone, fine).

`reqcache` is per request: fine, as long as the middleware runs first.

### Files

`BLOB_STORE=db`: a file's bytes stay in its row, in the sandbox's schema, so `DROP SCHEMA`
deletes them too, and seed files are copied with the template (a few MB per sandbox: keep the
seed's documents small). No Spaces bucket, and no `BLOB_ROOT` files to clean up apart from the schema.
Count bytes per sandbox on each upload (`registry.bytes`) and refuse beyond `DEMO_SANDBOX_MB`;
refuse any single upload beyond `DEMO_MAX_UPLOAD_MB` (one check where `FileContent` rows are
saved from an upload, and on the client so the visitor isn't kept waiting).

### The browser's offline copies

SimexOS Mail's and Messenger's service workers keep pages and IndexedDB copies per login, keyed
by `simex_js.uid` (the user's id). Two sandboxes have the same user ids, so after Start over the
visitor's phone could show the old sandbox's copies. In the demo, make `uid` `"<sandbox>:<user
id>"` (one place, `views_inbox`'s `_config` / `simex_js`, and Messenger's and the Assistant's
equivalents): the service workers already wipe the copies when another uid says hello.

### Web Push

Push subscriptions live in the sandbox's schema, so they go with it. Use the demo's own VAPID
keys. Pushes carry sender and subject only, as today.

### The scenario websites

Served on `web.demo.humex.org`. They need the sandbox cookie like everything else (set on the
parent domain, so the web host gets it), so a page a visitor publishes in their sandbox can't be
reached by anyone else: no phishing pages on our domain. Even so, in the demo:

- the MCP server and OAuth (`/mcp/`, `/.well-known/oauth-*`, `/oauth/*`) are off (404)
- `upload_file` from a URL and `web_media.fetch` are off
- uploading a site bundle is off (the seed's site is enough); editing pages in ExCon's editor stays,
  so the visitor can see it

---

## 9. What is switched off or locked in the demo

One module, `ops/demo/guard.py`, holds the list. Each entry is a view or a setting, and the guard
is enforced in one place (a check in the views or a URL-level wrapper, plus hiding the button).
`tests/test_demo.py` walks it.

**Sends nothing out:**

- all email: `MAILER=log` and no Resend key. Belt and braces: `mailer` refuses to send when
  `DEMO_MODE` is on, whatever is configured. That covers inject email, follow-ups, login emails
  (`logins.py`), `also_email` copies, role players' emails (`rp_email`), invitations' `.ics`, day
  reports and anything new
- `channel_mode` locked to `inapp`; Settings → Delivery channel read-only
- the Resend webhook and inbound fetch: 404
- People & logins → Email logins, sign-in slips' emails: hidden

**Can't break the instance or reach beyond the sandbox:**

- Django's `/admin/`: 404 (no superuser in the sandboxes anyway)
- Settings → New exercise, Restore, Database dump, Download backup, Domain: hidden and refused
- Settings → Start afresh: replaced by **Start over** (a new sandbox), the clean way to get the
  seed back
- Live arming and pause: locked armed and running (pausing would only confuse; keep Pause
  visible but explain it in a line? Decide while building: hiding it is simpler)
- AI settings: provider, models and the daily cap read-only; prompts editable (they only change
  this sandbox)
- the MCP server, OAuth, URL fetches (above)
- recordings (off), the debrief commands (not run on the instance)
- People & logins: adding people allowed (it's their sandbox); changing the role logins'
  usernames refused, so the role picker always finds them
- Roster, senders, NPC and Library imports: allowed (they stay in the sandbox), within the upload
  caps

**Stays fully working,** and is the point: injects (edit, schedule, send now, follow-ups, Draft
with AI), the desk, AI personas, the Network, Dashboards, grading, reports, Messenger, Calendar,
Drive, the Assistant, websites, practice mode, pacing, role play, learning, notes, search.

---

## 10. Abuse, privacy and the operator

### Limits

- `DEMO_PER_IP_HOUR` new sandboxes per IP address per hour; `DEMO_MAX_SANDBOXES` live at once.
  The IP address comes from Caddy's `X-Forwarded-For` (the value Caddy adds, not one a client
  sent: configure Caddy to overwrite the header rather than append to it). Store only a salted hash.
- Request size: the existing `DATA_UPLOAD_MAX_MEMORY_SIZE` (50 MB) is far too big for the
  demo: set it from `DEMO_MAX_UPLOAD_MB` when `DEMO_MODE` is on.
- Text fields: the app's own caps apply; check the composer and Messenger refuse very long
  bodies (say 20,000 characters) in the demo.
- A bot check before Start (Cloudflare Turnstile or similar) is a **later step**, only if abuse
  shows up: it needs a third-party script and network access to its host.

### Privacy

- The start page says: made-up exercise; don't type real personal data; deleted after
  `DEMO_MAX_HOURS` hours or an hour unused; the AI is Claude, via Anthropic's API, which receives
  what is sent to it.
- Nothing typed is logged by the app (check the demo doesn't turn on any request-body logging).
  No analytics script.
- The registry keeps no IP address, only a daily-salted hash, and the row goes with the sandbox.
- No sign-up, no email address, no name asked for.

### The operator

- An ExCon login of the operator's own in the template (`APP_USERNAME` / `APP_PASSWORD` as
  `seed_simex` makes today) isn't useful (it's copied into every sandbox). Instead,
  `/demo/admin/` on the demo host, behind a separate env password (`DEMO_ADMIN_PASSWORD`,
  HTTP basic or a simple form), shows the registry: sandboxes live, in the pool, created today,
  AI calls and spend today, the template version; with buttons to expire one, expire all and
  rebuild the template. Read-only otherwise: it never opens a sandbox's content.
- `/healthz` unchanged (never touches the database).

---

## 11. The landing page

- A **Try the demo** button on `templates/ops/landing.html` (hero and the end of the page),
  linking to `DEMO_URL` (a setting on the production app, empty = no button).
- A line in the features list. Take "Try it" off the roadmap if it's there.
- The landing page stays static: no database, no context processors.

---

## 12. Screenshots from the seed: the landing page and the manual

The landing page (26 pictures in `ops/static/ops/landing/`) and the manual and guides (in
`ops/static/ops/manual/`) are screenshots of a made-up exercise, taken by hand. Every UI change
or new feature leaves some of them out of date. The demo's seed is a made-up exercise with every
screen full, so the pictures come from it instead, taken by a script.

### What it is

`manage.py screenshots` (`ops/demo/screenshots.py`), run by a developer, locally, never on the
demo instance or production:

1. Builds the seed into a fresh local database (SQLite, as the tests do; `DEMO_MODE=1`, so the
   seed's own guard is satisfied, but **without** sandboxes: one database, one exercise) with
   the frozen AI output (§4): no model call.
2. Fixes the time: rebases the seed (§3) to a fixed moment (say, Tuesday 10:40 in
   `EXERCISE_TZ`) and freezes the clock there, so "12 min ago", the simulation clock and the
   calendar's "today" are the same on every run. The scheduler doesn't run; injects stay as the
   seed left them.
3. Starts the app (`runserver` in a thread, `DEBUG=0` with static files served) and drives it with
   Playwright (preinstalled in the cloud sessions; a dev dependency locally).
4. For each shot in the list, signs in as its role (the role logins of §5, by username),
   opens its page, does its steps, waits, and saves the picture.
5. Writes WebP files over the old ones, at the size the list says.
6. Prints what changed (by a perceptual hash, so a pixel's antialiasing isn't a change), for the
   developer to look at before committing.

### The shot list: `ops/demo/shots.py`

One entry per picture, data only:

```python
Shot("inbox", role="member", path="/inbox/", size=(1000, 389), scale=2,
     out="landing/inbox.webp", hide=["#simex-clock .real"], wait="[data-row]"),
Shot("network", role="excon", path="/dashboard/network/?screen=1", size=(1000, 611), scale=2,
     out="landing/network.webp", settle=4.0),   # the force layout settles
Shot("reply", role="member", path="/inbox/", steps=[click("[data-row]:first-child"),
     click("[data-act=reply]"), type_("#compose .rte", "We'll send the assessment team…")],
     out="landing/reply.webp", clip="#thread"),
Shot("phones", out="landing/phones.webp", compose=[    # several shots side by side, in phone frames
     phone("member", "/inbox/"), phone("member", "/chat/"), phone("rp", "/inbox/rp/")]),
```

- **`role`**: one of the role logins. Members' pictures show only simulation time, as members see
  it.
- **`size` and `scale`**: the CSS viewport and the device scale (2 for the landing page's
  pictures). The output's pixel size never changes by accident, so the `width` / `height` in
  `landing.html` stay right. A test checks that each landing picture's size matches its
  `<img>` attributes.
- **`steps`**: clicks, typing, hovering, scrolling, opening a menu: enough to show a composer
  open or a drawer out. A step that finds nothing fails the run with the shot's name.
- **`clip`**: a selector to crop to; `hide`: selectors hidden first; `wait`: a selector to wait
  for; `settle`: seconds to wait for animations and layouts.
- **`theme`** (light or dark) and **`light_mode`** (SimexOS Mail's low-bandwidth mode) where a
  shot needs them.
- **`compose`**: several shots put together with Pillow (already a dependency, `web_media`):
  phones side by side in a simple frame, a page with a panel beside it. The frames are drawn in
  code, never a phone maker's artwork.

Every picture now on the landing page and in the manual gets an entry, under its current file name,
so `landing.html` and the Markdown don't change. A new feature adds a shot, and the seed data it
needs (§4).

### Making the pictures steady

The same seed and the same code must give the same pictures:

- the clock frozen (above), and the browser's too (Playwright's clock, so `Date.now()` in
  mail.js and the calendar agrees)
- random choices seeded: the seed's, the network layout's starting positions (`network.js` takes a
  seed from a `?seed=` or a `data-` attribute when set, for the screenshots only), avatar colours
  already come from `Sender.colour`
- animations and transitions off (a style injected: `*{animation:none!important;transition:none!important}`),
  the caret hidden
- fonts loaded before the shot (`document.fonts.ready`)
- the demo bar (§5) hidden: the pictures show SimexOS, not the demo
- no service worker registered, no pushes, no polling during the shot (the pages' JS checks a
  `window.SIMEX_SHOT` flag the script sets, or the poll is simply let run against a frozen database)

### Where else the pictures go

- `ops/static/ops/manual/`: the manual's and guides' pictures (`MANUAL.md`, `DESK_GUIDE.md`,
  `LEADER_GUIDE.md`, `PARTICIPANT_GUIDE.md`), by the same list.
- The landing page's `og:image` (the network picture) comes out at 1200×630 as a shot of its own.
- Later, if useful: a GIF or short video of the tour (§5), from the same steps.

### When to run it

By hand, after a UI change or a new feature: `manage.py screenshots` (all), or
`manage.py screenshots inbox network` (some). It takes a few minutes. Not in CI: the pictures are
committed files, and an image diff in every pull request would be noise. A test (on SQLite, no
browser) checks that every shot's role exists in the seed, every `out` file exists and every
landing picture's size matches its `<img>`.

### Order

The seed (§14 step 2) is all it needs: the screenshots can come before the sandboxes, the worker
and the instance, and give the seed its first real use. Build the shot list as the seed grows, and
retake the landing page's pictures from it as soon as the seed covers them.

---

## 13. Tests

The tests run on SQLite, and schemas are Postgres-only. So split:

**On SQLite, in the normal suite** (`tests/test_demo.py`), with `DEMO_MODE` set in the tests that
need it (`override_settings`), the sandbox layer stubbed (`current` set, no `search_path`):

- `demo_seed` runs on an empty database and makes what §4 lists: two teams, the role logins,
  personas with profiles, sent and scheduled injects, mail in every kind of mailbox, desk
  conversations in each state, Messenger posts, calendar events, Drive files, a site. It makes no
  model call (`ai.set_client` with a client that fails if called).
- every seed key in `ai.json` exists in the seed
- the Network has edges between each team and several personas
- the rebase moves every `DateTimeField` (a model with a new one is covered automatically: check it
  with a model the test lists) and the time Settings in `rebase.SETTINGS`; a time-like
  `conf.DEFAULTS` key missing from that list fails
- with `DEMO_MODE`: no email can be sent (`mailer` refuses); each view in `guard.py` is refused;
  the role picker signs in only the role logins; the budget refuses past each cap and keeps
  the last calls for AI personas; uploads past the cap are refused
- without `DEMO_MODE`: `/demo/` is a 404 and nothing in the app changed (the existing suite
  passing is the check)
- no `threading.Thread(` in `ops/` outside `ops/threads.py` and the scheduler
- the demo bar is in every base template (as the source link is checked today)
- `tests/test_bandwidth.py` still passes with the bar

**On Postgres** (`tests/test_demo_pg.py`, skipped unless `DATABASE_URL` is Postgres; run them before
each deploy of the demo, and in CI if there is one with a Postgres service):

- build a template, copy two sandboxes, write to one, read from the other: nothing crosses
  (mail, sessions, a cache key, a thread's query)
- a request without the cookie reaches nothing but `/demo/`
- expiring drops the schema and the row; an orphan `sbx_` schema is dropped
- the pool claim under two concurrent claims gives two different sandboxes
- a deploy with a new template version expires the old sandboxes

---

## 14. The order to build it in

Each step ends with the tests passing and something to look at.

1. **Demo mode and the guard.** `DEMO_MODE`, `COOKIE_PREFIX`, the `DEMO_*` settings, `guard.py`,
   the mailer refusing, `ops/threads.py` replacing `threading.Thread(` (worth doing on its own).
   The app with `DEMO_MODE=1` is then a locked-down single exercise. **Done** (`ops/demo/__init__.py`: `current`, `schema`,
   `use`, the `connection_created` hook; `ops/demo/guard.py`: `VIEWS` and `PATHS` refused as 404s
   by its middleware, `locked()` settings held by `conf.get` / `conf.put`, the buttons hidden by
   the context `demo_mode`; `mailer.get()` always a log mailer and `ResendMailer.send` refusing;
   `web_media.fetch` refusing; `ops/threads.py` `start` / `bound`, pools of workers queueing
   `bound` jobs; `tests/test_demo.py`). Still to do with the role logins (step 2): refusing to
   rename them.
2. **The seed.** `ops/demo/content/`, `demo_seed`, then `--with-ai` and `demo_freeze` to make
   `ai.json`. Run locally with `DEMO_MODE=1` on one database and walk every role: this is the
   demo's content, and the most work. **In progress.** Done: the story and content (`content/story.md`,
   `people.json`, `personas.json`, `injects.json` (30 injects, each team's conversation after
   it), `mail.json`, `extras.json` (Messenger, Calendar, Drive, the MECA site, the Library, the
   role play, learning)); `ops/demo/seed.py` `build()` and `manage.py demo_seed`, which play the
   story in time order on the seed's clock (`ops/demo/clock.py`: `timezone.now` and the models'
   `default=timezone.now` pointed at it), signing in as each person with a test `Client` and
   posting to the app's own endpoints (rows by hand only for the injects, the learning setup
   and the role play); `ops/demo/rebase.py` (`shift`, `to`; written ahead of step 4, the
   screenshots need it too); `ops/demo/files.py` (made-up PDFs, spreadsheets, Word files);
   `tests/test_demo_seed.py` (what the seed makes, the history's times, the visitor's unread
   mail, the Network, every role's pages render) and the rebase tests in `test_demo.py`. It
   builds in about 3 s: `DEMO_MODE=1 DATABASE_URL=sqlite:////tmp/demo.db manage.py migrate`
   then `manage.py demo_seed`. The team leaders are ExCon, never participants, so they write
   only to their team and members; the replies to personas come from members (Lukas Berg,
   Deputy Team Leader, speaks for Team A). Also done: the role logins guarded (`guard.ROLE_VIEWS`:
   People & logins refuses deleting, deactivating or moving them, with a 403 and a line; signals
   on User and Person as a backstop); `demo_seed --with-ai` and `manage.py demo_freeze`
   (`ops/demo/frozen.py`). *As built:* rather than seed keys, the frozen rows keep their ids:
   the seed is deterministic, so on an empty database every build gives every row the same id,
   and the generated documents the same bytes (`files.steady_zip`); conversation ids (random) are
   written as their first Mail's id and times move by the two builds' T0. A `fingerprint` (the
   content files, `VERSION`, each model's row count and highest id) is stored by every build and
   in `ai.json`, which is loaded only into a build with the same one: a changed story never
   gets another's readings, and `test_the_shipped_ai_json_matches_the_seed` fails until it is
   frozen again. Run `--with-ai` on a fresh database (SQLite is fine: the ids match Postgres's
   unless something rolls back mid-build, which the fingerprint would catch). **Still to do:**
   make `ai.json` (a developer, with a real key: `DEMO_MODE=1 DATABASE_URL=sqlite:////tmp/ai.db
   manage.py migrate && ... demo_seed --with-ai && ... demo_freeze`), and walk every role in a
   browser to tune the story.
2b. **The screenshots.** `manage.py screenshots` and the shot list (§12), retaking the landing
   page's and the manual's pictures from the seed.
3. **The AI limits.** `ai.under_cap(purpose)` with the per-sandbox, per-purpose and daily caps (per
   database for now), the fast persona timing, the friendly refusals. **Done** (`ops/demo/limits.py`; `ai.refused(purpose)`
   is the one check, `ai.under_cap(purpose)` its yes/no, every caller passing its `AiCall`
   purpose; `ai.call`, `tool_create` and `tool_stream` refuse past the limits in the demo
   whoever calls; the refusals' lines come from `ai.refused`). *Not done, on purpose:*
   `DEMO_TOOL_TURNS`: the loops' last rounds force an answer (`MAX_ROUNDS`), so cutting them
   would turn answers into errors; the per-purpose caps bound a loop's cost already. The daily
   cap is per database until the registry's `demo_spend` (step 4).
4. **Sandboxes.** The registry, the template build, the copy, the rebase, the middleware, the
   `connection_created` hook, cache keys, the uid in the offline copies, the cookie. The Postgres
   tests. **Done** (`ops/demo/registry.py`, `sandbox.py`, `middleware.py`;
   `manage.py demo_init`, `demo_build [--pool N]`; `demo.in_schema` for the template's build,
   `demo.cache_key` as both caches' `KEY_FUNCTION` with `DEMO_MODE`, `demo.offline_uid` in
   SimexOS Mail's, Messenger's and the Assistant's `uid`; `file_text`'s idle timer per sandbox;
   `tests/test_demo_pg.py`). The template's version also hashes the content files, so a story
   change can't go out on an old template if `VERSION` isn't bumped. Foreign keys are copied
   `NOT VALID` (230 of them; a sandbox copies in well under a second locally, the template builds
   in about 7 s). On SQLite (tests, a local demo, the screenshots) the middleware does nothing:
   `DEMO_MODE` there is one locked-down exercise. While the seed builds a template its own
   requests pass the middleware (`demo._schema` set).
5. **The worker.** `run_scheduler --demo`: ticks per active sandbox, the pool, expiry, orphans,
   deploys. **Done** (`ops/demo/worker.py`). Also the instance-wide daily AI cap
   (`limits.daily_spent` from `public.demo_spend`, every `AiCall`'s cost added by a signal, with
   the sandbox's `ai_calls` / `ai_usd`). Not yet: the web process building a sandbox when the pool
   is empty (step 6, with the start page).
6. **The way in.** `/demo/`, the role picker, the demo bar on every base, the tour, the phone
   hand-off, `/demo/admin/`. **Done** (`ops/demo/views.py`, `bar.py`, `templates/ops/demo/`,
   `static/ops/demo.css`). *As built:* the bar is a small **Demo** pill at the bottom left that
   opens a panel (a bar across the top would push SimexOS Mail's and Messenger's full-height
   layouts); its forms post to the page's own host, as each host has its own CSRF cookie. With
   the pool empty the start page copies a sandbox there and then (a second or two) rather than
   showing a waiting page. A phone gets a secret of its own beside the computer's
   (`secret_hash` holds both), so neither is signed out. The tour is ticked from Responses,
   Messages, Posts, LoginEvents, ExerciseReports and AssistantTurns since the claim (the seed's
   T0 setting, moved by the rebase). The session cookie sits on `demo.humex.org` (a mail host
   under the public host now counts as its parent, settings.py).
7. **The instance.** `deploy/demo/` (Compose, Caddyfile, `.env.example`, runbook), the droplet
   set up by the runbook, DNS for the three hosts, the deploy workflow, the API key with its spend
   limit, VAPID keys. Deploy, try it on a computer and a phone, then add the button on the
   landing page (production). **Files done** (`deploy/demo/`, `.github/workflows/demo-deploy.yml`,
   `DEMO_URL` and the landing page's Try the demo, shown only when it is set). The web
   container runs `demo_init`, never `migrate`; the worker builds the template. **Still to do,
   by hand:** the droplet, DNS, the secrets, the first deploy, trying it on a computer and a
   phone, then `DEMO_URL` on production.

### Also done, from §6, §8 and §10

- the AI personas' demo rule (`ai.DEMO_PERSONA_RULE`, added to their system prompt by `ai.system("npc")`)
- uploads: `max_upload_mb` held at `DEMO_MAX_UPLOAD_MB` (SimexOS Mail, the Drive and Messenger
  check it, and tell the browser), and every new file row refused past `DEMO_MAX_UPLOAD_MB` or
  past `DEMO_SANDBOX_MB` stored in the sandbox (`guard.check_file`, from `FileContent.save`); the
  seed's own files are about 25 KB
- what people write: 20,000 characters at most per message, draft, chat post or Assistant
  question (`guard.TEXT_VIEWS`)

### Added after it went live

- AI teammates (`ops/demo/teammates.py`): a visitor is alone in their team, so in a chat with no
  persona (the team's room, a direct chat with a teammate, a group of teammates) one of the seed's
  teammates answers, written by SimexOS AI a few seconds later (AiCall purpose `teammate`, within
  the visitor's calls; while `npc_enabled`, so never during the seed's build; their posts never
  set off another answer).
- Near-instant personas: mail answers in 6 to 18 seconds (`seed.FAST`), Messenger in 3 to 9
  (`npc.DEMO_CHAT_MINUTES`), the worker's AI loop looking every 3 seconds.

### Not done yet

- ~~2b, the screenshots~~ built (`ops/demo/shots.py`, `screenshots.py`, `manage.py screenshots
  [names] [--into DIR] [--dry]`): the seed built around Tuesday 24 November 2026, 10:40, the app
  run on it with its clock frozen there (`SIMEX_SHOT_NOW`, read by `demo.clock.freeze_from_env`
  with `DEMO_MODE` only) and the browser's too, the demo bar and animations hidden, the local
  address replaced by the app's, the scheduler's tick set to that moment; a failing shot is
  reported and the others go on. Landing pictures are taken in a 1440 px window, the manual's
  in 1280, cropped to the files' sizes. 26 of the 36 are taken; the others wait for seed content
  (`needs`: an Assistant chat, a Suggest a reply draft, a reports portal, a recorded call).
  The seed now also has what the last ten pictures need: an Assistant chat (asked and answered
  by SimexOS AI in `--with-ai`), a Suggest a reply draft on the desk, a reports portal
  (`kestrel-hub`) and a recorded meeting read by SimexOS AI; `--with-ai` runs on the seed's clock
  (T0 + 1 min), and is best run `--at` the screenshots' moment, so what SimexOS AI wrote names the
  same day as the pictures. The screenshots' server shows recordings (`guard.shooting()`); the demo
  instance never does. All 36 pictures are taken. Not yet: a seed for `network.js`'s layout.
- ~~`ai.json`~~ made (Bedrock through AWS SSO, 144 calls, about $0.60 estimated, no failure):
  204 readings (every reply, rubric suggestions, inject reviews, documents, 57 conversations'
  notes, 15 persona memories, the desk's readings, the exercise summary and the three reports);
  a fresh build loads them all and leaves SimexOS AI nothing to read of the seed.
- Trying the whole demo in a browser, on a computer and a phone.

## 15. Keeping it alive

- `CLAUDE.md` and `web/README.md` get a paragraph on the demo: the module, `DEMO_MODE`, the rule
  that a new feature with data worth showing adds some to the seed, a new model holding times is
  rebased (automatic), a new thread goes through `ops/threads.py`, a new cache goes through the
  default caches, a new way of sending outside the box is refused by the guard.
- `web/docs/MANUAL.md` doesn't need it (it's for exercises), but the README's deployment section
  should say how to run the demo instance (`deploy/demo/RUNBOOK.md`, its env, `/demo/admin/`),
  and how to retake the screenshots (`manage.py screenshots`).
- A UI change people will see: retake the pictures it touches. A new feature: a shot for it, and
  the seed data to fill it.
- The seed's `VERSION` is bumped whenever the story or `ai.json` changes.
- What's new: no entry needed (exercise users don't see the demo). The landing page's features
  list mentions it.

## 16. Open questions for the owner

1. **The demo's content in this repo.** The rule is "no exercise content in git" and the websites'
   content never here. The demo's story is made-up and generic like `practice.MESSAGES` and the
   manual's screenshots, so this plan keeps it in `ops/demo/content/`. If you'd rather it lived in
   `../undac-simex` (exported like the site bundles), the seed reads it from a file uploaded at
   build time instead.
2. **The names:** demo hosts (`demo.humex.org`, `mail.demo.humex.org`, `web.demo.humex.org`) and the
   story's country and storm. Any names you prefer?
3. **How long a sandbox lives:** this plan says an hour idle, four hours at most. Longer costs
   database space; shorter frustrates a visitor who comes back after lunch.
4. **Team B:** played entirely by the seed and AI. Should the visitor be able to be a Team B member
   too (to see that teams never cross), or is Team A enough?
5. **Spend:** `DEMO_AI_CALLS=60` per sandbox and `DEMO_AI_DAILY_USD=5` per day are first guesses.
   Measure a full tour's calls on Haiku and set them from that.
