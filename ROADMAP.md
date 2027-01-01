# Thruster Strategic Horizon

**Objective:** Provide a hardened, pre-warmed OS foundation for Jetscale's
Docker ecosystem.

## Phase 1: Ignition (Initialization)

> _Goal: Establish the base images._

- [x] **The Blueprint:** Create `Dockerfile` with standardized `thruster-dev`
      and `thruster` targets.
- [x] **The Mechanics:** Install the standard toolset (`jq`, `yq`, `git`) to
      ensure downstream consistency.
- [x] **The Spark:** Implement the `release.yml` workflow to publish these
      images.

## Phase 2: Calibration (Hardening)

> _Goal: Security and Performance._

- [ ] **Security Scan:** Ensure zero critical CVEs in the base OS layers.
- [ ] **Minimalism:** Audit the Alpine layer to ensure no bloat exists.

## Phase 3: Integration (Coupling)

> _Goal: Connect to Booster._

- [x] **Update Booster:** Refactor `jetscale/booster` to use
      `FROM ghcr.io/jetscale-ai/thruster`.
- [x] **Trigger Booster Rebuilds:** Dispatch Booster's release workflow after a
      successful Thruster release so downstream images refresh automatically.
