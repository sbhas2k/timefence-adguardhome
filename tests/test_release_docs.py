"""Public release text must match the code it describes.

Several things rot quietly: the changelog grows a second heading for the same
version, a doc keeps naming the backup file of an older schema, a `git checkout`
drops the `v` that release tags carry, and a Docker recipe execs into a service
it has just stopped. Each is checked against the real database module or against
the real text, never against a copy of what the text should say.
"""

from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo

from timefence import db

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "CHANGELOG.md"
PUBLIC_DOCS = [ROOT / "README.md", CHANGELOG, *sorted((ROOT / "docs").glob("*.md"))]

HEADING = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>\S+))?", re.MULTILINE)
BACKUP_NAME = re.compile(r"pre-v(\d+)\.bak")
STALE_SCHEMA = re.compile(r"schema v(\d+)")

# the changelog sections for releases older than 1.0.0 describe history
HISTORICAL = re.compile(r"^0\.")

# a paragraph may name an older schema when it is plainly talking about the past
PAST_BUILD = ("before 2026-11-28", "0.3.x", "0.3.0")

GIT_CHECKOUT = re.compile(r"git checkout (?P<ref>[^\s`'\"]+)")
DOCKER_COMMAND = re.compile(r"docker compose (?P<action>stop|down|start|restart|up|exec|run)\b")
STOPS_CONTAINER = {"stop", "down"}
STARTS_CONTAINER = {"start", "restart", "up"}
# prose that warns about the trap mentions the command without recommending it
KNOWN_TO_FAIL = ("cannot", "can not", "does not work", "doesn't work", "would fail")
SECTION = re.compile(r"(?m)^#{1,6} ")
HOST_MOUNT = re.compile(r'-v "\$PWD/(?P<file>[^:"]+):')


def changelog_entries() -> list[dict]:
    """Every `## [version]` heading with the text that follows it."""
    text = CHANGELOG.read_text(encoding="utf-8")
    matches = list(HEADING.finditer(text))
    entries = []
    for index, match in enumerate(matches):
        stop = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        entries.append(
            {
                "version": match.group("version"),
                "date": match.group("date"),
                "body": text[match.end() : stop],
            }
        )
    return entries


def current_doc_texts() -> list[tuple[str, str]]:
    """The public text a reader sees today: docs, README, and current changelog entries."""
    texts = [
        (path.name, path.read_text(encoding="utf-8")) for path in PUBLIC_DOCS if path != CHANGELOG
    ]
    for entry in changelog_entries():
        if HISTORICAL.match(entry["version"]):
            continue
        texts.append((f"CHANGELOG.md [{entry['version']}]", entry["body"]))
    return texts


def migrated_backup_names(tmp_path) -> tuple[str, list[str]]:
    """Migrate a real v3 database to the current schema and list the copies written."""
    path = tmp_path / "timefence.db"
    old = db.connect(path)
    try:
        assert db.migrate(old, ZoneInfo("UTC"), target=3) == 3
    finally:
        old.close()
    current = db.connect(path)
    try:
        assert db.migrate(current, ZoneInfo("UTC")) == db.SCHEMA_VERSION
    finally:
        current.close()
    return path.name, sorted(copy.name for copy in tmp_path.glob("*.bak"))


def test_the_changelog_has_one_entry_per_version_and_an_open_unreleased_section():
    entries = changelog_entries()
    versions = [entry["version"] for entry in entries]
    assert versions, "no version headings found"
    assert len(versions) == len(set(versions)), f"duplicate version heading: {versions}"
    assert versions[0] == "Unreleased", versions[:2]
    assert entries[0]["body"].strip() == "", "the Unreleased section must start empty"
    # the first public release is one section, dated the day it was published
    assert versions[1] == "1.0.0", versions[:3]
    assert entries[1]["date"] == "2026-11-28", entries[1]["date"]


def test_the_docs_name_the_backup_file_the_migration_really_writes(tmp_path):
    database, backups = migrated_backup_names(tmp_path)
    assert backups == [f"{database}.pre-v{db.SCHEMA_VERSION}.bak"], backups
    documented = {
        f"pre-v{match}.bak"
        for _, text in current_doc_texts()
        for match in BACKUP_NAME.findall(text)
    }
    assert documented, "no public doc names a backup file"
    assert documented == {f"pre-v{db.SCHEMA_VERSION}.bak"}, sorted(documented)


def public_doc_texts() -> list[tuple[str, str]]:
    """Every public doc as written, changelog entries included."""
    return [(path.name, path.read_text(encoding="utf-8")) for path in PUBLIC_DOCS]


def exec_while_stopped(text: str) -> list[str]:
    """`docker compose exec` steps that follow a stop with nothing to start it again.

    The stopped state carries across blank lines inside one section (a step, then
    its code block) and resets at a heading and on start/up. `run` is a throwaway
    container and is fine on a stopped service, which is why it is the documented
    way to touch one. A mention that says the command cannot reach a stopped
    service is an explanation, not a step.
    """
    problems = []
    bounds = []
    previous = 0
    for heading in SECTION.finditer(text):
        bounds.append((previous, heading.start()))
        previous = heading.start()
    bounds.append((previous, len(text)))
    for begin, end in bounds:
        section = text[begin:end]
        stopped = False
        for command in DOCKER_COMMAND.finditer(section):
            action = command.group("action")
            if action in STOPS_CONTAINER:
                stopped = True
            elif action in STARTS_CONTAINER:
                stopped = False
            elif action == "exec" and stopped and not _warns_against(section, command):
                first_line = section.strip().splitlines()[0] if section.strip() else ""
                problems.append(first_line[:60])
                break
    return problems


def _warns_against(body: str, command: re.Match) -> bool:
    """True when the sentence around `command` says it does not work here."""
    window = body[max(0, command.start() - 120) : command.end() + 120].lower()
    return any(phrase in window for phrase in KNOWN_TO_FAIL)


def test_public_docs_check_out_version_tags_with_a_v_prefix():
    """The release tags carry a `v` (v1.0.0); image tags and versions do not."""
    wrong = [
        (name, ref)
        for name, text in public_doc_texts()
        for ref in GIT_CHECKOUT.findall(text)
        if ref[:1].isdigit()
    ]
    assert not wrong, wrong


def test_no_docker_recipe_execs_into_a_service_it_has_just_stopped():
    problems = {
        name: found for name, text in public_doc_texts() if (found := exec_while_stopped(text))
    }
    assert not problems, problems


def test_no_current_doc_presents_an_older_schema_as_the_upgrade_target():
    """An older `schema vN` may only appear in a paragraph about the past."""
    stale = []
    for name, text in current_doc_texts():
        for paragraph in re.split(r"\n\s*\n", text):
            past = any(marker in paragraph for marker in PAST_BUILD)
            for found in STALE_SCHEMA.findall(paragraph):
                if int(found) != db.SCHEMA_VERSION and not past:
                    stale.append((name, f"schema v{found}"))
    assert not stale, stale


def test_the_exec_check_carries_the_stopped_state_to_the_next_step_and_block():
    """A stop in one step, an exec two blocks later: still the same procedure."""
    stop_then_exec = (
        "1. Stop it (`docker compose stop timefence`).\n"
        "\n"
        "2. Then clean up:\n"
        "\n"
        "```bash\n"
        "docker compose exec timefence rm -f /data/timefence.db-wal\n"
        "```\n"
    )
    assert exec_while_stopped(stop_then_exec)
    # a heading begins a new procedure: the stop above it does not count
    later = (
        "## One\n\ndocker compose stop timefence\n\n## Two\n\ndocker compose exec timefence ls\n"
    )
    assert not exec_while_stopped(later)
    # and so does starting the service again
    started = stop_then_exec.replace(
        "2. Then", "2. Start it (`docker compose start timefence`), then"
    )
    assert not exec_while_stopped(started)
    # an explanation of the trap is not a step
    explained = "`docker compose stop timefence`, and `docker compose exec` cannot reach it.\n"
    assert not exec_while_stopped(explained)


def test_the_rollback_says_0_3_0_reads_only_a_v3_database():
    """0.3.0 is schema v3 and refuses anything newer, so v4 is not readable."""
    text = (ROOT / "docs" / "upgrading.md").read_text(encoding="utf-8")
    rollback = text[text.index("### Rollback") : text.index("## Upgrading within 1.x")]
    assert "v3/v4" not in rollback, "0.3.0 cannot read a v4 database"
    assert "schema v3" in rollback.replace("**", "")
    assert "refuse" in rollback


def test_the_docker_restore_puts_the_session_secret_back_before_starting():
    """The app reads the secret once at startup, so it must precede the start."""
    text = (ROOT / "docs" / "backup-restore.md").read_text(encoding="utf-8")
    restore = text[text.index("## Restore") : text.index("## Locked out")]
    assert "restore-secret" in restore, "no Docker secret restore to order"
    assert restore.index("restore-secret") < restore.index("docker compose start timefence")


def test_every_host_file_a_docker_recipe_mounts_is_one_the_docs_tell_you_to_make():
    """Mounting a file nobody created makes Docker create a directory there."""
    missing = [
        (name, match.group("file"))
        for name, text in public_doc_texts()
        for match in HOST_MOUNT.finditer(text)
        if f"./{match.group('file')}" not in text
    ]
    assert not missing, missing


def test_every_docker_run_that_mounts_a_host_file_checks_it_exists():
    """A missing host path would be created as a directory and mounted empty."""
    unguarded = []
    for name, text in public_doc_texts():
        for run in re.finditer(r"docker compose run\b", text):
            block_start = text.rfind("\n\n", 0, run.start()) + 1
            block_end = text.find("\n\n", run.end())
            block = text[block_start : block_end if block_end != -1 else len(text)]
            command = block[run.start() - block_start :]
            if not HOST_MOUNT.search(command):
                continue
            if "test -f" not in block[: run.start() - block_start].splitlines()[-1]:
                unguarded.append((name, block.splitlines()[-1].strip()[:60]))
    assert not unguarded, unguarded
