import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.trivy_coverage import audit, get, manifests, relation

IMAGE = "sha256:" + "a" * 64
NOW = "2026-12-25T05:00:00+09:00"


def ref(obj):
    return {k: obj[k] for k in ("name", "kind", "uid")} | {"controller": True}


def obj(kind, name, parent=None):
    return {
        "kind": kind,
        "name": name,
        "uid": "id-" + name,
        "ns": "demo",
        "owner": [ref(parent)] if parent else [],
    }


class CoverageTest(unittest.TestCase):
    def setUp(self):
        self.parent = obj("Cluster", "db")
        self.pod = obj("Pod", "db-1", self.parent)
        self.pod.update(
            node="worker",
            cs=[
                {"type": "initContainers", "name": "bootstrap", "imageID": "a@" + IMAGE}
            ],
        )
        self.report = obj("VulnerabilityReport", "hashed", self.pod)
        self.report.update(
            container="bootstrap", digest=IMAGE, updated=NOW, scanner={"name": "Trivy"}
        )
        self.data = {
            "owners": [self.parent],
            "pods": [self.pod],
            "reports": [self.report],
            "nodes": {"worker": ["linux", "amd64"]},
            "observed": NOW,
            "excluded": [],
        }

    def state(self):
        result = audit(self.data, {})
        self.assertEqual(result["tuples"], 1)
        self.assertEqual(result["db"], "unverified")
        return result["rows"][0]["state"]

    def test_pod_reports_follow_uid_even_with_custom_and_node_parents(self):
        for kind in ("Cluster", "AutoscalingListener", "Node"):
            self.parent["kind"] = kind
            self.parent["ns"] = None if kind == "Node" else "demo"
            self.pod["owner"] = [ref(self.parent)]
            self.assertEqual(self.state(), "exact")

    def test_replicaset_hash_and_parent_chain(self):
        deployment = obj("Deployment", "edge")
        rs = obj("ReplicaSet", "x" * 70, deployment)
        self.data["owners"] = [deployment, rs]
        self.pod["owner"] = self.report["owner"] = [ref(rs)]
        self.assertEqual(self.state(), "exact")
        self.assertEqual(
            audit(self.data, {})["rows"][0]["instances"][0]["chain"][-1],
            "Deployment/edge",
        )
        deployment["uid"] = "new"
        self.assertEqual(self.state(), "unverifiable")

    def test_no_name_or_image_fallback(self):
        for field in ("kind", "name", "uid"):
            self.report["owner"] = [ref(self.pod) | {field: "changed"}]
            self.assertEqual(self.state(), "missing")
        self.report["owner"] = [ref(self.pod)]
        self.report["container"] = "sidecar"
        self.assertEqual(self.state(), "missing")
        self.data["excluded"] = ["demo"]
        self.assertEqual(self.state(), "excluded")

    def test_one_missing_replica_does_not_inherit_a_match(self):
        self.data["pods"].append(self.pod | {"name": "db-2", "uid": "new"})
        self.assertEqual(self.state(), "unverifiable")

    def test_time_boundary(self):
        for timestamp, status in (
            ("2026-12-23T20:00:00Z", "exact"),
            ("2026-12-23T19:59:59Z", "stale"),
            ("2026-12-24T20:00:01Z", "unverifiable"),
            (None, "unverifiable"),
            ("bad", "unverifiable"),
        ):
            self.report["updated"] = timestamp
            self.assertEqual(self.state(), status)

    def test_incomplete_or_ambiguous(self):
        self.pod["cs"][0]["imageID"] = "latest"
        self.assertEqual(self.state(), "unverifiable")
        self.pod["cs"][0]["imageID"] = IMAGE
        self.data["reports"].append(self.report)
        self.assertEqual(self.state(), "unverifiable")
        self.pod["cs"][0]["type"] = "ephemeralContainers"
        self.assertEqual(self.state(), "unsupported")

    def test_index_requires_content_addressed_child_and_unambiguous_platform(self):
        with TemporaryDirectory() as tmp:
            child = Path(tmp) / "child"
            index = Path(tmp) / "index"
            child.write_text(
                json.dumps(
                    {
                        "schemaVersion": 2,
                        "mediaType": "application/vnd.oci.image.manifest.v1+json",
                        "config": {"digest": IMAGE},
                    }
                )
            )
            platform = {"architecture": "amd64", "os": "linux"}
            entry = {
                "digest": "sha256:" + hashlib.sha256(child.read_bytes()).hexdigest(),
                "platform": platform,
            }
            index.write_text(
                json.dumps(
                    {
                        "schemaVersion": 2,
                        "mediaType": "application/vnd.oci.image.index.v1+json",
                        "manifests": [entry],
                    }
                )
            )
            digest = "sha256:" + hashlib.sha256(index.read_bytes()).hexdigest()
            blobs = manifests([index, child])
            self.assertEqual(
                relation(IMAGE, digest, ["linux", "amd64"], blobs), "index-linked"
            )
            self.assertEqual(
                relation(IMAGE, digest, ["linux", "arm64"], blobs), "unverifiable"
            )
            child.write_text("{}")
            self.assertEqual(
                relation(IMAGE, digest, ["linux", "amd64"], manifests([index, child])),
                "unverifiable",
            )
            blobs[digest]["manifests"].append(entry)
            self.assertEqual(
                relation(IMAGE, digest, ["linux", "amd64"], blobs), "unverifiable"
            )

    @patch("scripts.trivy_coverage.subprocess.check_output", return_value=b"{}")
    def test_pinned_read_only_command(self, run):
        get("pods", "-A")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:3], ["kubectl", "get", "pods"])
        self.assertEqual(cmd[cmd.index("--context") + 1], "kkamji-lab")
        self.assertEqual(
            cmd[cmd.index("--kubeconfig") + 1],
            str(Path.home() / ".kube/config_personal"),
        )

    def test_dashboard_uses_report_identity_and_preserves_unknowns(self):
        root = Path(__file__).resolve().parents[1]
        dashboard = json.loads(
            (
                root
                / "charts/security-observability/dashboards/security-sbom-overview.json"
            ).read_text()
        )
        queries = {p["id"]: p["targets"][0]["expr"] for p in dashboard["panels"]}
        for i in (1, 2, 3, 5):
            self.assertNotIn("vector(0)", queries[i])
        self.assertIn("namespace, name", queries[5])
        self.assertIn("kube_pod_init_container_info", queries[16])
        self.assertIn('namespace!~"ci-pr|ci-full"', queries[16])
        self.assertIn('namespace=~"ci-pr|ci-full"', queries[17])
        self.assertIn('resource_name=""', queries[18])
