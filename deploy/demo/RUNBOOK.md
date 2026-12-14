# The demo instance: runbook

The public demo (web/docs/DEMO_PLAN.md) runs on one DigitalOcean droplet with Docker Compose:
Caddy, the web app, its worker and Postgres. Its data is thrown away within hours: no backups.
It is never production's app or database.

## Setting the droplet up (once, by hand)

1. A droplet: Ubuntu LTS, 2 GB (4 GB if the memory graphs say so), with a reserved IP.
2. SSH keys only (`PasswordAuthentication no` in `/etc/ssh/sshd_config`), a non-root user in the
   `docker` group, Docker Engine and the Compose plugin from Docker's apt repository.
3. Firewall (DO cloud firewall, or `ufw`): 22, 80 and 443 in, nothing else.
4. `unattended-upgrades` on, with `Automatic-Reboot "true"` and a reboot time at night.
5. Docker's log rotation in `/etc/docker/daemon.json`:
   `{"log-driver": "json-file", "log-opts": {"max-size": "10m", "max-file": "3"}}`.
6. DNS: `demo.humex.org`, `mail.demo.humex.org` and `web.demo.humex.org`, A records to the
   reserved IP.
7. `git clone` this repository into the user's home; in `deploy/demo/`, `cp .env.example .env`,
   fill in the secrets (`SECRET_KEY`: `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`;
   `POSTGRES_PASSWORD`, the same in `DATABASE_URL`; `ANTHROPIC_API_KEY`, a key of the demo's own
   with a monthly spend limit set in the Anthropic Console; `VAPID_PRIVATE_KEY`, from
   `docker compose run --rm web python manage.py vapid_keys`; `DEMO_ADMIN_PASSWORD`), `chmod 600 .env`.
8. `docker compose up -d --build`. The worker builds the template (about 10 s) and fills the pool.
9. A free uptime check on `https://demo.humex.org/healthz`; DO's disk and memory alerts.
10. A droplet snapshot, so this needn't be done again.

## Deploying

From the checkout, `git pull && cd deploy/demo && docker compose up -d --build`; or run the GitHub
Actions workflow `demo-deploy` (by hand, or a push to the `demo` branch, never `main`). A deploy
that changed the migrations or the seed builds a new template; the sandboxes of the old one end
(their visitors see "the demo was just updated" and start again).

Before deploying, run the Postgres tests locally:
`DATABASE_URL=postgres://... .venv/bin/python -m pytest -q ops/tests/test_demo_pg.py`.

## Trying it locally

Without Caddy (ports 80/443 and real certificates don't work on a laptop), the web container on
127.0.0.1:8090: `docker-compose.local.yml`. In `.env`: `PUBLIC_URL=http://demo.localhost:8090`,
`MAIL_URL=http://mail.demo.localhost:8090`, `WEB_HOSTS=web.demo.localhost` (browsers resolve
`*.localhost` to the computer itself), `AI_PROVIDER=off` unless you mean to spend, and a higher
`DEMO_PER_IP_HOUR` (every request comes from the same Docker address). Then:

    export COMPOSE_FILE=docker-compose.yml:docker-compose.local.yml
    docker compose up -d --build

The http addresses make `settings.PRODUCTION` false: DEBUG on (error pages with tracebacks), cookies
without `Secure`, static files under their plain names. Behind Caddy on https none of that holds.

## Looking at it

- `docker compose logs -f worker` (the template, the pool, expiries, the ticks), `... web`.
- `https://demo.humex.org/demo/admin/` (user anything, password `DEMO_ADMIN_PASSWORD`): sandboxes
  live and in the pool, AI calls and spending today, the template; expire one or all, rebuild the
  template. It never opens a sandbox's content.
- `docker compose exec postgres psql -U simex -c "select state, count(*) from public.demo_sandbox group by 1"`.

## When something is wrong

- **The disk fills:** `docker system df`; `docker image prune -a` (old images); Postgres:
  expire all sandboxes from /demo/admin/ (each is a schema), then `VACUUM FULL` if needed.
- **The demo says it's full:** raise `DEMO_MAX_SANDBOXES` in `.env` if memory allows, then
  `docker compose up -d`.
- **The AI is resting:** the day's `DEMO_AI_DAILY_USD` is spent. It comes back at midnight
  (exercise timezone); raise it in `.env` to give more.
- **A bad template:** /demo/admin/ → Rebuild the template, or `docker compose exec worker python
  manage.py demo_build`.
- **Start from nothing:** `docker compose down -v` (deletes the database volume), then `up -d`.
