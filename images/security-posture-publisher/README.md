# security-posture-publisher

Rust CronJob binary for `charts/security-observability` that collects:

- OWASP Dependency-Track v5 portfolio metrics (`GET /api/v1/metrics/portfolio/current` via `X-Api-Key`)
- Prometheus security KPIs (`trivy-operator`, `tetragon`, `hubble`, `envoy-gateway`)
- Alertmanager active security alerts (`category` in `sbom|traffic|siem|edge`)

and publishes a validated `schemaVersion: 2` (or `1` when `DEPENDENCY_TRACK_URL` is unset) JSON snapshot to `https://platform.kkamji.net/api/ingest/security-posture`.

## Local checks

```bash
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
```
