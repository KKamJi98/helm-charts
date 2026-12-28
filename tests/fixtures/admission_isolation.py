"""Offline renderer. Only send probe documents with server-side dry-run."""

import json
import re

ADMISSION = "admissionregistration.k8s.io/v1"
GW = "gateway.networking.k8s.io"
EG = "gateway.envoyproxy.io"
HOST = "issuer-trial.invalid"
TYPES = {
    "HTTPRoute": "httproutes",
    "GRPCRoute": "grpcroutes",
    "ListenerSet": "listenersets",
    "BackendTrafficPolicy": "backendtrafficpolicies",
    "ClientTrafficPolicy": "clienttrafficpolicies",
    "SecurityPolicy": "securitypolicies",
    "EnvoyExtensionPolicy": "envoyextensionpolicies",
    "EnvoyPatchPolicy": "envoypatchpolicies",
}


def render(prefix):
    if not re.fullmatch(r"adm-[0-9a-f]{12}", prefix):
        raise ValueError("use a fresh test prefix")
    home, other = prefix + "-a", prefix + "-b"
    ghost, spare, route = prefix + "-absent", prefix + "-other", prefix + "-route"
    namespaces = [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}
        for ns in (home, other)
    ]
    selector = {
        "matchExpressions": [
            {
                "key": "kubernetes.io/metadata.name",
                "operator": "In",
                "values": [home, other],
            }
        ]
    }
    policies, bindings, probes = [], [], []
    for kind, plural in TYPES.items():
        group = GW if kind in ("HTTPRoute", "GRPCRoute", "ListenerSet") else EG
        version = group + ("/v1" if group == GW else "/v1alpha1")
        name = prefix + "-" + plural
        message = "isolated overlap " + plural
        names = []

        def probe(
            label,
            ns,
            spec,
            deny,
            *,
            api=version,
            resource=kind,
            scope=names,
            policy=name,
            reason=message,
        ):
            objname = policy + "-" + label
            scope.append(objname)
            probes.append(
                {
                    "object": {
                        "apiVersion": api,
                        "kind": resource,
                        "metadata": {"name": objname, "namespace": ns},
                        "spec": spec,
                    },
                    "deny": deny,
                    "policy": policy,
                    "message": reason,
                }
            )

        if kind in ("HTTPRoute", "GRPCRoute"):
            overlap = (
                "(!has(object.spec.hostnames) || object.spec.hostnames.size() == 0 || "
                f"object.spec.hostnames.exists(h, h in ['{HOST}', '*.invalid'])) && "
                "has(object.spec.parentRefs) && object.spec.parentRefs.exists(p, "
                f"p.name == '{ghost}' && (!has(p.group) || p.group == '{GW}') && "
                f"(!has(p.kind) || p.kind == 'Gateway') && (has(p.namespace) ? p.namespace : request.namespace) == '{home}' && "
                "(!has(p.sectionName) || p.sectionName == 'https') && (!has(p.port) || p.port == 443))"
            )
            parent = {"name": ghost, "sectionName": "https"}
            cross = {**parent, "namespace": home}
            base = {"parentRefs": [parent]}
            probe("wild", home, {**base, "hostnames": ["*.invalid"]}, True)
            probe("hostless", home, base, True)
            probe("cross", other, {"parentRefs": [cross], "hostnames": [HOST]}, True)
            probe("local", other, base, False)
            probe("sibling", home, {**base, "hostnames": ["elsewhere.invalid"]}, False)
            probe(
                "http",
                home,
                {"parentRefs": [{"name": ghost, "sectionName": "http"}]},
                False,
            )
            if kind == "HTTPRoute":
                probe(
                    "mixed",
                    other,
                    {
                        "parentRefs": [{"name": spare}, cross],
                        "hostnames": ["elsewhere.invalid", "*.invalid"],
                    },
                    True,
                )
                probe(
                    "port", home, {"parentRefs": [{"name": ghost, "port": 443}]}, True
                )
                probe(
                    "other-port",
                    home,
                    {"parentRefs": [{"name": ghost, "port": 80}]},
                    False,
                )
        elif kind == "ListenerSet":
            overlap = (
                f"object.spec.parentRef.name == '{ghost}' && "
                f"(has(object.spec.parentRef.namespace) ? object.spec.parentRef.namespace : request.namespace) == '{home}'"
            )
            base = {"listeners": [{"name": "dummy", "protocol": "HTTP", "port": 8080}]}
            probe("attach", home, {**base, "parentRef": {"name": ghost}}, True)
            probe(
                "cross",
                other,
                {**base, "parentRef": {"name": ghost, "namespace": home}},
                True,
            )
            probe("other", home, {**base, "parentRef": {"name": spare}}, False)
        else:
            gateway = {"group": GW, "kind": "Gateway", "name": ghost}
            second = {**gateway, "name": spare}
            direct = (
                f"t.group == '{GW}' && ((t.kind == 'Gateway' && t.name == '{ghost}') || "
                f"(t.kind == 'HTTPRoute' && t.name == '{route}'))"
            )
            one = direct.replace("t.", "object.spec.targetRef.")
            overlap = f"(request.namespace == '{home}' && has(object.spec.targetRef) && {one})"
            spec = {"type": "JSONPatch"} if kind == "EnvoyPatchPolicy" else {}
            probe("direct", home, {**spec, "targetRef": gateway}, True)
            probe("other", home, {**spec, "targetRef": second}, False)
            probe("same-name", other, {**spec, "targetRef": gateway}, False)
            if kind != "EnvoyPatchPolicy":
                overlap += (
                    f" || (request.namespace == '{home}' && has(object.spec.targetRefs) && "
                    f"object.spec.targetRefs.exists(t, {direct})) || "
                    "(has(object.spec.targetSelectors) && object.spec.targetSelectors.exists(t, "
                    f"(!has(t.group) || t.group == '{GW}') && t.kind in ['HTTPRoute','Gateway'] && "
                    f"(request.namespace == '{home}' || (has(t.namespaces) && t.namespaces.from != 'Same'))))"
                )
                dest = (
                    gateway
                    if kind == "ClientTrafficPolicy"
                    else {"group": GW, "kind": "HTTPRoute", "name": route}
                )
                probe("mixed", home, {"targetRefs": [second, dest]}, True)
                probe("safe-list", home, {"targetRefs": [second]}, False)
                sel = {"kind": "Gateway", "matchLabels": {"scope": prefix}}
                probe("local-select", home, {"targetSelectors": [sel]}, True)
                probe("remote-local", other, {"targetSelectors": [sel]}, False)
                probe(
                    "all",
                    other,
                    {"targetSelectors": [{**sel, "namespaces": {"from": "All"}}]},
                    True,
                )
                by_ns = {
                    "from": "Selector",
                    "selector": {"matchLabels": {"kubernetes.io/metadata.name": home}},
                }
                probe(
                    "by-ns",
                    other,
                    {"targetSelectors": [{**sel, "namespaces": by_ns}]},
                    True,
                )
        limits = {
            "namespaceSelector": selector,
            "matchPolicy": "Exact",
            "resourceRules": [
                {
                    "apiGroups": [group],
                    "apiVersions": [version.split("/")[1]],
                    "operations": ["CREATE"],
                    "resources": [plural],
                    "scope": "Namespaced",
                    "resourceNames": names,
                }
            ],
        }
        policies.append(
            {
                "apiVersion": ADMISSION,
                "kind": "ValidatingAdmissionPolicy",
                "metadata": {"name": name},
                "spec": {
                    "failurePolicy": "Fail",
                    "matchConstraints": limits,
                    "matchConditions": [
                        {
                            "name": "only-probes",
                            "expression": f"request.namespace in {json.dumps([home, other])} && request.name in {json.dumps(names)}",
                        }
                    ],
                    "validations": [
                        {"expression": "!(" + overlap + ")", "message": message}
                    ],
                },
            }
        )
        bindings.append(
            {
                "apiVersion": ADMISSION,
                "kind": "ValidatingAdmissionPolicyBinding",
                "metadata": {"name": name},
                "spec": {
                    "policyName": name,
                    "matchResources": limits,
                    "validationActions": ["Deny"],
                },
            }
        )
    return namespaces, policies, bindings, probes
