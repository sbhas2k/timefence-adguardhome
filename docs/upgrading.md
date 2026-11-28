# Upgrading

TimeFence 1.0.0 is the first release, so there is no older database to bring
along: everything here is about moving from 1.0.0 (or a later 1.0.x) to the next
release. Check that release's entry in the [changelog](../CHANGELOG.md) first; if
it says nothing about the database schema, the upgrade only replaces the code.

## Take a backup first

The upgrade writes its own verified copy when a release changes the schema, but
take one yourself as well. Script install:

```bash
sudo -u timefence python3 - <<'PY'
import sqlite3

source = sqlite3.connect("/var/lib/timefence/timefence.db")
copy = sqlite3.connect("/var/lib/timefence/backup.db")
source.backup(copy)
copy.close()
source.close()
PY
sudo install -o root -g root -m 600 /var/lib/timefence/backup.db /root/timefence-pre-upgrade.db
sudo rm -f /var/lib/timefence/backup.db
```

Docker: the same copy, written inside the container and taken out to
`./timefence-pre-upgrade.db`. The service is still up at this point, so `docker
compose exec` works:

```bash
docker compose exec timefence python -c "import sqlite3; s=sqlite3.connect('/data/timefence.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d); d.close(); s.close()"
docker compose cp timefence:/data/backup.db ./timefence-pre-upgrade.db
docker compose exec timefence rm -f /data/backup.db
```

The whole set of files, including `session-secret`, is under
[backup-restore.md](backup-restore.md). The copies contain the database, so they
contain password hashes and any alert secrets: keep them at mode 0600 like the
database itself.

## What the upgrade does to the database

Migrations are append-only, atomic and applied on start; an interrupted upgrade
rolls back and the next start retries. When a release changes the schema, the
upgrade first writes one verified copy next to the database, named after the new
schema version: `timefence.db.pre-v<schema>.bak`. A fresh install runs the same
migrations on an empty file and writes no copy. `TIMEFENCE_SKIP_MIGRATION_BACKUP=1`
skips the copy, which is not recommended. A database from a newer schema than
the running build is refused instead of being touched, which is why the copy
matters.

## Script install

`v1.0.1` below is an example: use the tag of the release you are moving to.
Release tags carry a `v` (`v1.0.1`); image tags and versions do not (`1.0.1`).

```bash
cd timefence-adguardhome
git fetch --tags
git checkout v1.0.1                          # example: the release tag you want
sudo ./install.sh                            # idempotent, keeps config and data
sudo journalctl -u timefence -n 50 --no-pager
```

`install.sh` reinstalls the package into the existing venv from
`requirements.lock` (hash-checked) and keeps `/etc/timefence/timefence.env`
(mode 600). It never touches the database; the schema change, if the release has
one, is applied by the built-in migration on start.

## Manual update from a git checkout (no registry, no CI)

If TimeFence runs from a git checkout on the same host, `deploy/update.sh` does the
whole update. It pulls (fast-forward only), builds `timefence:<version>` from the
checkout, points the compose file at that tag, restarts, and waits for `/healthz`.
Nothing is fetched from a registry.

```bash
cd timefence-adguardhome
sudo -E ./deploy/update.sh                  # pull, build, restart, health-check
sudo -E ./deploy/update.sh --rollback 1.0.0 # back to a tag you built earlier
```

It reads these environment variables (all optional):

| variable | default | meaning |
|---|---|---|
| `COMPOSE_FILE` | `docker-compose.yml` in the checkout | the compose file that runs TimeFence; its `image:` line must read `timefence:<tag>` |
| `BASE_PATH` | `/` | your `BASE_PATH` (for example `/timer`), used to build the health URL |
| `LISTEN_PORT` | `8099` | the port TimeFence listens on |
| `HEALTH_URL` | derived from the two above | override the full URL if a proxy is in the way |

`--rollback` takes the tag the script built earlier (`1.0.0` for this release),
not a `v`-prefixed git tag. Take a database copy first (the recipe above); the
script does not. If `git pull --ff-only` refuses because the local history has
diverged from the remote's, nothing is changed and the script stops.

## Docker (image from a registry)

```bash
docker compose pull timefence
docker compose up -d timefence
docker compose logs -f timefence
```

The image is published to `ghcr.io` on every `v*` release tag: published
today are `1.0.0`, `1.0` and `latest`, and a later release adds its own
numbers. Pin a version (or a digest) for controlled upgrades; `:latest` moves
with every release. The shipped compose file builds from the
checkout instead (`image: timefence:local`), so `docker compose pull` alone does
not upgrade that install: use `git pull` and
`docker compose build && docker compose up -d`, or `deploy/update.sh`.

The image has no `/etc/localtime` of its own, so a read-only mount of the host's
file is what lets it follow the host timezone.

## Rollback

If the release you moved to did not change the database schema (its changelog
entry does not say it did), do not restore any database: the running one holds
everything since the copy, and restoring would throw that away. Just put the
previous release back and start it (step 3).

If the schema did change, restore the copy from before the upgrade first.

1. Stop the new version (`sudo systemctl stop timefence` or
   `docker compose stop timefence`).
2. Restore the database and drop stale write-ahead files.

   Use an automatic copy only if this upgrade wrote it: its name carries the new
   schema number and its modification time is from just before the upgrade. A
   `.bak` with a different number is a leftover from an earlier upgrade and
   holds older data — restore your own pre-upgrade copy instead.

   Script install: set `COPY` to the file name (for example
   `timefence.db.pre-v8.bak`, the schema that release reaches). The data
   directory is readable only by its service user, so the check needs sudo as
   well. Left as written, the block restores nothing and says so:

   ```bash
   COPY=
   if [ -z "$COPY" ]; then
     echo "nothing restored: set COPY to the copy the upgrade wrote (look in /var/lib/timefence)" >&2
   elif ! sudo test -f "/var/lib/timefence/$COPY"; then
     echo "nothing restored: no file named '$COPY' in /var/lib/timefence" >&2
   elif sudo install -o timefence -g timefence -m 600 \
       "/var/lib/timefence/$COPY" /var/lib/timefence/timefence.db; then
     sudo rm -f /var/lib/timefence/timefence.db-wal /var/lib/timefence/timefence.db-shm
   else
     echo "restore of '$COPY' failed; check the error above" >&2
     false
   fi
   ```

   Docker: the service is stopped, so `docker compose exec` cannot reach it, and
   `docker compose cp` gives you no control over the owner and mode of the file
   it writes, so the app (uid 10001) may not be able to open it. The file is
   inside the volume, so the check runs in a throwaway container that sets owner
   and mode as well:

   ```bash
   COPY=
   test -n "$COPY" && docker compose run --rm --no-deps -e COPY="$COPY" --user root \
     --entrypoint sh timefence -c 'if test -f "/data/$COPY"; then install -o timefence -g timefence -m 600 "/data/$COPY" /data/timefence.db && rm -f /data/timefence.db-wal /data/timefence.db-shm; else echo "no copy named $COPY in /data; nothing restored" >&2; fi'
   ```

   Your own copy comes from the host (mount it read-only, with a guard so a
   missing file stops the line instead of becoming an empty directory):

   ```bash
   test -f "$PWD/timefence-pre-upgrade.db" && docker compose run --rm --no-deps \
     --user root -v "$PWD/timefence-pre-upgrade.db:/restore.db:ro" --entrypoint sh \
     timefence -c 'install -o timefence -g timefence -m 600 /restore.db /data/timefence.db && rm -f /data/timefence.db-wal /data/timefence.db-shm'
   ```

   Script install, your own copy (`/root` is root-only, so the check needs sudo
   here too, and a missing file says so):

   ```bash
   if ! sudo test -f /root/timefence-pre-upgrade.db; then
     echo "nothing restored: /root/timefence-pre-upgrade.db does not exist" >&2
   elif sudo install -o timefence -g timefence -m 600 \
       /root/timefence-pre-upgrade.db /var/lib/timefence/timefence.db; then
     sudo rm -f /var/lib/timefence/timefence.db-wal /var/lib/timefence/timefence.db-shm
   else
     echo "restore of /root/timefence-pre-upgrade.db failed; check the error above" >&2
     false
   fi
   ```

3. Run the release you had before and start it:

   - Script install: `git checkout v1.0.0` (the tag you were on), `sudo
     ./install.sh`, then `sudo systemctl start timefence`.
   - Docker from a registry: set the service's `image:` back to the tag you were
     on and run `docker compose up -d timefence`; Compose fetches it because it is
     not in the local store. **Never roll back to `latest`**: it moves with every
     release, so it would run the new version again and upgrade the restored
     database once more.
   - Docker built from the checkout: `sudo -E ./deploy/update.sh --rollback 1.0.0`
     switches to the tag you built before, restarts and waits for `/healthz`.

A database from a newer schema is refused on start instead of being silently
corrupted. A rollback that restores a copy loses everything after that copy: the
edits and accounts created since.

## Version compatibility

| TimeFence | AdGuard Home | Python |
|---|---|---|
| 1.0.x | 0.107.x (control API v1) | 3.12 or newer |

Newer AdGuard Home releases speak the same control API, so 0.107.x is a floor,
not a ceiling; check the changelog of a major AdGuard Home release before
upgrading it blindly.
