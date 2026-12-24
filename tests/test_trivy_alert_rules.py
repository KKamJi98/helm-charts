"""Exercise the actual Helm-rendered alert using synthetic Prometheus samples."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PG184 = "sha256:42708a75345b7a48fdd9257b071830783a97fd228529196b6313187a7198e185"
PG187 = "sha256:12865265f2a0f5bb63c3acd644bc8dc6c3bdf688e7c8a6cf77978d69bfbfca28"


def samples(digest=PG187, summary: int | None = 1, detail=1, copies=1, missing=None, **overrides):
    common = dict(name="scan", image_registry="ghcr.io", image_repository="cloudnative-pg/postgresql",
                  image_digest=digest, severity="High")
    labels = dict(secret_title="Asymmetric Private Key", secret_category="AsymmetricPrivateKey",
                  secret_target="/etc/ssl/private/ssl-cert-snakeoil.key", secret_rule_id="private-key")
    for key, value in overrides.items():
        (common if key in common else labels)[key] = value

    def series(metric, fields, value):
        dims = ",".join(f"{k}={json.dumps(v)}" for k, v in fields.items() if v is not None)
        return {"series": metric + "{" + dims + "}", "values": f"{value}x8"}

    if missing is not None:
        del labels[missing]
    rows = [] if summary is None else [series("trivy_image_exposedsecrets", common, summary)]
    for i in range(copies):
        if i:
            labels["secret_title"] = "second key"
        rows.append(series("trivy_exposedsecrets_info", {**common, **labels}, detail))
    return rows


class TrivyRules(unittest.TestCase):
    def test_dashboard_current_samples(self):
        dashboard = ROOT / "charts/security-observability/dashboards/security-sbom-overview.json"
        panels = {p["id"]: p for p in json.loads(dashboard.read_text())["panels"]}
        series = [
            'trivy_image_vulnerabilities{severity="Critical",namespace="lab",name="example"}',
            'trivy_image_vulnerabilities{severity="High",namespace="lab",name="example"}',
            'trivy_image_vulnerabilities{severity="Medium",namespace="lab",name="example"}',
            'trivy_image_exposedsecrets{namespace="lab"}',
            'trivy_resource_configaudits{namespace="lab",severity="High"}',
        ]
        cases = []
        for name, values, current, at in (
            ("no series", None, None, "1m"),
            ("past lookback", "7", None, "6m"),
            ("stale marker", "7 stale", None, "1m"),
            ("current zero", "7 0", 0, "1m"),
            ("current positive", "0 3", 3, "1m"),
        ):
            checks = []
            for panel_id in range(1, 7):
                target, = panels[panel_id]["targets"]
                self.assertIs(target.get("instant"), True)
                self.assertIs(target.get("range"), False)
                # Panel 5 counts a report even when its Critical sample is zero.
                value = 1 if panel_id == 5 else current
                checks.append({
                    "expr": target["expr"].replace("$namespace", "lab"),
                    "eval_time": at,
                    "exp_samples": [] if current is None else [{"labels": "{}", "value": value}],
                })
            cases.append({
                "name": name,
                "interval": "1m",
                "input_series": [{"series": metric, "values": values} for metric in series] if values else [],
                "promql_expr_test": checks,
            })
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "dashboard.yaml").write_text(yaml.safe_dump({"tests": cases}))
            tool = os.environ.get("PROMTOOL_BIN", "promtool")
            subprocess.run([tool, "test", "rules", "dashboard.yaml"], check=True, cwd=tmp, timeout=60)

    def test_exposed_secret_lifecycle(self):
        chart = ROOT / "charts/security-observability"
        rendered = subprocess.check_output([
            os.environ.get("HELM_BIN", "helm"), "template", "security-observability", str(chart),
            "-n", "security", "-f", str(chart / "kkamji_local_values.yaml"),
            "--show-only", "templates/prometheus-rules.yaml",
        ], text=True)
        spec = yaml.safe_load(rendered)["spec"]
        name = "TrivyExposedSecretDetected"
        rule, = [r for g in spec["groups"] for r in g["rules"] if r.get("alert") == name]
        self.assertEqual(rule["for"], "5m")
        self.assertEqual(rule["labels"], {"severity": "critical", "category": "sbom"})
        cases = []

        def case(title, data, count=1):
            expected = {"exp_labels": rule["labels"], "exp_annotations": {
                k: v.replace('{{ $value | printf "%.0f" }}', str(count))
                for k, v in rule["annotations"].items()}}
            cases.append({"name": title, "interval": "1m", "input_series": data, "alert_rule_test": [
                {"alertname": name, "eval_time": "4m", "exp_alerts": []},
                {"alertname": name, "eval_time": "5m", "exp_alerts": [expected] if count else []},
            ]})

        case("two verified digests", samples(PG184) + samples(), 0)
        case("changed digest", samples("sha256:" + "1" * 64))
        case("leading characters", samples("x" + PG184))
        case("trailing characters", samples(PG187 + "0"))
        case("other registry", samples(image_registry="other"))
        case("other repository", samples(image_repository="other"))
        case("other severity", samples(severity="Critical"))
        case("multiple findings", samples(summary=2), 2)
        case("two distinct keys", samples(copies=2))
        case("missing detail", samples(copies=0))
        case("missing summary", samples(summary=None))
        case("zero summary", samples(summary=0))
        case("unexpected value", samples(detail=2))
        case("mixed reports", samples(PG184) + samples(secret_target="other"))
        for key in ("secret_target", "secret_category", "secret_rule_id", "secret_title"):
            case("missing " + key, samples(missing=key))

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "rules.yaml").write_text(yaml.safe_dump(spec))
            Path(tmp, "cases.yaml").write_text(yaml.safe_dump({
                "rule_files": ["rules.yaml"], "evaluation_interval": "1m", "tests": cases}))
            tool = os.environ.get("PROMTOOL_BIN", "promtool")
            subprocess.run([tool, "check", "rules", "rules.yaml"], check=True, cwd=tmp, timeout=60)
            subprocess.run([tool, "test", "rules", "cases.yaml"], check=True, cwd=tmp, timeout=60)

class CriticalChanges(unittest.TestCase):
    @staticmethod
    def render(chart, namespace, template=None):
        root = ROOT / "charts" / chart
        args = [os.environ.get("HELM_BIN", "helm"), "template", chart, str(root), "-n", namespace,
                "-f", str(root / "kkamji_local_values.yaml")]
        if template:
            args += ["--show-only", "templates/" + template]
        return [d for d in yaml.safe_load_all(subprocess.check_output(args, text=True)) if d]

    def test_critical_detail_only(self):
        docs = self.render("trivy-operator", "security")
        config, = [d["data"] for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "trivy-operator-config"]
        self.assertEqual(config["OPERATOR_METRICS_VULN_ID_ENABLED"], "true")
        sm, = [d for d in docs if d["kind"] == "ServiceMonitor"]
        self.assertEqual(sm["spec"]["endpoints"][0]["metricRelabelings"], [{
            "action": "drop", "sourceLabels": ["__name__", "severity"],
            "regex": "trivy_vulnerability_id;(High|Medium|Low|Unknown)"}])

    def test_event_route_is_not_a_recovery(self):
        ces, = self.render("kube-prometheus-stack", "monitoring", "alertmanager-discord-ces.yaml")
        text = ces["spec"]["externalSecretSpec"]["target"]["template"]["data"]["alertmanager.yaml"]
        cfg = yaml.safe_load(text)
        routes = cfg["route"]["routes"]
        self.assertEqual(routes[-2]["receiver"], "discord-trivy-events")
        self.assertEqual(routes[-2]["matchers"], ['severity = "warning"', 'notification = "trivy-event"'])
        self.assertEqual(routes[-1]["receiver"], "discord-warning")
        receivers = {r["name"]: r["discord_configs"][0] for r in cfg["receivers"] if "discord_configs" in r}
        event = receivers["discord-trivy-events"]
        self.assertFalse(event["send_resolved"])
        self.assertTrue(receivers["discord-warning"]["send_resolved"])
        self.assertEqual(event["webhook_url"], receivers["discord-warning"]["webhook_url"])

    def test_alert_transitions(self):
        rules, = self.render("security-observability", "security", "prometheus-rules.yaml")
        spec = rules["spec"]
        alerts = {r["alert"]: r for g in spec["groups"] for r in g["rules"] if "alert" in r}
        names = ["TrivyCriticalVulnerabilityDetected", "TrivyCriticalFixAvailable",
                 "TrivyCriticalRecovered", "TrivyCriticalWeekly", "TrivyCriticalDetailMissing"]
        self.assertTrue(set(names) <= alerts.keys())
        for name in names[:-1]:
            self.assertEqual(alerts[name]["labels"]["notification"], "trivy-event")
        self.assertNotIn("notification", alerts[names[-1]]["labels"])
        self.assertEqual(alerts["TrivyOperatorScrapeDown"]["for"], "10m")
        cases = []
        base = 'namespace="apps",resource_kind="ReplicaSet",container_name="api",severity="Critical"'

        def samples_for(rs, values, *findings, deployment="store"):
            key = f'{base},resource_name="{rs}",name="report-{rs}"'
            owner = f'namespace="apps",replicaset="{rs}",owner_kind="Deployment",owner_name="{deployment}",owner_is_controller="true"'
            rows = [(f'kube_replicaset_owner{{{owner}}}', '1x240'),
                    (f'trivy_image_vulnerabilities{{{key}}}', values)]
            for cve, fix, data in findings:
                labels = f'{key},vuln_id="{cve}",resource="lib",fixed_version="{fix}"'
                rows.append((f'trivy_vulnerability_id{{{labels}}}', data))
            return rows

        def case(title, rows, checks, up="1x240"):
            rows = rows + [('up{job="trivy-operator"}', up)]
            cases.append({"name": title, "interval": "30s",
                          "input_series": [{"series": k, "values": v} for k, v in rows],
                          "promql_expr_test": [
                              {"expr": 'count(ALERTS{alertstate="firing",alertname="' + names[i] + '"}) or vector(0)',
                               "eval_time": f"{minute}m", "exp_samples": [{"labels": "{}", "value": count}]}
                              for minute, i, count in checks]})

        one = samples_for("a", "1x240", ("CVE-A", "", "1x240"))
        case("new then unchanged", one, [(14, 0, 0), (16, 0, 1), (32, 0, 0), (100, 0, 0), (100, 4, 0)])
        case("observed before startup", one, [(46, 0, 0), (54, 0, 0)], "_x59 1x180")
        case("same count replacement", samples_for("a", "1x240", ("CVE-A", "", "1x79 stale"),
             ("CVE-B", "", "_x79 1x160")), [(50, 0, 0), (56, 0, 1), (56, 2, 1), (90, 2, 0)])
        case("fixed version added", samples_for("a", "1x240", ("CVE-A", "", "1x79 stale"),
             ("CVE-A", "2.0", "_x79 1x160")), [(43, 1, 1), (56, 0, 0), (56, 2, 0), (90, 1, 0)])
        case("another deployment", one + samples_for("b", "_x79 1x160", ("CVE-A", "", "_x79 1x160"),
             deployment="cart"), [(56, 0, 1), (90, 0, 0)])
        case("same owner rollout", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale")) +
             samples_for("b", "_x79 1x160", ("CVE-A", "", "_x79 1x160")), [(56, 0, 0), (56, 2, 0)])
        case("scan gap", samples_for("a", "1x79 stale _x59 1x99", ("CVE-A", "", "1x79 stale _x59 1x99")),
             [(60, 2, 0), (87, 0, 0)], "1x79 0x60 1x99")
        case("details lost", samples_for("a", "1x240", ("CVE-A", "", "1x79 stale")),
             [(56, 2, 0), (56, 4, 1)])
        case("report gone", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale")), [(56, 2, 0)])
        case("clean and recurrent", samples_for("a", "1x79 0x60 1x99", ("CVE-A", "", "1x79 stale _x59 1x99")),
             [(49, 2, 0), (56, 2, 1), (70, 2, 0), (87, 0, 1)])
        sidecar = [(k.replace('container_name="api"', 'container_name="sidecar"'), v)
                   for k, v in samples_for("b", "0x240")]
        case("missing report is not a clean sibling", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale"))
             + sidecar, [(56, 2, 0)])
        case("missing detail on another report", one + samples_for("b", "1x240"), [(56, 4, 1)])
        case("lost positive, clean peer", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale"))
             + samples_for("b", "0x240"), [(56, 2, 0)])
        case("fix before confirmation", samples_for("a", "1x240", ("CVE-A", "", "1x7 stale"),
             ("CVE-A", "2.0", "_x7 1x232")), [(14, 1, 0), (18, 1, 1), (35, 1, 0)])
        case("owner rollout during warmup", samples_for("a", "1x69 stale", ("CVE-A", "", "1x69 stale"))
             + samples_for("b", "_x69 1x170", ("CVE-A", "", "_x69 1x170")),
             [(46, 0, 0), (54, 0, 0)], "_x59 1x180")
        case("existing version before startup", samples_for("a", "1x240", ("CVE-A", "2.0", "1x240")),
             [(48, 1, 0), (54, 1, 0)], "_x59 1x180")
        retired = [(metric + '{namespace="apps",replicaset="a"}', '1x79 0x160') for metric in
                   ("kube_replicaset_spec_replicas", "kube_replicaset_status_replicas")]
        case("retired replica set with clean successor", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale"))
             + samples_for("b", "_x79 0x160") + retired, [(49, 2, 0), (56, 2, 1)])
        case("scale down still pending", samples_for("a", "1x79 stale", ("CVE-A", "", "1x79 stale"))
             + samples_for("b", "0x240") + retired[:1], [(56, 2, 0)])
        case("unconfirmed transient", samples_for("a", "1x10 0x228", ("CVE-A", "", "1x10 stale")),
             [(16, 0, 0), (23, 2, 0)])
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "rules.yaml").write_text(yaml.safe_dump(spec))
            Path(tmp, "cases.yaml").write_text(yaml.safe_dump({
                "rule_files": ["rules.yaml"], "evaluation_interval": "30s", "tests": cases}))
            subprocess.run([os.environ.get("PROMTOOL_BIN", "promtool"), "test", "rules", "cases.yaml"],
                           check=True, cwd=tmp, timeout=90)

    def test_weekly_window(self):
        rules, = self.render("security-observability", "security", "prometheus-rules.yaml")
        weekly, = [r for g in rules["spec"]["groups"] for r in g["rules"] if r.get("alert") == "TrivyCriticalWeekly"]
        # promtool starts at Thursday 00:00 UTC; minute 5760 is Monday 09:00 KST.
        case = {"interval": "1m", "input_series": [
            {"series": 'trivy:critical:present{vuln_id="CVE-A",workload="' + key + '"}', "values": "1x5771"}
            for key in ("api", "db")], "promql_expr_test": [
                {"expr": weekly["expr"], "eval_time": f"{minute}m",
                 "exp_samples": [{"labels": '{cve="CVE-A"}', "value": 2}] if firing else []}
                for minute, firing in [(5759, False), (5760, True), (5769, True), (5770, False)]]}
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "weekly.yaml").write_text(yaml.safe_dump({"tests": [case]}))
            subprocess.run([os.environ.get("PROMTOOL_BIN", "promtool"), "test", "rules", "weekly.yaml"],
                           check=True, cwd=tmp, timeout=60)
