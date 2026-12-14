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

Automatic: the GitHub Actions workflow `demo-deploy` (`.github/workflows/demo-deploy.yml`) runs
on every push to the `demo` branch, or to `main` once the demo's code is there, that changes
`web/` or `deploy/demo/`; or by hand (Actions → demo-deploy → Run workflow, any branch). It runs
the demo's tests, copies the checkout to `/home/simex/simex-ops` over SSH (rsync; the droplet's
`.env` is kept), runs `docker compose up -d --build`, and checks `/healthz` and `/demo/`.
Its repository secrets: `DEMO_SSH_KEY` (a deploy key of its own, in simex's
`~/.ssh/authorized_keys`; remove that line there to revoke it), `DEMO_HOST`, `DEMO_USER`,
`DEMO_KNOWN_HOSTS`.

By hand, from a checkout:

    git ls-files -z | rsync -az --from0 --files-from=- ./ simex@<reserved IP>:/home/simex/simex-ops/
    ssh simex@<reserved IP> 'cd simex-ops/deploy/demo && docker compose up -d --build'

A deploy that changed the migrations, the seed or its content builds a new template; the
sandboxes of the old one end (their visitors see "the demo was just updated" and start again).

Before deploying by hand, run the Postgres tests locally:
`DATABASE_URL=postgres://... .venv/bin/python -m pytest -q ops/tests/test_demo_pg.py`.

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
