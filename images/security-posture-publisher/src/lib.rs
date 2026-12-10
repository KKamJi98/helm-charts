use std::env;
use std::fmt;
use std::time::Duration;

use chrono::{DateTime, SecondsFormat, TimeZone, Utc};
use reqwest::StatusCode;
use reqwest::blocking::Client;
use serde::{Deserialize, Deserializer, Serialize};

pub const SCHEMA_VERSION_V1: i32 = 1;
pub const SCHEMA_VERSION_V2: i32 = 2;
const MAX_ACTIVE_ALERTS: usize = 50;
const MAX_ALERT_NAME_LEN: usize = 128;
const MAX_NAMESPACE_LEN: usize = 64;
const MAX_SUMMARY_LEN: usize = 256;
const DEFAULT_TIMEOUT_SECS: u64 = 15;

#[derive(Clone)]
pub struct PublisherConfig {
    pub cluster_id: String,
    pub platform_api_url: String,
    pub platform_ingest_token: String,
    pub prometheus_url: String,
    pub alertmanager_url: String,
    pub dependency_track_url: Option<String>,
    pub dependency_track_api_key: Option<String>,
    pub timeout: Duration,
}

impl fmt::Debug for PublisherConfig {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PublisherConfig")
            .field("cluster_id", &self.cluster_id)
            .field("platform_api_url", &self.platform_api_url)
            .field("platform_ingest_token", &"[REDACTED]")
            .field("prometheus_url", &self.prometheus_url)
            .field("alertmanager_url", &self.alertmanager_url)
            .field("dependency_track_url", &self.dependency_track_url)
            .field(
                "dependency_track_api_key",
                &self.dependency_track_api_key.as_ref().map(|_| "[REDACTED]"),
            )
            .field("timeout", &self.timeout)
            .finish()
    }
}

impl PublisherConfig {
    pub fn from_env() -> Result<Self, String> {
        let cluster_id = required_env("CLUSTER_ID")?;
        validate_cluster_id(&cluster_id)?;
        let platform_api_url = required_env("PLATFORM_API_URL")?;
        validate_https_endpoint("PLATFORM_API_URL", &platform_api_url)?;
        let platform_ingest_token = required_env("PLATFORM_INGEST_TOKEN")?;
        let prometheus_url = required_env("PROMETHEUS_URL")?
            .trim_end_matches('/')
            .to_string();
        let alertmanager_url = required_env("ALERTMANAGER_URL")?
            .trim_end_matches('/')
            .to_string();
        let dependency_track_url =
            optional_env("DEPENDENCY_TRACK_URL").map(|url| url.trim_end_matches('/').to_string());
        if let Some(url) = dependency_track_url.as_deref() {
            validate_https_endpoint("DEPENDENCY_TRACK_URL", url)?;
        }
        let dependency_track_api_key = optional_env("DEPENDENCY_TRACK_API_KEY");
        let timeout_secs = match optional_env("HTTP_TIMEOUT_SECS") {
            Some(raw) => {
                let parsed = raw
                    .parse::<u64>()
                    .map_err(|_| format!("invalid HTTP_TIMEOUT_SECS: {raw}"))?;
                if !(1..=60).contains(&parsed) {
                    return Err(format!("HTTP_TIMEOUT_SECS must be 1..=60, got {parsed}"));
                }
                parsed
            }
            None => DEFAULT_TIMEOUT_SECS,
        };
        Ok(Self {
            cluster_id,
            platform_api_url,
            platform_ingest_token,
            prometheus_url,
            alertmanager_url,
            dependency_track_url,
            dependency_track_api_key,
            timeout: Duration::from_secs(timeout_secs),
        })
    }
}

fn validate_https_endpoint(name: &str, value: &str) -> Result<(), String> {
    let valid = reqwest::Url::parse(value).is_ok_and(|url| {
        url.scheme() == "https"
            && url.host_str().is_some()
            && url.username().is_empty()
            && url.password().is_none()
            && url.query().is_none()
            && url.fragment().is_none()
    });
    if valid {
        Ok(())
    } else {
        Err(format!(
            "{name} must be an HTTPS URL without credentials, query, or fragment"
        ))
    }
}

fn required_env(name: &str) -> Result<String, String> {
    let val = env::var(name).map_err(|_| format!("missing required env var {name}"))?;
    let trimmed = val.trim().to_string();
    if trimmed.is_empty() {
        return Err(format!("env var {name} must not be empty"));
    }
    Ok(trimmed)
}

fn optional_env(name: &str) -> Option<String> {
    env::var(name)
        .ok()
        .map(|val| val.trim().to_string())
        .filter(|val| !val.is_empty())
}

pub fn validate_cluster_id(cluster_id: &str) -> Result<(), String> {
    let bytes = cluster_id.as_bytes();
    if bytes.is_empty() || bytes.len() > 64 {
        return Err("CLUSTER_ID must be 1..=64 ASCII characters".to_string());
    }
    if !bytes[0].is_ascii_alphanumeric() {
        return Err("CLUSTER_ID must start with an ASCII alphanumeric character".to_string());
    }
    if !bytes
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
    {
        return Err("CLUSTER_ID contains unsupported characters".to_string());
    }
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VulnerabilityCounts {
    pub critical: i32,
    pub high: i32,
    pub medium: i32,
    pub low: i32,
    pub unknown: i32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SbomPayload {
    pub status: String,
    pub last_scan_at: Option<String>,
    pub tracked_workloads: i32,
    pub sbom_reports: i32,
    pub vulnerabilities: VulnerabilityCounts,
    pub exposed_secrets: i32,
    pub config_audit_critical: i32,
    pub config_audit_high: i32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DependencyTrackVulnerabilities {
    pub critical: i32,
    pub high: i32,
    pub medium: i32,
    pub low: i32,
    pub unassigned: i32,
    pub kev: i32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DependencyTrackPolicyViolations {
    pub fail: i32,
    pub warn: i32,
    pub info: i32,
    pub total: i32,
    pub audited: i32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DependencyTrackPayload {
    pub status: String,
    pub last_occurrence: Option<String>,
    pub projects: i32,
    pub vulnerable_projects: i32,
    pub components: i32,
    pub vulnerable_components: i32,
    pub vulnerabilities: DependencyTrackVulnerabilities,
    pub suppressed: i32,
    pub findings_total: i32,
    pub findings_audited: i32,
    pub findings_unaudited: i32,
    pub policy_violations: DependencyTrackPolicyViolations,
    pub inherited_risk_score: i32,
}

impl DependencyTrackPayload {
    pub fn empty(status: &str) -> Self {
        Self {
            status: status.to_string(),
            last_occurrence: None,
            projects: 0,
            vulnerable_projects: 0,
            components: 0,
            vulnerable_components: 0,
            vulnerabilities: DependencyTrackVulnerabilities {
                critical: 0,
                high: 0,
                medium: 0,
                low: 0,
                unassigned: 0,
                kev: 0,
            },
            suppressed: 0,
            findings_total: 0,
            findings_audited: 0,
            findings_unaudited: 0,
            policy_violations: DependencyTrackPolicyViolations {
                fail: 0,
                warn: 0,
                info: 0,
                total: 0,
                audited: 0,
            },
            inherited_risk_score: 0,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimePayload {
    pub status: String,
    pub tetragon_nodes_ready: i32,
    pub tetragon_nodes_expected: i32,
    pub siem_events_1h: i32,
    pub enforcement_events_24h: i32,
    pub hubble_drops_1h: i32,
    pub dns_nxdomain_1h: i32,
    pub edge_4xx_1h: i32,
    pub edge_5xx_1h: i32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActiveAlertPayload {
    pub alert_name: String,
    pub severity: String,
    pub category: String,
    pub namespace: Option<String>,
    pub summary: String,
    pub starts_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AlertsPayload {
    pub firing_critical: i32,
    pub firing_warning: i32,
    pub active: Vec<ActiveAlertPayload>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SecurityPosturePayload {
    pub schema_version: i32,
    pub cluster_id: String,
    pub observed_at: String,
    pub sbom: SbomPayload,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dependency_track: Option<DependencyTrackPayload>,
    pub runtime: RuntimePayload,
    pub alerts: AlertsPayload,
}

#[derive(Debug, Deserialize)]
struct PromResponse {
    status: String,
    data: Option<PromData>,
}

#[derive(Debug, Deserialize)]
struct PromData {
    #[serde(default)]
    result: Vec<PromResult>,
}

#[derive(Debug, Deserialize)]
struct PromResult {
    value: Option<(serde_json::Value, String)>,
}

#[derive(Debug, Deserialize)]
struct AlertmanagerItem {
    #[serde(default)]
    labels: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    annotations: std::collections::BTreeMap<String, String>,
    #[serde(rename = "startsAt")]
    starts_at: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DtPortfolioMetrics {
    critical: i64,
    high: i64,
    medium: i64,
    low: i64,
    unassigned: i64,
    kev: i64,
    projects: i64,
    vulnerable_projects: i64,
    components: i64,
    vulnerable_components: i64,
    suppressed: i64,
    findings_total: i64,
    findings_audited: i64,
    findings_unaudited: i64,
    inherited_risk_score: f64,
    policy_violations_fail: i64,
    policy_violations_warn: i64,
    policy_violations_info: i64,
    policy_violations_total: i64,
    policy_violations_audited: i64,
    #[serde(default, deserialize_with = "deserialize_dt_timestamp")]
    last_occurrence: Option<DateTime<Utc>>,
}

fn deserialize_dt_timestamp<'de, D>(deserializer: D) -> Result<Option<DateTime<Utc>>, D::Error>
where
    D: Deserializer<'de>,
{
    let raw = Option::<serde_json::Value>::deserialize(deserializer)?;
    match raw {
        None | Some(serde_json::Value::Null) => Ok(None),
        Some(serde_json::Value::Number(num)) => {
            let millis = num
                .as_i64()
                .or_else(|| num.as_f64().map(|v| v.round() as i64))
                .ok_or_else(|| serde::de::Error::custom("invalid numeric timestamp"))?;
            if millis <= 0 {
                return Ok(None);
            }
            // Dependency-Track Jackson serializes java.util.Date as epoch milliseconds.
            let dt = if millis >= 100_000_000_000 {
                Utc.timestamp_millis_opt(millis).single()
            } else {
                Utc.timestamp_opt(millis, 0).single()
            };
            Ok(dt)
        }
        Some(serde_json::Value::String(s)) => {
            let trimmed = s.trim();
            if trimmed.is_empty() {
                return Ok(None);
            }
            let parsed = DateTime::parse_from_rfc3339(trimmed)
                .map(|dt| dt.with_timezone(&Utc))
                .map_err(|_| serde::de::Error::custom("invalid RFC-3339 timestamp"))?;
            Ok(Some(parsed))
        }
        Some(_) => Err(serde::de::Error::custom(
            "unsupported timestamp type for lastOccurrence",
        )),
    }
}

pub fn format_utc_sec(ts: DateTime<Utc>) -> String {
    ts.to_rfc3339_opts(SecondsFormat::Secs, true)
}

pub fn normalize_rfc3339_to_sec(raw: &str) -> Option<String> {
    DateTime::parse_from_rfc3339(raw.trim())
        .ok()
        .map(|dt| format_utc_sec(dt.with_timezone(&Utc)))
}

pub fn sanitize_text(raw: &str, max_chars: usize) -> Option<String> {
    let cleaned: String = raw
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        return None;
    }
    let truncated: String = trimmed.chars().take(max_chars).collect();
    let final_trimmed = truncated.trim();
    if final_trimmed.is_empty() {
        None
    } else {
        Some(final_trimmed.to_string())
    }
}

fn clamp_i64_to_nonneg_i32(value: i64) -> i32 {
    if value <= 0 {
        0
    } else if value >= i64::from(i32::MAX) {
        i32::MAX
    } else {
        value as i32
    }
}

fn clamp_f64_to_nonneg_i32(value: f64) -> i32 {
    if !value.is_finite() || value <= 0.0 {
        0
    } else if value >= f64::from(i32::MAX) {
        i32::MAX
    } else {
        value.round() as i32
    }
}

pub fn build_http_client(timeout: Duration) -> Result<Client, String> {
    Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(timeout)
        .user_agent(concat!(
            "security-posture-publisher/",
            env!("CARGO_PKG_VERSION")
        ))
        .build()
        .map_err(|err| format!("failed to build HTTP client: {err}"))
}

fn prom_scalar(client: &Client, prom_url: &str, query: &str) -> Result<Option<f64>, String> {
    let endpoint = format!("{prom_url}/api/v1/query");
    let resp = client
        .get(&endpoint)
        .query(&[("query", query)])
        .send()
        .map_err(|err| format!("prometheus query failed ({query}): {err}"))?;
    if !resp.status().is_success() {
        return Err(format!(
            "prometheus returned HTTP {} for query ({query})",
            resp.status()
        ));
    }
    let parsed: PromResponse = resp
        .json()
        .map_err(|err| format!("invalid prometheus JSON ({query}): {err}"))?;
    if parsed.status != "success" {
        return Ok(None);
    }
    let Some(data) = parsed.data else {
        return Ok(None);
    };
    let Some(first) = data.result.first() else {
        return Ok(None);
    };
    let Some((_, raw_val)) = first.value.as_ref() else {
        return Ok(None);
    };
    match raw_val.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(Some(v)),
        _ => Ok(None),
    }
}

fn prom_int(client: &Client, prom_url: &str, query: &str, default: i32) -> Result<i32, String> {
    Ok(match prom_scalar(client, prom_url, query)? {
        Some(val) => clamp_f64_to_nonneg_i32(val),
        None => default,
    })
}

fn fetch_alerts(client: &Client, am_url: &str, fallback_ts: &str) -> Result<AlertsPayload, String> {
    let endpoint = format!("{am_url}/api/v2/alerts");
    let resp = client
        .get(&endpoint)
        .query(&[
            ("active", "true"),
            ("silenced", "false"),
            ("inhibited", "false"),
        ])
        .send()
        .map_err(|err| format!("alertmanager query failed: {err}"))?;
    if !resp.status().is_success() {
        return Err(format!("alertmanager returned HTTP {}", resp.status()));
    }
    let items: Vec<AlertmanagerItem> = resp
        .json()
        .map_err(|err| format!("invalid alertmanager JSON: {err}"))?;

    let mut firing_critical: i32 = 0;
    let mut firing_warning: i32 = 0;
    let mut active = Vec::new();

    for item in items {
        let category = item
            .labels
            .get("category")
            .map(String::as_str)
            .unwrap_or("");
        if !matches!(category, "sbom" | "traffic" | "siem" | "edge") {
            continue;
        }
        let is_critical = item.labels.get("severity").map(String::as_str) == Some("critical");
        if is_critical {
            firing_critical = firing_critical.saturating_add(1);
        } else {
            firing_warning = firing_warning.saturating_add(1);
        }
        if active.len() < MAX_ACTIVE_ALERTS {
            let alert_name = item
                .labels
                .get("alertname")
                .and_then(|s| sanitize_text(s, MAX_ALERT_NAME_LEN))
                .unwrap_or_else(|| "UnknownAlert".to_string());
            let namespace = item
                .labels
                .get("namespace")
                .and_then(|s| sanitize_text(s, MAX_NAMESPACE_LEN));
            let summary = item
                .annotations
                .get("summary")
                .and_then(|s| sanitize_text(s, MAX_SUMMARY_LEN))
                .unwrap_or_else(|| alert_name.clone());
            let starts_at = item
                .starts_at
                .as_deref()
                .and_then(normalize_rfc3339_to_sec)
                .unwrap_or_else(|| fallback_ts.to_string());
            active.push(ActiveAlertPayload {
                alert_name,
                severity: if is_critical { "critical" } else { "warning" }.to_string(),
                category: category.to_string(),
                namespace,
                summary,
                starts_at,
            });
        }
    }

    Ok(AlertsPayload {
        firing_critical,
        firing_warning,
        active,
    })
}

fn fetch_dependency_track(
    client: &Client,
    dt_url: &str,
    api_key: Option<&str>,
) -> DependencyTrackPayload {
    let Some(key) = api_key.map(str::trim).filter(|k| !k.is_empty()) else {
        eprintln!(
            "warn: DEPENDENCY_TRACK_API_KEY not configured; reporting dependencyTrack=unavailable"
        );
        return DependencyTrackPayload::empty("unavailable");
    };

    let endpoint = format!("{dt_url}/api/v1/metrics/portfolio/current");
    let resp = match client
        .get(&endpoint)
        .header("X-Api-Key", key)
        .header("Accept", "application/json")
        .send()
    {
        Ok(r) => r,
        Err(err) => {
            eprintln!("warn: dependency-track request failed: {err}");
            return DependencyTrackPayload::empty("unavailable");
        }
    };

    if resp.status() == StatusCode::NO_CONTENT {
        return DependencyTrackPayload::empty("degraded");
    }
    if !resp.status().is_success() {
        eprintln!("warn: dependency-track returned HTTP {}", resp.status());
        return DependencyTrackPayload::empty("unavailable");
    }

    let body = match resp.text() {
        Ok(b) => b,
        Err(err) => {
            eprintln!("warn: failed reading dependency-track body: {err}");
            return DependencyTrackPayload::empty("unavailable");
        }
    };
    if body.trim().is_empty() {
        return DependencyTrackPayload::empty("degraded");
    }

    let metrics: DtPortfolioMetrics = match serde_json::from_str(&body) {
        Ok(m) => m,
        Err(err) => {
            eprintln!("warn: invalid dependency-track portfolio JSON: {err}");
            return DependencyTrackPayload::empty("unavailable");
        }
    };

    let projects = clamp_i64_to_nonneg_i32(metrics.projects);
    let status = if projects > 0 { "ok" } else { "degraded" };

    DependencyTrackPayload {
        status: status.to_string(),
        last_occurrence: metrics.last_occurrence.map(format_utc_sec),
        projects,
        vulnerable_projects: clamp_i64_to_nonneg_i32(metrics.vulnerable_projects),
        components: clamp_i64_to_nonneg_i32(metrics.components),
        vulnerable_components: clamp_i64_to_nonneg_i32(metrics.vulnerable_components),
        vulnerabilities: DependencyTrackVulnerabilities {
            critical: clamp_i64_to_nonneg_i32(metrics.critical),
            high: clamp_i64_to_nonneg_i32(metrics.high),
            medium: clamp_i64_to_nonneg_i32(metrics.medium),
            low: clamp_i64_to_nonneg_i32(metrics.low),
            unassigned: clamp_i64_to_nonneg_i32(metrics.unassigned),
            kev: clamp_i64_to_nonneg_i32(metrics.kev),
        },
        suppressed: clamp_i64_to_nonneg_i32(metrics.suppressed),
        findings_total: clamp_i64_to_nonneg_i32(metrics.findings_total),
        findings_audited: clamp_i64_to_nonneg_i32(metrics.findings_audited),
        findings_unaudited: clamp_i64_to_nonneg_i32(metrics.findings_unaudited),
        policy_violations: DependencyTrackPolicyViolations {
            fail: clamp_i64_to_nonneg_i32(metrics.policy_violations_fail),
            warn: clamp_i64_to_nonneg_i32(metrics.policy_violations_warn),
            info: clamp_i64_to_nonneg_i32(metrics.policy_violations_info),
            total: clamp_i64_to_nonneg_i32(metrics.policy_violations_total),
            audited: clamp_i64_to_nonneg_i32(metrics.policy_violations_audited),
        },
        inherited_risk_score: clamp_f64_to_nonneg_i32(metrics.inherited_risk_score),
    }
}

pub fn collect_snapshot(
    client: &Client,
    config: &PublisherConfig,
    now: DateTime<Utc>,
) -> Result<SecurityPosturePayload, String> {
    let observed_at = format_utc_sec(now);
    let prom = config.prometheus_url.as_str();

    let trivy_up = prom_scalar(client, prom, r#"max(up{job=~".*trivy-operator.*"})"#)?;
    let tetragon_ready = prom_int(
        client,
        prom,
        r#"count(count by (node) (up{namespace="security",service="tetragon",node!=""} == 1))"#,
        0,
    )?;
    let worker_nodes = prom_int(
        client,
        prom,
        r#"count(kube_node_role{role="control-plane"} == 0) or (count(kube_node_info) - 1)"#,
        2,
    )?;
    let tracked = prom_int(
        client,
        prom,
        "count(count by (namespace, resource_name) (trivy_image_vulnerabilities))",
        0,
    )?;
    // Report Trivy SbomReport CRD count honestly (0 when sbomGenerationEnabled=false).
    let sbom_reports = prom_int(client, prom, "count(trivy_image_sbom_components > 0)", 0)?;

    let trivy_online = trivy_up.is_some_and(|v| (v - 1.0).abs() < f64::EPSILON);
    let sbom_status = if trivy_online && tracked > 0 {
        "ok"
    } else if trivy_online {
        "degraded"
    } else {
        "unavailable"
    };

    let expected_workers = worker_nodes.max(1);
    let runtime_status = if tetragon_ready >= expected_workers {
        "ok"
    } else if tetragon_ready > 0 {
        "degraded"
    } else {
        "unavailable"
    };

    let sbom = SbomPayload {
        status: sbom_status.to_string(),
        last_scan_at: None,
        tracked_workloads: tracked,
        sbom_reports,
        vulnerabilities: VulnerabilityCounts {
            critical: prom_int(
                client,
                prom,
                r#"sum(trivy_image_vulnerabilities{severity="Critical"})"#,
                0,
            )?,
            high: prom_int(
                client,
                prom,
                r#"sum(trivy_image_vulnerabilities{severity="High"})"#,
                0,
            )?,
            medium: prom_int(
                client,
                prom,
                r#"sum(trivy_image_vulnerabilities{severity="Medium"})"#,
                0,
            )?,
            low: prom_int(
                client,
                prom,
                r#"sum(trivy_image_vulnerabilities{severity="Low"})"#,
                0,
            )?,
            unknown: prom_int(
                client,
                prom,
                r#"sum(trivy_image_vulnerabilities{severity="Unknown"})"#,
                0,
            )?,
        },
        exposed_secrets: prom_int(client, prom, "sum(trivy_image_exposedsecrets)", 0)?,
        config_audit_critical: prom_int(
            client,
            prom,
            r#"sum(trivy_resource_configaudits{severity="Critical"})"#,
            0,
        )?,
        config_audit_high: prom_int(
            client,
            prom,
            r#"sum(trivy_resource_configaudits{severity="High"})"#,
            0,
        )?,
    };

    let runtime = RuntimePayload {
        status: runtime_status.to_string(),
        tetragon_nodes_ready: tetragon_ready,
        tetragon_nodes_expected: expected_workers,
        siem_events_1h: prom_int(client, prom, "sum(increase(tetragon_events_total[1h]))", 0)?,
        enforcement_events_24h: prom_int(
            client,
            prom,
            r#"sum(increase(tetragon_policy_events_total{enforcement_action="SIGKILL"}[24h]))"#,
            0,
        )?,
        hubble_drops_1h: prom_int(client, prom, "sum(increase(hubble_drop_total[1h]))", 0)?,
        dns_nxdomain_1h: prom_int(
            client,
            prom,
            r#"sum(increase(hubble_dns_responses_total{rcode="Non-Existent Domain"}[1h]))"#,
            0,
        )?,
        edge_4xx_1h: prom_int(
            client,
            prom,
            r#"sum(increase(envoy_http_downstream_rq_xx{envoy_response_code_class="4"}[1h]))"#,
            0,
        )?,
        edge_5xx_1h: prom_int(
            client,
            prom,
            r#"sum(increase(envoy_http_downstream_rq_xx{envoy_response_code_class="5"}[1h]))"#,
            0,
        )?,
    };

    let alerts = fetch_alerts(client, &config.alertmanager_url, &observed_at)?;

    let (schema_version, dependency_track) = match config.dependency_track_url.as_deref() {
        Some(dt_url) => (
            SCHEMA_VERSION_V2,
            Some(fetch_dependency_track(
                client,
                dt_url,
                config.dependency_track_api_key.as_deref(),
            )),
        ),
        None => (SCHEMA_VERSION_V1, None),
    };

    Ok(SecurityPosturePayload {
        schema_version,
        cluster_id: config.cluster_id.clone(),
        observed_at,
        sbom,
        dependency_track,
        runtime,
        alerts,
    })
}

pub fn publish_snapshot(
    client: &Client,
    config: &PublisherConfig,
    payload: &SecurityPosturePayload,
) -> Result<(), String> {
    let resp = client
        .post(&config.platform_api_url)
        .bearer_auth(&config.platform_ingest_token)
        .json(payload)
        .send()
        .map_err(|err| format!("platform ingest request failed: {err}"))?;
    if !resp.status().is_success() {
        return Err(format!(
            "platform ingest rejected payload with HTTP {}",
            resp.status()
        ));
    }
    Ok(())
}

pub fn run_self_test() -> Result<String, String> {
    let now = Utc
        .with_ymd_and_hms(2026, 12, 10, 0, 0, 0)
        .single()
        .ok_or_else(|| "invalid fixed timestamp".to_string())?;
    let ts = format_utc_sec(now);
    let sample_v2 = SecurityPosturePayload {
        schema_version: SCHEMA_VERSION_V2,
        cluster_id: "kkamji-lab".to_string(),
        observed_at: ts.clone(),
        sbom: SbomPayload {
            status: "ok".to_string(),
            last_scan_at: Some(ts.clone()),
            tracked_workloads: 10,
            sbom_reports: 0,
            vulnerabilities: VulnerabilityCounts {
                critical: 0,
                high: 1,
                medium: 0,
                low: 0,
                unknown: 0,
            },
            exposed_secrets: 0,
            config_audit_critical: 0,
            config_audit_high: 0,
        },
        dependency_track: Some(DependencyTrackPayload {
            status: "ok".to_string(),
            last_occurrence: Some(ts),
            projects: 4,
            vulnerable_projects: 1,
            components: 120,
            vulnerable_components: 2,
            vulnerabilities: DependencyTrackVulnerabilities {
                critical: 0,
                high: 2,
                medium: 3,
                low: 4,
                unassigned: 0,
                kev: 0,
            },
            suppressed: 1,
            findings_total: 9,
            findings_audited: 4,
            findings_unaudited: 5,
            policy_violations: DependencyTrackPolicyViolations {
                fail: 0,
                warn: 1,
                info: 0,
                total: 1,
                audited: 0,
            },
            inherited_risk_score: 12,
        }),
        runtime: RuntimePayload {
            status: "ok".to_string(),
            tetragon_nodes_ready: 2,
            tetragon_nodes_expected: 2,
            siem_events_1h: 5,
            enforcement_events_24h: 0,
            hubble_drops_1h: 0,
            dns_nxdomain_1h: 0,
            edge_4xx_1h: 0,
            edge_5xx_1h: 0,
        },
        alerts: AlertsPayload {
            firing_critical: 0,
            firing_warning: 0,
            active: Vec::new(),
        },
    };
    let encoded = serde_json::to_string(&sample_v2)
        .map_err(|err| format!("self-test serialization failed: {err}"))?;
    let decoded: SecurityPosturePayload = serde_json::from_str(&encoded)
        .map_err(|err| format!("self-test roundtrip failed: {err}"))?;
    if decoded != sample_v2 {
        return Err("self-test roundtrip mismatch".to_string());
    }
    Ok(serde_json::json!({
        "ok": true,
        "binary": "security-posture-publisher",
        "version": env!("CARGO_PKG_VERSION"),
        "schemaVersions": [SCHEMA_VERSION_V1, SCHEMA_VERSION_V2]
    })
    .to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::sync::{Arc, Mutex};
    use std::thread;

    #[derive(Debug, Clone)]
    struct RecordedRequest {
        method: String,
        path: String,
        headers: std::collections::BTreeMap<String, String>,
        body: String,
    }

    struct MockServer {
        base_url: String,
        requests: Arc<Mutex<Vec<RecordedRequest>>>,
        handle: Option<thread::JoinHandle<()>>,
    }

    impl MockServer {
        fn start<F>(expected_requests: usize, handler: F) -> Self
        where
            F: Fn(&RecordedRequest) -> (u16, String) + Send + 'static,
        {
            let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock server");
            let addr = listener.local_addr().expect("local addr");
            let requests = Arc::new(Mutex::new(Vec::new()));
            let requests_clone = Arc::clone(&requests);
            let handle = thread::spawn(move || {
                for _ in 0..expected_requests {
                    let (mut stream, _) = listener.accept().expect("accept");
                    let req = read_http_request(&mut stream);
                    let (status, body) = handler(&req);
                    requests_clone.lock().unwrap().push(req);
                    let reason = match status {
                        200 => "OK",
                        202 => "Accepted",
                        204 => "No Content",
                        401 => "Unauthorized",
                        500 => "Internal Server Error",
                        _ => "Status",
                    };
                    let response = format!(
                        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    stream
                        .write_all(response.as_bytes())
                        .expect("write response");
                }
            });
            Self {
                base_url: format!("http://{addr}"),
                requests,
                handle: Some(handle),
            }
        }

        fn finish(mut self) -> Vec<RecordedRequest> {
            if let Some(handle) = self.handle.take() {
                handle.join().expect("mock server thread");
            }
            self.requests.lock().unwrap().clone()
        }
    }

    fn read_http_request(stream: &mut std::net::TcpStream) -> RecordedRequest {
        let mut buf = Vec::new();
        let mut chunk = [0u8; 4096];
        let header_end;
        loop {
            let n = stream.read(&mut chunk).expect("read headers");
            assert!(n > 0, "unexpected EOF reading headers");
            buf.extend_from_slice(&chunk[..n]);
            if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                header_end = pos + 4;
                break;
            }
        }
        let header_text = String::from_utf8_lossy(&buf[..header_end - 4]);
        let mut lines = header_text.split("\r\n");
        let request_line = lines.next().expect("request line");
        let mut parts = request_line.split_whitespace();
        let method = parts.next().unwrap_or("").to_string();
        let path = parts.next().unwrap_or("").to_string();
        let mut headers = std::collections::BTreeMap::new();
        let mut content_length: usize = 0;
        for line in lines {
            if let Some((k, v)) = line.split_once(':') {
                let key = k.trim().to_ascii_lowercase();
                let val = v.trim().to_string();
                if key == "content-length" {
                    content_length = val.parse().unwrap_or(0);
                }
                headers.insert(key, val);
            }
        }
        while buf.len() < header_end + content_length {
            let n = stream.read(&mut chunk).expect("read body");
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&chunk[..n]);
        }
        let body =
            String::from_utf8_lossy(&buf[header_end..header_end + content_length]).to_string();
        RecordedRequest {
            method,
            path,
            headers,
            body,
        }
    }

    fn prom_value(val: &str) -> String {
        serde_json::json!({
            "status": "success",
            "data": {
                "resultType": "vector",
                "result": [{"metric": {}, "value": [1765324800, val]}]
            }
        })
        .to_string()
    }

    fn prom_empty() -> String {
        serde_json::json!({
            "status": "success",
            "data": {"resultType": "vector", "result": []}
        })
        .to_string()
    }

    fn sample_prom_handler(req: &RecordedRequest) -> (u16, String) {
        let p = &req.path;
        if p.contains("trivy-operator") {
            (200, prom_value("1"))
        } else if p.contains("tetragon.*") || p.contains("kube_node_role") {
            (200, prom_value("2"))
        } else if p.contains("resource_name") {
            (200, prom_value("42"))
        } else if p.contains("trivy_image_sbom_components") {
            (200, prom_empty())
        } else if p.contains("severity%3D%22Critical%22")
            && p.contains("trivy_image_vulnerabilities")
        {
            (200, prom_value("1"))
        } else if p.contains("severity%3D%22High%22") && p.contains("trivy_image_vulnerabilities") {
            (200, prom_value("5"))
        } else if p.contains("trivy_image_exposedsecrets") {
            (200, prom_value("0"))
        } else if p.contains("trivy_resource_configaudits") && p.contains("High") {
            (200, prom_value("3"))
        } else if p.contains("tetragon_events_total") {
            (200, prom_value("120.4"))
        } else if p.contains("hubble_drop_total") {
            (200, prom_value("7.6"))
        } else {
            (200, prom_empty())
        }
    }

    #[test]
    fn debug_redacts_secrets_and_normalizes_timestamps() {
        let cfg = PublisherConfig {
            cluster_id: "kkamji-lab".to_string(),
            platform_api_url: "https://platform.kkamji.net/api/ingest/security-posture".to_string(),
            platform_ingest_token: "super-secret-ingest-token".to_string(),
            prometheus_url: "http://prom:9090".to_string(),
            alertmanager_url: "http://am:9093".to_string(),
            dependency_track_url: Some("http://dt:8080".to_string()),
            dependency_track_api_key: Some("odt_secret_api_key".to_string()),
            timeout: Duration::from_secs(10),
        };
        let dbg = format!("{cfg:?}");
        assert!(!dbg.contains("super-secret-ingest-token"));
        assert!(!dbg.contains("odt_secret_api_key"));
        assert!(dbg.contains("[REDACTED]"));

        assert_eq!(
            normalize_rfc3339_to_sec("2026-12-10T01:02:03.123456789Z"),
            Some("2026-12-10T01:02:03Z".to_string())
        );
        assert_eq!(
            sanitize_text("  line1\nline2\t ", 10),
            Some("line1 line".to_string())
        );
    }

    #[test]
    fn collects_and_publishes_v2_payload_with_dependency_track_metrics() {
        // 19 Prom queries + 1 Alertmanager + 1 Dependency-Track + 1 Platform POST = 22 requests
        let server = MockServer::start(22, |req| {
            if req.path.starts_with("/api/v1/query") {
                return sample_prom_handler(req);
            }
            if req.path.starts_with("/api/v2/alerts") {
                return (
                    200,
                    serde_json::json!([
                        {
                            "labels": {
                                "alertname": "TrivyCriticalVulnerabilityDetected",
                                "severity": "warning",
                                "category": "sbom",
                                "namespace": "security"
                            },
                            "annotations": {
                                "summary": "Critical CVE\nin image"
                            },
                            "startsAt": "2026-12-10T00:01:02.987654321Z"
                        },
                        {
                            "labels": {
                                "alertname": "UnrelatedAlert",
                                "severity": "critical",
                                "category": "infra"
                            }
                        }
                    ])
                    .to_string(),
                );
            }
            if req.path == "/api/v1/metrics/portfolio/current" {
                assert_eq!(
                    req.headers.get("x-api-key").map(String::as_str),
                    Some("dt-test-key")
                );
                return (
                    200,
                    serde_json::json!({
                        "critical": 2,
                        "high": 6,
                        "medium": 9,
                        "low": 14,
                        "unassigned": 1,
                        "kev": 1,
                        "projects": 12,
                        "vulnerableProjects": 4,
                        "components": 380,
                        "vulnerableComponents": 11,
                        "suppressed": 3,
                        "findingsTotal": 32,
                        "findingsAudited": 10,
                        "findingsUnaudited": 22,
                        "policyViolationsFail": 1,
                        "policyViolationsWarn": 2,
                        "policyViolationsInfo": 1,
                        "policyViolationsTotal": 4,
                        "policyViolationsAudited": 2,
                        "inheritedRiskScore": 42.6,
                        "lastOccurrence": 1796861040000i64
                    })
                    .to_string(),
                );
            }
            if req.path == "/api/ingest/security-posture" && req.method == "POST" {
                assert_eq!(
                    req.headers.get("authorization").map(String::as_str),
                    Some("Bearer ingest-test-token")
                );
                return (202, serde_json::json!({"accepted": true}).to_string());
            }
            (
                500,
                format!("unexpected request: {} {}", req.method, req.path),
            )
        });

        let config = PublisherConfig {
            cluster_id: "kkamji-lab".to_string(),
            platform_api_url: format!("{}/api/ingest/security-posture", server.base_url),
            platform_ingest_token: "ingest-test-token".to_string(),
            prometheus_url: server.base_url.clone(),
            alertmanager_url: server.base_url.clone(),
            dependency_track_url: Some(server.base_url.clone()),
            dependency_track_api_key: Some("dt-test-key".to_string()),
            timeout: Duration::from_secs(5),
        };
        let client = build_http_client(config.timeout).expect("client");
        let now = Utc
            .with_ymd_and_hms(2026, 12, 10, 0, 5, 0)
            .single()
            .unwrap();
        let snapshot = collect_snapshot(&client, &config, now).expect("collect");
        publish_snapshot(&client, &config, &snapshot).expect("publish");

        let recorded = server.finish();
        let post = recorded.last().expect("post request");
        let wire: serde_json::Value = serde_json::from_str(&post.body).expect("valid json");
        assert_eq!(wire["schemaVersion"], 2);
        assert_eq!(wire["sbom"]["sbomReports"], 0);
        assert!(wire["sbom"]["lastScanAt"].is_null());
        assert!(
            recorded
                .iter()
                .any(|req| req.path.contains("service%3D%22tetragon%22")
                    && req.path.contains("by+%28node%29"))
        );
        assert_eq!(wire["sbom"]["trackedWorkloads"], 42);
        assert_eq!(wire["dependencyTrack"]["status"], "ok");
        assert_eq!(wire["dependencyTrack"]["projects"], 12);
        assert_eq!(wire["dependencyTrack"]["vulnerabilities"]["kev"], 1);
        assert_eq!(wire["dependencyTrack"]["inheritedRiskScore"], 43);
        assert_eq!(
            wire["dependencyTrack"]["lastOccurrence"],
            "2026-12-10T00:04:00Z"
        );
        assert_eq!(wire["alerts"]["firingWarning"], 1);
        assert_eq!(wire["alerts"]["firingCritical"], 0);
        assert_eq!(
            wire["alerts"]["active"][0]["summary"],
            "Critical CVE in image"
        );
        assert_eq!(
            wire["alerts"]["active"][0]["startsAt"],
            "2026-12-10T00:01:02Z"
        );
    }

    #[test]
    fn rejects_untrusted_endpoints_and_incomplete_metrics() {
        assert!(validate_https_endpoint("DT", "https://sbom.example").is_ok());
        for url in [
            "http://sbom.example",
            "https://user@sbom.example",
            "https://sbom.example?query=1",
        ] {
            assert!(validate_https_endpoint("DT", url).is_err());
        }
        assert!(serde_json::from_str::<DtPortfolioMetrics>("{}").is_err());
        assert!(serde_json::from_str::<DtPortfolioMetrics>(r#"{"projects":3}"#).is_err());
    }

    #[test]
    fn degrades_gracefully_when_dependency_track_returns_error_or_empty() {
        let server = MockServer::start(21, |req| {
            if req.path.starts_with("/api/v1/query") {
                return sample_prom_handler(req);
            }
            if req.path.starts_with("/api/v2/alerts") {
                return (200, "[]".to_string());
            }
            if req.path == "/api/v1/metrics/portfolio/current" {
                return (401, "unauthorized".to_string());
            }
            (500, "unexpected".to_string())
        });

        let config = PublisherConfig {
            cluster_id: "kkamji-lab".to_string(),
            platform_api_url: format!("{}/api/ingest/security-posture", server.base_url),
            platform_ingest_token: "ingest-test-token".to_string(),
            prometheus_url: server.base_url.clone(),
            alertmanager_url: server.base_url.clone(),
            dependency_track_url: Some(server.base_url.clone()),
            dependency_track_api_key: Some("bad-key".to_string()),
            timeout: Duration::from_secs(5),
        };
        let client = build_http_client(config.timeout).expect("client");
        let now = Utc
            .with_ymd_and_hms(2026, 12, 10, 0, 5, 0)
            .single()
            .unwrap();
        let snapshot = collect_snapshot(&client, &config, now).expect("collect");
        let _ = server.finish();

        assert_eq!(snapshot.schema_version, SCHEMA_VERSION_V2);
        let dt = snapshot.dependency_track.expect("dt present");
        assert_eq!(dt.status, "unavailable");
        assert_eq!(dt.projects, 0);
        assert!(dt.last_occurrence.is_none());
    }

    #[test]
    fn emits_v1_without_dependency_track_when_dt_url_unset() {
        let server = MockServer::start(20, |req| {
            if req.path.starts_with("/api/v1/query") {
                return sample_prom_handler(req);
            }
            if req.path.starts_with("/api/v2/alerts") {
                return (200, "[]".to_string());
            }
            (500, "unexpected".to_string())
        });

        let config = PublisherConfig {
            cluster_id: "kkamji-lab".to_string(),
            platform_api_url: format!("{}/api/ingest/security-posture", server.base_url),
            platform_ingest_token: "ingest-test-token".to_string(),
            prometheus_url: server.base_url.clone(),
            alertmanager_url: server.base_url.clone(),
            dependency_track_url: None,
            dependency_track_api_key: None,
            timeout: Duration::from_secs(5),
        };
        let client = build_http_client(config.timeout).expect("client");
        let now = Utc
            .with_ymd_and_hms(2026, 12, 10, 0, 5, 0)
            .single()
            .unwrap();
        let snapshot = collect_snapshot(&client, &config, now).expect("collect");
        let _ = server.finish();

        assert_eq!(snapshot.schema_version, SCHEMA_VERSION_V1);
        assert!(snapshot.dependency_track.is_none());
        let encoded: serde_json::Value = serde_json::to_value(&snapshot).unwrap();
        assert!(encoded.get("dependencyTrack").is_none());
    }

    #[test]
    fn self_test_succeeds_offline() {
        let out = run_self_test().expect("self-test");
        let parsed: serde_json::Value = serde_json::from_str(&out).expect("json");
        assert_eq!(parsed["ok"], true);
        assert_eq!(parsed["binary"], "security-posture-publisher");
    }
}
