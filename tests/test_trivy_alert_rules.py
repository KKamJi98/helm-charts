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
