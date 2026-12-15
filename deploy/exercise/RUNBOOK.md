# An exercise on a droplet of its own: runbook

For a short-lived run (a course, a refresher) that should not share production's app or database
(ops.humex.org on App Platform). One droplet, Docker Compose: Caddy, the app's web and scheduler,
Postgres, and a backup job. Email is off (`MAILER=log`, Settings → Delivery channel: in-app);
files are kept in the database (`BLOB_STORE=db`), so one database dump is the whole exercise.

The first one is **br26**, the Belgium refresher (December 2026):

| | |
|---|---|
| Droplet | `simex-br26`, fra1, 2 vCPU / 4 GB, reserved IP `209.38.187.109`, firewall `simex-br26` (22, 80, 443) |
| ExCon | https://ops.br26.humex.org (`br26.humex.org` redirects there) |
| SimexOS Mail, Messenger, Assistant | https://mail.br26.humex.org |
| Scenario websites | https://web.br26.humex.org |
| Backups | Spaces bucket `simex-br26`, `backups/br26-*.dump`, every 4 hours |
| Deploys | push to the `br26` branch (`.github/workflows/br26-deploy.yml`) |

## Setting one up

1. A droplet (Ubuntu LTS, 4 GB, monitoring on, tagged), a reserved IP, a DO cloud firewall with
   22, 80 and 443 in.
2. As root: swap (2 GB), Docker Engine and the Compose plugin from Docker's apt repository,
   Docker's log rotation (`/etc/docker/daemon.json`), a user `simex` in the `docker` group with
   root's SSH keys, `PasswordAuthentication no`, `unattended-upgrades` with automatic reboots at
   night (02:30 UTC). The script used for br26 is the demo's (deploy/demo/RUNBOOK.md) with these.
3. DNS: A records for the four hosts in `.env` (`OPS_HOST`, `MAIL_HOST`, `WEB_HOST`,
   `REDIRECT_HOST`) to the reserved IP.
4. Copy the code to `/home/simex/simex-ops` (`git ls-files -z | rsync -az --from0 --files-from=- ./
   simex@<IP>:/home/simex/simex-ops/`); in `deploy/exercise/`, `cp .env.example .env`, set the
   hosts, `COOKIE_PREFIX` (its own: production's cookies on humex.org reach every subdomain),
   `EXERCISE_TZ`, and the secrets (`SECRET_KEY`, `APP_PASSWORD`, `POSTGRES_PASSWORD` and the same
   in `DATABASE_URL`; `VAPID_PRIVATE_KEY` from `docker compose run --rm --no-deps web python
   manage.py vapid_keys`), `chmod 600 .env`. Keep a copy of the secrets off the droplet
   (br26's: `~/.simex-br26-secrets.env` on Josh's machine).
5. `docker compose up -d --build`. web migrates and makes the ExCon login (`APP_USERNAME` /
   `APP_PASSWORD`); the worker starts after it. Caddy gets the certificates.
6. Settings → Delivery channel: in-app (or `manage.py shell -c "from ops import conf;
   conf.put('channel_mode', 'inapp')"`).
7. Backups (below), the deploy workflow's secrets (below), an uptime check on
   `https://<OPS_HOST>/healthz?db=1`.

## Backups

`backup.py` (the `backup` service, profile `backup`) streams `pg_dump --format=custom` straight to
the bucket, nothing written on the droplet, and keeps the newest `BACKUP_KEEP` (120). Its key is a
Spaces key with readwrite on that bucket only (`doctl spaces keys create simex-br26-backup
--grants 'bucket=simex-br26;permission=readwrite'`), in `.env` as `BACKUP_KEY` / `BACKUP_SECRET`.
Cron, as simex (`crontab -e`):

    0 */4 * * * cd /home/simex/simex-ops/deploy/exercise && docker compose run --rm -T backup >> /home/simex/backup.log 2>&1

By hand: `docker compose run --rm -T backup`. Settings → Download backup (the app's own JSON) and
Settings → Database dump still work as on production.

Restoring a dump (stop the app first so nothing writes):

    docker compose stop web worker
    docker compose exec -T postgres pg_restore -U simex -d simex --clean --if-exists --no-owner < br26-....dump
    docker compose up -d

## Deploying

Push to `br26` (the refresher's work merged there): the workflow runs the whole test suite, copies
the checkout over SSH (rsync; the droplet's `.env` is kept), `docker compose up -d --build`, and
waits for `/healthz?db=1`. Its secrets: `BR26_SSH_KEY` (a deploy key of its own, in simex's
`~/.ssh/authorized_keys`), `BR26_HOST`, `BR26_USER`, `BR26_KNOWN_HOSTS`.

By hand, from a checkout:

    git ls-files -z | rsync -az --from0 --files-from=- ./ simex@209.38.187.109:/home/simex/simex-ops/
    ssh simex@209.38.187.109 'cd simex-ops/deploy/exercise && docker compose up -d --build'

## Looking at it

- `docker compose logs -f web`, `... worker`; `docker compose ps`.
- `free -m`, `df -h /`, DO's graphs (set memory and disk alerts).
- `tail /home/simex/backup.log`; the bucket's `backups/` folder.

## After the run

Download the last backup (and Settings → Download backup), run the debrief from it locally
(`web/docs/DEBRIEF.md`), then destroy the droplet, release the reserved IP, delete the firewall,
the DNS records, the deploy key's secrets, the backup key and, once the debrief is done, the bucket.
