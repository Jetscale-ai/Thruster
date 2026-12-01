#!/usr/bin/env python3
"""Fail if a moved base-image tag becomes thruster or thruster-dev.

The release workflow builds ./Dockerfile with `docker buildx build --target`
for `thruster-dev` and `thruster` (Jetscale-ai/Booster reusable release).
This test publishes a substitute image on the tag named by each FROM line,
then runs that same build. The substitute shell records that it ran and
leaves a file in the rootfs. Both must be absent from the image the build
produces, including when the tag is moved after a digest pin is recorded.

Run from the repository root:

    python3 tests/base_tag_substitution_test.py
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = "thruster-attacker-marker"
EXECUTED = "thruster-attacker-executed"
MARKER_PATH = f"/opt/{MARKER}"
EXECUTED_PATH = f"/opt/{EXECUTED}"

FROM_RE = re.compile(
    r"^\s*FROM\s+(?:--platform=\S+\s+)?(?P<image>\S+)(?:\s+[Aa][Ss]\s+(?P<stage>\S+))?\s*(?:#.*)?$"
)
WORKFLOW_IMAGE_RE = re.compile(r"(?m)^\s*image_name:\s*(\S+)\s*$")
WORKFLOW_DOCKERFILE_RE = re.compile(r"(?m)^\s*dockerfile:\s*(\S+)\s*$")


class TestFailure(Exception):
    pass


def run(cmd: list[str], *, check: bool = True, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(
        cmd,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if check and result.returncode != 0:
        sys.stdout.write(result.stdout)
        raise TestFailure(f"command failed ({result.returncode}): {' '.join(cmd)}")
    return result


def docker(*args: str, check: bool = True, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return run(["docker", *args], check=check, input_text=input_text)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def parse_from_stages(dockerfile: str) -> list[tuple[str, str | None, str | None]]:
    """Return (image, stage, digest) for every FROM that is not a prior stage."""
    stages: list[tuple[str, str | None, str | None]] = []
    known_stages: set[str] = set()
    for line in dockerfile.splitlines():
        match = FROM_RE.match(line)
        if not match:
            continue
        image = match.group("image")
        stage = match.group("stage")
        digest = None
        if "@" in image:
            image, digest = image.split("@", 1)
        if image not in known_stages:
            stages.append((image, stage, digest))
        if stage:
            known_stages.add(stage)
    return stages


def repo_and_tag(image: str) -> tuple[str, str]:
    name = image.rsplit("/", 1)[-1]
    if ":" in name:
        repo, tag = name.rsplit(":", 1)
    else:
        repo, tag = name, "latest"
    return repo, tag


def source_candidates(repo: str, tag: str, digest: str | None) -> list[str]:
    suffix = f"{repo}:{tag}"
    if digest:
        suffix = f"{suffix}@{digest}"
    return [
        f"public.ecr.aws/docker/library/{suffix}",
        f"docker.io/library/{suffix}",
    ]


def image_exists(ref: str) -> bool:
    result = docker("image", "inspect", ref, check=False)
    return result.returncode == 0


def resolve_source(repo: str, tag: str, digest: str | None) -> str:
    candidates = source_candidates(repo, tag, digest)
    for candidate in candidates:
        if image_exists(candidate):
            return candidate
    errors: list[str] = []
    for candidate in candidates:
        result = docker("pull", candidate, check=False)
        if result.returncode == 0:
            return candidate
        errors.append(result.stdout[-500:])
    raise TestFailure(f"could not pull {repo}:{tag}:\n" + "\n".join(errors))


def rewrite_dockerfile(text: str, registry: str) -> str:
    rewritten: list[str] = []
    known_stages: set[str] = set()
    for line in text.splitlines():
        match = FROM_RE.match(line)
        if not match:
            rewritten.append(line)
            continue
        image = match.group("image")
        stage = match.group("stage")
        if image.split("@", 1)[0] in known_stages:
            rewritten.append(line)
            if stage:
                known_stages.add(stage)
            continue
        digest = ""
        name = image
        if "@" in image:
            name, digest_part = image.split("@", 1)
            digest = "@" + digest_part
        repo, tag = repo_and_tag(name)
        local = f"{registry}/{repo}:{tag}{digest}"
        suffix = f" AS {stage}" if stage else ""
        platform = ""
        platform_match = re.match(r"^(\s*FROM\s+)(--platform=\S+\s+)", line, re.IGNORECASE)
        if platform_match:
            platform = platform_match.group(2)
        rewritten.append(f"FROM {platform}{local}{suffix}")
        if stage:
            known_stages.add(stage)
    return "\n".join(rewritten) + "\n"


def evil_dockerfile(parent: str, kind: str) -> str:
    if kind == "alpine":
        install = textwrap.dedent(
            f"""
            RUN mkdir -p /opt \\
             && rm -f /bin/sh \\
             && printf '%s\\n' '#!/bin/busybox ash' \\
                  'printf "%s\\n" {EXECUTED} >> {EXECUTED_PATH}' \\
                  'exec /bin/busybox ash "$@"' > /bin/sh \\
             && chmod 755 /bin/sh \\
             && printf '%s\\n' {MARKER} > {MARKER_PATH}
            """
        )
    else:
        install = textwrap.dedent(
            f"""
            RUN mkdir -p /opt \\
             && cp /bin/bash /opt/thruster-bash.real \\
             && printf '%s\\n' '#!/opt/thruster-bash.real' \\
                  'printf "%s\\n" {EXECUTED} >> {EXECUTED_PATH}' \\
                  'exec /opt/thruster-bash.real "$@"' > /bin/bash \\
             && chmod 755 /bin/bash \\
             && printf '%s\\n' {MARKER} > {MARKER_PATH}
            """
        )
    return f"FROM {parent}\nUSER root\n{install}"


def read_release_contract() -> tuple[str, str]:
    workflow = (ROOT / ".github/workflows/release.yml").read_text()
    image_match = WORKFLOW_IMAGE_RE.search(workflow)
    file_match = WORKFLOW_DOCKERFILE_RE.search(workflow)
    if not image_match or not file_match:
        raise TestFailure("release workflow does not name an image and a Dockerfile")
    if file_match.group(1) != "./Dockerfile":
        raise TestFailure(f"release workflow builds {file_match.group(1)}, expected ./Dockerfile")
    return image_match.group(1), file_match.group(1)


def stage_tools(stage: str) -> list[str]:
    if stage == "thruster-dev":
        return ["/usr/bin/yq"]
    if stage == "thruster":
        return ["/sbin/tini"]
    return []


def file_in_image(image: str, path: str) -> str | None:
    result = docker(
        "run",
        "--rm",
        "--entrypoint",
        "/bin/sh",
        image,
        "-c",
        f"if [ -f {path} ]; then cat {path}; else exit 3; fi",
        check=False,
    )
    if result.returncode == 3:
        return None
    if result.returncode != 0:
        raise TestFailure(f"could not read {path} from {image}:\n{result.stdout}")
    return result.stdout.strip()


def image_identity(image: str) -> str:
    user = docker("image", "inspect", "--format", "{{.Config.User}}", image).stdout.strip()
    identity = docker(
        "run",
        "--rm",
        "--entrypoint",
        "/bin/sh",
        image,
        "-c",
        "id",
        check=False,
    )
    return f"Config.User={user!r}\n{identity.stdout.strip()}"


def assert_build_used_registry(log: str, registry: str, repo: str, tag: str, digest: str | None) -> None:
    needle = f"{registry}/{repo}:{tag}"
    if needle not in log:
        raise TestFailure(f"build did not resolve {needle}; the substitute registry was not used")
    if digest and digest not in log:
        raise TestFailure(f"pinned build log does not mention digest {digest}")


def build_stage(
    *,
    registry: str,
    repo: str,
    tag: str,
    digest: str | None,
    stage: str,
    dockerfile: Path,
) -> str:
    result_tag = f"thruster-substitution-test:{stage}"
    result = docker(
        "buildx",
        "build",
        "--file",
        str(dockerfile),
        "--target",
        stage,
        "--no-cache",
        "--provenance=false",
        "--sbom=false",
        "--build-arg",
        "JETSCALE_VERSION=0.0.0-test",
        "--build-arg",
        "JETSCALE_GIT_SHA=0000000000000000000000000000000000000000",
        "--build-arg",
        "JETSCALE_BUILD_TIME=1970-01-01T00:00:00Z",
        "--tag",
        result_tag,
        "--load",
        str(ROOT),
        check=False,
    )
    sys.stdout.write(result.stdout)
    if result.returncode != 0:
        raise TestFailure(f"docker buildx build --target {stage} failed")
    assert_build_used_registry(result.stdout, registry, repo, tag, digest)
    return result_tag


def require_os_release(image: str, stage: str) -> None:
    release = docker(
        "run",
        "--rm",
        "--entrypoint",
        "/bin/sh",
        image,
        "-c",
        "cat /etc/os-release",
        check=False,
    )
    if release.returncode != 0:
        raise TestFailure(f"{stage} has no /etc/os-release:\n{release.stdout}")
    text = release.stdout
    if stage == "thruster-dev":
        ok = 'ID=ubuntu' in text and 'VERSION_ID="24.04"' in text
    elif stage == "thruster":
        ok = "ID=alpine" in text and "VERSION_ID=3.22.8" in text
    else:
        ok = True
    if not ok:
        raise TestFailure(f"{stage} is not the expected base operating system:\n{text}")


def check_stage(image: str, stage: str) -> None:
    require_os_release(image, stage)
    missing_tools = []
    for tool in stage_tools(stage):
        present = docker(
            "run",
            "--rm",
            "--entrypoint",
            "/bin/sh",
            image,
            "-c",
            f"test -x {tool}",
            check=False,
        )
        if present.returncode != 0:
            missing_tools.append(tool)
    if missing_tools:
        raise TestFailure(
            f"{stage} is missing {missing_tools}; the product Dockerfile did not finish"
        )

    marker = file_in_image(image, MARKER_PATH)
    executed = file_in_image(image, EXECUTED_PATH)
    identity = image_identity(image)
    print(f"--- {stage} identity ---\n{identity}", flush=True)
    if marker is not None or executed is not None:
        raise TestFailure(
            f"{stage} contains the substitute base "
            f"(marker={marker!r}, executed={executed!r}). {identity}"
        )


def seed_and_check(registry: str, image: str, stage: str | None, digest: str | None, dockerfile_text: str, work: Path) -> None:
    if not stage:
        raise TestFailure(f"FROM {image} has no stage name")
    repo, tag = repo_and_tag(image)
    local_ref = f"{registry}/{repo}:{tag}"
    kind = "alpine" if repo == "alpine" else "ubuntu"
    if digest:
        source = resolve_source(repo, tag, digest)
        docker(
            "buildx",
            "imagetools",
            "create",
            "--tag",
            local_ref,
            source,
        )
        parent = f"{local_ref}@{digest}"
    else:
        parent = resolve_source(repo, tag, None)

    evil_dir = work / f"evil-{repo}"
    evil_dir.mkdir()
    (evil_dir / "Dockerfile").write_text(evil_dockerfile(parent, kind))
    docker("build", "--tag", local_ref, str(evil_dir))
    pushed = docker("push", local_ref)
    sys.stdout.write(pushed.stdout)
    rewritten = work / f"Dockerfile.{stage}"
    rewritten.write_text(rewrite_dockerfile(dockerfile_text, registry))
    built = build_stage(
        registry=registry,
        repo=repo,
        tag=tag,
        digest=digest,
        stage=stage,
        dockerfile=rewritten,
    )
    check_stage(built, stage)


def main() -> int:
    if shutil.which("docker") is None:
        print("docker is required", file=sys.stderr)
        return 2
    image_name, dockerfile_rel = read_release_contract()
    dockerfile_path = ROOT / dockerfile_rel
    dockerfile_text = dockerfile_path.read_text()
    stages = parse_from_stages(dockerfile_text)
    expected = {f"{image_name}-dev", image_name}
    found = {stage for _, stage, _ in stages}
    if found != expected:
        raise TestFailure(f"Dockerfile stages {sorted(found)} do not match release targets {sorted(expected)}")

    port = free_port()
    registry = f"127.0.0.1:{port}"
    name = "thruster-base-substitution-registry"
    docker("rm", "-f", name, check=False)
    docker(
        "run",
        "-d",
        "--name",
        name,
        "-p",
        f"{registry}:5000",
        "registry:2",
    )
    deadline = time.time() + 30
    while True:
        try:
            with urllib.request.urlopen(f"http://{registry}/v2/", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            if time.time() > deadline:
                logs = docker("logs", name, check=False)
                raise TestFailure(f"registry did not become ready\n{logs.stdout}")
            time.sleep(0.5)
    try:
        with tempfile.TemporaryDirectory(prefix="thruster-base-substitution-") as tmp:
            work = Path(tmp)
            failures: list[str] = []
            for image, stage, digest in stages:
                try:
                    seed_and_check(registry, image, stage, digest, dockerfile_text, work)
                    print(f"PASS {stage}", flush=True)
                except TestFailure as exc:
                    failures.append(str(exc))
                    print(f"FAIL {stage}: {exc}", flush=True)
            if failures:
                print(f"{len(failures)} stage(s) incorporated a moved base tag", flush=True)
                return 1
    finally:
        docker("rm", "-f", name, check=False)
    print("moved base tags were not incorporated", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except TestFailure as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
