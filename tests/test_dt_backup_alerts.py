"""Exercise the actual Dependency-Track rules with the CI-pinned promtool."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


class BackupAlertTests(unittest.TestCase):
    def test_missing_signals_and_recovery(self):
        chart = Path(__file__).resolve().parents[1] / "charts/dependency-track"
        body = subprocess.check_output([
            os.environ.get("HELM_BIN", "helm"), "template", "dependency-track", str(chart), "-n", "security",
            "-f", str(chart / "kkamji_local_values.yaml"), "--set", "database.backup.phase=active",
            "--show-only", "templates/backup-alerts.tpl",
        ])
        spec = yaml.safe_load(body)["spec"]
        cnpg = 'namespace="security",job="security/dependency-track-db",pod="dependency-track-db-1"'
        node = 'job="node-exporter",instance="worker:9100",mountpoint="/"'
        samples = {
            "cnpg_collector_up": (cnpg, 1),
            "cnpg_collector_last_available_backup_timestamp": (cnpg, 100),
            "cnpg_collector_last_failed_backup_timestamp": (cnpg, 0),
            "cnpg_pg_stat_archiver_failed_count": (cnpg, 0),
            "cnpg_collector_pg_wal_archive_status": (cnpg + ',value="ready"', 0),
            "kube_pod_info": ('job="kube-state-metrics",namespace="security",pod="dependency-track-db-1",node="w1"', 1),
            "node_uname_info": ('job="node-exporter",instance="worker:9100",nodename="w1"', 1),
            "node_filesystem_avail_bytes": (node, 50),
            "node_filesystem_size_bytes": (node, 100),
        }
        cases = []
        for signal, (labels, normal) in samples.items():
            cases.append((signal, "DTrackMetricsMissing", "_x13 " + str(normal), 10, 13))
        cases.extend([
            ("cnpg_collector_last_failed_backup_timestamp", "DTrackBackupFailed", "200+0x4 0", 2, 5),
            ("node_filesystem_avail_bytes", "DTrackStorageLow", "10+0x6 50", 5, 7),
            ("cnpg_collector_pg_wal_archive_status", "DTrackWalBacklog", "21+0x16 0", 15, 17),
        ])
        tests = []
        for signal, alert, values, firing, recovery in cases:
            series = [{"series": name + "{" + labels + "}",
                       "values": values if name == signal else f"{normal}+0x20"}
                      for name, (labels, normal) in samples.items()]
            checks = [{"expr": 'count(ALERTS{alertname="' + alert + '",alertstate="firing"})',
                       "eval_time": f"{minute}m",
                       "exp_samples": [{"labels": "{}", "value": 1}] if minute == firing else []}
                      for minute in (firing - 1, firing, recovery)]
            tests.append({"name": signal + ": " + alert, "interval": "1m", "input_series": series,
                          "promql_expr_test": checks})
        tests.append({
            "name": "backup timestamps during a primary Pod IP change",
            "interval": "1m",
            "input_series": [
                {"series": 'cnpg_collector_last_' + metric + '_backup_timestamp{' + cnpg
                 + ',instance="' + instance + ':9187"}', "values": values}
                for instance, metric, values in [
                    ("old", "available", "300+0x5"),
                    ("old", "failed", "0+0x5"),
                    ("new", "available", "100+0x4 400"),
                    ("new", "failed", "200+0x5"),
                ]
            ],
            "promql_expr_test": [
                {"expr": 'count(ALERTS{alertname="DTrackBackupFailed",alertstate="firing",instance="new:9187"})',
                 "eval_time": "2m", "exp_samples": [{"labels": "{}", "value": 1}]},
                {"expr": 'ALERTS{alertname="DTrackBackupFailed"}', "eval_time": "5m", "exp_samples": []},
            ],
        })
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "rules.yaml").write_text(yaml.safe_dump(spec))
            (path / "fixture.yaml").write_text(yaml.safe_dump({
                "rule_files": ["rules.yaml"], "evaluation_interval": "1m", "tests": tests}))
            subprocess.run([os.environ.get("PROMTOOL_BIN", "promtool"), "test", "rules", "fixture.yaml"],
                           cwd=path, check=True)
