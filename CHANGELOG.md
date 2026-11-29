# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0] - 2026-11-29

Initial public release.

### Added

- Groups with a name, an emoji and targets: AdGuard blocked services and/or
  custom domains of your own.
- Up to four allowed times per group, each a start, an end and a day list such
  as `mon,fri`; windows may cross midnight. A group is open inside its allowed
  times and blocked outside them, and a group with no allowed time is always
  open.
- Per group: block until local midnight, free time until a chosen moment, or
  pause; free time overrides the allowed times.
- One row to block, free or return every non-paused group to its schedule at
  once.
- Today tab: each group's status and when it opens or closes next, with a
  warning when AdGuard Home is unreachable or the timezone falls back to UTC.
- Phone-first kid screen: a `user` account sees only its own and shared groups,
  with their schedule and status.
- Accounts with `admin` and `user` roles, Argon2id hashes, a forced first-run
  setup, a change-password card, and `timefence passwd` for offline recovery.
- Sessions carry the account and an epoch, so disabling, deleting, demoting or
  password-changing an account revokes its cookies, and logout ends every
  session of that account.
- Sign-in protection: JSON-only login, failure limits per account+address and
  per address, a dummy hash for unknown accounts and bounded key derivation.
- Alerts (off by default) to Telegram, an ntfy topic or a webhook: a group's
  allowed time running out, AdGuard Home becoming unreachable and becoming
  reachable again. One message per closing and an hourly cap keep them quiet.
- Discover: recent query-log domains grouped by registrable domain (offline
  Public Suffix List), noise filtering, and one-tap add to a group.
- AdGuard reconciliation every 30 s and right after each action: it manages the
  blocked services it owns and one user-rule section, preserves foreign rules and
  services, and writes only when the desired state differs.
- Fail-safe stop: stopping TimeFence blocks every managed group, `timefence
  release` lifts the blocks again, and `/healthz` reports 503 when the
  reconciler has not synced recently.
- Timezone handling from `TZ`, the host's zone or a bind-mounted zone file, with
  DST-safe window edges; every printed time is 24-hour in the server's zone.
- SQLite storage with atomic, append-only migrations, one verified copy before a
  schema change, one store lock for all database access and AdGuard calls made
  outside that lock.
- Docker image (non-root, health check, multi-arch on `v*` release tags),
  systemd unit, nginx/Caddy examples, an idempotent installer and uninstaller,
  and an update script with rollback.
- CLI: `timefence run`, `timefence check`, `timefence passwd` and `timefence
  release`.
- Tests against a fake AdGuard Home, ruff, and CI with CodeQL, gitleaks and
  pip-audit.
