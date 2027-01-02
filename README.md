# Thruster

**Thruster** is the kinetic engine of the Jetscale infrastructure. It provides
the raw operating environment and mechanical toolchain required to generate
propulsion.

It serves as the **Base Image** for all upstream vehicles (specifically
**[Booster](https://github.com/Jetscale-ai/Booster)**), providing:

1. **Thruster Dev (`thruster-dev`)**: A heavy-duty Ubuntu 26.04 LTS environment
   pre-loaded with the "mechanic's kit" (`curl`, `git`, `jq`, `yq`, `make`).
2. **Thruster Runtime (`thruster`)**: A streamlined Alpine 3.25.1 combustion
   chamber, hardened for production with only the essentials (`tini`,
   `ca-certificates`).

## Architecture

| Image                              | Base OS          | Purpose           | Key Tools                                           |
| :--------------------------------- | :--------------- | :---------------- | :-------------------------------------------------- |
| `ghcr.io/jetscale-ai/thruster-dev` | Ubuntu 26.04 LTS | CI, DevContainers | `git`, `curl`, `vim`, `jq`, `yq`, `make`, `tini`    |
| `ghcr.io/jetscale-ai/thruster`     | Alpine 3.25.1    | Production        | `tini`, `ca-certificates`, `tzdata`, `bash`, `curl` |

These bases describe this checkout. The
[v1.4.6 stable control](https://github.com/Jetscale-ai/Thruster/releases/tag/v1.4.6)
uses Ubuntu 24.04 LTS and Alpine 3.22.8.

## Usage

This image is intended to be the `FROM` instruction for downstream projects.

```dockerfile
# Example inheritance
FROM ghcr.io/jetscale-ai/thruster-dev:latest AS dev-base
# ... install languages ...
```

## Development

To build locally:

```bash
docker buildx build --target thruster-dev .
docker buildx build --target thruster .
```

### Updating base images

Both `FROM` lines are pinned by digest (`image:tag@sha256:...`), so the build
ignores where the tag currently points. To move to a new base, resolve the
multi-arch index digest, cross-check it (for example against
[docker-library/repo-info](https://github.com/docker-library/repo-info)), and
update the `FROM` line in a reviewed change:

```bash
docker buildx imagetools inspect ubuntu:26.04 --format '{{json .Manifest.Digest}}'
docker buildx imagetools inspect alpine:3.25.1 --format '{{json .Manifest.Digest}}'
```

The `yq` download is verified against `YQ_SHA256`; update it together with
`YQ_VERSION` using the release's `checksums` file.

### Governance capabilities

With a trusted `main` checkout of Jetscale Governance beside this repo, run
`pnpm govern --repo ../thruster` from Governance. Thruster commits its
[import manifest](.agents/imports.json); generated agent and editor projections
stay local.

## Release

Stable releases run from `main` via the shared **Booster** reusable workflow:

- Wrapper workflow: `.github/workflows/release.yml`
- Reusable workflow: `Jetscale-ai/Booster/.github/workflows/release.yml`, pinned
  to a reviewed commit and passed only its three declared secrets.

Versioning is driven by `go-semantic-release` (commit history); images are
published to GHCR and optionally Docker Hub (if credentials exist). See
[delivery to `main`](.agents/operations.md#deliver-changes-to-main) for the
approval and validation rules.

A successful validation of a push to `unstable` automatically publishes both
verified images to GHCR as `<base>-unstable.<run_id>.<run_attempt>`, with a
matching Git tag and GitHub prerelease. It does not update `latest`, publish to
Docker Hub, dispatch Booster, or deploy. See
[publication and recovery](.agents/operations.md#publish-from-unstable).

## License

MIT
