"""Render only the isolated, empty-key transport trial. No cluster calls."""

import json

NAME = "oidc-proof-ff16739bed"
HOST = "demo.kkamji.net"
NS = "envoy-gateway-system"
ADMISSION = "admissionregistration.k8s.io/v1"
GW = "gateway.networking.k8s.io"
EG = "gateway.envoyproxy.io"
DNS = "external-dns.alpha.kubernetes.io/controller"


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def pair(suffix, group, resource, condition, checks, publisher):
    name = NAME + "-" + suffix
    policy = {
        "apiVersion": ADMISSION, "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": name},
        "spec": {
            "failurePolicy": "Fail",
            "matchConstraints": {"matchPolicy": "Equivalent", "resourceRules": [{
                "apiGroups": [group], "apiVersions": ["*"], "scope": "Namespaced",
                "operations": ["CREATE", "UPDATE", "DELETE"], "resources": [resource],
            }]},
            "matchConditions": [{"name": "only-trial", "expression": condition}],
            "validations": [
                {"expression": "request.userInfo.username == " + compact(publisher),
                 "message": "trial publisher mismatch"},
                *[{"expression": "request.operation == 'DELETE' || (" + expr + ")",
                   "message": msg} for msg, expr in checks],
            ],
        },
    }
    binding = {
        "apiVersion": ADMISSION, "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": name},
        "spec": {"policyName": name, "validationActions": ["Deny"]},
    }
    return policy, binding


def render(publisher):
    if not isinstance(publisher, str) or not publisher.strip():
        raise ValueError("one authenticated publisher required")
    issuer = f"https://{HOST}/{NAME}"
    paths = [f"/{NAME}/.well-known/openid-configuration", f"/{NAME}/keys.json"]
    bodies = [compact({"issuer": issuer, "jwks_uri": issuer + "/keys.json",
                       "response_types_supported": ["id_token"], "subject_types_supported": ["public"],
                       "id_token_signing_alg_values_supported": ["RS256"]}), '{"keys":[]}']
    names = [NAME + "-discovery", NAME + "-keys"]
    filters, rules = [], []
    for ref, path, body in zip(names, paths, bodies, strict=True):
        filters.append({
            "apiVersion": EG + "/v1alpha1", "kind": "HTTPRouteFilter",
            "metadata": {"name": ref, "namespace": NS},
            "spec": {"directResponse": {
                "statusCode": 200, "contentType": "application/json",
                "header": {"set": [{"name": "Cache-Control", "value": "no-store"},
                                   {"name": "X-Content-Type-Options", "value": "nosniff"}]},
                "body": {"type": "Inline", "inline": body},
            }},
        })
        rules.append({
            "matches": [{"method": "GET", "path": {"type": "Exact", "value": path}}],
            "filters": [{"type": "ExtensionRef", "extensionRef": {
                "group": EG, "kind": "HTTPRouteFilter", "name": ref}}],
        })
    route = {
        "apiVersion": GW + "/v1", "kind": "HTTPRoute",
        "metadata": {"name": NAME, "namespace": NS, "annotations": {DNS: "lab-issuer-disabled"}},
        "spec": {"parentRefs": [{"group": GW, "kind": "Gateway", "name": "kkamji", "sectionName": "https"}],
                 "hostnames": [HOST], "rules": rules},
    }

    response = "object.spec.directResponse"
    exact_body = " || ".join(
        f"(object.metadata.name == '{ref}' && {response}.body.inline == {compact(body)})"
        for ref, body in zip(names, bodies, strict=True)
    )
    filter_guard = pair("documents", EG, "httproutefilters",
        f"request.namespace == '{NS}' && request.name in {compact(names)}", [
            ("trial document bytes pinned", exact_body),
            ("trial inline response only",
             "!has(object.spec.credentialInjection) && !has(object.spec.urlRewrite) && !has(object.spec.matches) && "
             f"{response}.statusCode == 200 && {response}.contentType == 'application/json' && "
             f"{response}.body.type == 'Inline' && !has({response}.body.valueRef) && "
             f"!has({response}.header.add) && !has({response}.header.remove) && "
             f"{response}.header.set.size() == 2 && "
             f"{response}.header.set[0].name == 'Cache-Control' && {response}.header.set[0].value == 'no-store' && "
             f"{response}.header.set[1].name == 'X-Content-Type-Options' && {response}.header.set[1].value == 'nosniff'"),
        ], publisher)
    # Include explicit foreign parents targeting this listener from another namespace.
    pinned = f"request.namespace == '{NS}' && request.name == '{NAME}'"
    condition = (
        f"({pinned}) || (request.operation != 'DELETE' && has(object.spec.hostnames) && "
        f"'{HOST}' in object.spec.hostnames && has(object.spec.parentRefs) && "
        "object.spec.parentRefs.exists(p, p.name == 'kkamji' && "
        f"(!has(p.group) || p.group == '{GW}') && (!has(p.kind) || p.kind == 'Gateway') && "
        f"(has(p.namespace) ? p.namespace : request.namespace) == '{NS}' && "
        "(!has(p.sectionName) || p.sectionName == 'https') && (!has(p.port) || p.port == 443)))"
    )
    parent = "object.spec.parentRefs[0]"
    base = (
        f"object.spec.hostnames == ['{HOST}'] && object.spec.parentRefs.size() == 1 && "
        f"{parent}.name == 'kkamji' && {parent}.kind == 'Gateway' && {parent}.group == '{GW}' && "
        f"{parent}.sectionName == 'https' && !has({parent}.port) && !has({parent}.namespace) && "
        f"has(object.metadata.annotations) && '{DNS}' in object.metadata.annotations && "
        f"object.metadata.annotations['{DNS}'] == 'lab-issuer-disabled' && "
        "object.metadata.annotations.size() == 1 && !has(object.spec.useDefaultGateways) && object.spec.rules.size() == 2"
    )
    rows = []
    for i in range(2):
        r = f"object.spec.rules[{i}]"
        m, f = r + ".matches[0]", r + ".filters[0]"
        rows.append(
            f"!has({r}.backendRefs) && !has({r}.retry) && !has({r}.sessionPersistence) && !has({r}.timeouts) && "
            f"{r}.matches.size() == 1 && {m}.method == 'GET' && !has({m}.headers) && !has({m}.queryParams) && "
            f"{m}.path.type == 'Exact' && {m}.path.value == '{paths[i]}' && "
            f"{r}.filters.size() == 1 && {f}.type == 'ExtensionRef' && "
            f"{f}.extensionRef.group == '{EG}' && {f}.extensionRef.kind == 'HTTPRouteFilter' && "
            f"{f}.extensionRef.name == '{names[i]}'"
        )
    route_guard = pair("route", GW, "httproutes", condition, [
        ("trial hostname reserved", pinned),
        ("trial listener and DNS exclusion pinned", base),
        ("trial exact GET references only", " && ".join(rows)),
    ], publisher)
    return [*route_guard, *filter_guard, *filters, route]
