---
title: Job failure alert recovery exception
updated: 2026-12-24T04:54:24+09:00
type: runbook
status: current
---

# Job failure alert recovery exception

## Scope

The [v0.94.2 security rebuild](https://github.com/prometheus-operator/prometheus-operator/releases/tag/v0.94.2) changes the controller image. Verify admission, reconciliation, rule health and the existing Prometheus and Alertmanager pods after rollout. Revert the controller image pin if these checks regress.

The kube-state-metrics v2.21.0 pin changes the exporter binary only.
Check that the target is up and Job status, ownership and start-time series
remain queryable. The [release notes](https://github.com/kubernetes/kube-state-metrics/releases/tag/v2.21.0)
describe label removals for experimental metrics. The Job recovery rule
does not depend on those labels. Revert the image pin if scraping or rule
evaluation regresses.

For the full render check, use the original Job rule baseline and the
independently committed Trivy event template from `ec7a8e5`. The test
compares the entire rendered alert route, including its receivers.

The Trivy event route updates the local Grafana whole-render hashes only for
`alertmanager-discord-ces`. `KubeJobFailed` does not carry `notification=trivy-event`;
its existing warning delivery and recovery conditions stay unchanged.
The Keycloak composition checks also include this exact routing delta in the
132-object and 142-object monitoring renders. The Job expression stays fixed.

The Argo CD comparison checks the exact five-minute Degraded trigger before normalizing that field to the historical baseline.
The Rollouts installer check in `test_keycloak_current_main.py` is scoped to
`argocd-server` only. It does not change the monitoring render oracle, the Job
recovery exception, or the handling of failed Trivy scan jobs.

The Hubble certgen comparison verifies both Job and CronJob images and the
new Job name before restoring the historical render for comparison. It rejects
a duplicate old Job. A failed certificate Job still follows the normal
`KubeJobFailed` rule.

The local `kube-prometheus-stack` values replace only the upstream `KubeJobFailed`
rule using `defaultRules.disabled.KubeJobFailed` and an additional rule of the same
name. All other upstream rules remain enabled. The original failed-Job selector,
`for: 15m`, warning severity, labels and annotations are preserved.

The replacement excludes a failed Job only when all of this evidence exists:

1. The namespace and owner pair is either `real-life-rpg` with
   `real-life-rpg-scheduler`, or `security` with
   `security-observability-posture-publisher`. The two joins remain independent.
2. `kube_job_owner` identifies that exact controlling `CronJob`. A name prefix
   alone is never an exclusion.
3. A positive `kube_job_status_start_time` exists.
4. The exact CronJob has a positive `kube_cronjob_status_last_successful_time`
   strictly later than that Job's start time, in the same cluster and namespace.

No later success, zero timestamps, missing owner/start/success metadata, a new
failure after recovery, any other namespace/owner pair preserve the default
alert. Missing metadata fails open toward alerting, not toward silence. Exporter
replicas are aggregated before matching; exporter labels on actual alerts are
unchanged. The publisher retains five failed Jobs instead of two. No failed Job
is manually deleted. Alertmanager silences, routes and repeat intervals are unchanged.

This is a failed-Job recovery exception, not a new dead-man alert. A missing
success metric alone, without a failed Job, does not generate `KubeJobFailed`.
Each of the two observed CronJobs uses `concurrencyPolicy: Forbid`; the comparison models a
later successful run. Do not generalize this start-time comparison to overlapping
CronJobs without reviewing completion/failure ordering.

## Read-only source evidence

On 2026-11-27 at approximately 09:39 KST, context `kkamji-lab`, namespace
`real-life-rpg` had five retained failed scheduler Jobs ending in `29928510`,
`29928525`, `29928540`, `29928555`, and `29928570`. Their positive failed-condition
series remained present after subsequent successful scheduler Jobs. The observed
last-success timestamp was `1795739403`; the failed Jobs' start timestamps ranged
from `1795710600` to `1795714200`. The CronJob schedule was `*/15 * * * *`.

The active rule was `kube_job_failed{job="kube-state-metrics",namespace=~".*"} > 0`,
with a 900-second pending period, warning severity and no keep-firing delay.
Read-only instant evaluation against the same live metrics returned five results
for the upstream expression and zero for the candidate. This is expression
validation, not deployed-rule, notification or Alertmanager delivery proof.

The security publisher retained two failed Jobs (`29951045`, `29951290`)
whose start times were earlier than the latest successful run. Both had exact
controller ownership and the publisher uses `Forbid`. At validation only these two
series dropped out of the live expression. The rendered monitoring overlay
changed one expression in one of 156 objects. No Job was deleted.

Keep five failed publisher Jobs. With the five-minute schedule and a one-minute
execution deadline, two failures can be evicted before the 15-minute pending
period ends. The rendered CronJob drives a regression with six consecutive
failures, actual series eviction, ongoing alerting and subsequent recovery.
Changing this limit affects future cleanup, not the Job template. Rolling it
back to two could prune evidence and reintroduce the detection gap.

## Offline verification

Use Helm `4.2.1`, matching the GitOps renderer, and promtool `3.15.0`, matching the
observed Prometheus build. Install PyYAML and jsonschema in an isolated tool
environment (this candidate used PyYAML `6.0.3` and jsonschema `4.25.1`). Set
`HELM_BIN` and `PROMTOOL_BIN` to the verified binaries, then run from the repo root:

```bash
python -m unittest discover -s tests -p 'test_kube_job_failed_rules.py' -v
"$HELM_BIN" lint charts/kube-prometheus-stack --namespace monitoring \
  -f charts/kube-prometheus-stack/kkamji_local_values.yaml
python -m unittest discover -s tests -p 'test_grafana_pvc*.py' -v
python -m unittest discover -s tests -p 'test_keycloak_current_main.py' -v
git diff --check
```

The test extracts the actual rendered rule and runs `promtool check rules` and
`promtool test rules`. The same fixture runs for both owners and covers pending/firing, recovery,
new-failure/refiring, another recovery, missing/zero metadata, equal timestamps,
other workloads, exporter labels/replicas, cluster isolation, and historical
silence beyond twelve hours. All rendered rules are also parsed together.

The immutable full-chart comparison against
`fc09262727ab1cd6e6bd9f7247166a70f8b601e2` first verifies the local Grafana
dashboard and datasource sidecars against the exact `2.14.3` tag and digest.
After reversing just those two image references, it permits only removal of the old
`KubeJobFailed` entry and addition of the one-rule PrometheusRule. Full rendering
with CRDs changes from 141 to 142 objects, or 131 to 132 without CRDs. Vendor
archive, Chart.yaml, Chart.lock, all other rules, every workload, storage, Secret,
route and receiver remain identical. Rendered Secret values are never logged or
persisted. Only local monitoring whole-render counts/hashes in older regression
checks are rebased; fixed Grafana Deployment/Pod, storage guard, crypto and
original `main9a.json` oracles are retained. In the shared legacy-render test,
the Cilium agent and operator image pins and one-node rollout limit are checked
alongside the Hubble pins, then normalized before the original whole-render hash. The Argo CD
branch likewise verifies seven exact v3.5.12 image pins before restoring the
original references for its hash check. The Hindsight check also verifies the
API and model image pins and image-derived Job name before restoring the
legacy inputs. Monitoring, storage and credential assertions remain unchanged.

The first historical-failure test was observed failing against the upstream rule
before the values edit, then passing against the rendered replacement. Fixtures
use synthetic timestamps for repeatable lifecycle checks; actual queried series
and exact validation logs belong in task-local evidence, not application secrets.

## Deployment and rollback boundary

The security/SBOM workflow runs both rendered alert lifecycle tests on changes
to the relevant values, rule sources or fixtures. After GitOps sync, compare
one loaded `KubeJobFailed` rule with the desired expression and verify both
historical publisher alerts clear in Alertmanager. Keep the 15-minute delay for
an unrecovered failure. Revisit the time comparison before allowing overlapping
runs. The signal does not detect a publisher which never starts.

To roll back the exception alone, remove only the publisher clause and revert
its regression baselines. Keep the five-Job limit. This restores alerts for
retained publisher failures and leaves the RPG recovery check unchanged.

## Primary references

- [Prometheus rule unit testing](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/)
- [kube-state-metrics Job metrics](https://github.com/kubernetes/kube-state-metrics/blob/v2.17.0/docs/metrics/workload/job-metrics.md)
- [kube-state-metrics CronJob metrics](https://github.com/kubernetes/kube-state-metrics/blob/v2.17.0/docs/metrics/workload/cronjob-metrics.md)

Metric availability and the rendered default expression were checked against the
actual running cluster and the pinned vendored chart, not assumed from these
reference versions. Last-success is an experimental kube-state-metrics metric;
its disappearance conservatively restores default failed-Job alerting.
