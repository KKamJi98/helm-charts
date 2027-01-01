"""Hindsight recall-only extension logic, with Hindsight and FastAPI stubbed.

The deployed-image import and signature check is a separate acceptance step;
this keeps the auth, fixed-bank and input contracts in offline CI.
"""

import importlib
import sys
import types
import unicodedata
import unittest
from dataclasses import dataclass
from enum import Enum
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

KEY = 'moka-v2-' + 'k' * 40


def install_stubs():
    class Budget(str, Enum):
        LOW = 'low'
        MID = 'mid'
        HIGH = 'high'

    @dataclass
    class RequestContext:
        api_key: str | None = None
        internal: bool = False
        authenticated_schema: str | None = None

    class HttpExtension:
        def __init__(self, config):
            self.config = config

    class APIRouter:
        """Minimal stand-in: records POST handlers, like FastAPI include_router would mount them."""

        def __init__(self):
            self.routes = []

        def post(self, path, include_in_schema=True):
            def register(handler):
                self.routes.append((path, handler))
                return handler
            return register

    fastapi = types.ModuleType('fastapi')
    fastapi.APIRouter = APIRouter
    fastapi.Request = object
    fastapi_responses = types.ModuleType('fastapi.responses')
    fastapi_responses.JSONResponse = JSONResponse

    modules = {
        'fastapi': fastapi,
        'fastapi.responses': fastapi_responses,
        'hindsight_api': types.ModuleType('hindsight_api'),
        'hindsight_api.config': types.ModuleType('hindsight_api.config'),
        'hindsight_api.engine': types.ModuleType('hindsight_api.engine'),
        'hindsight_api.engine.memory_engine': types.ModuleType('hindsight_api.engine.memory_engine'),
        'hindsight_api.extensions': types.ModuleType('hindsight_api.extensions'),
        'hindsight_api.models': types.ModuleType('hindsight_api.models'),
    }
    modules['hindsight_api.config'].get_config = lambda: SimpleNamespace(database_schema='public')
    modules['hindsight_api.engine.memory_engine'].Budget = Budget
    modules['hindsight_api.engine.memory_engine'].VALID_RECALL_FACT_TYPES = frozenset({'world', 'experience', 'observation'})
    modules['hindsight_api.extensions'].HttpExtension = HttpExtension
    modules['hindsight_api.models'].RequestContext = RequestContext
    sys.modules.update(modules)
    sys.modules.pop('hindsight_moka_recall_ext', None)
    return importlib.import_module('hindsight_moka_recall_ext')


class Memory:
    def __init__(self):
        self.calls = []

    async def recall_async(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(results=[SimpleNamespace(
            text='fixture fact', fact_type='world', mentioned_at='2026-11-01T00:00:00Z',
            occurred_start=None, occurred_end=None, document_id='hidden',
            metadata={'scope': 'personal', 'hidden': True, 'origin': 'owner_summary'},
            tags=['personal', 'moka-visible'])])


class RecallExtensionTest(unittest.TestCase):
    def setUp(self):
        self.ext_module = install_stubs()
        self.memory = Memory()
        ext = self.ext_module.MokaRecallHttpExtension({'moka_recall_key': KEY})
        router = ext.get_router(self.memory)
        app = Starlette(routes=[Route('/ext' + path, handler, methods=['POST']) for path, handler in router.routes])
        self.client = TestClient(app)
        self.url = '/ext/moka-recall/recall'
        self.ok = {'Authorization': 'Bearer ' + KEY}

    def test_rejects_missing_wrong_or_non_bearer_keys(self):
        for headers in ({}, {'Authorization': 'Bearer ' + 'x' * 40}, {'Authorization': 'Basic ' + KEY},
                        {'Authorization': 'Bearer ' + KEY + 'x'}, {'Authorization': KEY}):
            with self.subTest(headers=sorted(headers)):
                self.assertEqual(self.client.post(self.url, json={'query': 'q'}, headers=headers).status_code, 401)
        self.assertEqual(self.memory.calls, [])

    def test_body_can_only_carry_a_bounded_query(self):
        for body, status in (({'query': 'q', 'bank_id': 'other'}, 400), ({'bank_id': 'other'}, 400),
                             ({'query': ' '}, 400), ({'query': 'a' * 1001}, 400), ({'query': 1}, 400),
                             (['query'], 400)):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(self.url, json=body, headers=self.ok).status_code, status)
        big = b'{"query":"' + b'a' * 5000 + b'"}'
        self.assertEqual(self.client.post(self.url, content=big, headers=self.ok).status_code, 413)
        self.assertEqual(self.client.post(self.url, content=b'{', headers=self.ok).status_code, 400)
        self.assertEqual(self.client.get(self.url, headers=self.ok).status_code, 405)
        self.assertEqual(self.client.post('/ext/moka-recall/retain', json={'query': 'q'}, headers=self.ok).status_code, 404)
        self.assertEqual(self.memory.calls, [])

    def test_recall_uses_fixed_bank_and_returns_only_public_fields(self):
        res = self.client.post(self.url, json={'query': ' homelab '}, headers=self.ok)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers['cache-control'], 'no-store')
        self.assertEqual(res.json(), {'bank': 'personal', 'results': [{
            'origin': 'owner_summary', 'text': 'fixture fact', 'type': 'world', 'mentioned_at': '2026-11-01T00:00:00Z',
            'occurred_start': None, 'occurred_end': None}]})
        call, = self.memory.calls
        self.assertEqual((call['bank_id'], call['query']), ('personal', 'homelab'))
        self.assertEqual(call['request_context'].authenticated_schema, 'public')
        self.assertEqual((call['tags'], call['tags_match'], call['prefer_observations']),
                         (['personal'], 'all_strict', False))
        self.assertIsNone(call['request_context'].api_key)
        self.assertFalse(call['request_context'].internal)

    def test_recall_drops_conflicting_bank_without_requiring_optional_bank_id(self):
        async def recall(**kwargs):
            self.memory.calls.append(kwargs)
            base = dict(fact_type='world', mentioned_at=None, occurred_start=None, occurred_end=None,
                        metadata={'scope': 'personal', 'origin': 'owner_summary'},
                        tags=['personal', 'moka-visible'])
            return SimpleNamespace(results=[
                SimpleNamespace(**base, text='compatible'),
                SimpleNamespace(**base, text='explicit', bank_id='personal'),
                *(SimpleNamespace(**base, text='wrong', bank_id=value)
                  for value in ('company', 'personal_shared', None, '', 1)),
                SimpleNamespace(**{**base, 'metadata': {**base['metadata'], 'bank_id': 'company'}},
                                text='conflict', bank_id='personal'),
            ])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r['text'] for r in res.json()['results']], ['compatible', 'explicit'])
        self.assertEqual([c['bank_id'] for c in self.memory.calls], ['personal'])

    def test_recall_rejects_wrong_response_bank(self):
        async def recall(**kwargs):
            return SimpleNamespace(bank_id='company', results=[])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual(res.status_code, 502)
        self.assertNotIn('company', res.text)

    def test_recall_rejects_private_query_before_memory(self):
        for text in ('otp: ' + '0' * 6, '010-0000-' + '0' * 4, '011 ' + '0' * 7):
            res = self.client.post(self.url, json={'query': text}, headers=self.ok)
            self.assertEqual(self.memory.calls, [])
            self.assertEqual(res.status_code, 422)
            self.assertEqual(res.json(), {'error': 'query_rejected_by_policy'})
            self.assertEqual(res.headers['cache-control'], 'no-store')

    def test_recall_filters_private_results_without_dropping_safe_neighbors(self):
        async def recall(**kwargs):
            self.memory.calls.append(kwargs)
            return SimpleNamespace(results=[SimpleNamespace(
                text=text, fact_type='world', mentioned_at=None, occurred_start=None, occurred_end=None,
                metadata={'scope': 'personal', 'origin': 'owner_summary'},
                tags=['personal', 'moka-visible']) for text in (
                    'OTP = ' + '0' * 6, '010' + '0' * 8, 'safe', '019 ' + '000 0000')])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(self.memory.calls), 1)
        self.assertEqual([r['text'] for r in res.json()['results']], ['safe'])

    def test_company_identifiers_are_blocked_in_queries_and_results(self):
        blocked = ('bunjang deploy', 'bunjang의 배포 일정', 'bgzt에서 장애', 'bunjang_api', 'DAC-1234 처리',
                   'DAC-1234를 처리', '번개장터', unicodedata.normalize('NFD', '번개장터'), '번개 장터',
                   'bun\u200bjang', '번개\u200b장터', 'ｂｕｎｊａｎｇ', '토큰ghp_' + 'a' * 24 + '를',
                   'bunjang™ 앱', 'DAC-1234™', 'DAC-١٢٣٤', 'bunjang\u200bx', 'x\u200bbunjang', '우리\u200b번장',
                   '010-0000-0000™', 'globalbunjang.com', 'bunjangapi')
        allowed = ('homelab backup', '번개가 쳤다', 'bgztx', 'disk-' + 'a' * 24)
        for text in blocked:
            with self.subTest(query=ascii(text)):
                res = self.client.post(self.url, json={'query': text}, headers=self.ok)
                self.assertEqual(res.status_code, 422)
        self.assertEqual(self.memory.calls, [])

        async def recall(**kwargs):
            return SimpleNamespace(results=[SimpleNamespace(
                text=text, fact_type='world', mentioned_at=None, occurred_start=None, occurred_end=None,
                metadata={'scope': 'personal', 'origin': 'owner_summary'},
                tags=['personal', 'moka-visible']) for text in (*blocked, *allowed)])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual([r['text'] for r in res.json()['results']], list(allowed))

    def test_owner_summary_needs_the_exact_visible_marking(self):
        meta = {'scope': 'personal', 'origin': 'owner_summary'}
        valid = dict(text='hidden', fact_type='world', mentioned_at=None, occurred_start=None,
                     occurred_end=None, tags=['personal', 'moka-visible'], metadata=meta)
        cases = [{'tags': tags} for tags in (
            [], ['personal'], ['moka-visible'], ['personal', 'dialogue'], ['personal', 'moka-visible', 'x'],
            ['personal', 'moka-visible', 'moka-visible'], ('personal', 'moka-visible'), None)]
        cases += [{'metadata': {'scope': 'personal', **change}} for change in (
            {}, {'origin': 'dialogue'}, {'origin': None})]
        cases += [{'metadata': {**meta, field: 'x'}} for field in (
            'event_id', 'goal_id', 'revision', 'source_commit', 'source_blob', 'locator',
            'content_sha256', 'derived')]
        cases += [{'document_id': 'wiki-x'}]
        cases += [{field: 'x'} for field in ('event_id', 'locator', 'content_sha256')]

        async def recall(**kwargs):
            return SimpleNamespace(results=[
                *(SimpleNamespace(**{**valid, **change}) for change in cases),
                SimpleNamespace(**{**valid, 'text': 'visible'})])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual([r['text'] for r in res.json()['results']], ['visible'])

    def test_refuses_weak_keys_at_startup(self):
        for key in ('', 'short', ' ' + KEY, 'k' * 48, 'moka-v2-' + 'k' * 31):
            with self.subTest(length=len(key)):
                with self.assertRaises(ValueError):
                    self.ext_module.MokaRecallHttpExtension({'moka_recall_key': key})

    def test_rejects_shadowed_origin_documents_and_scope_before_flattening(self):
        meta = {'scope': 'personal', 'origin': 'owner_summary'}
        valid = dict(text='neighbor', fact_type='world', mentioned_at=None, occurred_start=None,
                     occurred_end=None, tags=['personal', 'moka-visible'], metadata=meta)
        nested = dict(meta, document_id='wiki-' + 'a' * 64)
        cases = [{'metadata': nested}, {'origin': 'wiki_git'}, {'origin': 'wiki_git', 'metadata': nested},
                 {'scope': 'company'}, {'workspace': 'company'}, {'scope': None}, {'origin': None},
                 {'workspace': None}, {'metadata': dict(meta, document_id=['wiki-x'])}]

        async def recall(**kwargs):
            bad = [SimpleNamespace(**{**valid, 'text': 'invalid', **change}) for change in cases]
            return SimpleNamespace(results=[*bad, SimpleNamespace(**valid, origin='owner_summary',
                                                                 scope='personal', workspace='personal')])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual([x['text'] for x in res.json()['results']], ['neighbor'])

    def test_native_result_types_and_times_are_scalar_and_bounded(self):
        valid = dict(text='neighbor', fact_type='world', mentioned_at='2024-02-29T11:40:09.125+09:00',
                     occurred_start=None, occurred_end='2024-02-29T02:40:09Z',
                     tags=['personal', 'moka-visible'], metadata={'scope': 'personal', 'origin': 'owner_summary'})
        invalid = ({'mark': 'SYNTHETIC-MARKER'}, ['SYNTHETIC-MARKER'], True, 1, 'unexpected')
        rows = [dict(valid, **{key: value}) for key in ('fact_type', 'mentioned_at', 'occurred_start', 'occurred_end')
                for value in invalid]
        rows.extend(dict(valid, mentioned_at=value) for value in (
            '2023-02-29T00:00:00Z', '2026-01-01T00:00:00+24:00', '2026-01-01T00:00:00+02:61',
            '2026-01-01T25:00:00Z', '2026-01-01T00:00:00Z\n'))
        rows.append(dict(valid, fact_type=None))

        async def recall(**kwargs):
            return SimpleNamespace(results=[*(SimpleNamespace(**x) for x in rows),
                                            *(SimpleNamespace(**dict(valid, fact_type=v))
                                              for v in ('world', 'experience', 'observation'))])

        self.memory.recall_async = recall
        res = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('SYNTHETIC-MARKER', res.text)
        self.assertEqual([x['type'] for x in res.json()['results']], ['world', 'experience', 'observation'])

    def test_nested_response_bank_must_match(self):
        for value in ('company', None, 1):
            async def recall(**kwargs):
                return SimpleNamespace(bank_id='personal', metadata={'bank_id': value}, results=[])
            self.memory.recall_async = recall
            result = self.client.post(self.url, json={'query': 'fixture'}, headers=self.ok)
            self.assertEqual(result.status_code, 502)

    def test_only_personal_visible_facts_and_allowlisted_provenance(self):
        from unittest.mock import patch
        import moka_oauth_scanner as scanner
        pins = {'76db41d0af569b9be6f9159f92aed70e1b3ff4db17f2a82660c77af9e67a5bf0'}
        self.enterContext(patch.object(scanner, 'WIKI_PINS', pins, create=True))
        event = 'a' * 64
        meta = {'origin': 'wiki_git', 'scope': 'personal', 'derived': 'true',
                'goal_id': 'd' * 64, 'event_id': event, 'source_commit': 'b' * 40, 'source_blob': 'c' * 40,
                'locator': 'wiki/SCHEMA.md#L180-L182', 'revision': '2', 'hidden': 'private'}
        fact = SimpleNamespace(metadata=meta, document_id='wiki-' + event,
            tags=['personal', 'wiki-derived', 'event:' + event], text='fixture',
            fact_type='world', mentioned_at=None, occurred_start=None, occurred_end=None)
        async def recall(**kwargs):
            return SimpleNamespace(results=[fact])
        self.memory.recall_async = recall
        def hits():
            return self.client.post(self.url, json={'query': 'log policy'}, headers=self.ok).json()['results']
        result, = hits()
        self.assertEqual(result['source_commit'], 'b' * 40)
        self.assertEqual(result['locator'], 'wiki/SCHEMA.md#L180-L182')
        self.assertNotIn('hidden', str(result))
        for field in ('source_blob', 'source_commit', 'content_sha256', 'event_id'):
            setattr(fact, field, 'e' * 40)
            self.assertEqual(hits(), [])
            delattr(fact, field)
        for change in ({'derived': 'false'}, {'source_blob': 'e' * 40}, {'source_commit': 'f' * 40}, {'bank_id': None},
                       {'revision': '1'}, {'goal_id': 'e' * 64}, {'content_sha256': 'e' * 64},
                       {'locator': 'wiki/SCHEMA.md#L181'}, {'workspace': 'company'}, {'scope': 'other'}, {'origin': 'recall'},
                       {'source_commit': 'not-a-commit'}, {'locator': '../private'}, {'event_id': '0' * 64}):
            fact.metadata = {**meta, **change}
            self.assertEqual(hits(), [])
        fact.metadata = {**meta, 'locator': 'wiki/SCHEMA.md#L182-L180'}
        self.assertEqual(hits(), [])
        fact.metadata = {**meta, 'event_id': '0' * 64}
        fact.document_id = 'wiki-' + '0' * 64
        fact.tags = ['personal', 'wiki-derived', 'event:' + '0' * 64]
        self.assertEqual(hits(), [])
        fact.document_id = 'wiki-' + event
        fact.metadata = meta
        fact.tags = ['personal', 'wiki-derived', 'event:' + event]
        fact.text = 'fixture!'
        self.assertEqual(hits(), [])
        fact.text = 'fixture'
        for tags in ([], ['personal', 'other'], ['personal', 'wiki-derived', 'event:' + event, 'mixed']):
            fact.tags = tags
            self.assertEqual(hits(), [])


if __name__ == '__main__':
    unittest.main()
