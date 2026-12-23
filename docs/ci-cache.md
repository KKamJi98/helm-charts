---
title: CI cache registry (zot)
updated: 2026-12-23T04:29:52+09:00
type: architecture
status: current
---

# CI cache registry (zot)

`charts/ci-cache` runs one zot registry for ci-full job Pods. Stage 1 is a
Docker Hub pull-through mirror. Later stages add the CI image cache and the
test archive hand-off under the same registry. Each stage changes this page.

## What it serves

| Path | Source | Who writes |
| --- | --- | --- |
| `library/**` | Docker Hub, synced on demand | zot only (sync) |
| `ci/**` | CI images keyed by input hash | main-only publish workflows |

Anonymous clients have `read` everywhere and `create` under `ci/**`. Nobody
has `update` or `delete`, so a pushed tag is immutable.

A tag is not a trust anchor. Any ci-full job can reach zot, including PR jobs
and third-party build scripts they run, and could push first under a
predictable tag. Consumers therefore pull only by a digest that a main-only
workflow recorded in the GitHub Actions cache: caches saved on the default
branch are readable by pull requests, and caches a pull request saves stay in
its own scope. The publisher pushes its own build under a unique per-run tag
and records the digest of that build; if the tag already exists the push fails
and nothing is recorded. Anonymous `create` leaves storage abuse (bounded by the
30Gi store, fail-open) as the remaining risk.

## Boundaries

- Network: `cache-from-full-jobs` admits only `ci-full` Pods labelled
  `arc.kkamji.net/role: job`, port 5000. Light runners (`ci-pr`) and every
  other namespace are denied. `full-jobs` in `charts/arc-full` gains one
  matching egress rule; all other private ranges stay excluded.
- Upstream: `cache-upstream` allows DNS and HTTPS to the Docker Hub registry,
  its token service and blob CDNs only. `production.cloudfront.docker.com` was
  the observed redirect on 2026-10-19.
- No credentials. A GitHub Environment would be the only way to give main
  jobs a secret that PR jobs cannot read, and the Platform repository
  has none. The boundary is the network policy plus `read`-only access.
- Transport is plain HTTP inside the cluster. Docker verifies every layer and
  manifest by digest.

## Argo project

The live AppProject `ci-cache` is rendered by the argocd umbrella from
`charts/argocd/kkamji_local_values.yaml`. `charts/argo-projects/kkamji_local_values.yaml`
keeps the same definition; `tests/test_ci_cache.py` checks both and the kinds.

## Sizing

| Resource | Value | Why |
| --- | --- | --- |
| cpu | request 15m (override in `kkamji_local_values.yaml`), limit 1 | 7d peak CPU is 6.5m; 15m avoids scheduling bloat while preserving burst |
| memory | request 256Mi, limit 1Gi, `GOMEMLIMIT` 768MiB | sync streams blobs to disk (7d peak 504.6Mi) |
| store | emptyDir `sizeLimit` 30Gi, ephemeral request 30Gi | local-path PVCs do not enforce size |
| extensions | `sync` only | search/CVE would download a trivy DB and use memory |

kubelet evicts the Pod if the store passes 30Gi. That resets the cache instead
of filling the node disk. A restart also starts cold.

## Mirror settings that matter

- `http.compat: ["docker2s2"]` keeps Docker media types and digests. In
  v2.1.22 the old `preserveDigest` sync option is ignored. Platform pins base
  images by digest, so a converted manifest would miss and fall back.
- `onDemand` with `content: library/**` and no `pollInterval`: zot runs
  periodic sync only when both content and pollInterval are set
  (`pkg/extensions/extension_sync.go`).
- Tag requests are checked against Docker Hub on every request, so moving
  tags such as `ubuntu:26.04` stay current. Digest requests are served locally.
- Retention deletes `library/**` content not pulled for 14 days; GC runs hourly.
- `ci/**` tags are kept while pulled or pushed within 14 days; untagged
  manifests there go after 24 hours.

## Default deny

`cache-default-deny` uses `ingress: [{}]` and `egress: [{}]`. Cilium 1.19
rejects `ingress: []` / `egress: []` as a rule with no sections (status
`Valid: False`), so that form denies nothing. Stage 1 shipped the invalid
form; zot itself was still locked down because its two valid policies put
both directions into default deny. `full-default-deny` in `charts/arc-full`
and `runtime-no-network` in `charts/arc-runtime` were aligned to the same
`ingress: [{}]` / `egress: [{}]` form on 2026-11-27.

## Fail-open

`trusted-runtime.py` starts dockerd with `--registry-mirror` and
`--insecure-registry` for `zot.ci-cache.svc.cluster.local:5000`. dockerd and its
BuildKit fall back to Docker Hub when the mirror fails. Measured with Docker
29.9.1 (the pinned engine) on 2026-10-19:

| Mirror failure | `docker pull` | BuildKit `FROM` |
| --- | --- | --- |
| connection refused | 3.1s | 3.5s |
| DNS NXDOMAIN | 3.3s | 3.4s |
| silent drop (blackhole) | 3m34s | 2m35s |

A Service with no ready endpoint refuses. A wrong network policy drops
silently, so check the first CI run's pull time after any policy change.

## Image updates

The [v2.1.24 release](https://github.com/project-zot/zot/releases/tag/v2.1.24)
checks descriptor sizes on sync. Before changing the digest, wait for active
CI builds to finish and confirm that losing the ephemeral cache is acceptable.
Verify a cold pull, a cached pull and a BuildKit cache export on a new tag.
Revert the image pin to restore the previous binary. The old emptyDir contents
cannot be recovered by reverting Git.

## Rollback

Set `applications.ci-cache.enabled: false` and revert the two `charts/arc-full`
lines (mirror flags, egress rule). Runners pick up the runtime on their next
Pod. Without the egress rule a running mirror config would blackhole, so revert
both together.

## Verification

- `python3 -m unittest tests.test_ci_cache`
- After sync: Pod Ready, Argo Synced/Healthy, no hook Pods (Argo skips
  `helm.sh/hook: test`), zot memory idle and under CI load.
- Before/After: base image pull time in Platform image jobs (before: 38.5s
  for `rust:1.99.0-alpine3.22`, 338MB at about 10MB/s).
