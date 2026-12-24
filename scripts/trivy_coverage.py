"""Read-only kkamji-lab inventory. Report identity and scan DB proof are independent."""

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
BUILTIN = {"ReplicaSet", "ReplicationController", "DaemonSet", "StatefulSet", "Job"}
LABEL = "trivy-operator.container.name"


def get(resource, *args):
    cmd = [
        "kubectl",
        "get",
        resource,
        "--context",
        "kkamji-lab",
        "--kubeconfig",
        str(Path.home() / ".kube/config_personal"),
        "--request-timeout=30s",
        "-o",
        "json",
        *args,
    ]
    return json.loads(subprocess.check_output(cmd))


def identity(item):
    m = item["metadata"]
    return {
        "kind": item["kind"],
        "ns": m.get("namespace"),
        "name": m["name"],
        "uid": m["uid"],
        "owner": m.get("ownerReferences", []),
    }


def collect():
    deploy = get("deployment", "trivy-operator", "-n", "security")
    env = {
        e["name"]: e.get("value", "") if "valueFrom" not in e else None
        for e in deploy["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    if env["OPERATOR_TARGET_NAMESPACES"] != "" or set(
        env["OPERATOR_TARGET_WORKLOADS"].split(",")
    ) != ({k.lower() for k in BUILTIN} | {"pod", "cronjob"}):
        raise ValueError("Review changed operator target scope")
    excluded = env["OPERATOR_EXCLUDE_NAMESPACES"].split(",")
    if any(re.search(r"[^a-z0-9-]", n) for n in excluded):
        raise ValueError("Review namespace patterns before auditing")
    resources = (
        "rs,deploy,ds,sts,rc,job,cronjob,nodes,clusters.postgresql.cnpg.io,"
        "autoscalinglisteners.actions.github.com,gatewayclasses.gateway.networking.k8s.io,"
        "alertmanagers.monitoring.coreos.com,prometheuses.monitoring.coreos.com,"
        "keycloaks.k8s.keycloak.org"
    )
    objects = get(resources, "-A")["items"]
    nodes = {
        o["metadata"]["name"]: [
            o["status"]["nodeInfo"][field]
            for field in ("operatingSystem", "architecture")
        ]
        for o in objects
        if o["kind"] == "Node"
    }
    pods = []
    for p in get("pods", "-A")["items"]:
        if p["status"]["phase"] != "Running":
            continue
        containers = []
        for spec, status in (
            ("containers", "containerStatuses"),
            ("initContainers", "initContainerStatuses"),
            ("ephemeralContainers", "ephemeralContainerStatuses"),
        ):
            ids = {s["name"]: s.get("imageID", "") for s in p["status"].get(status, [])}
            containers.extend(
                {"name": c["name"], "imageID": ids.get(c["name"], ""), "type": spec}
                for c in p["spec"].get(spec, [])
            )
        pods.append(
            dict(
                **identity(p),
                node=p["spec"]["nodeName"],
                cs=containers,
                mirror="kubernetes.io/config.mirror"
                in p["metadata"].get("annotations", {}),
            )
        )
    reports = []
    for r in get("vulnerabilityreports.aquasecurity.github.io", "-A")["items"]:
        data = r["report"]
        reports.append(
            dict(
                **identity(r),
                container=r["metadata"].get("labels", {}).get(LABEL),
                digest=data.get("artifact", {}).get("digest"),
                scanner=data.get("scanner", {}),
                updated=data.get("updateTimestamp"),
                summary=data.get("summary", {}),
            )
        )
    return {
        "observed": datetime.now(UTC).isoformat(),
        "excluded": excluded,
        "nodes": nodes,
        "owners": list(map(identity, objects)),
        "pods": pods,
        "reports": reports,
    }


def controller(item):
    refs = [r for r in item.get("owner") or [] if r.get("controller")]
    if len(refs) > 1:
        raise ValueError("Multiple controllers")
    return refs[0] if refs else None


def owner_chain(pod, owners):
    chain = [pod]
    while ref := controller(chain[-1]):
        obj = owners.get(ref["uid"])
        if (
            not obj
            or obj["kind"] != ref["kind"]
            or obj["name"] != ref["name"]
            or (obj["ns"] != pod["ns"] and obj["kind"] not in {"Node", "GatewayClass"})
            or obj in chain
        ):
            return chain, False
        chain.append(obj)
    return chain, True


def manifests(paths):
    result = {}
    for path in paths:
        raw = path.read_bytes()
        result["sha256:" + hashlib.sha256(raw).hexdigest()] = json.loads(raw)
    return result


def relation(runtime, report, platform, blobs):
    if not DIGEST.fullmatch(runtime) or not DIGEST.fullmatch(report or ""):
        return "unverifiable"
    if runtime == report:
        return "exact"
    index = blobs.get(report, {})
    if index.get("schemaVersion") != 2 or index.get("mediaType") not in {
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    }:
        return "unverifiable"
    matches = [
        m
        for m in index.get("manifests", [])
        if [m.get("platform", {}).get(k) for k in ("os", "architecture")] == platform
    ]
    if len(matches) != 1:
        return "unverifiable"
    child = matches[0]["digest"]
    manifest = blobs.get(child, {})
    if manifest.get("schemaVersion") != 2 or manifest.get("mediaType") not in {
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    }:
        return "unverifiable"
    if runtime in (child, manifest.get("config", {}).get("digest")):
        return "index-linked"
    return "unverifiable"


def classify(reports, runtime, platform, blobs, now):
    if not reports:
        return "missing"
    if len(reports) != 1 or reports[0]["scanner"].get("name") != "Trivy":
        return "unverifiable"
    r = reports[0]
    try:
        age = now - datetime.fromisoformat(r["updated"])
    except (ValueError, AttributeError, TypeError):
        return "unverifiable"
    if age < timedelta():
        return "unverifiable"
    if age > timedelta(hours=24):
        return "stale"
    return relation(runtime, r["digest"], platform, blobs)


def audit(snapshot, blobs):
    owners = {o["uid"]: o for o in snapshot["owners"]}
    now = datetime.fromisoformat(snapshot["observed"])
    rows = {}
    for pod in snapshot["pods"]:
        chain, complete = owner_chain(pod, owners)
        parent = chain[1] if len(chain) > 1 else pod
        target = parent if parent["kind"] in BUILTIN else pod
        if target["kind"] == "Job" and len(chain) > 2 and chain[2]["kind"] == "CronJob":
            target = chain[2]
        platform = snapshot["nodes"].get(pod["node"])
        for c in pod["cs"]:
            runtime = (
                c["imageID"]
                .removeprefix("docker-pullable://")
                .removeprefix("containerd://")
                .removeprefix("docker://")
            )
            if runtime.count("@") == 1:
                runtime = runtime.split("@")[1]
            matches = []
            for report in snapshot["reports"]:
                ref = controller(report)
                if (
                    report["ns"] == pod["ns"]
                    and report["container"] == c["name"]
                    and ref
                    and all(ref[k] == target[k] for k in ("uid", "kind", "name"))
                ):
                    matches.append(report)
            if pod["ns"] in snapshot["excluded"]:
                state = "excluded"
            elif c["type"] == "ephemeralContainers":
                state = "unsupported"
            elif not complete or not platform or not DIGEST.fullmatch(runtime):
                state = "unverifiable"
            else:
                state = classify(matches, runtime, platform, blobs, now)
            key = (pod["ns"], parent["uid"], c["name"], runtime)
            row = rows.setdefault(
                key,
                {
                    "namespace": pod["ns"],
                    "controller": parent["name"],
                    "controllerUid": parent["uid"],
                    "container": c["name"],
                    "runtime": runtime,
                    "state": state,
                    "db": "unverified",
                    "instances": [],
                },
            )
            if row["state"] != state:
                row["state"] = "unverifiable"
            row["instances"].append(
                {
                    "chain": [x["kind"] + "/" + x["name"] for x in chain],
                    "platform": platform,
                    "type": c["type"],
                    "reports": [
                        {k: r[k] for k in ("name", "digest", "updated", "scanner")}
                        for r in matches
                    ],
                }
            )
    if not rows:
        raise ValueError("Empty inventory")
    return {
        "observed": snapshot["observed"],
        "tuples": len(rows),
        "reports": len(snapshot["reports"]),
        "states": Counter(r["state"] for r in rows.values()),
        "db": "unverified",
        "rows": list(rows.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--collect", type=Path, help="save new metadata snapshot (owner only)"
    )
    source.add_argument(
        "--snapshot", type=Path, help="replay offline at observation time"
    )
    parser.add_argument("--manifest", type=Path, action="append", default=[])
    args = parser.parse_args()
    if args.collect:
        import os

        snapshot = collect()
        with os.fdopen(
            os.open(args.collect, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as f:
            json.dump(snapshot, f)
    else:
        snapshot = json.loads(args.snapshot.read_bytes())
    print(json.dumps(audit(snapshot, manifests(args.manifest)), indent=2))
