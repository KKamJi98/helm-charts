"""Offline validation tests for homelab security & SBOM Helm charts."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
HELM = os.environ.get("HELM_BIN", "helm")
EXPECTED_DT_CHART_SHA256 = (
    "a60fdb77d4d47f5f7507afc7034dc4be74dec96b904887d7acabbf5999ba4175"
)
EXPECTED_DT_APISERVER_IMAGE = (
    "ghcr.io/dependencytrack/apiserver"
    "@sha256:d676e488cd25b4d4fc20c0354521ae0a647778da2c8bb81482b8959c32474535"
)
EXPECTED_DT_FRONTEND_IMAGE = (
    "ghcr.io/dependencytrack/frontend"
    "@sha256:14520c3742eecb1cb20d76824468264db56c40ead217445ac57a558c68b2d2a3"
)
EXPECTED_CNPG_IMAGE = (
    "ghcr.io/cloudnative-pg/postgresql:18.7-system-trixie"
    "@sha256:12865265f2a0f5bb63c3acd644bc8dc6c3bdf688e7c8a6cf77978d69bfbfca28"
)


def run_helm(args):
    result = subprocess.run([HELM, *args], capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(
            f"helm {' '.join(args)} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return result.stdout


def run_helm_expect_failure(args):
    result = subprocess.run([HELM, *args], capture_output=True, text=True, timeout=120)
    if result.returncode == 0:
        raise AssertionError(
            f"expected helm {' '.join(args)} to fail, but it succeeded"
        )
    return result.stderr + "\n" + result.stdout


def parse_yaml_docs(rendered):
    return [doc for doc in yaml.safe_load_all(rendered) if doc]


def assert_no_duplicate_env_names(testcase, docs):
    for doc in docs:
        kind = doc.get("kind")
        pod_spec = None
        if kind in ("Deployment", "StatefulSet", "DaemonSet"):
            pod_spec = doc["spec"]["template"]["spec"]
        elif kind == "CronJob":
            pod_spec = doc["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        if not pod_spec:
            continue
        for container in pod_spec.get("containers", []) + pod_spec.get("initContainers", []):
            names = [e["name"] for e in container.get("env", [])]
            testcase.assertEqual(
                len(names),
                len(set(names)),
                f"duplicate env names in {kind}/{doc['metadata']['name']}/{container['name']}: {names}",
            )


class SecuritySbomChartsTests(unittest.TestCase):
    def test_dependency_track_backup_requires_prometheus_selection(self):
        chart = ROOT / "charts/dependency-track"
        args = ["template", "dependency-track", str(chart), "-f", str(chart / "kkamji_local_values.yaml"),
                "-n", "security", "--set", "database.backup.phase=active"]
        for setting in ("enabled=false", "enabled=true", "releaseLabel=other", "releaseLabel="):
            with self.subTest(setting=setting):
                invalid = args + ["--set-string", "database.monitoring." + setting]
                self.assertIn("backup requires", run_helm_expect_failure(invalid))

    def test_dependency_track_backup_is_opt_in_and_isolated(self):
        chart = ROOT / "charts/dependency-track"
        args = ["template", "dependency-track", str(chart), "-f", str(chart / "kkamji_local_values.yaml")]

        def render(phase):
            docs = parse_yaml_docs(run_helm(args + ["-n", "security", "--set", f"database.backup.phase={phase}"]))
            return {(d["kind"], d["metadata"]["name"]): d for d in docs}

        for phase in ("credentials", "active"):
            for setting in ("database.enabled=false", "externalSecrets.enabled=false",
                            "database.enabled=true", "externalSecrets.enabled=true",
                            "externalSecrets.database.targetSecretName=dependency-track-backup-s3",
                            "externalSecrets.kek.targetSecretName=dependency-track-backup-s3"):
                with self.subTest(phase=phase, setting=setting):
                    invalid = args + ["-n", "security", "--set", f"database.backup.phase={phase}",
                                      "--set-string", setting]
                    self.assertIn("backup requires", run_helm_expect_failure(invalid))

        default = parse_yaml_docs(run_helm(["template", "dependency-track", str(chart), "-n", "security"]))
        self.assertFalse(any(d["kind"] == "ScheduledBackup" or
                             d["kind"] == "Cluster" and "backup" in d["spec"] for d in default))
        original = render("disabled")
        cluster = ("Cluster", "dependency-track-db")
        secret = ("ExternalSecret", "dependency-track-backup-s3")
        schedule = ("ScheduledBackup", "dependency-track-db-backup")
        self.assertNotIn("backup", original[cluster]["spec"])
        self.assertNotIn(secret, original)
        self.assertNotIn(schedule, original)
        prepared = render("credentials")
        es = prepared.pop(secret, None)
        self.assertIsNotNone(es)
        self.assertEqual(prepared, original)
        self.assertEqual(es["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "-2")
        spec = es["spec"]
        self.assertEqual(spec["secretStoreRef"], {"name": "parameter-store", "kind": "ClusterSecretStore"})
        self.assertEqual(spec["target"]["creationPolicy"], "Orphan")
        self.assertEqual(spec["target"]["deletionPolicy"], "Retain")
        self.assertEqual(spec["target"]["name"], secret[1])
        self.assertEqual(spec["target"]["template"]["data"], {"AWS_REGION": "ap-northeast-2"})
        self.assertEqual(spec["target"]["template"]["mergePolicy"], "Merge")
        self.assertEqual({d["remoteRef"]["key"] for d in spec["data"]}, {"/kkamji/security/dependency-track/backup-s3"})
        self.assertEqual({d["secretKey"]: d["remoteRef"]["property"] for d in spec["data"]},
                         {"ACCESS_KEY_ID": "access_key_id", "ACCESS_SECRET_KEY": "secret_access_key"})
        active = render("active")
        self.assertEqual(active.pop(secret), es)
        job = active.pop(schedule)["spec"]
        self.assertEqual(job["cluster"], {"name": cluster[1]})
        self.assertEqual(job["method"], "barmanObjectStore")
        self.assertEqual(job["schedule"], "0 30 18 * * *")
        self.assertIs(job["immediate"], False)
        self.assertIs(job["suspend"], False)
        self.assertEqual(job["backupOwnerReference"], "cluster")
        backup = active[cluster]["spec"].pop("backup")
        rule = active.pop(("PrometheusRule", "dependency-track-db-safety"))
        self.assertEqual(rule["metadata"]["labels"]["release"], "kube-prometheus-stack")
        self.assertEqual({r["alert"] for r in rule["spec"]["groups"][0]["rules"]}, {
            "DTrackWalFailures", "DTrackWalBacklog", "DTrackBackupAge", "DTrackBackupFailed",
            "DTrackStorageLow", "DTrackMetricsMissing"})
        self.assertEqual(active, original)
        self.assertNotIn("retentionPolicy", backup)
        store = backup["barmanObjectStore"]
        self.assertEqual(store["destinationPath"], "s3://kkamji-dependency-track-pg-backup/dependency-track")
        self.assertEqual(store["serverName"], cluster[1])
        drill = yaml.safe_load((ROOT / "examples/dependency-track-recovery.yaml.in").read_text())
        self.assertEqual(drill["metadata"], {"namespace": "dtrack-restore-isolated", "name": "dtrack-recovery-drill"})
        clone = drill["spec"]
        self.assertNotIn("backup", clone)
        self.assertNotIn("plugins", clone)
        self.assertEqual(clone["imageName"], original[cluster]["spec"]["imageName"])
        self.assertEqual(clone["bootstrap"], {"recovery": {"source": "source-dtrack",
            "database": "dtrack", "owner": "dtrack", "recoveryTarget": {
            "backupID": "${VERIFIED_BACKUP_ID}", "targetImmediate": True}}})
        source, = clone["externalClusters"]
        self.assertEqual(source["name"], "source-dtrack")
        archive = source["barmanObjectStore"]
        self.assertEqual(set(archive), {"serverName", "destinationPath", "s3Credentials"})
        for key in ("serverName", "destinationPath"):
            self.assertEqual(archive[key], store[key])
        self.assertEqual(set(archive["s3Credentials"]), {"accessKeyId", "secretAccessKey", "region"})
        for field, key in (("accessKeyId", "ACCESS_KEY_ID"), ("secretAccessKey", "ACCESS_SECRET_KEY"), ("region", "AWS_REGION")):
            self.assertEqual(archive["s3Credentials"][field], {"name": "dependency-track-restore-readonly", "key": key})
            self.assertEqual(store["s3Credentials"][field], {"name": secret[1], "key": key})
        for field in ("wal", "data"):
            self.assertEqual(store[field], {"encryption": "AES256", "compression": "gzip"})
        for ns, override in [("other", ""), ("security", ",database.enabled=false"),
                             ("security", ",database.monitoring.enabled=false"),
                             ("security", ",externalSecrets.enabled=false"), ("security", ",database.name=postgres"),
                             ("security", ",externalSecrets.secretStoreRef.name=other")]:
            self.assertIn("backup requires", run_helm_expect_failure(args + ["-n", ns, "--set", "database.backup.phase=active" + override]))
        self.assertIn("invalid backup phase", run_helm_expect_failure(args + ["-n", "security", "--set", "database.backup.phase=typo"]))

    def test_dependency_track_v5_vendored_checksum_and_profiles(self):
        chart = ROOT / "charts/dependency-track"
        values = chart / "kkamji_local_values.yaml"
        tgz = chart / "charts/dependency-track-2.11.0.tgz"
        self.assertTrue(tgz.is_file(), "vendored dependency-track-2.11.0.tgz missing")
        actual_sha = hashlib.sha256(tgz.read_bytes()).hexdigest()
        self.assertEqual(actual_sha, EXPECTED_DT_CHART_SHA256)

        # Default profile stays internal ClusterIP (zero Ingress, zero HTTPRoute, zero raw Secret).
        run_helm(["lint", str(chart)])
        default_rendered = run_helm(
            [
                "template",
                "dependency-track",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "--skip-tests",
            ]
        )
        default_docs = parse_yaml_docs(default_rendered)
        self.assertEqual([d for d in default_docs if d.get("kind") == "Ingress"], [])
        self.assertEqual([d for d in default_docs if d.get("kind") == "HTTPRoute"], [])
        self.assertEqual([d for d in default_docs if d.get("kind") == "Secret"], [])
        self.assertNotIn("operator: Exists", default_rendered)
        assert_no_duplicate_env_names(self, default_docs)

        # The bootstrap override disables public routing without changing the production profile.
        run_helm(["lint", str(chart), "-n", "security", "-f", str(values)])
        rendered = run_helm(
            [
                "template",
                "dependency-track",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "--skip-tests",
                "-f",
                str(values),
                "--set",
                "dependency-track.httpRoute.enabled=false",
            ]
        )
        self.assertNotIn("operator: Exists", rendered)
        docs = parse_yaml_docs(rendered)
        assert_no_duplicate_env_names(self, docs)
        self.assertEqual([d for d in docs if d.get("kind") == "Ingress"], [])
        self.assertEqual([d for d in docs if d.get("kind") == "Secret"], [])

        # Envoy Gateway HTTPRoute contract
        self.assertFalse(any(d.get("kind") == "HTTPRoute" for d in docs))
        policy = next(d for d in docs if d.get("kind") == "NetworkPolicy")
        self.assertEqual(policy["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "-2")
        self.assertEqual([r["ports"][0]["port"] for r in policy["spec"]["ingress"]], [9000])
        routed = parse_yaml_docs(run_helm([
            "template", "dependency-track", str(chart), "-n", "security",
            "-f", str(values),
        ]))
        allowed = next(d for d in routed if d.get("kind") == "NetworkPolicy")["spec"]["ingress"][1]
        self.assertEqual(allowed["ports"], [{"protocol": "TCP", "port": 8080}])
        self.assertEqual(allowed["from"][0]["podSelector"]["matchLabels"]["gateway.envoyproxy.io/owning-gateway-name"], "kkamji")
        routes = [d for d in routed if d.get("kind") == "HTTPRoute"]
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route["spec"]["hostnames"], ["sbom.kkamji.net"])
        self.assertEqual(
            route["spec"]["parentRefs"],
            [
                {
                    "group": "gateway.networking.k8s.io",
                    "kind": "Gateway",
                    "name": "kkamji",
                    "namespace": "envoy-gateway-system",
                    "sectionName": "https",
                }
            ],
        )
        rules = route["spec"]["rules"]
        self.assertEqual(rules[0]["matches"][0]["path"]["value"], "/api")
        self.assertEqual(rules[0]["backendRefs"][0]["name"], "dependency-track-api-server")
        self.assertEqual(rules[0]["backendRefs"][0]["port"], 8080)
        self.assertEqual(rules[1]["matches"][0]["path"]["value"], "/")
        self.assertEqual(rules[1]["backendRefs"][0]["name"], "dependency-track-frontend")
        self.assertEqual(rules[1]["backendRefs"][0]["port"], 8080)

        # Dedicated CNPG Cluster contract
        clusters = [d for d in docs if d.get("kind") == "Cluster"]
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(cluster["metadata"]["name"], "dependency-track-db")
        self.assertEqual(cluster["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "-1")
        self.assertEqual(
            cluster["metadata"]["annotations"]["argocd.argoproj.io/sync-options"],
            "Prune=false,Delete=false",
        )
        self.assertEqual(cluster["spec"]["instances"], 1)
        self.assertEqual(cluster["spec"]["imageName"], EXPECTED_CNPG_IMAGE)
        self.assertFalse(cluster["spec"]["enableSuperuserAccess"])
        self.assertEqual(cluster["spec"]["storage"]["size"], "20Gi")
        self.assertEqual(cluster["spec"]["storage"]["storageClass"], "local-path")
        self.assertIn(
            "CREATE EXTENSION IF NOT EXISTS pg_trgm;",
            cluster["spec"]["bootstrap"]["initdb"]["postInitApplicationSQL"],
        )
        self.assertTrue(cluster["spec"].get("affinity"))

        # ExternalSecrets contract (external-secrets.io/v1, Orphan + Retain, wave -2)
        es_list = [d for d in docs if d.get("kind") == "ExternalSecret"]
        self.assertIn("backup", cluster["spec"])
        self.assertEqual(sum(d["kind"] == "ScheduledBackup" for d in docs), 1)
        self.assertEqual(len(es_list), 3)
        es_by_name = {d["metadata"]["name"]: d for d in es_list}
        self.assertEqual(set(es_by_name), {"dependency-track-db-app", "dependency-track-kek", "dependency-track-backup-s3"})
        for es in es_list:
            self.assertEqual(es["apiVersion"], "external-secrets.io/v1")
            self.assertEqual(es["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "-2")
            self.assertEqual(es["spec"]["secretStoreRef"]["name"], "parameter-store")
            self.assertEqual(es["spec"]["secretStoreRef"]["kind"], "ClusterSecretStore")
            self.assertEqual(es["spec"]["target"]["creationPolicy"], "Orphan")
            self.assertEqual(es["spec"]["target"]["deletionPolicy"], "Retain")
        self.assertEqual(
            es_by_name["dependency-track-db-app"]["spec"]["data"][0]["remoteRef"]["key"],
            "/kkamji/security/dependency-track/database",
        )
        self.assertEqual(
            es_by_name["dependency-track-kek"]["spec"]["data"][0]["remoteRef"]["key"],
            "/kkamji/security/dependency-track/kek",
        )

        # Deployments: digest pins, no-surge API rollout, worker affinity, relative API_BASE_URL
        deployments = {d["metadata"]["name"]: d for d in docs if d.get("kind") == "Deployment"}
        api_dep = deployments["dependency-track-api-server"]
        fe_dep = deployments["dependency-track-frontend"]
        self.assertEqual(
            api_dep["spec"]["template"]["spec"]["containers"][0]["image"],
            EXPECTED_DT_APISERVER_IMAGE,
        )
        self.assertEqual(
            fe_dep["spec"]["template"]["spec"]["containers"][0]["image"],
            EXPECTED_DT_FRONTEND_IMAGE,
        )
        self.assertEqual(api_dep["spec"]["strategy"]["rollingUpdate"]["maxSurge"], 0)
        self.assertTrue(api_dep["spec"]["template"]["spec"].get("affinity"))
        self.assertTrue(fe_dep["spec"]["template"]["spec"].get("affinity"))
        fe_env = {e["name"]: e.get("value") for e in fe_dep["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(fe_env["API_BASE_URL"], "")

        # Namespace isolation check
        custom_args = [
            "template", "dependency-track", str(chart), "-n", "custom-sec",
            "--kube-version", "1.36.1", "--skip-tests", "-f", str(values),
        ]
        self.assertIn("backup requires", run_helm_expect_failure(custom_args))
        custom_ns_rendered = run_helm(custom_args + ["--set", "database.backup.phase=disabled"])
        self.assertIn(
            "dependency-track-db-rw.custom-sec.svc.cluster.local:5432/dtrack",
            custom_ns_rendered,
        )
        custom_docs = parse_yaml_docs(custom_ns_rendered)
        sm = next(d for d in custom_docs if d.get("kind") == "ServiceMonitor")
        self.assertEqual(sm["spec"]["namespaceSelector"]["matchNames"], ["custom-sec"])

        # Negative probes: ingress+httpRoute conflict and v4 image tag must fail
        err_route = run_helm_expect_failure(
            [
                "template",
                "dependency-track",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "--skip-tests",
                "-f",
                str(values),
                "--set",
                "dependency-track.ingress.enabled=true",
                "--set",
                "dependency-track.httpRoute.enabled=true",
            ]
        )
        self.assertIn("ingress", err_route.lower())
        err_v4 = run_helm_expect_failure(
            [
                "template",
                "dependency-track",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "--skip-tests",
                "-f",
                str(values),
                "--set",
                "dependency-track.apiServer.image.tag=4.13.6",
            ]
        )
        self.assertIn("4.13.6", err_v4)

    def test_trivy_operator_runtime_only_client_server_profile(self):
        chart = ROOT / "charts/trivy-operator"
        values = chart / "kkamji_local_values.yaml"
        run_helm(["lint", str(chart), "-f", str(values)])
        rendered = run_helm(
            [
                "template",
                "trivy-operator",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
            ]
        )
        self.assertNotIn("operator: Exists", rendered)
        # Enterprise 2-tier split: Dependency-Track owns SBOMs; Trivy Operator stays runtime-only.
        self.assertIn('OPERATOR_SBOM_GENERATION_ENABLED: "false"', rendered)
        self.assertIn('OPERATOR_BUILT_IN_TRIVY_SERVER: "true"', rendered)
        self.assertIn('OPERATOR_CONCURRENT_SCAN_JOBS_LIMIT: "1"', rendered)
        self.assertIn("ci-pr,ci-full", rendered)
        self.assertIn("kind: ServiceMonitor", rendered)
        self.assertIn("release: kube-prometheus-stack", rendered)
        docs = parse_yaml_docs(rendered)
        assert_no_duplicate_env_names(self, docs)
        trivy_cfg = next(
            d
            for d in docs
            if d.get("kind") == "ConfigMap"
            and d["metadata"]["name"] == "trivy-operator-trivy-config"
        )
        self.assertEqual(trivy_cfg["data"]["trivy.mode"], "ClientServer")
        self.assertEqual(trivy_cfg["data"]["trivy.severity"], "HIGH,CRITICAL")
        sts = next(d for d in docs if d.get("kind") == "StatefulSet" and d["metadata"]["name"] == "trivy-server")
        tag = "0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
        self.assertEqual(trivy_cfg["data"]["trivy.tag"], tag)
        self.assertEqual(trivy_cfg["data"]["trivy.repository"], "mirror.gcr.io/aquasec/trivy")
        self.assertEqual(sts["spec"]["replicas"], 1)
        self.assertEqual(sts["spec"]["template"]["spec"]["containers"][0]["image"], f"mirror.gcr.io/aquasec/trivy:{tag}")
        self.assertFalse(sts["spec"]["template"]["spec"].get("tolerations"))
        operator_cfg = next(d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "trivy-operator")
        scan_affinity = json.loads(operator_cfg["data"]["scanJob.affinity"])
        pvc = sts["spec"]["volumeClaimTemplates"][0]["spec"]
        self.assertEqual(pvc["storageClassName"], "local-path")
        self.assertEqual(pvc["resources"]["requests"]["storage"], "5Gi")
        op_dep = next(d for d in docs if d.get("kind") == "Deployment" and d["metadata"]["name"] == "trivy-operator")
        operator = op_dep["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(
            operator["image"],
            "mirror.gcr.io/aquasec/trivy-operator:0.37.0@sha256:4dfe61ed257069e865b695f4bf9b7a03c858507aa14a281358902c7716048a46",
        )
        self.assertEqual(op_dep["spec"]["template"]["spec"]["affinity"], scan_affinity)
        required = scan_affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(required["nodeSelectorTerms"][0]["matchExpressions"][0]["values"], ["k8s-w1", "k8s-w2"])

    def test_tetragon_worker_only_and_audit_policy(self):
        chart = ROOT / "charts/tetragon"
        values = chart / "kkamji_local_values.yaml"
        run_helm(["lint", str(chart), "-f", str(values)])
        rendered = run_helm(
            [
                "template",
                "tetragon",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
            ]
        )
        # CRITICAL guard: k8s-m1 sits at >90% RAM, so upstream operator: Exists must NOT appear.
        self.assertNotIn("operator: Exists", rendered)
        self.assertIn("kind: TracingPolicy", rendered)
        policy = next(d for d in parse_yaml_docs(rendered) if d.get("kind") == "TracingPolicy")
        self.assertEqual(policy["metadata"]["name"], "homelab-sensitive-file-read-audit")
        self.assertEqual(policy["metadata"]["annotations"], {
            "argocd.argoproj.io/sync-options": "SkipDryRunOnMissingResource=true",
            "argocd.argoproj.io/sync-wave": "1",
        })
        self.assertNotIn("action: Sigkill", rendered)
        self.assertIn("release: kube-prometheus-stack", rendered)
        self.assertIn("export-stdout", rendered)

    def test_security_observability_dashboards_rules_and_rust_publisher(self):
        chart = ROOT / "charts/security-observability"
        values = chart / "kkamji_local_values.yaml"
        run_helm(["lint", str(chart), "-f", str(values)])
        rendered = run_helm(
            [
                "template",
                "security-observability",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
                "--set",
                "posturePublisher.enabled=false",
            ]
        )
        self.assertIn("kind: ServiceMonitor", rendered)
        self.assertIn("security-observability-hubble-metrics", rendered)
        loki = next(
            doc
            for doc in rendered.split("\n---")
            if "name: security-observability-loki-metrics\n" in doc
        )
        self.assertIn(
            'key: prometheus.io/service-monitor\n        operator: NotIn\n        values: ["false"]',
            loki,
        )
        self.assertIn("kind: PrometheusRule", rendered)
        self.assertIn("TrivyCriticalVulnerabilityDetected", rendered)
        rules = next(d for d in yaml.safe_load_all(rendered) if d and d["kind"] == "PrometheusRule")
        alerts = {r["alert"]: r for g in rules["spec"]["groups"] for r in g["rules"] if "alert" in r}
        for fmt, names in {
            "%.0f": ("TrivyCriticalVulnerabilityDetected", "DependencyTrackWorkflowFailures",
                     "TetragonEnforcementSigkill"),
            "%.1f": ("HubbleHighDropRate", "HubbleDnsNxdomainSpike", "EnvoyEdge4xxSpike", "EnvoyEdge5xxSpike"),
            "%.2f": ("TetragonHighEventErrorRate",),
        }.items():
            for name in names:
                description = alerts[name]["annotations"]["description"]
                self.assertIn('{{ $value | printf "' + fmt + '" }}', description, name)
                self.assertNotIn("%!", description, name)
        exposed = alerts["TrivyExposedSecretDetected"]
        self.assertEqual(exposed["for"], "5m")
        self.assertIn(
            'image_digest=~"sha256:('
            '42708a75345b7a48fdd9257b071830783a97fd228529196b6313187a7198e185|'
            '12865265f2a0f5bb63c3acd644bc8dc6c3bdf688e7c8a6cf77978d69bfbfca28)"',
            exposed["expr"],
        )
        self.assertIn('secret_target="/etc/ssl/private/ssl-cert-snakeoil.key"', exposed["expr"])
        self.assertIn('secret_title="Asymmetric Private Key"', exposed["expr"])
        self.assertIn('trivy_image_exposedsecrets == 1', exposed["expr"])
        self.assertIn('{{ $value | printf "%.0f" }}', exposed["annotations"]["description"])
        self.assertIn("DependencyTrackScrapeDown", rendered)
        self.assertIn("DependencyTrackWorkflowFailures", rendered)
        self.assertIn("HubbleHighDropRate", rendered)
        self.assertIn("TetragonEnforcementSigkill", rendered)
        self.assertIn("EnvoyEdge4xxSpike", rendered)
        self.assertIn('grafana_dashboard: "1"', rendered)
        self.assertIn('grafana_folder: "Security"', rendered)
        # The recovery override disables the publisher without altering observability.
        self.assertNotIn("kind: CronJob", rendered)
        self.assertNotIn("kind: ExternalSecret", rendered)

        # Negative probe: enabling publisher without an immutable sha256 image digest must fail.
        err_digest = run_helm_expect_failure(
            [
                "template",
                "security-observability",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
                "--set",
                "posturePublisher.enabled=true",
                "--set-string",
                "posturePublisher.image.digest=",
            ]
        )
        self.assertIn("sha256", err_digest.lower())

        # Positive probe: Rust publisher with digest pin + Dependency-Track v5 enrichment.
        fake_digest = "sha256:" + "a" * 64
        enabled = run_helm(
            [
                "template",
                "security-observability",
                str(chart),
                "-n",
                "security",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
                "--set",
                "posturePublisher.enabled=true",
                "--set",
                f"posturePublisher.image.digest={fake_digest}",
                "--set",
                "posturePublisher.dependencyTrack.enabled=true",
                "--set",
                "posturePublisher.image.pullSecretName=publisher-ghcr",
            ]
        )
        self.assertNotIn("python", enabled.lower())
        self.assertNotIn("operator: Exists", enabled)
        docs = parse_yaml_docs(enabled)
        assert_no_duplicate_env_names(self, docs)
        es_docs = {d["metadata"]["name"]: d for d in docs if d.get("kind") == "ExternalSecret"}
        self.assertEqual(
            set(es_docs.keys()),
            {
                "security-observability-posture-ingest-token",
                "security-observability-posture-dt-api-key",
            },
        )
        for es in es_docs.values():
            self.assertEqual(es["apiVersion"], "external-secrets.io/v1")
            self.assertEqual(es["spec"]["target"]["creationPolicy"], "Orphan")
            self.assertEqual(es["spec"]["target"]["deletionPolicy"], "Retain")
        cron = next(d for d in docs if d.get("kind") == "CronJob")
        pod_spec = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertFalse(pod_spec["automountServiceAccountToken"])
        self.assertEqual(pod_spec["imagePullSecrets"], [{"name": "publisher-ghcr"}])
        self.assertTrue(pod_spec["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod_spec["securityContext"]["runAsUser"], 65534)
        container = pod_spec["containers"][0]
        self.assertEqual(
            container["image"],
            f"ghcr.io/kkamji98/security-posture-publisher@{fake_digest}",
        )
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        env_map = {e["name"]: e for e in container["env"]}
        self.assertEqual(
            env_map["PLATFORM_API_URL"]["value"],
            "https://platform.kkamji.net/api/ingest/security-posture",
        )
        self.assertEqual(
            env_map["DEPENDENCY_TRACK_URL"]["value"],
            "https://sbom.kkamji.net",
        )
        self.assertEqual(
            env_map["DEPENDENCY_TRACK_API_KEY"]["valueFrom"]["secretKeyRef"]["name"],
            "security-posture-dt-api-key",
        )

        live = parse_yaml_docs(run_helm([
            "template", "security-observability", str(chart), "-n", "security", "-f", str(values),
        ]))
        active = next(d for d in live if d.get("kind") == "CronJob")
        live_pod = active["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertNotIn("imagePullSecrets", live_pod)
        self.assertRegex(live_pod["containers"][0]["image"], r"^ghcr\.io/kkamji98/security-posture-publisher@sha256:[0-9a-f]{64}$")
        self.assertTrue(any(e["name"] == "DEPENDENCY_TRACK_API_KEY" for e in live_pod["containers"][0]["env"]))

    def test_rust_posture_publisher_image_contract(self):
        img_dir = ROOT / "images/security-posture-publisher"
        for rel in ("Cargo.toml", "Cargo.lock", "src/lib.rs", "src/main.rs", "Containerfile", ".dockerignore"):
            self.assertTrue((img_dir / rel).is_file(), f"missing {rel}")
        containerfile = (img_dir / "Containerfile").read_text(encoding="utf-8")
        self.assertIn("--locked", containerfile)
        self.assertIn("USER 65534:65534", containerfile)
        self.assertNotIn("python", containerfile.lower())

    def test_grafana_dashboard_json_validity(self):
        dashboards_dir = ROOT / "charts/security-observability/dashboards"
        files = sorted(dashboards_dir.glob("*.json"))
        self.assertEqual(len(files), 3)
        seen_uids = set()
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn(data["uid"], seen_uids)
            seen_uids.add(data["uid"])
            self.assertGreaterEqual(data["schemaVersion"], 39)
            panel_ids = [p["id"] for p in data["panels"]]
            self.assertEqual(
                len(panel_ids),
                len(set(panel_ids)),
                f"duplicate panel ID in {path.name}",
            )
            for p in data["panels"]:
                pos = p["gridPos"]
                self.assertLessEqual(
                    pos["x"] + pos["w"], 24, f"panel overflow in {path.name}"
                )
        sbom_dash = (dashboards_dir / "security-sbom-overview.json").read_text(encoding="utf-8")
        self.assertIn("dt_dex_engine_workflow_runs_current", sbom_dash)
        self.assertIn("dt_dex_engine_runs_completed_total", sbom_dash)

    def test_loki_retention_extension_renders_cleanly(self):
        chart = ROOT / "charts/loki"
        values = chart / "kkamji_local_values.yaml"
        run_helm(["lint", str(chart), "-f", str(values)])
        rendered = run_helm(
            [
                "template",
                "loki",
                str(chart),
                "-n",
                "monitoring",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
            ]
        )
        self.assertIn("retention_period: 168h", rendered)
        self.assertIn("reject_old_samples_max_age: 168h", rendered)
        sts = next(
            obj for obj in parse_yaml_docs(rendered)
            if obj["kind"] == "StatefulSet" and obj["metadata"]["name"] == "loki"
        )
        self.assertEqual(sts["metadata"]["labels"]["app.kubernetes.io/version"], "3.6.23")
        containers = {c["name"]: c for c in sts["spec"]["template"]["spec"]["containers"]}
        self.assertEqual(
            containers["loki-sc-rules"]["image"],
            "ghcr.io/kkamji98/k8s-sidecar-security:1.30.10-20261216"
            "@sha256:d422699ff343f5bfeb39ae635c19ec5eda3cc25cea8907dae19b94f16b705189",
        )
        core = containers["loki"]
        self.assertEqual(
            core["image"],
            "docker.io/grafana/loki"
            "@sha256:2ec89e3d043b0d2a869f3db6747a417869cb9ee28b32904615bedc0f4bca87d8",
        )
        gateway = next(
            obj for obj in parse_yaml_docs(rendered)
            if obj["kind"] == "Deployment" and obj["metadata"]["name"] == "loki-gateway"
        )
        nginx = next(c for c in gateway["spec"]["template"]["spec"]["containers"] if c["name"] == "nginx")
        self.assertEqual(
            nginx["image"],
            "docker.io/nginx/nginx-unprivileged"
            "@sha256:4d4a6da0f8f556d28219a23cf9560936a6c340575989adb5446e56847bf74829",
        )

    def test_security_reference_disabled_and_live_rollout_scoped(self):
        chart = ROOT / "charts/argo-applications"
        values = chart / "security_local_values.yaml"
        rendered = run_helm(
            [
                "template",
                "security-root",
                str(chart),
                "-n",
                "argocd",
                "--kube-version",
                "1.36.1",
                "-f",
                str(values),
            ]
        )
        # All 4 security apps default to enabled: false so merge never auto-deploys unapproved workloads.
        self.assertEqual(rendered.strip(), "")

        auto_values = chart / "automation_local_values.yaml"
        auto_rendered = run_helm(
            [
                "template",
                "automation-root",
                str(chart),
                "-n",
                "argocd",
                "--kube-version",
                "1.36.1",
                "-f",
                str(auto_values),
            ]
        )
        auto_names = {
            d["metadata"]["name"]
            for d in parse_yaml_docs(auto_rendered)
            if d.get("kind") == "Application"
        }
        self.assertIn("security-observability", auto_names)
        self.assertIn("dependency-track", auto_names)
        self.assertIn("trivy-operator", auto_names)
        dt = next(d for d in parse_yaml_docs(auto_rendered) if d.get("metadata", {}).get("name") == "dependency-track")
        self.assertEqual(dt["spec"]["ignoreDifferences"], [{
            "group": "gateway.networking.k8s.io", "kind": "HTTPRoute",
            "name": "dependency-track", "namespace": "security",
            "jqPathExpressions": ['.spec.rules[]?.backendRefs[]? | select(.kind == "Service" and .group == "") | .group'],
        }])
        self.assertIn("tetragon", auto_names)


if __name__ == "__main__":
    unittest.main()
