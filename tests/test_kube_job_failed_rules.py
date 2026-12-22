"""Offline tests exercise the actual rendered KubeJobFailed, not a copied expression."""
import copy
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

import yaml

import test_grafana_pvc_preparation as prep

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "charts/kube-prometheus-stack"
HELM = os.environ.get("HELM_BIN", "helm")
PROMTOOL = os.environ.get("PROMTOOL_BIN", "promtool")
# Immutable source anchor, not a mutable second copy of candidate values.
BASELINE = "fc09262727ab1cd6e6bd9f7247166a70f8b601e2"
TRIVY_EVENT_ROUTE = "ec7a8e5647f57577195dd1bfe0fd94a4b6ad84ca"


class HelmLoader(yaml.SafeLoader):
    """Pinned CRDs contain the unquoted enum scalar '='."""


HelmLoader.add_constructor("tag:yaml.org,2002:value", HelmLoader.construct_scalar)


def command(argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise AssertionError(f"command failed ({result.returncode}): {argv}\n{result.stderr}")
    return result.stdout


def render(chart=CHART):
    # Keep all render data in memory: it can contain Secret objects.
    text = command([HELM, "template", "kube-prometheus-stack", str(chart),
                    "-n", "monitoring", "--kube-version", "1.36.1", "--skip-tests",
                    "--include-crds", "-f", str(chart / "kkamji_local_values.yaml")])
    return [obj for obj in yaml.load_all(text, Loader=HelmLoader) if obj]


def job_failed_rules(objects):
    return [rule for obj in objects if obj["kind"] == "PrometheusRule"
            for group in obj["spec"]["groups"] for rule in group["rules"]
            if rule.get("alert") == "KubeJobFailed"]


def object_map(objects):
    result = {}
    for obj in objects:
        key = (obj["apiVersion"], obj["kind"], obj["metadata"].get("namespace", ""),
               obj["metadata"]["name"])
        if key in result:
            raise AssertionError(f"duplicate object identity: {key}")
        result[key] = obj
    return result


class KubeJobFailedRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = render()
        cls.rules = job_failed_rules(cls.objects)
        if len(cls.rules) != 1:
            raise AssertionError(f"expected exactly one KubeJobFailed, got {len(cls.rules)}")

    def test_complete_render_changes_only_the_job_failed_rule(self):
        archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", BASELINE,
                                           "charts/kube-prometheus-stack"])
        with tempfile.TemporaryDirectory(prefix="job-failed-baseline-") as tmp:
            with tarfile.open(fileobj=io.BytesIO(archive)) as source:
                source.extractall(tmp, filter="data")
            chart = Path(tmp) / "charts/kube-prometheus-stack"
            # The independently approved Trivy route postdates the Job rule baseline.
            route = Path("templates/alertmanager-discord-ces.yaml")
            (chart / route).write_bytes(subprocess.check_output([
                "git", "-C", str(ROOT), "show", f"{TRIVY_EVENT_ROUTE}:charts/kube-prometheus-stack/{route}"
            ]))
            baseline = render(chart)
            for relative in ["Chart.yaml", "Chart.lock", "charts/kube-prometheus-stack-92.3.0.tgz"]:
                self.assertEqual((CHART / relative).read_bytes(), (chart / relative).read_bytes())
        upstream = job_failed_rules(baseline)
        self.assertEqual(len(upstream), 1)
        self.assertEqual({k: v for k, v in self.rules[0].items() if k != "expr"},
                         {k: v for k, v in upstream[0].items() if k != "expr"})
        before = object_map(baseline)
        after = object_map(copy.deepcopy(self.objects))
        prep.revert_verified_monitoring_images(self, after)
        extra = ("monitoring.coreos.com/v1", "PrometheusRule", "monitoring",
                 "kube-prometheus-stack-kkamji-job-failed")
        self.assertEqual(set(after) - set(before), {extra})
        self.assertEqual(set(before) - set(after), set())
        self.assertEqual(after[extra]["spec"]["groups"],
                         [{"name": "kkamji.job-failed", "rules": self.rules}])
        del after[extra]
        for obj in before.values():
            if obj["kind"] == "PrometheusRule":
                for group in obj["spec"]["groups"]:
                    group["rules"] = [r for r in group["rules"] if r.get("alert") != "KubeJobFailed"]
        # Compare Secret objects privately, with no values in assertion output.
        for key in before:
            self.assertTrue(before[key] == after[key], f"unexpected object change: {key}")
        print(f"render contract: {len(baseline)} -> {len(self.objects)} objects; "
              "verified Job rule, Trivy route and image pins, vendor identical")

    def test_all_rendered_rules_parse_with_target_promtool(self):
        groups = [group for obj in self.objects if obj["kind"] == "PrometheusRule"
                  for group in obj["spec"]["groups"]]
        with tempfile.TemporaryDirectory(prefix="all-rendered-rules-") as tmp:
            path = Path(tmp) / "rules.yaml"
            path.write_text(yaml.safe_dump({"groups": groups}))
            print(command([PROMTOOL, "check", "rules", str(path)]).strip())

    def publisher_churn(self):
        chart = ROOT / "charts/security-observability"
        body = command([HELM, "template", "security-observability", str(chart), "-n", "security",
                        "-f", str(chart / "kkamji_local_values.yaml")])
        cron, = [o for o in yaml.safe_load_all(body) if o and o["kind"] == "CronJob"]
        spec = cron["spec"]
        self.assertEqual(spec["schedule"], "*/5 * * * *")
        self.assertEqual(spec["concurrencyPolicy"], "Forbid")
        self.assertNotIn("ttlSecondsAfterFinished", spec["jobTemplate"]["spec"])
        owner = cron["metadata"]["name"]
        labels = 'job="kube-state-metrics",namespace="security"'
        samples = [{"series": f'kube_cronjob_status_last_successful_time{{{labels},cronjob="{owner}"}}',
                    "values": "50+0x29 2000"}]
        alerts = []
        for start in range(0, 30, 5):
            job = f"{owner}-{start}"
            end = start + spec["failedJobsHistoryLimit"] * 5
            for metric, extra, value in [
                ("kube_job_failed", ',condition="true"', 1),
                ("kube_job_status_start_time", "", 100 + start * 60),
                ("kube_job_owner", f',owner_kind="CronJob",owner_name="{owner}",owner_is_controller="true"', 1),
            ]:
                points = ["_"] * start + [str(value)] * (min(end, 31) - start)
                if end < 30:  # The success at 30m does not evict another failed Job.
                    points.append("stale")
                samples.append({"series": f'{metric}{{{labels},job_name="{job}"{extra}}}',
                                "values": " ".join(points)})
        for minute in (14, 15, 20, 25, 29, 30):
            expected = []
            if 15 <= minute < 30:
                for start in range(0, minute - 14, 5):
                    if start + 25 <= minute:
                        continue
                    job = f"{owner}-{start}"
                    expected.append({"exp_labels": {"job": "kube-state-metrics", "namespace": "security",
                                                   "job_name": job, "condition": "true", "severity": "warning"},
                                     "exp_annotations": {
                                         "summary": "Job failed to complete.",
                                         "description": f"Job security/{job} failed to complete. Removing failed job "
                                                        "after investigation should clear this alert on cluster .",
                                         "runbook_url": "https://runbooks.prometheus-operator.dev/runbooks/kubernetes/kubejobfailed"}})
            alerts.append({"alertname": "KubeJobFailed", "eval_time": f"{minute}m", "exp_alerts": expected})
        return {"name": "publisher: six failures with history eviction then recovery", "interval": "1m",
                "input_series": samples, "alert_rule_test": alerts,
                "promql_expr_test": [{"expr": f"count(kube_job_failed{{{labels}}})", "eval_time": "30m",
                                     "exp_samples": [{"labels": "{}", "value": 5}]}]}

    def test_promtool_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="kube-job-failed-") as tmp:
            tmp = Path(tmp)
            rule_path = tmp / "rules.yaml"
            rule_path.write_text(yaml.safe_dump({"groups": [{"name": "rendered-job-failed",
                                                            "rules": self.rules}]}))
            source = (ROOT / "tests/prometheus/kube-job-failed.test.yaml").read_text()
            fixture = yaml.safe_load(source)
            publisher = source.replace("real-life-rpg-scheduler", "security-observability-posture-publisher")
            for case in yaml.safe_load(publisher.replace("real-life-rpg", "security"))["tests"]:
                case["name"] = "publisher: " + case["name"]
                fixture["tests"].append(case)
            fixture["tests"].append(self.publisher_churn())
            fixture["rule_files"] = [str(rule_path)]
            fixture_path = tmp / "test.yaml"
            fixture_path.write_text(yaml.safe_dump(fixture))
            command([PROMTOOL, "check", "rules", str(rule_path)])
            result = subprocess.run([PROMTOOL, "test", "rules", str(fixture_path)],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
