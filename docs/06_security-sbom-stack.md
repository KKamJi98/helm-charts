---
title: Homelab security and SBOM stack
updated: 2026-12-25T05:50:00+09:00
type: architecture
status: current
---

# Homelab security and SBOM stack

## Runtime report coverage

Grafana SBOM panels 1-6 request instant samples. Empty input stays absent. Historical values outside Prometheus lookback do not fill the current stats. A sample can still be as old as the lookback window. Panel 5 counts distinct namespace and report name pairs with a Critical series, including a current sample of zero. A missing severity series provides no evidence of zero findings.

The dashboard checks reporting gaps separately. Its three diagnostic tables show missing Pod metric signals for Node, Cluster and AutoscalingListener owners, excluded namespace containers and reports without resource names. Check the operator namespace exclusions when changing these filters. Empty tables can also mean missing telemetry. Use the audit for UID, digest and age checks.

Run the collector only with an active authorized lab session. It uses the existing personal kubeconfig and explicit kkamji-lab context. Keep the output private and outside Git. It never creates scan jobs or changes permissions.

```bash
umask 077
evidence=$(mktemp -d)
python3 scripts/trivy_coverage.py --collect "$evidence/snapshot.json" > "$evidence/audit.json"
jq '{observed,tuples,reports,states,db}' "$evidence/audit.json"
```

The denominator groups Running pods by namespace, immediate controller UID (or Pod UID), container and immutable runtime digest. It includes init containers. The audit follows controller UIDs through the parent chain. Built-in workloads use their operator reporting owner. Custom controller and mirror pods use the Pod UID. A missing parent, conflicting replicas, invalid timestamp or ambiguous digest remains unverifiable. Age is evaluated at capture time with a 24h inclusive limit. Collection uses sequential lists, so repeat after a rollout settles.

For an index, fetch the registry bytes by the report digest and then by the unique matching OS and architecture descriptor. Keep both files unmodified. Replay without accessing the cluster.

```bash
python3 scripts/trivy_coverage.py --snapshot "$evidence/snapshot.json" \
  --manifest "$evidence/index.json" --manifest "$evidence/platform.json"
python3 -m unittest discover -s tests -p test_trivy_coverage.py
```

Repeat the manifest arguments for each index. File hashes anchor the lookup. An index link to a child or its config proves identity linkage only. Exact digest equality can itself refer to an index. Neither establishes the scanned platform, package completeness or per-scan DB. Keep DB status unverified for operator reports. A server version snapshot cannot identify the DB used by a previous scan.

For an approved gap only, use a separate local cache and the pinned platform manifest. Record the Trivy version, DB metadata and DB SHA-256 before and after scanning, image config, detected package targets and findings. Keep these results separate from operator coverage. Never infer cross-workload coverage from a tag or a zero total. Revert the dashboard commit via GitOps to roll back. The audit has no runtime component.

## Critical notification inputs

Trivy exports per-finding IDs. The ServiceMonitor drops non-Critical detail at ingestion,
not the existing severity totals. Check operator memory and scrape health after the
Recreate rollout. Compare Critical report counts and `trivy_vulnerability_id` before
switching rules. The dedicated `notification=trivy-event` warning route uses the existing
Discord destination. Event expiry does not send a resolved message. Revert event rules
before reverting the route and metric input. No scanner exceptions or new credentials.

### Critical state changes

`homelab.security.trivy-events` runs every 30s. Stable identity uses namespace,
controller (or kind/name), container, vulnerability ID and package. Changing a
ReplicaSet under the same Deployment does not create a new affected workload.
A new or recovered state needs 31 consecutive observations spanning 15 minutes.
A new nonempty `fixed_version` for a confirmed finding gets a separate 2-minute
check after confirmation, even if the version first appeared while pending.
This is scanner evidence, not an upstream release watcher. A missing positive report
blocks recovery even when a peer is clean. A replacement ReplicaSet needs a clean
successor and both desired and actual old replica counts at zero. Without that
retirement evidence, recovery can remain unconfirmed. If detail counts disagree
with a positive summary for 15m,
`TrivyCriticalDetailMissing` goes through the regular warning route.

Compare to the last confirmation in a rolling 12h window ending 10m ago. Events
expire without automatic recovery notifications. Only a covered clean transition
sends `TrivyCriticalRecovered`. On initial rollout, collect detail for at least
12 minutes first. Match past reports with their owners at the same historical instant.
A 26-minute raw offset bridges the first 15m + 10m event window
when there is no recorded state yet. Old aggregate alert expiry can produce one
legacy resolved notification even if findings remain. Do not interpret this as a fix.
After long outages or loss of history, pending findings can notify again.

`TrivyCriticalWeekly` groups current findings (including pending) on Mondays 09:00-09:10
KST using a shared Alertmanager group. No report is sent when the list is empty or
monitoring is unavailable for the whole window. Check rule health, comparison of
`trivy:critical:detail` with reports, and the existing `TrivyOperatorScrapeDown`
and `TrivyExposedSecretDetected` rules after sync. Revert the policy change first
to restore the aggregate alert; keep the event receiver through group expiry.

## Architecture summary

This is the target architecture for the `kkamji-lab` SBOM testbed. Stages 1 through 4 are enabled in GitOps. Custom runtime components use Rust.

- **Tier 1 - Central SBOM ledger (`charts/dependency-track`)**: OWASP Dependency-Track v5 (`5.2.3`, upstream Helm chart `2.11.0`, digest-pinned GHCR images) backed by a dedicated CloudNativePG PostgreSQL 18.7 instance (`dependency-track-db`, `20Gi` `local-path`, `pg_trgm` extension) in the `security` namespace. The platform release workflow generates CycloneDX SBOMs with Syft after promotion. Once enabled, the upload job sends them to `https://sbom.kkamji.net` (Envoy Gateway `envoy-gateway-system/kkamji`, listener `https`, `/api` -> `dependency-track-api-server:8080`, `/` -> `dependency-track-frontend:8080`).
- **Tier 2 - Runtime cluster verification (`charts/trivy-operator`, `charts/tetragon`)**:
  - `charts/trivy-operator` (v0.38.1) runs in runtime-only mode (`sbomGenerationEnabled: false`, `builtInTrivyServer: true` -> `ClientServer` mode, `severity: HIGH,CRITICAL`). Disabling `SbomReport` CRDs removes etcd MVCC pressure on `k8s-m1` while preserving continuous `VulnerabilityReport`, `ExposedSecretReport`, `ConfigAuditReport`, and `RbacAssessmentReport` checks for deployed pods.
  - Keep chart 0.38.1. Pin the [operator 0.37.0](https://github.com/aquasecurity/trivy-operator/releases/tag/v0.37.0) image by digest. Its default scanner now matches the configured 0.77.0. The operator still maps missing vendor severity keys to UNKNOWN. Compare the same image digest against Trivy Server before interpreting a decrease. During the single-replica Recreate rollout, wait for active scan jobs to finish first. Verify the scrape target, preserved reports, new scan jobs and server uptime. Revert only the operator image pin if reconciliation fails.
  - Pin the shared `trivy.image.tag` to the 0.77.0 index digest (scanner version used by upstream chart 0.39.0). This changes the built-in server and scan job ConfigMap together, not RBAC or the 5Gi PVC. Local linux/amd64 comparison: CVE-2026-111497 cleared; two HIGH package findings remain. Check server readiness, scanner version reporting and a fresh scan job after any rollout. A stale operator config or an in-flight old job can temporarily mix versions. Revert the shared pin as a unit if needed.
  - `charts/tetragon` (v1.7.1) runs on worker nodes only (`tolerations: []`, audit-only `TracingPolicy`), exporting JSON events to container `stdout` so `alloy` ships them to `loki` alongside Prometheus metrics.
- **Security observability (`charts/security-observability`)**: Prometheus `ServiceMonitor`s (`hubble-metrics`, `loki-metrics`), `PrometheusRule` alerts (Trivy, Dependency-Track v5 workflows/scrape, Hubble, Tetragon, Envoy edge), and 3 Grafana dashboards in folder `Security`.
- [Publisher release 51117176389](https://github.com/KKamJi98/helm-charts/actions/runs/51117176389) produced the pinned linux/amd64 image. The read-only self-test passed as UID 65534. Trivy 0.77.0 with the 2026-12-22 13:16 UTC database reported zero HIGH and CRITICAL findings.
- The publisher build pins the Rust builder and Alpine 3.24 runtime by digest. Require BusyBox 1.37.0-r35 and OpenSSL libraries 3.5.10-r0 or later. Verify the published digest with the offline self-test and rescan before updating the CronJob. Check the next scheduled receipt, including the runtime, SBOM and Dependency-Track statuses. Restore the previous digest through GitOps if ingestion fails.
- **Rust posture publisher (`images/security-posture-publisher`)**: Replaces the earlier inline Python CronJob script with a statically linked Rust binary (`alpine:3.24`, `USER 65534:65534`, `readOnlyRootFilesystem: true`, `automountServiceAccountToken: false`). The CronJob queries Prometheus, Alertmanager, and optionally Dependency-Track v5 (`https://sbom.kkamji.net/api/v1/metrics/portfolio/current`), then posts compact sanitized KPI snapshots (v1 without Dependency-Track, v2 with it) to `https://platform.kkamji.net/api/ingest/security-posture` (gated off by default until an immutable GHCR digest is pinned).

## Live resource audit and sizing (2026-12-10)

Read-only measurements on `kkamji-lab` (Hyper-V VMs, 78 pods, 60 distinct images): The candidate also renders against the server version `v1.37.1`.

- `k8s-m1` (control-plane): 2.98 GiB allocatable, **2778 MiB (91%) used** (`kube-apiserver` 1417 MiB). **Do not schedule the new workloads or DaemonSets on `k8s-m1`, and do not enable SBOM report generation.** All security charts set `tolerations: []` and never render `operator: Exists`.
- `k8s-w1` (worker): 14.77 GiB allocatable, 7010 MiB (46%) used (~8.1 GiB free).
- `k8s-w2` (worker): 14.77 GiB allocatable, 5307 MiB (35%) used (~9.8 GiB free). Worker affinity prefers `k8s-w1` (`weight: 50`) while allowing `k8s-w2` to preserve `3584Mi` scheduling headroom for `kkamji-platform-full` ARC runners ([homelab resource optimization](07_homelab-resource-optimization.md)).
- Default StorageClass: `local-path` (`rancher.io/local-path`, `WaitForFirstConsumer`).
- Existing PVCs: `charts/loki/kkamji_local_values.yaml` keeps `168h` (7-day) retention with right-sized single-binary requests/limits.

Rendered steady-state resources and rollout peak budget (`security` namespace):

| Component | Placement | CPU req | Memory req / lim | Storage / Rollout Notes |
|---|---|---:|---:|---|
| `dependency-track-db` (CNPG PG 18.7) | 1 worker (`k8s-w1` pref) | 150m | 512Mi / 1536Mi | `20Gi` `local-path`, `pg_trgm`, `Prune=false,Delete=false`, `sync-wave: "-1"` |
| `dependency-track-api-server` (v5.2.3 monolith) | 1 worker (`k8s-w1` pref) | 250m | 1Gi / 2Gi | `5Gi` `local-path`, `maxSurge: 0` (no double-RAM upgrade spike), `MaxRAMPercentage=70.0` |
| `dependency-track-frontend` (v5.2.3) | 1 worker (`k8s-w1` pref) | 20m | 64Mi / 192Mi | Relative `API_BASE_URL=""` over `sbom.kkamji.net` |
| `trivy-operator` | 1 worker (`k8s-w1` pref) | 50m | 150Mi / 512Mi | `sbomGenerationEnabled: false`, `scanJobsConcurrentLimit: 1`, excludes `ci-pr,ci-full` |
| `trivy-server` (built-in ClientServer) | Either worker (local PVC, control-plane taint required) | 50m | 256Mi / 768Mi | `5Gi` `local-path` shared vulnerability DB cache; scan jobs `50m / 128Mi-512Mi` (`HIGH,CRITICAL`) |
| `tetragon` DaemonSet | `k8s-w1`, `k8s-w2` only | 2x (50m+10m) | 2x (128Mi+32Mi) / 2x (384Mi+96Mi) | `tolerations: []` skips `k8s-m1`; audit-only `TracingPolicy` |
| `tetragon-operator` | 1 worker | 10m | 64Mi / 128Mi | Manages `TracingPolicy` CRDs |
| `security-observability` + Rust `posture-publisher` | CRs + 5m CronJob (`enabled: false`) | 20m (ephemeral) | 16Mi / 64Mi | Requires immutable `ghcr.io/kkamji98/security-posture-publisher@sha256:...` digest |

Combined steady-state request addition across all stages is ~2.39 GiB (vs ~18.5 GiB worker free RAM), with `maxSurge: 0` preventing a 2x 2GiB surge during Dependency-Track API updates. Note that Dependency-Track v5 sizing (`1Gi / 2Gi` API + `512Mi / 1536Mi` PG) is an initial homelab evaluation profile for ~60 images; observe OSV/NVD initial mirror sync and adjust memory limits if needed.

## External Secrets prerequisites (SSM Parameter Store)

All stateful credentials use `external-secrets.io/v1` (`ClusterSecretStore/parameter-store`, `creationPolicy: Orphan`, `deletionPolicy: Retain`, `sync-wave: "-2"` for Dependency-Track) and never store secret values in Git:

- `/kkamji/security/dependency-track/database` (`SecureString` JSON with `username`, `password`) -> `Secret/dependency-track-db-app` (`kubernetes.io/basic-auth`)
- `/kkamji/security/dependency-track/kek` (`SecureString` JSON with `kek`, base64-encoded 32-byte AES key) -> `Secret/dependency-track-kek` (`Opaque`)
- `/kkamji/personal/kkamji-platform/app/ingest-token` (`SecureString`) -> `Secret/security-posture-ingest-token` (`PLATFORM_INGEST_TOKEN`)
- `/kkamji/security/dependency-track/posture-api-key` (`SecureString` JSON with `api_key`, DT read-only `VIEW_PORTFOLIO` team key) -> `Secret/security-posture-dt-api-key` (`DEPENDENCY_TRACK_API_KEY`)

## Alert number rendering

Keep Prometheus numeric formats literal during Helm rendering. Use `print` or a raw string rather than an outer `printf` so the percent sign reaches Prometheus. The expressions, thresholds and receivers are unchanged.

## Exposed-secret alert exception

Trivy retains the scan report and summary for all findings. The critical alert exempts a report and severity only when its summary and complete detail each show exactly one matching `private-key` finding at `/etc/ssl/private/ssl-cert-snakeoil.key` for the verified `ghcr.io/cloudnative-pg/postgresql` images `18.4-system-trixie` (`sha256:42708a75345b7a48fdd9257b071830783a97fd228529196b6313187a7198e185`) and `18.7-system-trixie` (`sha256:12865265f2a0f5bb63c3acd644bc8dc6c3bdf688e7c8a6cf77978d69bfbfca28`). Each of the four PostgreSQL services presented its own CNPG server certificate. In each database Pod the server certificate public key differed from the packaged snakeoil certificate public key. An unexpected detail can trigger on its own. Missing or inconsistent data, duplicate details, another finding in the same image, and a new digest do not qualify for the exception. Reverify the exception when the image changes; do not disable the scanner. The vulnerability alert is unchanged.

## Dependency-Track database recovery gate

The local profile selects `active`. Active requires boolean `database.monitoring.enabled=true` and `releaseLabel=kube-prometheus-stack` to match the live Prometheus selectors. Recheck the single-instance Pod name `dependency-track-db-1` and root mount after replacement. CI verifies missing telemetry and alert recovery against the rendered rules. The recovery gate below applies even after
Argo reports Healthy. An active schedule is not a successful backup.

`database.backup.phase` defaults to `disabled`. The original database template has no backup stanza. Prune protection, a Bound local-path PVC and a healthy instance do not establish recoverability. Keep PostgreSQL on the current image until backup and isolated restore are proven. This profile targets the installed CNPG 1.30 in-tree Barman support, not a plugin migration.

1. Before changing phase, verify the proposed private bucket `kkamji-dependency-track-pg-backup` in `ap-northeast-2`, versioning, public access block, TLS and SSE-S3. Reserve `dependency-track/` only. Verify the Barman server directory `dependency-track/dependency-track-db/` is unused. Do not share another application's writer, access key or WAL archive. Check storage headroom, egress and WAL archive failure handling.
2. Require a dedicated prefix-scoped writer and a SecureString JSON at `/kkamji/security/dependency-track/backup-s3` with `access_key_id` and `secret_access_key`. Verify the existing ESO reader can read only the required additional parameter and decrypt it if necessary. Do not grant S3 access to ESO. These resources and grants are prerequisites, not created by this chart.
3. Set `credentials` in the local values only after approval. Verify the `parameter-store` ExternalSecret is Ready and `dependency-track-backup-s3` is available without reading values. `Orphan` and `Retain` preserve the target when the ExternalSecret is removed. This stage must not change the Cluster.
4. Set `active` only after review. Verify continuous WAL archiving, the first completed base backup and its matching catalog entry. The daily schedule is 18:30 UTC, not immediate. No retention policy is set. Never enable automatic deletion without a separate review and approval. A missing retention policy does not restrict the IAM writer. Do not expire live WAL by bucket age.
5. The sync wave before the database installs `dependency-track-db-safety`. Check the six rules in Prometheus. Stop on any failed WAL upload, growing backlog, a failed backup, missing telemetry or less than 20% free on the backing filesystem. The local-path volume is a host directory on the node root filesystem, not a metered filesystem of its own. Recheck the mount after changing storage or moving nodes. Run an initial manual Backup and verify its WAL and catalog entry; a zero timestamp triggers the backup age alert after 30 minutes. Subsequent backups must be younger than 36 hours. `DTrackBackupFailed` compares the failed and successful backup timestamps for the same scrape instance. During a Pod replacement, old and new targets can briefly share the same Pod name.
6. Outside GitOps use `examples/dependency-track-recovery.yaml.in` only after substituting a verified catalog ID, confirming the image and provisioning a fresh isolated namespace. Test the read-only account and network policies first. Restore a verified backup ID to a new isolated namespace, Cluster and PVC with the same image, `bootstrap.recovery`, `targetImmediate: true`, source `serverName: dependency-track-db` and read-only archive access. Never set a backup destination on the clone. Deny application traffic and external writes. Compare recovery point, schema, `pg_trgm`, project, BOM, component and exception inventories against the matching source checkpoint. Verify separate KEK recovery before any application-level acceptance. Record RPO/RTO. Do not infer PITR or application recovery from database readiness.
7. On failure stop promotion. Before activation, revert to `disabled` without deleting retained credentials. After activation first protect WAL, catalog and PVC, investigate archive lag and plan a reviewed return to `credentials` if necessary. This stops new archiving and breaks continuous recovery coverage. After resuming take a new base backup and repeat the restore drill. Never delete or reinitialize the original Cluster, archive or drill data as a rollback.

## Hubble metrics discovery fix

Live Prometheus audit found zero `hubble_*` series because `kube-system/hubble` ServiceMonitor lacked `release: kube-prometheus-stack`. `charts/security-observability/templates/servicemonitors.yaml` adds a labeled `ServiceMonitor` targeting `kube-system` (`k8s-app: hubble`, port `hubble-metrics`) and `monitoring` (`loki`, port `http-metrics`) without modifying SHA-pinned `charts/cilium`.

The Loki monitor excludes Services labeled `prometheus.io/service-monitor: "false"`. This skips the gateway and headless discovery paths while keeping the single-binary Loki metrics endpoint.

The Loki gateway pins `nginx/nginx-unprivileged:1.30.9-alpine` by digest. Its rolling update leaves the single-binary StatefulSet, rules sidecar and storage unchanged. Verify the gateway readiness probe and log queries before and after the update.

The single-binary Loki image is pinned to `3.6.23` by digest. Keep the v13 filesystem schema, 168h retention and existing PVC. Before rollout, verify an isolated restore, WAL replay and the fixed historical query. Never scale down or delete this StatefulSet: its PVC retention policy is `Delete`. Check ingestion and the same query after rollout. For rollback, restore the previous image by digest through GitOps, not the volume. Verify the rules sidecar separately.

The linux/amd64 rules sidecar is a local rebuild of `kiwigrid/k8s-sidecar:1.30.10` with libcrypto3 and libssl3 `3.5.10-r0` and certifi `2026.11.20`. It retains the existing WATCH client without adding an HTTP listener. Check rule watches and log ingestion after rollout. Roll back to the previous sidecar digest `sha256:835d79d8fbae62e42d8a86929d4e3c5eec2e869255dd37756b5a3166c2f22309` without changing the Loki core image.

These homelab rebuilds are not upstream releases. Verify each immutable reference with `cosign verify --key images/homelab-security/signing.pub --insecure-ignore-tlog IMAGE@sha256:DIGEST`. Trust the pinned public key (SHA-256 `05ab5b6ffd786f9899fb819fff6df55562902ea930b8983cf45ea81c7e1cbef0`), not the tag. No transparency log was used; signature and digest verification remain mandatory.

## Staged rollout and rollback

`charts/argo-applications/automation_local_values.yaml` manages the staged rollout for `security-observability`, `dependency-track`, `trivy-operator`, and `tetragon` under `project: management` (`namespace: security`) without modifying SHA-pinned `charts/argocd` or OIDC-coupled `management_local_values.yaml`. `charts/argo-applications/security_local_values.yaml` retains the offline reference template (all 4 apps `enabled: false`).

1. **Stage 1 (Observability + Loki 7d - live):** `security-observability` (`enabled: true`) and Loki `168h` retention are synced and healthy. Grafana folder `Security` hosts 3 dashboards including Dependency-Track v5 workflow/API panels.
2. **Stage 2a (Central SBOM Ledger - Dependency-Track v5 + CNPG):** Dependency-Track is enabled independently of the runtime scanners. Bootstrap starts without HTTPRoute: pass `dependency-track.httpRoute.enabled=false` before initialization, provision the DB and KEK SSM SecureStrings, and verify CNPG, `pg_trgm`, API and Prometheus scraping. The bootstrap policy allows only Prometheus TCP 9000. The production profile enables `sbom.kkamji.net` after the admin password is rotated and an ordinary pod is verified unable to reach the API or frontend. Only this Envoy Gateway may reach TCP 8080. ExternalDNS publishes the route; its `upsert-only` policy can leave DNS on route removal. To close access, revert the route and its paired network allow rule before any DNS cleanup. Retain CNPG, PVCs, and saved credentials. The DT Application ignores only Kubernetes-defaulted empty groups on Service backends for its named HTTPRoute; destinations and ports still participate in drift detection.
3. **Stage 2b (Runtime CVE/Config Layer):** The automation profile enables the runtime-only `trivy-operator`. Verify `trivy-server` StatefulSet Ready, `trivy.mode: ClientServer`, `OPERATOR_SBOM_GENERATION_ENABLED=false` (no `SbomReport` objects generated), and `trivy_image_vulnerabilities` metrics.
4. **Stage 3 (Runtime SIEM):** The automation profile enables `tetragon` in audit-only mode. Verify 2 DaemonSet pods (`k8s-w1`, `k8s-w2`; 0 on `k8s-m1`) and JSON logs in Loki (`{namespace="security", container="export-stdout"}`). The operator, not the Helm render, registers the Tetragon CRDs. On first install, only `homelab-sensitive-file-read-audit` skips dry-run while its CRD is missing; sync wave 1 places it after the operator. Later applies use the installed schema. The chart renders the CRD defaults explicitly to avoid a permanent false Argo drift.
5. **Stage 4 (Rust Posture Publisher + Platform Hub v2):** The publisher uses a published immutable GHCR digest verified with an anonymous amd64 pull and self-test. External Secrets syncs the existing platform ingest token and the dedicated DT `VIEW_PORTFOLIO` key. Both the publisher and DT enrichment are enabled; verify a scheduled v2 snapshot lands in the V45 backend. Roll back by setting `posturePublisher.enabled: false` without removing stored credentials.
6. **Stage 5 (CI Syft CycloneDX Upload):** Dependency-Track provider `github-actions` and service account `kkamji-platform-ci` trust only exact `main` release workflows for this repository and have only `BOM_UPLOAD` and `PROJECT_CREATION_UPLOAD`, with no API keys. A real CI token from a non-main branch was refused. With `DEPENDENCY_TRACK_UPLOAD=true`, manual replay confirmed upload and analysis for all three live component digests. The push path continues to trigger for verified promotions, with its next automatic upload to be observed independently.

Disable CI upload by clearing the repository variable and deny the workload identity binding if immediate revocation is required. Revert the specific GitOps flag for other stages after previewing the prune set. The CNPG `Cluster` has `Prune=false,Delete=false`; ExternalSecret targets are orphaned and retained. Do not assume those safeguards protect every PVC. Back up or explicitly preserve local file storage before removing the Application. The single CNPG instance and its `local-path` volume are not highly available or backed up by this profile. Audit-only `TracingPolicy` performs no `SIGKILL` enforcement.

## Release and alert verification

The December 13 release (Actions run `49065284417`) produced three CycloneDX
1.6 documents. Matching the exact running image versions to `PROJECT` and `BOM`
showed imports followed by vulnerability analysis and project metrics for API
(470 components), search (309) and web (1,282). This verifies these versions,
not all later uploads. Check each new digest rather than the portfolio count.

The publisher retains five failed Jobs so repeated failures survive the 15-minute alert delay.
The security workflow verifies the Prometheus 3.15.0 distribution checksum
before running the rendered Trivy and [Job failure](rules/job-failure-alerts.md)
regression tests. Set `PROMTOOL_BIN` and `HELM_BIN` for local tests. The known
key exception must not hide new digests, missing evidence or extra details.

## Local validation

```bash
helm lint charts/dependency-track
helm lint charts/dependency-track -n security -f charts/dependency-track/kkamji_local_values.yaml
helm lint charts/trivy-operator -f charts/trivy-operator/kkamji_local_values.yaml
helm lint charts/tetragon -f charts/tetragon/kkamji_local_values.yaml
helm lint charts/security-observability -f charts/security-observability/kkamji_local_values.yaml
helm lint charts/loki -f charts/loki/kkamji_local_values.yaml
python3 -m unittest discover -s tests -p test_security_sbom_charts.py -v
python3 -m unittest discover -s tests -p test_trivy_alert_rules.py -v
(cd images/security-posture-publisher && cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked && cargo run --locked -- --self-test)
python3 docs/_meta/docs_lint.py --root . --base origin/main
```
