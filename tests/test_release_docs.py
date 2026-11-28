"""Public release text must match the code it describes.

TimeFence is published as its first release, 1.0.0, with no earlier history: the
public text has to read as one release and must never describe an older one.
These checks tie that text to the schema code, to the workflow that publishes the
image, and to the recipes a reader has to be able to run unchanged.
"""

from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo

from timefence import db
from timefence.reconciler import LEGACY_MARKERS

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "CHANGELOG.md"
README = ROOT / "README.md"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"

# local-only planning files (docs/DESIGN.md, docs/DEVIATIONS.md) never ship
PUBLIC_DOCS = [
    README,
    CHANGELOG,
    ROOT / "SECURITY.md",
    ROOT / "CONTRIBUTING.md",
    *sorted(
        path
        for path in (ROOT / "docs").glob("*.md")
        if path.name not in {"DESIGN.md", "DEVIATIONS.md"}
    ),
]
# everything a reader can see, including the shipped configuration and UI strings
PUBLIC_TEXT = [
    *PUBLIC_DOCS,
    ROOT / "docker-compose.yml",
    ROOT / ".env.example",
    *sorted(path for path in (ROOT / "deploy").glob("*") if path.is_file()),
    ROOT / "src" / "timefence" / "i18n.py",
]

HEADING = re.compile(r"^## \[(?P<version>[^\]]+)\](?: - (?P<date>\S+))?", re.MULTILINE)
NUMBERED_BACKUP = re.compile(r"pre-v\d+\.bak")
GENERIC_BACKUP = "timefence.db.pre-v<schema>.bak"
GIT_CHECKOUT = re.compile(r"git checkout (?P<ref>[^\s`'\"]+)")
DOCKER_COMMAND = re.compile(r"docker compose (?P<action>stop|down|start|restart|up|exec|run)\b")
STOPS_CONTAINER = {"stop", "down"}
STARTS_CONTAINER = {"start", "restart", "up"}
# prose that warns about the trap mentions the command without recommending it
KNOWN_TO_FAIL = ("cannot", "can not", "does not work", "doesn't work", "would fail")
SECTION = re.compile(r"(?m)^#{1,6} ")
HOST_MOUNT = re.compile(r'-v "\$PWD/(?P<file>[^:"]+):')
FENCE = re.compile(r"```[^\n]*\n(?P<code>.*?)```", re.S)
QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"")
PLACEHOLDER = re.compile(r"<[A-Za-z_][^<>\n]*>")

# paths only root may read/write; a plain `test -f` on them fails for a sudo user
PROTECTED_PREFIXES = ("/var/lib/timefence", "/root")
PATH_TEST = re.compile(
    r"(?P<sudo>\bsudo\s+)?test\s+-[fde]\s+(?P<path>\"[^\"]+\"|'[^']+'|[^\s;|&]+)"
)

# The owner approved this README section verbatim. It describes how the project
# was built and names the tools used, so the release-history scan skips it and
# nothing else.
APPROVED_SECTION = "## How this was built"

# Anything that would tell a reader about a release before 1.0.0.
HISTORY = {
    "an earlier version": re.compile(r"(?<![\d.])0\.[1-5](?:\.\d+|\.x)?(?![\d.])"),
    "a pre-release build": re.compile(r"pre-?release", re.IGNORECASE),
    "a dated past": re.compile(r"before 2026-11-28"),
    "the minutes budget": re.compile(r"minutes budget", re.IGNORECASE),
    "the shared PIN": re.compile(r"shared PIN", re.IGNORECASE),
    "a removal note": re.compile(r"\b(?:was|were) removed in\b", re.IGNORECASE),
    "an older schema": re.compile(r"schema v[1-6]\b"),
    "the previous app": re.compile(r"screentime", re.IGNORECASE),
    "the old importer": re.compile(r"migrate_legacy"),
}

# a claim that contradicts .github/workflows/release.yml
NO_PUBLISHED_IMAGE = re.compile(
    r"no image (?:is|has been) published|nothing is published to a registry", re.IGNORECASE
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def public_texts() -> list[tuple[str, str]]:
    """Every public file as written."""
    return [(str(path.relative_to(ROOT)), read(path)) for path in PUBLIC_TEXT]


def without_approved_section(text: str) -> str:
    """The README without the owner-approved build section."""
    start = text.find(APPROVED_SECTION)
    if start == -1:
        return text
    end = text.find("\n## ", start + len(APPROVED_SECTION))
    return text[:start] + (text[end:] if end != -1 else "")


def changelog_entries() -> list[dict]:
    """Every `## [version]` heading with the text that follows it."""
    text = read(CHANGELOG)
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
    """True when the sentence around `command` says it really does not work here."""
    window = body[max(0, command.start() - 120) : command.end() + 120].lower()
    return any(phrase in window for phrase in KNOWN_TO_FAIL)


# --------------------------------------------------------------- the release


def test_the_changelog_has_an_open_unreleased_section_and_one_initial_release():
    entries = changelog_entries()
    assert [entry["version"] for entry in entries] == ["Unreleased", "1.0.0"], entries
    assert entries[0]["body"].strip() == "", "the Unreleased section must start empty"
    assert entries[1]["date"] == "2026-11-28", entries[1]["date"]
    assert "Initial public release." in entries[1]["body"]


def test_the_initial_release_lists_only_what_the_product_does():
    body = changelog_entries()[1]["body"]
    assert body.count("\n### ") == 1, "one list only"
    assert "### Added" in body
    for other in ("Breaking", "Changed", "Fixed", "Removed", "Deprecated", "Security"):
        assert f"### {other}" not in body, other


def test_no_public_text_refers_to_an_earlier_release():
    hits = []
    for name, text in public_texts():
        if name == "README.md":
            text = without_approved_section(text)
        for label, pattern in HISTORY.items():
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                hits.append((name, line, label, match.group(0)))
    assert not hits, hits


def test_the_approved_build_section_is_present_and_is_the_only_exemption():
    text = read(README)
    assert APPROVED_SECTION in text
    assert "agentic-engineering-blueprint" in text
    # the one place a past build may be mentioned, and the scan skips only it
    assert re.search(r"pre-?release", text, re.IGNORECASE)
    assert not re.search(r"pre-?release", without_approved_section(text), re.IGNORECASE)


def test_the_old_app_importer_is_gone():
    assert not (ROOT / "scripts" / "migrate_legacy.py").exists()
    assert not (ROOT / "tests" / "test_migrate_legacy.py").exists()


def test_the_docs_name_the_backup_file_the_migration_really_writes(tmp_path):
    database, backups = migrated_backup_names(tmp_path)
    assert backups == [f"{database}.pre-v{db.SCHEMA_VERSION}.bak"], backups
    for doc in ("docs/upgrading.md", "docs/backup-restore.md"):
        assert GENERIC_BACKUP in read(ROOT / doc), f"{doc} lost the generic copy name"


def test_no_command_pins_a_backup_number():
    """A copy written by a later upgrade carries that release's schema, not today's.

    A pinned number in a command either misses the file or restores a leftover.
    Commands must take the name from a variable, empty as written.
    """
    pinned = [
        (name, found)
        for name, text in public_texts()
        for block in FENCE.finditer(text)
        for found in NUMBERED_BACKUP.findall(block.group("code"))
    ]
    assert not pinned, pinned
    # the rule has teeth: a pinned name inside a command is caught
    assert NUMBERED_BACKUP.search("install -m 600 /data/timefence.db.pre-v7.bak /data/timefence.db")


def test_no_public_text_names_an_older_schema_as_current():
    stale = [
        (name, found)
        for name, text in public_texts()
        for found in re.findall(r"schema v(\d+)", text)
        if int(found) != db.SCHEMA_VERSION
    ]
    assert not stale, stale


def test_the_docs_describe_a_table_a_fresh_database_really_has(tmp_path):
    path = tmp_path / "timefence.db"
    conn = db.connect(path)
    try:
        db.migrate(conn, ZoneInfo("UTC"))
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        conn.close()
    assert "sessions" in tables
    assert "**sessions**" in read(ROOT / "docs" / "how-it-works.md")


def test_no_public_text_denies_the_image_the_release_job_publishes():
    workflow = read(RELEASE_WORKFLOW)
    assert "ghcr.io" in workflow and "build-push-action" in workflow
    denials = [
        (name, match.group(0))
        for name, text in public_texts()
        for match in NO_PUBLISHED_IMAGE.finditer(text)
    ]
    assert not denials, denials


# --------------------------------------------------------------- the recipes


def test_public_docs_check_out_version_tags_with_a_v_prefix():
    """The release tags carry a `v` (v1.0.0); image tags and versions do not."""
    refs = [(name, ref) for name, text in public_texts() for ref in GIT_CHECKOUT.findall(text)]
    assert refs, "no public doc shows a git checkout, so there is nothing to check"
    wrong = [(name, ref) for name, ref in refs if ref[:1].isdigit()]
    assert not wrong, wrong


def test_no_docker_recipe_execs_into_a_service_it_has_just_stopped():
    problems = {name: found for name, text in public_texts() if (found := exec_while_stopped(text))}
    assert not problems, problems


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


def test_the_docker_restore_puts_the_session_secret_back_before_starting():
    """The app reads the secret once at startup, so it must precede the start."""
    text = read(ROOT / "docs" / "backup-restore.md")
    restore = text[text.index("## Restore") : text.index("## Locked out")]
    assert "restore-secret" in restore, "no Docker secret restore to order"
    assert restore.index("restore-secret") < restore.index("docker compose start timefence")


def test_every_host_file_a_docker_recipe_mounts_is_one_the_docs_tell_you_to_make():
    """Mounting a file nobody created makes Docker create a directory there."""
    mounts = [
        (name, match.group("file"), text)
        for name, text in public_texts()
        for match in HOST_MOUNT.finditer(text)
    ]
    assert mounts, "no public doc mounts a host file, so there is nothing to check"
    missing = [(name, file) for name, file, text in mounts if f"./{file}" not in text]
    assert not missing, missing


def test_every_docker_run_that_mounts_a_host_file_checks_it_exists():
    """A missing host path would be created as a directory and mounted empty."""
    unguarded = []
    checked = 0
    for name, text in public_texts():
        for run in re.finditer(r"docker compose run\b", text):
            block_start = text.rfind("\n\n", 0, run.start()) + 1
            block_end = text.find("\n\n", run.end())
            block = text[block_start : block_end if block_end != -1 else len(text)]
            command = block[run.start() - block_start :]
            if not HOST_MOUNT.search(command):
                continue
            checked += 1
            if "test -f" not in block[: run.start() - block_start].splitlines()[-1]:
                unguarded.append((name, block.splitlines()[-1].strip()[:60]))
    assert checked, "no guarded mount to check"
    assert not unguarded, unguarded


def test_no_command_block_holds_a_bare_angle_bracket_placeholder():
    """`<tag>` in a shell line is a redirect; placeholders belong in comments."""
    offenders = []
    for name, text in public_texts():
        for block in FENCE.finditer(text):
            for line in block.group("code").splitlines():
                if PLACEHOLDER.search(QUOTED.sub("", line)):
                    offenders.append((name, line.strip()[:60]))
    assert not offenders, offenders
    # the rule has teeth
    assert PLACEHOLDER.search("git checkout <release-tag>")


def test_the_rollback_restores_only_when_the_schema_changed_and_never_guesses():
    """Restoring without a schema change throws away everything since the copy."""
    text = read(ROOT / "docs" / "upgrading.md")
    rollback = text[text.index("## Rollback") : text.index("## Version compatibility")]
    assert re.search(r"did not change the (?:database )?schema", rollback)
    # the automatic copy is chosen by a variable that is empty as written
    assert re.search(r"(?m)^\s*COPY=\s*$", rollback), "the copy name must start empty"
    # ... and the block does nothing while the variable is still empty
    assert "test -f" in rollback and "$COPY" in rollback
    # an automatic copy is only used when this upgrade wrote it
    assert "modification time" in rollback


def test_how_it_works_names_every_rule_section_the_reconciler_drops():
    """The doc says every other rule line survives, so it must name what does not."""
    assert LEGACY_MARKERS, "no marker to document"
    text = read(ROOT / "docs" / "how-it-works.md")
    missing = [marker for marker in LEGACY_MARKERS if f"# {marker}:begin" not in text]
    assert not missing, missing


def unsudoed_protected_tests(text: str) -> list[str]:
    """`test -f /root/...` fails for the invoking user even if the next command has sudo.

    The data directory is 0700 for the service user and /root is root-only, so a
    guard without sudo is silently false and nothing is restored.
    """
    problems = []
    for block in FENCE.finditer(text):
        for line in block.group("code").splitlines():
            for match in PATH_TEST.finditer(line):
                path = match.group("path").strip("\"'")
                if not path.startswith(PROTECTED_PREFIXES) or match.group("sudo"):
                    continue
                problems.append(line.strip()[:70])
    return problems


def test_a_test_on_a_root_only_path_runs_under_sudo():
    problems = {
        name: found for name, text in public_texts() if (found := unsudoed_protected_tests(text))
    }
    assert not problems, problems

    # the rule has teeth: the unsudoed form is caught, the sudoed one is not
    def fenced(*lines: str) -> str:
        return "```bash\n" + "\n".join(lines) + "\n```\n"

    assert unsudoed_protected_tests(fenced('test -f "/root/timefence-pre-upgrade.db" && echo ok'))
    assert unsudoed_protected_tests(fenced('test -f "/var/lib/timefence/$COPY" && echo ok'))
    assert not unsudoed_protected_tests(fenced('sudo test -f "/root/x.db" && echo ok'))
    assert not unsudoed_protected_tests(
        fenced('test -f "$PWD/timefence-pre-upgrade.db" && echo ok')
    )
    assert not unsudoed_protected_tests(fenced('if test -f "/data/$COPY"; then echo ok; fi'))


def test_the_upgrade_guide_keeps_the_heading_the_vm_guide_links_to():
    heading = "## Manual update from a git checkout (no registry, no CI)"
    assert heading in read(ROOT / "docs" / "upgrading.md")
    anchor = "upgrading.md#manual-update-from-a-git-checkout-no-registry-no-ci"
    assert anchor in read(ROOT / "docs" / "vm-deploy.md")
