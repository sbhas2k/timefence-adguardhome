# Backup and restore

Everything TimeFence knows is in one SQLite file plus two small files.

| file | contents |
|---|---|
| `/var/lib/timefence/timefence.db` | groups, allowed times, settings, events, hashed credentials |
| `/var/lib/timefence/session-secret` | signing key for session cookies |
| `/etc/timefence/timefence.env` | configuration (mode 600; contains the AdGuard password if inline) |

The data directory is mode 0700, the database and secret 0600. Keep backups at
the same mode: they contain password hashes and, once alerts are configured, the
ntfy topic/token and the webhook URL in plain text.

When a release changes the database schema, the upgrade first writes one verified
copy next to the database, named `timefence.db.pre-v<schema>.bak` (the number is
the schema it reaches). A fresh install writes none. Those files are full copies
of the database: treat them like the database itself, and delete them once you
are happy with the upgrade.

## Backup

SQLite's online backup API writes a consistent copy while TimeFence keeps
running, WAL included. The service user writes the copy into its own data
directory first (it cannot write to `/root`), and root takes it away:

```bash
# 1. A consistent copy, written by the service user into the data directory.
sudo -u timefence python3 - <<'PY'
import sqlite3

source = sqlite3.connect("/var/lib/timefence/timefence.db")
copy = sqlite3.connect("/var/lib/timefence/backup.db")
source.backup(copy)
copy.close()
source.close()
PY

# 2. Pack the copy with the secret and the configuration, then remove the copy.
sudo tar czf "/root/timefence-backup-$(date +%F).tar.gz" \
  -C /var/lib/timefence backup.db session-secret \
  -C /etc/timefence timefence.env
sudo rm -f /var/lib/timefence/backup.db
```

Docker:

```bash
docker compose exec timefence python -c "import sqlite3; s=sqlite3.connect('/data/timefence.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d); d.close(); s.close()"
docker compose cp timefence:/data/backup.db ./timefence-backup.db
docker compose cp timefence:/data/session-secret ./timefence-session-secret  # optional
docker compose exec timefence rm -f /data/backup.db
```

Restoring `session-secret` keeps everybody signed in; skip it to sign everyone
out (for example after losing the secret). Either way, a disabled, deleted,
demoted or password-changed account's cookies stop working as soon as the app
sees them, because the database records what each cookie was issued for. Signing
out in the UI also ends every session of that account, so a cookie copied from
the browser stops working too.

## Restore

```bash
# 1. Stop the service: a clean stop blocks every managed group in AdGuard.
sudo systemctl stop timefence

# 2. Unpack the files you saved into a scratch directory.
sudo mkdir -p /tmp/timefence-restore
sudo tar xzf /root/timefence-backup-YYYY-MM-DD.tar.gz -C /tmp/timefence-restore

# 3. Put the database back, drop stale write-ahead files, fix owner and mode.
sudo install -o timefence -g timefence -m 600 \
  /tmp/timefence-restore/backup.db /var/lib/timefence/timefence.db
sudo rm -f /var/lib/timefence/timefence.db-wal /var/lib/timefence/timefence.db-shm
sudo install -o timefence -g timefence -m 600 \
  /tmp/timefence-restore/session-secret /var/lib/timefence/session-secret   # optional
sudo rm -rf /tmp/timefence-restore

# 4. Start it again.
sudo systemctl start timefence
```

Docker, in this order. Stop the service, restore the database, put
`session-secret` back (optional: skip it to sign everybody out — the app reads the
secret once at startup, so it has to be in place before the start), then start:

```bash
docker compose stop timefence

test -f "$PWD/timefence-backup.db" && docker compose run --rm --no-deps --user root \
  -v "$PWD/timefence-backup.db:/restore.db:ro" --entrypoint sh timefence -c \
  'install -o timefence -g timefence -m 600 /restore.db /data/timefence.db && rm -f /data/timefence.db-wal /data/timefence.db-shm'

# optional: keep everybody signed in (skip this to sign everyone out)
test -f "$PWD/timefence-session-secret" && docker compose run --rm --no-deps --user root \
  -v "$PWD/timefence-session-secret:/restore-secret:ro" --entrypoint sh timefence -c \
  'install -o timefence -g timefence -m 600 /restore-secret /data/session-secret'

docker compose start timefence
```

`docker compose exec` cannot reach a stopped service, and `docker compose cp` gives
you no control over the owner and mode of the file it writes, which is why the
throwaway container sets both. The `test -f` guard stops the line when the host file
is missing, instead of letting Docker create an empty directory at that path.

Old `-wal` and `-shm` files must go: SQLite would otherwise replay them over the
restored file.

On startup TimeFence applies the restored state and blocks every group whose
status is not permitted, so a restore never leaves a group allowed by accident
(but a clean stop of the *current* process had already blocked everything, so
expect the groups to re-block right after the next reconcile).

## Locked out of the admin account

```bash
sudo -u timefence env DATA_DIR=/var/lib/timefence \
  /opt/timefence/venv/bin/python -m timefence passwd --role admin
```

It prompts twice (input hidden), validates the rules against the account's
stored role (an admin password needs at least 10 characters and may not be
`admin`; a `user` password needs at least 8), refuses a `--role` that does not
match the stored role, and writes a fresh Argon2id hash into the database. It
also signs that account out everywhere. Use `--username NAME --role user` for
another account. If sign-in is being refused because of the login lockout,
`sudo systemctl restart timefence` resets it (it is in-memory).

The command needs stdin: on a terminal it hides both prompts with `getpass`;
when stdin is piped (`printf '%s\n' "$NEW" "$NEW" | ... timefence passwd`), it
reads the two lines instead, which is what makes it usable from a script and on
Windows without a console.

## AdGuard Home side

TimeFence only owns its `# timefence:begin … # timefence:end` user-rule section
and the blocked services belonging to its groups. Backing up
`/opt/AdGuardHome/AdGuardHome.yaml` covers that.
