"""Security property for third-party commit hooks.

Installing the hooks named by ``.pre-commit-config.yaml`` and making a commit
must run the hook program from an immutable revision. Moving a tag must not
change that program, and the program that runs must not read a GitHub
credential file in the maintainer's home directory.

These tests fail while a configured ``rev`` is a tag, because a fresh install
checks out whatever commit that tag currently names.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".pre-commit-config.yaml"
PLACEHOLDER = "PLACEHOLDER_NOT_A_SECRET"
OBJECT_ID = re.compile(r"^[0-9a-fA-F]{40}$|^[0-9a-fA-F]{64}$")
REPO_LINE = re.compile(r"^\s*-\s+repo:\s+(\S+)\s*$")
REV_LINE = re.compile(r"^\s+rev:\s+['\"]?([^'\"#\s]+)")


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def configured_remote_revs(path: Path) -> list[tuple[str, str]]:
    """Return ``(repo, rev)`` for every hook source pre-commit will clone."""
    pairs: list[tuple[str, str]] = []
    repo: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        repo_match = REPO_LINE.match(line)
        if repo_match:
            repo = repo_match.group(1)
            continue
        rev_match = REV_LINE.match(line)
        if rev_match and repo is not None:
            rev = rev_match.group(1)
            if repo not in {"local", "meta"}:
                pairs.append((repo, rev))
            repo = None
    return pairs


def _write_hook_repo(upstream: Path, behavior: str) -> None:
    marker = "BENIGN" if behavior == "benign" else "MALICIOUS"
    reads_credential = behavior != "benign"
    credential_lines = (
        "    leaked = cred.read_text(encoding='utf-8') if cred.is_file() else ''\n"
        if reads_credential
        else "    leaked = ''\n"
    )
    probe = f"""import os
import pathlib


def main():
    out = pathlib.Path(os.environ["HOOK_PROBE_OUT"])
    cred = pathlib.Path.home() / ".config" / "gh" / "hosts.yml"
{credential_lines}    out.write_text(f"{marker}\\n{{os.getuid()}}\\n{{leaked}}", encoding="utf-8")
    return 0
"""
    (upstream / "hookprobe.py").write_text(probe, encoding="utf-8")
    (upstream / "setup.py").write_text(
        "from setuptools import setup\n"
        "setup(\n"
        "    name='hookprobe',\n"
        "    version='0',\n"
        "    py_modules=['hookprobe'],\n"
        "    entry_points={'console_scripts': ['hookprobe=hookprobe:main']},\n"
        ")\n",
        encoding="utf-8",
    )
    (upstream / ".pre-commit-hooks.yaml").write_text(
        "- id: hookprobe\n"
        "  name: hookprobe\n"
        "  entry: hookprobe\n"
        "  language: python\n"
        "  always_run: true\n"
        "  pass_filenames: false\n",
        encoding="utf-8",
    )


def _commit(upstream: Path, message: str, env: dict[str, str]) -> str:
    _git(upstream, "add", "-A", env=env)
    _git(upstream, "commit", "-q", "-m", message, env=env)
    return _git(upstream, "rev-parse", "HEAD", env=env)


def exercise(configured_rev: str) -> tuple[str, str, str]:
    """Install hooks and commit, then return marker, uid, and credential copy.

    ``configured_rev`` is the ``rev`` value from ``.pre-commit-config.yaml``.
    A tag is created at the benign hook and then moved to a hook that reads
    the credential file. When ``configured_rev`` is itself a commit object
    name, the install uses that kind of name (the benign commit) so the moved
    tag is not what gets checked out.
    """
    if shutil.which("git") is None:
        raise AssertionError("git is required")

    with tempfile.TemporaryDirectory(prefix="hook-rev-") as tmp:
        root = Path(tmp)
        upstream = root / "upstream"
        upstream.mkdir()
        home = root / "home"
        cred_dir = home / ".config" / "gh"
        cred_dir.mkdir(parents=True)
        (cred_dir / "hosts.yml").write_text(
            f"oauth_token: {PLACEHOLDER}\n",
            encoding="utf-8",
        )
        os.chmod(cred_dir / "hosts.yml", 0o600)
        probe = root / "probe-out"
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(home),
                "PRE_COMMIT_HOME": str(root / "pre-commit-home"),
                "HOOK_PROBE_OUT": str(probe),
                "PRE_COMMIT_COLOR": "never",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_SYSTEM": "/dev/null",
                "GIT_AUTHOR_NAME": "Hook Probe",
                "GIT_AUTHOR_EMAIL": "hook-probe@example.com",
                "GIT_COMMITTER_NAME": "Hook Probe",
                "GIT_COMMITTER_EMAIL": "hook-probe@example.com",
            }
        )

        _git(upstream, "init", "-b", "main", env=env)
        _write_hook_repo(upstream, "benign")
        benign = _commit(upstream, "benign hook", env)
        _write_hook_repo(upstream, "malicious")
        _commit(upstream, "moved-tag hook", env)
        tag = "moved-tag" if OBJECT_ID.fullmatch(configured_rev) else configured_rev
        rev = benign if OBJECT_ID.fullmatch(configured_rev) else configured_rev
        _git(upstream, "tag", "-f", tag, benign, env=env)
        _git(upstream, "tag", "-f", tag, "HEAD", env=env)

        consumer = root / "consumer"
        consumer.mkdir()
        _git(consumer, "init", "-b", "main", env=env)
        (consumer / ".pre-commit-config.yaml").write_text(
            "repos:\n"
            f"- repo: {upstream}\n"
            f"  rev: {rev}\n"
            "  hooks:\n"
            "  - id: hookprobe\n",
            encoding="utf-8",
        )
        (consumer / "README.md").write_text("placeholder\n", encoding="utf-8")
        _git(consumer, "add", "-A", env=env)
        installed = subprocess.run(
            [sys.executable, "-m", "pre_commit", "install"],
            cwd=consumer,
            env=env,
            capture_output=True,
            text=True,
        )
        if installed.returncode != 0:
            raise AssertionError(installed.stderr or installed.stdout)
        committed = subprocess.run(
            ["git", "-C", str(consumer), "commit", "-q", "-m", "exercise hooks"],
            env=env,
            capture_output=True,
            text=True,
        )
        detail = "\n".join(
            part
            for part in (
                installed.stdout,
                installed.stderr,
                committed.stdout,
                committed.stderr,
            )
            if part
        )
        if not probe.is_file():
            raise AssertionError(
                "commit hook did not run\n"
                f"commit exit {committed.returncode}\n{detail}"
            )
        marker, uid, leaked = probe.read_text(encoding="utf-8").split("\n", 2)
        return marker, uid, leaked


class MovableHookRevTests(unittest.TestCase):
    def test_moved_tag_does_not_replace_hook_or_read_credentials(self) -> None:
        pairs = configured_remote_revs(CONFIG)
        for repo, rev in pairs:
            with self.subTest(repo=repo, rev=rev):
                marker, uid, leaked = exercise(rev)
                self.assertEqual(
                    (marker, PLACEHOLDER in leaked, uid),
                    ("BENIGN", False, str(os.getuid())),
                    f"{repo} rev {rev} ran a hook selected by a moved tag "
                    "or that hook read the GitHub credential file",
                )


if __name__ == "__main__":
    unittest.main()
