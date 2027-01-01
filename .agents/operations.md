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
- Release execution: `Jetscale-ai/Booster/.github/workflows/release.yml@main`
- Downstream handoff: dispatch `Jetscale-ai/Booster` workflow
  `booster-release.yml` after a successful `main` release

### Deliver changes to main

The [delivery amendment](../AGENTS.md#delivery-policy) is not effective until
human-ratified on `main`. Until then, a person must commit and push. Once it
lands, authorized agents can commit and push to non-protected task branches.
Deliver to `main` by pull request. Before merging, the agent must verify that
`Validate images` passed for that PR head, that a current-head DR-007 risk
assessment is recorded, and that all required checks, approvals and holds are
satisfied. Do not rely on Referee or on GitHub enforcing these local policy
checks. Low and Medium need no additional Thruster human approval; High and
Critical need a person's current-head approval. `unstable` to `main` promotions
still need a person's approval at every tier.

A `main` merge can run the stable release and dispatch Booster, including when
Thruster publishes no new version. Opening or validating a PR does not publish
images. Never use a merge to test candidate publication.

### Publish from unstable

1. The human-reviewed adoption and workflows must be on Thruster `main`. Before
   the first `unstable` push, verify both public GHCR packages grant the
   Thruster workflow write access, tag and release rules permit its
   `GITHUB_TOKEN` to create the named prereleases, and no downstream automation
   treats prereleases as stable. Restrict `unstable` writes to authorized
   operators. Do not introduce another writer for the candidate tag namespace:
   GHCR tag absence checks and the subsequent writes are not atomic.
2. Create or advance `unstable` from the ratified `main` revision with a normal
   human push. `Validate images` tests the exact push SHA. On success, the
   default-branch publisher automatically consumes that attempt's archive only
   if the validator matches and the branch still points to the tested SHA.
   Coordinate one candidate at a time: wait for validation and publication to
   finish before pushing `unstable` again or rerunning either workflow.
3. Verify the completed prerelease records both GHCR digests, its Git tag
   resolves to the tested SHA, and neither stable aliases nor downstream release
   workflows changed because of the candidate. Give consumers the digest pair
   from the completed GitHub prerelease, not GHCR tags in isolation. The base
   version is the latest stable GitHub release at publication time, not a
   prediction of the next stable release.

To pause, disable `Publish unstable images` in GitHub Actions, cancel queued and
running publishers, and verify none remain. Validation can still run. On
failure, inspect the run, GHCR, Git tag and GitHub Release before retrying.
There is no automatic recovery hold: if concurrent runs were started, pause
publication before reconciling their effects. A partial publication can leave
images or a Git tag without a prerelease; it must not be consumed. Do not
overwrite, delete, or manually complete it. After reconciling, rerun validation
for the current `unstable` SHA; the new publisher uses a new version. If the SHA
is no longer current, validate the new tip instead. A branch can advance between
a freshness check and a write; the prerelease, when complete, always identifies
the exact tested SHA.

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
