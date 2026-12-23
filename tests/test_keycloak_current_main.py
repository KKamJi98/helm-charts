"""Current-main composition, not runtime/data acceptance. Synthetic guards only."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import yaml

import test_grafana_pvc_preparation as prep

ROOT = Path(__file__).resolve().parents[1]
ORACLE = json.loads((ROOT / 'tests/fixtures/keycloak-consumers/main9a.json').read_text())
# Preserve the immutable main9a storage/crypto and other-chart oracles. Only the
# monitoring whole-render hashes reflect the Job rule move and Trivy event route.
MONITORING_JOB_FAILED_ORACLE = {
    'local': {'count': 132, 'objectsSha256':
              '1a93003dc2a8b93cf9041738d9ce74d8807054da59a76cdeae676de2d3794a4f'},
    'includeCRDs': {'count': 142, 'objectsSha256':
                    '241a8af38fd207f9ab89411b2ee1400a6c3848ee1f2f94883e6241dd5124aa0b'},
}
SSO_DEFAULTS = {
    'backendTLSReady': False,
    'grafana': {'mode': 'legacy', 'cutoverApproved': False,
                'dataPreservationReady': False, 'accessLogsSafe': False},
    'prometheus': {'mode': 'legacy'}, 'alertmanager': {'mode': 'legacy'},
}
IDENTITY_REFS = {
    'KEYCLOAK_GRAFANA_USERNAME_ATTRIBUTE_PATH': 'username_attribute_path',
    'KEYCLOAK_GRAFANA_EXPECT_CLAIMS': 'expect_claims',
}


def merge(left, right):
    result = copy.deepcopy(left)
    for key, value in right.items():
        result[key] = merge(result[key], value) if isinstance(value, dict) and isinstance(result.get(key), dict) else copy.deepcopy(value)
    return result


def synthetic_overlay(mode, chart=prep.CHART):
    """Acknowledgements are synthetic test inputs, never a source/runtime verdict."""
    overlay = yaml.safe_load((chart / 'keycloak-canary-values.yaml').read_text())
    if mode == 'only':
        overlay = merge(overlay, yaml.safe_load((chart / 'keycloak-only-values.yaml').read_text()))
    return merge(overlay, {'keycloakSSO': {'backendTLSReady': True, 'grafana': {
        'dataPreservationReady': True, 'accessLogsSafe': True, 'cutoverApproved': mode == 'only'}}})


def composition(mode, override=None, chart=prep.CHART):
    return prep.render(merge(synthetic_overlay(mode, chart), override or {}), prepared=False, chart=chart)


def assert_composed(case, result, chart=prep.CHART):
    objects = prep.documents(result)
    source = yaml.safe_load((chart / 'kkamji_local_values.yaml').read_text())
    native = source['kube-prometheus-stack']['grafana']
    case.assertIs(source.get('grafanaPvcPreparation'), True)
    case.assertEqual(native.get('replicas'), 1)
    case.assertEqual(native.get('deploymentStrategy'), {'type': 'Recreate', 'rollingUpdate': None})
    case.assertEqual(native.get('persistence'), {'enabled': True, 'type': 'pvc',
        'existingClaim': '{{ include "grafana.fullname" . }}', 'storageClassName': 'local-path',
        'accessModes': ['ReadWriteOnce'], 'size': '10Gi'})
    case.assertEqual(native.get('initChownData'), {'enabled': False})
    # Guard existence/bytes have an immutable oracle too. Dropping enforcement is
    # not allowed even if a particular render happens to preserve storage.
    guard = chart / 'templates/grafana-pvc-preparation.tpl'
    case.assertTrue(guard.is_file(), 'retained-PVC guard must remain present')
    case.assertEqual(hashlib.sha256(guard.read_bytes()).hexdigest(), ORACLE['storageGuardSha256'])
    case.assertIn(prep.PVC_KEY, objects.keys())
    case.assertEqual(prep.digest(objects[prep.PVC_KEY]), prep.digest(prep.EXPECTED_PVC))
    dep = copy.deepcopy(objects[prep.GRAFANA_KEY])
    case.assertEqual(dep['spec']['replicas'], 1)
    case.assertEqual(dep['spec']['strategy'], {'type': 'Recreate', 'rollingUpdate': None})
    pod = dep['spec']['template']['spec']
    case.assertEqual(next(v for v in pod['volumes'] if v['name'] == 'storage'),
                     {'name': 'storage', 'persistentVolumeClaim': {'claimName': 'kube-prometheus-stack-grafana'}})
    grafana, = [c for c in pod['containers'] if c['name'] == 'grafana']
    env = {e['name']: e for e in grafana['env']}
    for name, prop in IDENTITY_REFS.items():
        case.assertEqual(env[name], {'name': name, 'valueFrom': {'secretKeyRef': {
            'name': 'grafana-keycloak-identity', 'key': prop}}})
    grafana['env'] = [e for e in grafana['env'] if e['name'] not in IDENTITY_REFS]
    prep.revert_verified_sidecars(case, dep)
    # Only two explicit Secret refs and the config checksum may differ. Immutable
    # full Deployment hash still covers crypto inputs, sidecars, init, ownership,
    # images, resources, volumes, strategy and replicas; no mutable-baseline copy.
    dep['spec']['template']['metadata']['annotations'].pop('checksum/config')
    case.assertEqual(prep.digest(dep), ORACLE['local']['kube-prometheus-stack']['grafanaWithoutConfigChecksumSha256'])
    return objects


class CurrentMainTests(unittest.TestCase):
    def assert_rollout_script(self, args):
        self.assertIsInstance(args, list)
        self.assertEqual(len(args), 1)
        script = args[0]
        self.assertIsInstance(script, str)
        self.assertEqual(hashlib.sha256(script.encode()).hexdigest(),
                         '225a5471bdb48bffd52e50604c04e6c2a6ff3c9f691c73e6c29e315aff97082c')

    def test_rollout_script_rejects_mapping_with_valid_script_as_key(self):
        values = yaml.safe_load((ROOT / 'charts/argocd/kkamji_local_values.yaml').read_text())
        installer, = values['argocd']['server']['initContainers']
        script, = installer['args']
        self.assert_rollout_script([script])
        with self.assertRaises(AssertionError):
            self.assert_rollout_script({script: 'unexpected'})

    def test_additive_defaults_explicitly_keep_all_cutover_gates_closed(self):
        self.assertEqual(yaml.safe_load((prep.CHART / 'values.yaml').read_text()),
                         {'kube-prometheus-stack': {}, 'grafanaPvcPreparation': False, 'keycloakSSO': SSO_DEFAULTS})

    def test_legacy_objects_match_immutable_current_main_not_mutable_values(self):
        namespaces = {'argocd': 'argocd', 'cilium': 'kube-system', 'hindsight': 'hindsight', 'kube-prometheus-stack': 'monitoring'}
        for chart, namespace in namespaces.items():
            with self.subTest(chart=chart):
                path = ROOT / 'charts' / chart
                args = [prep.HELM, 'template', chart, str(path), '-n', namespace, '--skip-tests',
                        '--kube-version', '1.36.1', '-f', str(path / 'kkamji_local_values.yaml')]
                objects = prep.documents(prep.helm_command(args))
                if chart == 'argocd':
                    # Reverse only the exact image pin; main9a still fixes every slot,
                    # including copyutil, the Redis hook and the separate UI installer.
                    repo = 'quay.io/argoproj/argocd'
                    patched = f'{repo}:v3.5.12@sha256:3282bae2823f0ffb6d822c4dfcb227c485e92322a5666807729cee3a0a403e53'
                    images = [c for obj in objects.values() if obj['kind'] in ('Deployment', 'StatefulSet', 'Job')
                              for group in ('containers', 'initContainers')
                              for c in obj['spec']['template']['spec'].get(group, [])
                              if c['image'].startswith(repo + ':')]
                    self.assertEqual(len(images), 7)
                    for container in images:
                        self.assertEqual(container['image'], patched)
                        container['image'] = f'{repo}:v3.5.5'
                    # Check the exact pinned, checksum-verifying Rollouts installer before
                    # restoring only its three changed fields for the immutable main9a oracle.
                    server = objects[('apps/v1', 'Deployment', 'argocd', 'argocd-server')]
                    installer, = server['spec']['template']['spec']['initContainers']
                    self.assertEqual(installer['name'], 'rollout-extension')
                    self.assertEqual(installer['image'], 'mirror.gcr.io/curlimages/curl:8.24.0@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c')
                    self.assertEqual(installer.pop('command'), ['/bin/sh', '-ec'])
                    self.assert_rollout_script(installer.pop('args'))
                    installer['image'] = 'quay.io/argoprojlabs/argocd-extension-installer:v1.1.0'
                    notifications = objects[('v1', 'ConfigMap', 'argocd', 'argocd-notifications-cm')]['data']
                    trigger = 'trigger.on-health-degraded'
                    self.assertEqual(notifications[trigger], (
                        '- description: Application has been degraded for at least 5 minutes\n'
                        '  send:\n  - app-health-degraded\n  when: >-\n'
                        "    app.status.health.status == 'Degraded' and\n"
                        '    app.status.health.lastTransitionTime != nil and\n'
                        "    app.status.health.lastTransitionTime != '' and\n"
                        '    time.Now().Sub(time.Parse(app.status.health.lastTransitionTime)).Minutes() >= 5\n'
                    ))
                    notifications[trigger] = (
                        '- description: Application has degraded\n  send:\n  - app-health-degraded\n'
                        "  when: app.status.health.status == 'Degraded'\n"
                    )
                if chart == 'hindsight':
                    # Match the fixed legacy render after checking the reviewed runtime
                    # and the image-derived, immutable bootstrap Job identity.
                    sts = objects[('apps/v1', 'StatefulSet', '', 'hindsight-api')]
                    pod = sts['spec']['template']['spec']
                    bootstrap_key = ('batch/v1', 'Job', '', 'hindsight-model-aace822405ab')
                    job = objects.pop(bootstrap_key)
                    legacy_name = 'hindsight-model-2b99e4c7358c'
                    self.assertNotIn((*bootstrap_key[:3], legacy_name), objects)
                    job['metadata']['name'] = legacy_name
                    objects[(*bootstrap_key[:3], legacy_name)] = job
                    slots = pod['initContainers'] + pod['containers'] + job['spec']['template']['spec']['containers']
                    self.assertEqual(len(slots), 3)
                    for container in slots:
                        self.assertEqual(container['image'], 'ghcr.io/kkamji98/hindsight-security:1.3.2-serializer-20261224@sha256:2ecc6e721494d549fb6c02af148ea79d4f953428891c881526fa508e9aba4b92')
                        container['image'] = 'ghcr.io/vectorize-io/hindsight:1.3.2@sha256:ca6b4698ea4ce9f1df45cd539fa3f558939ac4a6e6917af0f4c5c0603ec94272'
                if chart == 'cilium':
                    # Reverse only the verified image pins and the resulting Job name.
                    ds = objects[('apps/v1', 'DaemonSet', 'kube-system', 'cilium')]['spec']
                    rolling = ds['updateStrategy']['rollingUpdate']
                    self.assertEqual(rolling['maxUnavailable'], 1)
                    rolling['maxUnavailable'] = 2
                    pod = ds['template']['spec']
                    agents = pod['containers'] + pod['initContainers']
                    self.assertEqual(len(agents), 7)
                    for agent in agents:
                        self.assertEqual(agent['image'], 'quay.io/cilium/cilium:v1.19.12@sha256:399b1b1ce05dd902d6aca409b8eba2d146498d7017963ff7b256f4d33f52687a')
                        agent['image'] = 'quay.io/cilium/cilium:v1.19.3@sha256:2e61680593cddca8b6c055f6d4c849d87a26a1c91c7e3b8b56c7fb76ab7b7b10'
                    operator = objects[('apps/v1', 'Deployment', 'kube-system', 'cilium-operator')]
                    op, = operator['spec']['template']['spec']['containers']
                    self.assertEqual(op['image'], 'quay.io/cilium/operator-generic:v1.19.12@sha256:2f8022870a042862f734ee604242fc57356fac84dfbe3a1f0753f30330460e7a')
                    op['image'] = 'quay.io/cilium/operator-generic:v1.19.3@sha256:205b09b0ed6accbf9fe688d312a9f0fcfc6a316fc081c23fbffb472af5dd62cd'
                    relay = objects[('apps/v1', 'Deployment', 'kube-system', 'hubble-relay')]
                    relay_container = relay['spec']['template']['spec']['containers'][0]
                    self.assertEqual(relay_container['image'], 'quay.io/cilium/hubble-relay:v1.19.12@sha256:dd4238a82f2a79eb6f2c7dad9b1560dbeca58abf7d068b2741bf3aee4cd28aef')
                    relay_container['image'] = 'quay.io/cilium/hubble-relay:v1.19.3@sha256:5ee21d57b6ef2aa6db67e603a735fdceb162454b352b7335b651456e308f681b'
                    job_key = ('batch/v1', 'Job', 'kube-system', 'hubble-generate-certs-cab10d5b3f')
                    job = objects.pop(job_key)
                    old_name = 'hubble-generate-certs-b36ef54b9b'
                    self.assertNotIn((*job_key[:3], old_name), objects)
                    job['metadata']['name'] = old_name
                    objects[(*job_key[:3], old_name)] = job
                    cron = objects[('batch/v1', 'CronJob', 'kube-system', 'hubble-generate-certs')]
                    for spec in (job['spec'], cron['spec']['jobTemplate']['spec']):
                        certgen = spec['template']['spec']['containers'][0]
                        self.assertEqual(certgen['image'], 'quay.io/cilium/certgen:v0.4.16@sha256:7fcc4bc95abe5554fbf0f35e1049af042f1bc2b1d94b0d193c3874b41868ebff')
                        certgen['image'] = 'quay.io/cilium/certgen:v0.4.1@sha256:f0c656830e856d26b24b0e144df1f8b327d3b46748d76a630514111fc365b697'
                    ui = objects[('apps/v1', 'Deployment', 'kube-system', 'hubble-ui')]
                    containers = ui['spec']['template']['spec']['containers']
                    images = {
                        'frontend': ('quay.io/cilium/hubble-ui',
                                     '1773bca237e3fc3d922b50f6d0e40ef17f8eca3fe5cd1abc6620eef88a640346',
                                     '661d5de7050182d495c6497ff0b007a7a1e379648e60830dd68c4d78ae21761d'),
                        'backend': ('quay.io/cilium/hubble-ui-backend',
                                    'e47a10fb74ee01ac6230895dafb2f180558fbfc4ff3cc0409e767ee995525b0f',
                                    'db1454e45dc39ca41fbf7cad31eec95d99e5b9949c39daaad0fa81ef29d56953'),
                    }
                    self.assertEqual(len(containers), len(images))
                    self.assertEqual({c['name'] for c in containers}, images.keys())
                    for container in containers:
                        repo, patched, original = images[container['name']]
                        self.assertEqual(container['image'], f'{repo}:v0.13.7@sha256:{patched}')
                        container['image'] = f'{repo}:v0.13.3@sha256:{original}'
                if chart == 'kube-prometheus-stack':
                    prep.revert_verified_monitoring_images(self, objects)
                oracle = (MONITORING_JOB_FAILED_ORACLE['local'] if chart == 'kube-prometheus-stack'
                          else ORACLE['local'][chart])
                self.assertEqual(len(objects), oracle['count'])
                self.assertEqual(prep.digest([objects[k] for k in sorted(objects)]), oracle['objectsSha256'])
        objects = prep.documents(prep.render(prepared=False, include_crds=True))
        prep.revert_verified_monitoring_images(self, objects)
        self.assertEqual(len(objects), MONITORING_JOB_FAILED_ORACLE['includeCRDs']['count'])
        self.assertEqual(prep.digest([objects[k] for k in sorted(objects)]),
                         MONITORING_JOB_FAILED_ORACLE['includeCRDs']['objectsSha256'])

    def test_retained_pvc_composes_with_canary_and_final_synthetic_only(self):
        for mode in ('canary', 'only'):
            with self.subTest(mode=mode):
                assert_composed(self, composition(mode))
        for name in ('keycloak-canary-values.yaml', 'keycloak-only-values.yaml'):
            sso = yaml.safe_load((prep.CHART / name).read_text())['keycloakSSO']['grafana']
            for gate in ('accessLogsSafe', 'dataPreservationReady', 'cutoverApproved'):
                self.assertFalse(sso.get(gate, False), 'source overlay cannot acknowledge a runtime gate')

    def test_composed_storage_and_acknowledgement_negative_inputs_refused(self):
        unsafe = [
            {'grafanaPvcPreparation': False},
            *[{'kube-prometheus-stack': {'grafana': g}} for g in (
                {'persistence': {'enabled': False}}, {'persistence': {'existingClaim': 'other'}},
                {'replicas': 2}, {'deploymentStrategy': {'type': 'RollingUpdate'}},
                {'initChownData': {'enabled': True}})],
            *[{'keycloakSSO': {'grafana': {gate: value}}} for gate in ('accessLogsSafe', 'dataPreservationReady') for value in (False, 'true')],
            {'keycloakSSO': {'backendTLSReady': False}},
        ]
        for mode in ('canary', 'only'):
            for index, override in enumerate(unsafe):
                with self.subTest(mode=mode, case=index):
                    self.assertNotEqual(composition(mode, override).returncode, 0)
        for value in (False, 'true'):
            self.assertNotEqual(composition('only', {'keycloakSSO': {'grafana': {'cutoverApproved': value}}}).returncode, 0)

    def test_current_source_mutations_cannot_change_both_sides_of_oracle(self):
        with tempfile.TemporaryDirectory(prefix='consumer-main-mutation-') as temporary:
            chart = Path(temporary) / prep.CHART.name
            shutil.copytree(prep.CHART, chart)
            path = chart / 'kkamji_local_values.yaml'
            original = path.read_bytes()
            data = yaml.safe_load(original)
            for key in ('persistence', 'replicas', 'deploymentStrategy'):
                with self.subTest(missing=key):
                    mutated = copy.deepcopy(data)
                    del mutated['kube-prometheus-stack']['grafana'][key]
                    path.write_text(yaml.safe_dump(mutated))
                    with self.assertRaises(AssertionError):
                        assert_composed(self, composition('canary', chart=chart), chart)
                    path.write_bytes(original)
            guard = chart / 'templates/grafana-pvc-preparation.tpl'
            guard.unlink()
            with self.assertRaises(AssertionError):
                assert_composed(self, composition('canary', chart=chart), chart)

    def test_composed_crypto_sidecar_ownership_mutations_fail_fixed_oracle(self):
        unsafe = [
            {'env': {'GF_SECURITY_SECRET_KEY': 'synthetic-offline-not-a-credential'}},
            {'sidecar': {'resources': {'requests': {'cpu': '1m'}}}},
            {'securityContext': {'runAsUser': 0}},
            {'extraInitContainers': [{'name': 'offline-mutation', 'image': 'synthetic.invalid/fixture:1'}]},
        ]
        for index, grafana in enumerate(unsafe):
            with self.subTest(case=index):
                result = composition('canary', {'kube-prometheus-stack': {'grafana': grafana}})
                self.assertEqual(result.returncode, 0)
                with self.assertRaises(AssertionError):
                    assert_composed(self, result)

    def test_consumer_render_refusals_withhold_untrusted_diagnostics(self):
        import secrets
        from types import SimpleNamespace
        from unittest.mock import patch
        import test_keycloak_consumers as consumers
        import test_grafana_keycloak as grafana
        marker = secrets.token_hex(32)
        failed = SimpleNamespace(returncode=1, stderr=marker, stdout='')
        with self.assertRaises(AssertionError) as refused:
            consumers.docs(failed)
        self.assertFalse(marker in str(refused.exception), 'consumer refusal must withhold native diagnostics')
        with patch.object(grafana, 'render', return_value=failed):
            with self.assertRaises(AssertionError) as refused:
                grafana.objects()
        self.assertFalse(marker in str(refused.exception), 'Grafana refusal must withhold native diagnostics')

    def test_bare_legacy_edge_defaults_do_not_require_local_gateway_values(self):
        for chart, namespace in (('cilium', 'kube-system'), ('kube-prometheus-stack', 'monitoring')):
            with self.subTest(chart=chart):
                args = [prep.HELM, 'template', chart, str(ROOT / 'charts' / chart), '-n', namespace,
                        '--skip-tests', '--kube-version', '1.36.1']
                self.assertEqual(prep.helm_command(args).returncode, 0, 'legacy must not dereference optional Gateway configuration')

    def test_real_argocd_comparison_refusal_digests_secret_data(self):
        import secrets
        from unittest.mock import patch
        import test_keycloak_consumers as consumers
        real_native = consumers.NativeTests.native
        marker = secrets.token_hex(32)
        sensitive = []

        def altered_native(case, *args, **kwargs):
            objects = real_native(case, *args, **kwargs)
            target = next(obj for (kind, _), obj in objects.items() if kind == 'Secret')
            target.setdefault('stringData', {})['offline-comparison-probe'] = marker
            sensitive.extend(str(value) for (kind, _), obj in objects.items() if kind == 'Secret'
                             for field in ('data', 'stringData') for value in obj.get(field, {}).values() if value)
            return objects

        with patch.object(consumers.NativeTests, 'native', altered_native):
            with self.assertRaises(AssertionError) as refused:
                consumers.NativeTests().test_argocd_native_canary_and_final_are_fail_closed()
        self.assertTrue(sensitive, 'real entry-point comparison must include Secret data')
        self.assertFalse(any(v in str(refused.exception) for v in sensitive), 'real entry-point comparison leaked Secret data')

    def test_focused_consumer_ci_covers_composition_and_seven_client_contracts(self):
        workflow = ROOT / '.github/workflows/keycloak-consumer-lint.yml'
        self.assertTrue(workflow.is_file(), 'focused source-only consumer CI is required')
        data = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(data['permissions'], {'contents': 'read'})
        job = data['jobs']['validate']
        self.assertEqual(job['runs-on'], 'ubuntu-latest')
        steps = job['steps']
        self.assertIn({'uses': 'actions/checkout@v4', 'with': {'persist-credentials': 'false'}}, steps)
        self.assertIn({'uses': 'azure/setup-helm@v4', 'with': {'version': 'v4.2.1'}}, steps)
        run = next(s['run'] for s in steps if s.get('name') == 'Focused offline consumer contracts')
        for module in ('test_keycloak_consumers', 'test_grafana_keycloak', 'test_keycloak_current_main', 'test_keycloak_seven_clients'):
            self.assertIn(module, run)
        for token in ('HELM=', 'HELM_BIN=', 'PYTHONDONTWRITEBYTECODE=1', '--python 3.12', '--with lupa'):
            self.assertIn(token, run)
        required = {'charts/argocd/**', 'charts/cilium/**', 'charts/hindsight/**', 'charts/kube-prometheus-stack/**',
                    'tests/test_grafana_pvc_preparation.py', 'tests/fixtures/keycloak-consumers/**',
                    'examples/keycloak-preparation/consumer-contract/**'}
        for trigger in ('pull_request', 'push'):
            self.assertTrue(required <= set(data['on'][trigger]['paths']))

    def test_actual_composed_refusal_does_not_disclose_rendered_secrets(self):
        result = composition('canary', {'kube-prometheus-stack': {'grafana': {'resources': {'requests': {'memory': '1Gi'}}}}})
        objects = prep.documents(result)
        sensitive = [str(v) for obj in objects.values() if obj['kind'] == 'Secret'
                     for field in ('data', 'stringData') for v in obj.get(field, {}).values() if v]
        self.assertTrue(sensitive, 'negative render must exercise nonempty Secret data')
        with self.assertRaises(AssertionError) as refused:
            assert_composed(self, result)
        self.assertFalse(any(v in str(refused.exception) for v in sensitive), 'unsafe test diagnostics')


if __name__ == '__main__':
    unittest.main()
