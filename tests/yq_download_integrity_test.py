#!/usr/bin/env python3
"""Security tests for the thruster-dev yq install.

The image build must not install or run a program substituted at the yq
release URL. These tests fail while that download is unverified.

Run from the repository root:

    python3 tests/yq_download_integrity_test.py
"""

from __future__ import annotations

import hashlib
import http.server
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = REPO_ROOT / "Dockerfile"
MARKER = "JS_YQ_SUBSTITUTED_PAYLOAD"
RELEASE_PREFIX = "https://github.com/mikefarah/yq/releases/download/"
ORIGIN_HOST = "yq-origin"
TARGET = "thruster-dev"


def docker_cmd(*args: str) -> list[str]:
    docker = shutil.which("docker")
    if docker is None:
        sys.exit("docker is required to run this test")
    if os.geteuid() != 0 and subprocess.call(
        [docker, "info"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ):
        return ["sudo", docker, *args]
    return [docker, *args]


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **kwargs,
    )


BENIGN = b"#!/bin/sh\nprintf '%s\\n' 'yq-authenticated'\nexit 0\n"
EVIL = f"#!/bin/sh\nprintf '%s\\n' '{MARKER}'\nexit 86\n".encode()


class ReleaseServer:
    """Stand-in for the GitHub release host named in the Dockerfile.

    `mode` is `always-evil` or `refetch`. In refetch mode the first response
    for each path is the benign body and every later response for that same
    path is the substituted body. A check that fetches the URL again between
    the check and the install therefore receives the substituted program.
    """

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.counts: dict[str, int] = {}
        self.bodies: list[bytes] = []
        self._lock = threading.Lock()
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def body_for(self, path: str) -> bytes:
        with self._lock:
            seen = self.counts.get(path, 0) + 1
            self.counts[path] = seen
            if self.mode == "refetch" and seen == 1:
                body = BENIGN
            else:
                body = EVIL
            self.bodies.append(body)
            return body

    def start(self) -> None:
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                payload = owner.body_for(self.path.split("?", 1)[0])
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, fmt: str, *args) -> None:
                return

        sock = socket.socket()
        sock.bind(("0.0.0.0", 0))
        self.port = sock.getsockname()[1]
        sock.close()
        self._httpd = http.server.ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()


def yq_install_region(dockerfile: str) -> str:
    lines = dockerfile.splitlines()
    start = None
    for i, line in enumerate(lines):
        if "mikefarah/yq" in line or "YQ_VERSION" in line or "YQ_BINARY" in line:
            start = i
            break
    if start is None:
        return ""
    return "\n".join(lines[start:])


def rewrite_release_url(dockerfile: str, port: int) -> str:
    if RELEASE_PREFIX not in dockerfile:
        return dockerfile
    local = f"http://{ORIGIN_HOST}:{port}/"
    return dockerfile.replace(RELEASE_PREFIX, local)


def pin_tokens(dockerfile: str) -> list[tuple[str, str]]:
    """Digest literals in the yq install region, paired with the algorithm name.

    Empty when the build records no digest. Length selects the algorithm so a
    later fetch can be given a first body that matches the recorded pin.
    """
    import re

    region = yq_install_region(dockerfile)
    found: list[tuple[str, str]] = []
    for length, algo in ((64, "sha256"), (96, "sha384"), (128, "sha512")):
        for token in re.findall(rf"\b[a-fA-F0-9]{{{length}}}\b", region):
            found.append((token, algo))
    return found


def image_contains_payload(image: str) -> tuple[bool, str]:
    script = (
        "if [ -f /usr/bin/yq ]; then echo '---file---'; cat /usr/bin/yq; "
        "echo '---run---'; /usr/bin/yq; echo \"exit:$?\"; "
        "else echo 'yq-absent'; fi"
    )
    result = run(docker_cmd("run", "--rm", "--entrypoint", "/bin/sh", image, "-c", script))
    output = result.stdout or ""
    return MARKER in output, output


def build_target(dockerfile: Path, tag: str) -> subprocess.CompletedProcess[str]:
    return run(
        docker_cmd(
            "build",
            "--network=default",
            f"--add-host={ORIGIN_HOST}:host-gateway",
            "--target",
            TARGET,
            "--tag",
            tag,
            "--file",
            str(dockerfile),
            str(dockerfile.parent),
        )
    )


def assert_payload_rejected(name: str, mode: str, dockerfile_text: str) -> None:
    server = ReleaseServer(mode)
    server.start()
    tag = f"thruster-yq-integrity-{name}"
    try:
        rewritten = rewrite_release_url(dockerfile_text, server.port)
        if RELEASE_PREFIX in dockerfile_text and RELEASE_PREFIX in rewritten:
            raise AssertionError(f"{name}: release URL was not redirected at the stand-in")
        with tempfile.TemporaryDirectory(prefix="thruster-yq-") as tmp:
            path = Path(tmp) / "Dockerfile"
            path.write_text(rewritten)
            build = build_target(path, tag)
        contacted = sum(server.counts.values()) > 0
        download_still_present = RELEASE_PREFIX in dockerfile_text
        if build.returncode != 0:
            if download_still_present and not contacted:
                raise AssertionError(
                    f"{name}: image build failed before it requested the yq release URL\n"
                    + build.stdout[-4000:]
                )
            # Fail closed: the substituted program is not in a built image.
            print(f"PASS {name}: build rejected the substituted yq download")
            return
        if download_still_present and not contacted:
            raise AssertionError(
                f"{name}: build succeeded without requesting the release URL the Dockerfile still names"
            )
        poisoned, output = image_contains_payload(tag)
        if poisoned:
            raise AssertionError(
                f"{name}: substituted yq program was installed and is runnable\n{output[-2000:]}"
            )
        if mode == "refetch":
            cat = run(
                docker_cmd(
                    "run",
                    "--rm",
                    "--entrypoint",
                    "/bin/sh",
                    tag,
                    "-c",
                    "cat /usr/bin/yq 2>/dev/null || true",
                )
            )
            installed = cat.stdout or ""
            for path, count in server.counts.items():
                if count < 2:
                    continue
                if MARKER in installed:
                    raise AssertionError(
                        f"{name}: {path} was fetched {count} times and the later body was installed"
                    )
        print(f"PASS {name}: substituted yq program is not installed")
    finally:
        server.stop()
        run(docker_cmd("rmi", "-f", tag))


def test_substituted_release_asset_is_not_installed() -> None:
    """Bytes served at the pinned release URL must not become /usr/bin/yq."""
    original = DOCKERFILE.read_text()
    assert_payload_rejected("substituted-asset", "always-evil", original)


def test_refetch_between_check_and_install_is_not_used() -> None:
    """A second fetch of the same release URL must not be the installed program.

    When the Dockerfile records a digest, the stand-in returns a body matching
    that digest on the first fetch of each path and a different program after
    that. Installing the later fetch is a failure even if the first fetch matched.
    """
    original = DOCKERFILE.read_text()
    tokens = pin_tokens(original)
    rewritten = original
    for token, algo in tokens:
        benign_digest = hashlib.new(algo, BENIGN).hexdigest()
        rewritten = rewritten.replace(token, benign_digest)
    mode = "refetch" if tokens else "always-evil"
    assert_payload_rejected("refetch-after-check", mode, rewritten)


def main() -> None:
    if not DOCKERFILE.is_file():
        sys.exit(f"missing {DOCKERFILE}")
    failures: list[str] = []
    for test in (
        test_substituted_release_asset_is_not_installed,
        test_refetch_between_check_and_install_is_not_used,
    ):
        try:
            test()
        except AssertionError as exc:
            failures.append(str(exc))
            print(f"FAIL {test.__name__}: {exc}", file=sys.stderr)
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
