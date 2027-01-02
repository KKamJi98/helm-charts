"""Independent hold contract, with an optional loopback-only Envoy RDS reload."""

import base64
import http.client
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NAME = "platform-task-ingest-hold"
NAMESPACE = "kkamji-platform"
HOST = "platform.kkamji.net"
PATHS = ["/api/ingest/tasks/hermes", "/api/ingest/tasks/herdr"]
HELM = os.getenv("HELM_BIN", "helm")
ENVOY = os.getenv("ENVOY_BIN")
EGCTL = os.getenv("EGCTL_BIN")


def render(name, values, namespace):
    chart = f"charts/{name}"
    result = subprocess.run(
        [HELM, "template", name, chart, "-n", namespace, "-f", f"{chart}/{values}"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=20,
    )
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def hold():
    return {
        doc["kind"]: doc for doc in render(NAME, "kkamji_local_values.yaml", NAMESPACE)
    }


class Hold(unittest.TestCase):
    def test_separate_personal_application_does_not_replace_or_follow_platform_deploy(
        self,
    ):
        apps = {
            doc["metadata"]["name"]: doc["spec"]
            for doc in render(
                "argo-applications", "personal_local_values.yaml", "argocd"
            )
        }
        self.assertIn(NAME, apps)
        self.assertEqual(apps[NAMESPACE]["source"]["targetRevision"], "deploy")
        app = apps[NAME]
        self.assertEqual(app["destination"]["namespace"], NAMESPACE)
        self.assertEqual(app["project"], "personal")
        self.assertEqual(
            app["source"],
            {
                "repoURL": "https://github.com/KKamJi98/helm-charts.git",
                "targetRevision": "main",
                "path": f"charts/{NAME}",
                "helm": {"valueFiles": ["kkamji_local_values.yaml"]},
            },
        )
        self.assertNotIn("managedNamespaceMetadata", app["syncPolicy"])
        self.assertNotIn("CreateNamespace=true", app["syncPolicy"]["syncOptions"])
        self.assertIn(
            "CreateNamespace=true", apps[NAMESPACE]["syncPolicy"]["syncOptions"]
        )

    def test_no_other_listener_or_fallback_backend(self):
        with self.assertRaises(subprocess.CalledProcessError):
            render(NAME, "kkamji_local_values.yaml", "default")
        for resource in hold().values():
            self.assertNotIn("backendRefs", json.dumps(resource))
            self.assertNotIn("external-dns", json.dumps(resource))
        self.assertEqual(
            hold()["HTTPRouteFilter"]["metadata"]["annotations"][
                "argocd.argoproj.io/sync-wave"
            ],
            "-1",
        )

    def test_only_two_machine_paths_and_no_backend(self):
        docs = hold()
        self.assertEqual(sorted(docs), ["HTTPRoute", "HTTPRouteFilter"])
        self.assertEqual(len(render(NAME, "kkamji_local_values.yaml", NAMESPACE)), 2)
        for obj in docs.values():
            self.assertEqual(obj["metadata"]["namespace"], NAMESPACE)
            self.assertEqual(obj["metadata"]["name"], NAME)
        route = docs["HTTPRoute"]["spec"]
        self.assertEqual(route["hostnames"], [HOST])
        self.assertEqual(
            route["parentRefs"],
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
        self.assertEqual(
            route["rules"],
            [
                {
                    "matches": [{"path": {"type": "Exact", "value": p}} for p in PATHS],
                    "filters": [
                        {
                            "type": "ExtensionRef",
                            "extensionRef": {
                                "group": "gateway.envoyproxy.io",
                                "kind": "HTTPRouteFilter",
                                "name": NAME,
                            },
                        }
                    ],
                }
            ],
        )
        response = docs["HTTPRouteFilter"]["spec"]["directResponse"]
        self.assertEqual(response["statusCode"], 403)
        self.assertEqual(
            {item["name"]: item["value"] for item in response["header"]["set"]},
            {
                "Cache-Control": "no-store",
                "X-Task-Ingest-Hold": "active",
                "Strict-Transport-Security": "max-age=300",
            },
        )

    @unittest.skipUnless(ENVOY and EGCTL, "requires verified ENVOY_BIN and EGCTL_BIN")
    def test_existing_connection_switches_to_exact_denial_and_back(self):
        docs = hold()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.exercise_proxy(root, docs)

    def exercise_proxy(self, root, docs):
        # Keep the translated matcher order, normalization and denial headers. Substitute
        # empty 204 responses for unrelated upstreams so no request can leave loopback.
        resources = list(docs.values())
        platform = os.getenv("PLATFORM_RENDER")
        if platform:
            full = [d for d in yaml.safe_load_all(Path(platform).read_text()) if d]

            def isolated(objects):
                routes = [
                    d
                    for d in objects
                    if d["kind"]
                    in {
                        "HTTPRoute",
                        "Ingress",
                        "VirtualService",
                        "GRPCRoute",
                        "TLSRoute",
                    }
                ]
                if (
                    len(routes) != 1
                    or routes[0]["kind"] != "HTTPRoute"
                    or routes[0]["spec"].get("hostnames") != [HOST]
                ):
                    return False
                (pod_labels,) = [
                    d["spec"]["template"]["metadata"]["labels"]
                    for d in objects
                    if d["kind"] == "Deployment"
                    and d["metadata"]["name"] == NAMESPACE + "-api"
                ]
                services = [
                    d["spec"]
                    for d in objects
                    if d["kind"] == "Service"
                    and d["spec"].get("selector")
                    and d["spec"]["selector"].items() <= pod_labels.items()
                ]
                return (
                    len(services) == 1
                    and services[0].get("type", "ClusterIP") == "ClusterIP"
                    and not services[0].get("externalIPs")
                )

            self.assertTrue(isolated(full))
            self.assertFalse(
                isolated(
                    full
                    + [
                        {
                            "kind": "Service",
                            "spec": {
                                "type": "NodePort",
                                "selector": {
                                    "app.kubernetes.io/instance": "kkamji-platform"
                                },
                            },
                        }
                    ]
                )
            )
            for kind in (
                "Ingress",
                "VirtualService",
                "HTTPRoute",
                "GRPCRoute",
                "TLSRoute",
            ):
                self.assertFalse(isolated(full + [{"kind": kind}]))
            self.assertFalse(
                isolated(
                    full
                    + [
                        {
                            "kind": "Service",
                            "spec": {
                                "type": "NodePort",
                                "selector": {"app.kubernetes.io/component": "api"},
                            },
                        }
                    ]
                )
            )
            for doc in full:
                if (
                    doc
                    and doc["kind"] in ("HTTPRoute", "Service")
                    and doc["metadata"]["name"]
                    in (NAMESPACE, NAMESPACE + "-api", NAMESPACE + "-web")
                ):
                    doc["metadata"]["namespace"] = NAMESPACE
                    resources.append(doc)
        else:
            api = json.loads(json.dumps(docs["HTTPRoute"]))
            api["metadata"]["name"] = NAMESPACE
            api["spec"]["rules"] = [
                {
                    "matches": [{"path": {"type": "PathPrefix", "value": "/api"}}],
                    "backendRefs": [{"name": "fixture", "port": 80}],
                }
            ]
            resources.append(api)
        resources += [
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}
            for ns in (NAMESPACE, "envoy-gateway-system")
        ]
        listener = {
            "name": "https",
            "protocol": "HTTPS",
            "port": 443,
            "hostname": "*.kkamji.net",
            "allowedRoutes": {"namespaces": {"from": "All"}},
            "tls": {
                "mode": "Terminate",
                "certificateRefs": [{"kind": "Secret", "name": "dummy"}],
            },
        }
        resources.append(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "GatewayClass",
                "metadata": {"name": "envoy"},
                "spec": {
                    "controllerName": "gateway.envoyproxy.io/gatewayclass-controller"
                },
            }
        )
        resources.append(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "Gateway",
                "metadata": {"name": "kkamji", "namespace": "envoy-gateway-system"},
                "spec": {"gatewayClassName": "envoy", "listeners": [listener]},
            }
        )
        # egctl validates the HTTPS listener. The disposable pair never goes to disk or logs.
        cert = subprocess.check_output(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-keyout",
                "-",
                "-subj",
                "/CN=*.kkamji.net",
                "-addext",
                "subjectAltName=DNS:*.kkamji.net",
                "-days",
                "1",
            ],
            stderr=subprocess.DEVNULL,
            timeout=4,
        )
        cut = cert.index(b"-----BEGIN CERTIFICATE")
        resources.append(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "kubernetes.io/tls",
                "metadata": {"name": "dummy", "namespace": "envoy-gateway-system"},
                "data": {
                    "tls.key": base64.b64encode(cert[:cut]).decode(),
                    "tls.crt": base64.b64encode(cert[cut:]).decode(),
                },
            }
        )

        def translate(kind):
            result = subprocess.run(
                [
                    EGCTL,
                    "x",
                    "translate",
                    "--from",
                    "gateway-api",
                    "--to",
                    "xds",
                    "-t",
                    kind,
                    "--add-missing-resources",
                    "-f",
                    "-",
                    "-n",
                    NAMESPACE,
                    "-o",
                    "json",
                ],
                input=yaml.safe_dump_all(resources).encode(),
                env={"KUBECONFIG": "/dev/null", "GOMAXPROCS": "2"},
                check=True,
                capture_output=True,
                timeout=12,
            )
            return json.loads(result.stdout)["xds"]["envoy-gateway-system/kkamji"]

        def nodes(item):
            if isinstance(item, dict):
                yield item
                for value in item.values():
                    yield from nodes(value)
            elif isinstance(item, list):
                for value in item:
                    yield from nodes(value)

        (host,) = [
            obj for obj in nodes(translate("route")) if obj.get("domains") == [HOST]
        ]
        (manager,) = [
            obj
            for obj in nodes(translate("listener"))
            if "pathWithEscapedSlashesAction" in obj
        ]
        self.assertEqual(
            manager["pathWithEscapedSlashesAction"], "UNESCAPE_AND_REDIRECT"
        )
        self.assertTrue(manager["normalizePath"] and manager["mergeSlashes"])
        live, baseline = [], []
        for route in host["routes"]:
            if "directResponse" in route:
                live.append(
                    {
                        k: route[k]
                        for k in ("match", "directResponse", "responseHeadersToAdd")
                    }
                )
            else:
                entry = {"match": route["match"], "direct_response": {"status": 204}}
                baseline.append(entry)
                live.append(entry)
        order = [r["match"] for r in live]
        for path in PATHS:
            self.assertLess(
                order.index({"path": path}),
                order.index({"pathSeparatedPrefix": "/api"}),
            )
        routes = root / "routes.json"

        def publish(version, rules):
            content = {
                "version_info": str(version),
                "resources": [
                    {
                        "@type": "type.googleapis.com/envoy.config.route.v3.RouteConfiguration",
                        "name": "test",
                        "virtual_hosts": [
                            {"name": "platform", "domains": [HOST], "routes": rules}
                        ],
                    }
                ],
            }
            stage = root / "next"
            stage.write_text(json.dumps(content))
            stage.replace(routes)

        publish(1, baseline)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        hcm = {
            "@type": "type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager",
            "stat_prefix": "isolated",
            "normalize_path": manager["normalizePath"],
            "merge_slashes": manager["mergeSlashes"],
            "path_with_escaped_slashes_action": manager["pathWithEscapedSlashesAction"],
            "rds": {
                "route_config_name": "test",
                "config_source": {
                    "resource_api_version": "V3",
                    "path_config_source": {"path": str(routes)},
                },
            },
            "http_filters": [
                {
                    "name": "envoy.filters.http.router",
                    "typed_config": {
                        "@type": "type.googleapis.com/envoy.extensions.filters.http.router.v3.Router"
                    },
                }
            ],
        }
        listener = {
            "name": "isolated",
            "address": {"socket_address": {"address": "127.0.0.1", "port_value": port}},
            "filter_chains": [
                {
                    "filters": [
                        {
                            "name": "envoy.filters.network.http_connection_manager",
                            "typed_config": hcm,
                        }
                    ]
                }
            ],
        }
        config = root / "bootstrap.json"
        config.write_text(
            json.dumps(
                {
                    "node": {"id": "isolated", "cluster": "fixture"},
                    "static_resources": {"listeners": [listener]},
                }
            )
        )
        with (root / "diagnostics").open("wb") as log:
            process = subprocess.Popen(
                [
                    ENVOY,
                    "-c",
                    str(config),
                    "--concurrency",
                    "1",
                    "--disable-hot-restart",
                    "--log-level",
                    "error",
                ],
                cwd=root,
                env={},
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)

        def request(path):
            conn.request("POST", path, headers={"Host": HOST})
            res = conn.getresponse()
            res.read()
            return res

        def until(code):
            for _ in range(120):
                if process.poll() is not None:
                    self.fail((root / "diagnostics").read_text()[:360])
                try:
                    if request(PATHS[0]).status == code:
                        return
                except ConnectionRefusedError:
                    conn.close()
                time.sleep(0.025)
            self.fail("RDS did not converge")

        from h2.connection import H2Connection
        from h2.events import ResponseReceived, StreamEnded

        h2 = H2Connection()

        def stream(path):
            sid = h2.get_next_available_stream_id()
            h2.send_headers(
                sid,
                [
                    (":method", "POST"),
                    (":scheme", "http"),
                    (":authority", HOST),
                    (":path", path),
                ],
                end_stream=True,
            )
            peer.sendall(h2.data_to_send())
            response = {}
            for _ in range(30):
                chunk = peer.recv(16384)
                self.assertTrue(chunk)
                for event in h2.receive_data(chunk):
                    if isinstance(event, ResponseReceived) and event.stream_id == sid:
                        response = dict(event.headers)
                    if isinstance(event, StreamEnded) and event.stream_id == sid:
                        return response
            self.fail("HTTP/2 stream did not finish")

        peer = None
        try:
            until(204)
            peer = socket.create_connection(("127.0.0.1", port), timeout=2)
            h2.initiate_connection()
            self.assertEqual(stream(PATHS[0])[b":status"], b"204")
            original = conn.sock
            self.assertIsNotNone(original)
            publish(2, live)
            until(403)
            for path in PATHS + [
                PATHS[1] + "?seq=1",
                "/api/ingest/tasks/%68ermes",
                "/api//ingest/tasks/herdr",
                "/api/ingest/tasks/./herdr",
                "/api/ingest/tasks/x/../hermes",
            ]:
                reply = request(path)
                headers = stream(path)
                self.assertEqual(headers[b":status"], b"403")
                self.assertEqual(headers[b"x-task-ingest-hold"], b"active")
                self.assertEqual(headers[b"cache-control"], b"no-store")
                self.assertEqual(reply.status, 403, path)
                self.assertEqual(reply.getheader("Cache-Control"), "no-store")
                self.assertEqual(reply.getheader("X-Task-Ingest-Hold"), "active")
            for path in [
                "/api/tasks/work",
                "/api/tasks/dot",
                "/api/tasks",
                "/api/ingest/other",
                "/api/ingest/tasks/hermes-extra",
                "/api/ingest/tasks/unknown",
            ]:
                reply = request(path)
                self.assertEqual(stream(path)[b":status"], b"204")
                self.assertEqual(reply.status, 204)
                self.assertIsNone(reply.getheader("X-Task-Ingest-Hold"))
            self.assertIs(conn.sock, original)
            publish(3, baseline)
            until(204)
            self.assertIs(conn.sock, original)
            self.assertEqual(stream(PATHS[1])[b":status"], b"204")
            publish(4, live)
            until(403)
            redirect = request("/api/ingest/tasks%2Fhermes")
            self.assertIn(redirect.status, (301, 307, 308))
            self.assertTrue(redirect.getheader("Location").endswith(PATHS[0]))
            self.assertEqual(request(PATHS[0]).status, 403)
        finally:
            conn.close()
            if peer is not None:
                peer.close()
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
