# Thruster Repository Operations

<!-- markdownlint-disable MD013 -->

**Status:** Operational Details **Scope:** `Jetscale-ai/Thruster` only
**Authority:** [Repository Constitution](../AGENTS.md)

---

## 1. Verification Oracles

### Docker Validation

```bash
docker build --target thruster-dev -t thruster-test:thruster-dev .
docker build --target thruster -t thruster-test:thruster .
```

### Workflow Validation

```bash
gh run list --repo Jetscale-ai/Thruster --limit 10
gh run view <run-id> --repo Jetscale-ai/Thruster
gh run view <run-id> --repo Jetscale-ai/Thruster --log-failed
```

---

## 2. Release Flow

- Entry workflow: `.github/workflows/release.yml`
- Release execution: `Jetscale-ai/Booster/.github/workflows/release.yml`, pinned
  to a reviewed commit and passed only its declared secrets. Review the Booster
  workflow and its caller contract before updating the pin.
- Downstream handoff: dispatch `Jetscale-ai/Booster` workflow
  `booster-release.yml` after a successful `main` release

### Deliver changes to main

Follow the ratified [delivery policy](../AGENTS.md#delivery-policy). Deliver to
`main` by pull request. Before merging, verify that `Validate images` passed for
that PR head, that a current-head DR-007 risk assessment is recorded, and that
all required checks, approvals and holds are satisfied. Do not rely on Referee
or GitHub to enforce local policy. Low and Medium need no additional Thruster
human approval; High and Critical need a person's current-head approval.
Governance's DR-092 Rule 11 still requires a person's approval for an `unstable`
to `main` promotion at every risk level.

A `main` merge can run the stable release and dispatch Booster, including when
Thruster publishes no new version. Opening or validating a PR does not publish
images. Never merge to `main` to test candidate publication.

### Publish from unstable

1. Read the [unstable lane](../AGENTS.md#unstable-prerelease-publication) on
   Thruster `main`. Until agent autonomy is ratified there, only a person may
   create or advance `unstable`. After ratification an authorized SWE agent can
   perform these checks and push without a separate human sign-off.
2. Before the first push, and after any relevant permission or consumer change,
   verify both public GHCR packages grant the Thruster workflow write access,
   tag and release rules permit its `GITHUB_TOKEN` to create the named
   prereleases, and no downstream automation treats prereleases as stable.
   Restrict `unstable` writes to authorized operators. Do not introduce another
   writer for the candidate tag namespace: GHCR tag absence checks and writes
   are not atomic.
3. Before advancing `unstable`, coordinate with other writers and verify no
   candidate validation or publication is queued or running. For an agent push,
   record the task authority, actor, source SHA and remote tip (or verified
   absence), and verify applicable branch rules. Create the branch from ratified
   `origin/main` or push a fast-forward to the existing ref. Run
   `pre-commit run --all-files` for changes and the local Docker builds above
   for image-affecting changes. For a PR merge, use the delivery policy instead
   of direct-push authority. `Validate images` builds and smoke-tests both
   images on the exact push SHA. On success, the publisher on `main` uses that
   attempt's archive only if the validator matches and the branch still points
   to the tested SHA. Wait for both workflows to finish before another candidate
   push, merge into `unstable`, or retry.
4. Verify the completed prerelease records both GHCR digests, its Git tag
   resolves to the tested SHA, and neither stable aliases nor downstream release
   workflows changed because of the candidate. Give consumers the digest pair
   from the completed GitHub prerelease, not GHCR tags in isolation. The base
   version is the latest stable GitHub release at publication time, not a
   prediction of the next stable release.

Allow at most one retry and 90 minutes of CI observation per task, including any
retry. On failure, inspect the run, GHCR, Git tag, and GitHub Release. If
publication state remains uncertain, the branch moved, or permissions or
provenance cannot be verified, stop without retrying. A partial publication can
leave images or a Git tag without a prerelease; do not consume, overwrite,
delete, or manually complete it. Once the failure and any partial effects are
understood, rerun validation for the still-current `unstable` SHA. The new
publisher uses a new version. A branch can advance between a freshness check and
a write; a completed prerelease always identifies the exact tested SHA.

There is no automatic recovery hold. If candidates overlap, stop and have the
repository owner pause publication before reconciling their effects: disable
`Publish unstable images`, cancel queued and running publishers, and verify none
remain. Validation can still run. Correct faulty source with a new, authorized
fast-forward commit, not a ref rewrite. Existing immutable artifacts remain;
consumers keep the last verified digest pair.

---

## 3. Namespace CI Expectations

- Preferred runner profile: `namespace-profile-jetscale-build`
- Opt JavaScript actions into Node 24: `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24=true`
- Favor CLI-based workflow dispatch (`gh api`) over Node-based helper actions
  when that reduces deprecation or runtime noise

If CI annotations mention deprecated Node runtimes:

1. prefer newer major versions of first-party actions
2. prefer Namespace-native actions for checkout/buildx
3. replace third-party Node actions with direct CLI invocations when behavior is
   simple and auditable

---

## 4. Safety Boundaries

- Do not add tooling to `thruster` runtime unless it is foundational for
  multiple downstream repos.
- Keep `thruster-dev` and `thruster` target names stable; Booster depends on
  them.
- Treat downstream dispatch failures as release regressions and monitor them
  after every push to `main`.
