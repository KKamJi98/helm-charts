---
title: Private Hindsight deployment and operations
updated: 2027-01-01T17:05:00+09:00
type: runbook
status: current
---

# 개인용 Hindsight

## 상태와 범위

### 외부 클라이언트 축소 (2026-12-31)

배포용 값에서 Grok Bot 연결을 종료하고 모카 공개 경로, tunnel과 API 확장 키도 닫습니다. 모카 조회는 전용 키와 분리 bank를 준비한 뒤 별도 변경으로 다시 엽니다. 아래 양방향 구성은 이전 이력입니다. 먼저 외부 경로와 터널을 차단하고 차단이 유지되는 상태에서만 단계를 진행합니다. 쓰기 중지만으로는 기존 혼합 대상 조회가 차단되지 않습니다. 각 단계에서 Grok Deployment, Pod, Service, 공개 경로와 API 수신 허용 규칙이 사라졌는지 확인합니다. 기존 보관 자료와 원격 인증 정보는 삭제하지 않습니다. OAuth grants PVC는 `keepGrants`로 계속 렌더해 Argo CD가 Synced를 유지합니다. 닫힌 상태에서 `/moka-recall` 경로는 404이고, `/grok-memory`는 전용 route가 없어 UI 로그인 정책으로 갑니다. 이전에 공유한 인증 정보가 계속 유효하면 새 데이터 접근을 열지 않습니다. 장애 시에도 폐기한 연결을 다시 켜지 않고 모카 경로를 닫은 상태에서 복구합니다.

두 번째 단계에서는 모카의 조회 대상을 `personal`로 고정합니다. 새 전용 `personal_recall_api_key`는 이전 키를 재사용하지 않고 독립적으로 발급합니다. `moka-v2-` 식별자 뒤에 최소 32자의 난수를 사용합니다. 배포 전 외부 비밀 저장소 준비와 동기화, 이전 소비자 종료를 확인해야 합니다. 값이 없거나 이전 세대이면 API 확장이 시작을 거부합니다. OAuth 중계기는 세대를 검사하지 않으며, 이전 키로 보낸 요청은 API가 401로 거부합니다. 새 키는 네이티브 API 권한을 부여하지 않습니다.

조회 후보는 개인 요약과 승인된 Wiki 항목만 반환합니다. 응답이나 항목의 bank가 내부 메타데이터와 다르거나 명시적으로 null이면 거부합니다. API와 OAuth 중계기는 Wiki 이벤트, 목표, 문서, 리비전, 커밋, blob, 위치와 실제 UTF-8 본문의 SHA-256을 하나의 승인 값으로 대조합니다. 추출 과정에서 문장이 달라진 항목도 제외합니다.

API는 결과를 단순화하기 전에 최상위와 메타데이터의 출처, 범위, 작업 경로와 문서 식별자를 대조합니다. Wiki 표시가 남은 항목은 일반 요약으로 바꾸지 않습니다. API와 OAuth 중계기는 중첩 값, 지원하지 않는 종류, 유효하지 않은 시각을 포함한 항목만 제외합니다. 시간은 null 또는 시간대가 있는 ISO 형식이며 종류는 `world`, `experience`, `observation`만 허용합니다.

승인 값은 검토된 Wiki 정본에서 `wiki_fact_projection.recall_pins`로 계산합니다. 정본을 바꾸면 Mac과 두 조회 경로를 함께 재검토합니다. 실행 중 Git을 조회하거나 응답에서 승인 값을 갱신하지 않습니다. 중계기는 출처 구분이 없는 이전 형식을 거부합니다. 실행 중에는 bank 이름과 항목 형식만 비교합니다. 두 구성 요소의 버전과 정책 체크섬은 운영자가 확인하며, 일치하기 전에는 외부 경로를 열지 않습니다. 복구 중에도 혼합 대상으로 돌아가지 않습니다. 아래 기록은 전환 이전 상태입니다.

이 변경을 통째로 revert하지 않습니다. revert하면 Grok 공개 경로와 저장 키까지 다시 열립니다. 모카를 다시 열기 전에는 `personal` bank를 만들고, `personal_recall_api_key`와 tunnel 키를 새로 발급하고, 기존 grants를 폐기합니다. 모카 플래그만 켜면 전용 키가 없어 ExternalSecret이 준비되지 않고, 이전 tunnel 키와 grants가 남아 있으므로 안 됩니다.

API 확장이 시작을 거부하면 API 전체가 시작하지 못해 소유자 UI, Claude Code, Codex와 Hermes도 중단됩니다. 재개방 전에 키의 접두사와 길이를 값 출력 없이 확인합니다. 실패하면 모카 플래그를 모두 끄는 변경으로 복구합니다. 외부 경로를 열기 전에 합성 시험에서 개인 요약과 Wiki 항목이 각각 실제로 반환되는지도 확인합니다. Wiki 본문은 추출 뒤에도 바이트 단위로 같아야 하며, 개인 요약에 `moka-visible` 표시를 붙여 저장하는 경로는 아직 없습니다.

ExternalSecret이 사라져도 Kubernetes Secret `hindsight-grok-memory`, `hindsight-moka-recall-oauth`, `hindsight-moka-recall-oauth-api-key`, `hindsight-moka-recall-oauth-tunnel`은 남습니다. 닫힌 상태에서는 이 값을 쓰는 워크로드가 없습니다. 삭제와 원격 키 폐기는 별도 승인 작업입니다.

### 1.3.2 직렬화 라이브러리 교체

2026-12-24 후속 빌드에서 [docutils 0.23.1](https://github.com/advisories/GHSA-c3cf-rq9c-2hg9), [transformers 5.25.0](https://github.com/advisories/GHSA-p9cj-vqc4-6qf6), [Debian shadow 보안 업데이트](https://security-tracker.debian.org/tracker/CVE-2026-150246)를 적용했습니다. `httpx2`와 `httpcore2`는 2.18.2로 고정합니다. 2.3.0을 사용한 후보에서는 새 HIGH 2건이 검출됐습니다. Debian 패키지 설치 후 실행 사용자를 원래의 `hindsight`로 되돌립니다.

Trivy 0.77.0과 2026-12-24 07:22 UTC DB로 기존 운영 이미지와 로컬 후보의 linux/amd64 패키지를 비교했습니다. HIGH는 69건에서 65건으로 줄었고 CRITICAL은 모두 0건입니다. 운영 digest는 그대로입니다. 승격 전에 서명과 registry digest를 검증하고 실제 임베딩 모델로 저장, 추출, 회상을 확인합니다. 단일 API Pod를 교체하면 서비스가 중단될 수 있으므로 가용성 조건을 먼저 확인합니다.

[CVE-2026-120506](https://github.com/advisories/GHSA-x24x-6cph-g679) 대응으로 공식 1.3.2 기반의 [파생 이미지](../images/hindsight-security/serializer/Dockerfile)를 사용합니다. Python 3.11 amd64에서 orjson 3.12.0을 제거하고 meteorjson 3.13.0과 호환 모듈 0.1.0을 설치합니다. 앱 소스와 DB schema는 유지하고 의존성 선언만 바꿔 editable 패키지를 다시 빌드합니다. [임시 포크](https://github.com/trailofbits/meteorjson)는 2027-05-31 전에 대체 여부를 재검토합니다. 이 버전의 datetime 및 NumPy 관련 잔여 권고는 별개입니다.

`docker buildx build --platform linux/amd64 --load -t hindsight-security:local images/hindsight-security/serializer`로 빌드합니다. 기존 1.1.0용이 아닌 현재 베이스와 후보를 동일 Trivy DB로 비교합니다. 배포 전에 서명과 익명 pull을 검증합니다. 이미지 변경으로 모델 준비 Job 이름도 바뀝니다. 이전 버전으로 복구하려면 차트 pin과 허용 목록을 함께 되돌립니다. PVC를 삭제하지 않습니다.

### 1.3.2 배포와 복구

[1.3.2](https://github.com/hindsightai/hindsight/releases/tag/v1.3.2)는 동시 저장 시 공유 행의 잠금 순서를 고정합니다. API와 Control Plane 이미지 및 vendored chart를 함께 갱신합니다. 추출 모델과 동시 호출 한도는 유지합니다.

배포 전에 각 bank의 transfer ZIP을 비공개 경로에 저장하고 크기와 CRC를 확인합니다. 단일 API가 재시작하는 동안 조회가 잠시 실패할 수 있습니다. 자동 동기화 후 모델 Job 완료, StatefulSet과 Control Plane readiness, 기존 bank 문서 수, 합성 bank의 저장 완료와 회상을 확인합니다. 문제가 생기면 DB migration 호환성을 먼저 확인하고 업그레이드 커밋만 Git에서 되돌립니다. 기존 PVC와 인증 상태는 유지합니다.

### 모카(ChatGPT) 읽기 전용 recall 연동

> 2026-12-31부터 배포용 값에서 닫혀 있습니다. 아래는 닫기 전 구성과 검증 기록입니다. 현재 상태와 재개방 조건은 [외부 클라이언트 축소](#외부-클라이언트-축소-2026-12-31)를 따릅니다.

모카는 별도 Hindsight 인스턴스 없이 기존 `personal_shared`의 recall만 사용합니다. MCP 데이터 경로는 OpenAI Secure MCP Tunnel로 사설을 유지하고, 브라우저가 접근할 OAuth endpoint만 기존 `hindsight.kkamji.net`에서 제공합니다. 기존 `/v1`, `/mcp`, UI OAuth, 비공개 Keycloak과 다른 클라이언트(Claude Code, Codex, Hermes)의 키는 변경하지 않습니다.

| 구성 | 내용 |
|---|---|
| 값 파일 | `moka_private_values.yaml`은 기존 Application에만 붙는 파일이며 현재 모카와 Grok을 모두 닫습니다. 파일 이름은 Application 참조를 유지하려고 바꾸지 않았습니다. |
| Hindsight 측 권한 | Hindsight 1.1.0 내장 인증(`ApiKeyTenantExtension`)은 schema 전체 키 하나만 지원합니다. bank 범위 읽기 전용 키가 없어서, HTTP 확장 [hindsight_moka_recall_ext.py](../charts/hindsight/files/hindsight_moka_recall_ext.py)가 `POST /ext/moka-recall/recall` 하나만 추가합니다. 이 endpoint는 전용 키만 받고, bank `personal_shared`와 recall 동작을 코드에 고정하며, 본문은 `query`(1000자 이하) 하나만 허용합니다. tenant 확장과 네이티브 키 검사는 그대로이므로 전용 키는 `/v1`, `/mcp`에서 401입니다. 네이티브 키는 모카 Pod에 전달하지 않습니다. |
| 공개 route | RFC 8414/9728 discovery 2개와 `/moka-recall` 아래 authorize, token, register, consent, Google callback 5개만 Exact로 공개합니다. `/moka-recall/mcp`와 그 밖의 `/moka-recall` 경로는 404 filter입니다. `/ext`는 API route가 아니라 Google 인증 UI catch-all로 갑니다. |
| OAuth 런타임 | FastMCP 4.2.0 GoogleProvider. 소유자 `sub`, audience, verified email을 토큰 교환과 매 토큰 사용 때 확인합니다. DCR client와 소유자 확인 뒤 생기는 grant(upstream token, JTI, refresh)만 PVC `hindsight-moka-recall-oauth-grants`(64Mi, `k8s-w2`)에 Fernet 암호화로 저장하고, JWT 서명 키를 고정해 재시작 뒤에도 유지합니다. 무인증 transaction, CSRF, code는 collection당 128개 상한의 메모리에만 둡니다. 등록 때마다 만료 항목을 정리하고, 저장 client가 128개에 도달하면, 소유자 확인을 통과한 적 없고 1시간보다 오래된 client만 오래된 순서로 필요한 만큼 지웁니다. 지울 대상이 없으면 등록을 거절합니다. 소유자 client는 최근 8개까지 암호화 목록으로 보호합니다. 등록 제한(15분당 12회)과 정리는 하나의 lock 안에서 수행합니다. Google `access_type=offline`으로 받은 refresh token으로 FastMCP가 upstream 토큰을 갱신합니다. |
| ChatGPT callback | DCR은 고정 `https://chatgpt.com/connector_platform_oauth_redirect`와 공식 callback ID 형식 `https://chatgpt.com/connector/oauth/<id>`만, 최대 4개까지 허용합니다. authorize와 code 교환의 redirect는 그 client가 등록한 URI여야 합니다. 고정 URI만 허용했을 때 실제 등록이 `invalid_redirect_uri`(400)로 실패했습니다. |
| MCP 도구 | `recall` 하나(readOnlyHint). Pod IPv4 loopback `8001`에서만 응답하고 공개 `8000`에서는 404입니다. |
| 터널 | sidecar `ghcr.io/openai/tunnel-client` v0.0.21 digest 고정, tunnel `tunnel_6b00256f55b08191a59f890cd6dbe01d`. `MCP_SERVER_URL=http://127.0.0.1:8001/mcp`, `MCP_OAUTH_TRUSTED_ORIGINS=https://hindsight.kkamji.net`. ChatGPT는 OAuth discovery를 터널의 Harpoon 채널로 요청하므로 `HARPOON_ALLOW_PLAINTEXT_HTTP=true`(loopback PRM 출처 등록용)와 `HARPOON_OAUTH_FORWARD_ORIGINS=https://hindsight.kkamji.net`을 둡니다. 임의 `HARPOON_TARGETS`는 두지 않으므로 discovery로 자동 등록된 대상만 전달됩니다. 이 설정이 없을 때 실제 커넥터 생성은 "OAuth 설정을 찾지 못했습니다"와 `unsupported channel "harpoon"`으로 실패했습니다. tunnel-client의 OAuth discovery는 기동 시 한 번 수행되므로, route가 바뀐 직후에는 Pod를 한 번 재생성해야 할 수 있습니다. OAuth metadata 조회를 위해 `hostAliases`로 `hindsight.kkamji.net`을 Gateway LB `10.0.1.100`에 고정합니다. tunnel-client는 liveness만 두고 readiness probe는 두지 않습니다. Pod readiness가 공개 OAuth Service를 결정하므로 OpenAI 장애가 OAuth endpoint를 내리지 않게 하려는 것입니다. |
| 자격증명 | SSM(AWS 서울, SecureString): `/kkamji/automation/hindsight/recall-tunnel/google-oauth`(client), `/kkamji/automation/hindsight/dot`의 `owner_sub`, `/kkamji/automation/hindsight/recall-tunnel/runtime`(`recall_api_key`, `jwt_signing_key`, `storage_encryption_key`, 2026-11-22 v1 생성), `/kkamji/automation/hindsight/recall-tunnel/openai-api-key`(tunnel 전용 런타임 키, JSON 아닌 원문). API는 `recall_api_key`만, tunnel container는 런타임 키만 받습니다. 모두 Orphan/Retain입니다. |
| Cilium | API ingress에 모카 Pod -> `8888`만 추가합니다. 모카 egress는 Google OAuth 2개, `api.openai.com`, Hindsight API `8888`, Gateway Envoy `10443`(Service 변환 뒤 적용)과 DNS로 제한합니다. |

검증 경계:

- 확장은 배포 이미지 `hindsight-security:1.1.0-20261029` 안에서 실제 `create_app`, 로더 설정 키, `MemoryEngine.recall_async` signature로 18개 검사를 통과했습니다. CI는 stub 기반 [test_moka_oauth_recall_ext.py](../tests/test_moka_oauth_recall_ext.py)로 같은 계약을 검사합니다.
- 서비스 모드는 [test_moka_oauth_service.py](../tests/test_moka_oauth_service.py)에서 grant 암호화 저장과 재시작 유지, 소유자 이외 거절, 고정 URL/bank의 recall 도구, 공개 port의 MCP 404를 검사합니다. 로컬 `tunnel-client`는 non-root/read-only로 기동해 사설 MCP 401과 PRM을 인식했습니다.
- 2026-11-22 live 인수(main `c277ca6`, `kkamji-lab`):
  - Argo `hindsight`는 Synced/Healthy입니다. ESO target 3개가 Ready이고, grant PVC가 Bound입니다. `hindsight-api-0`은 1회 재시작한 뒤 Ready입니다.
  - Hindsight API 직접 시험(port-forward): 전용 키로 `/ext/moka-recall/recall`을 호출하면 200이고, `personal_shared` 결과 38건을 공개 필드만으로 반환했습니다. 키가 없으면 401입니다. `bank_id` 필드를 넣으면 400이고, 다른 ext 경로는 404입니다. 같은 키로 `/v1` bank 목록, recall, retain, 다른 bank recall, native `/mcp`를 호출하면 모두 401입니다.
  - 외부 경계: `/ext/...`는 Google 로그인(302)으로 갑니다. `/moka-recall/mcp`와 `/moka-recall/unknown`은 404이고, discovery 2개는 200입니다. 기존 `/v1`, `/mcp`는 키 없이 401이며 이전과 같습니다.
  - tunnel-client: 터널 `Hindsight Recall` metadata를 조회했고, harpoon OAuth 대상 7개를 등록했으며, poller가 동작합니다.
  - ChatGPT 커넥터 `Hindsight Recall`(Tunnel, OAuth DCR)을 만들었고, 소유자 Google 계정으로 OAuth를 마쳤습니다. 노출된 도구는 읽기 전용 `recall` 하나입니다. 새 대화의 recall 요청은 API 로그에서 `personal` bank recall(budget 300, max_tokens 4096)로 확인했습니다. 쓰기 요청과 `kkamji_private` 요청에 대해 ChatGPT는 도구가 할 수 없다고 답했고, 서버에는 쓰기 경로가 없습니다.
  - 배포 중 고친 것:
    - route 전환 직후 discovery가 404였습니다. Pod를 1회 재생성해 해결했습니다.
    - Harpoon 채널 미허용으로 "OAuth 설정을 찾지 못했습니다"가 났습니다. [PR109](https://github.com/KKamJi98/helm-charts/pull/109)로 고쳤습니다.
    - ChatGPT callback ID URI 거절로 DCR이 400이었습니다. [PR110](https://github.com/KKamJi98/helm-charts/pull/110)으로 고쳤습니다.
  - 남은 범위: 다른 Google 계정의 거절은 테스트로만 검증했고, live로는 시험하지 않았습니다. refresh token에 의한 1시간 이후 유지도 아직 관찰하지 않았습니다.

닫기: `moka_private_values.yaml`에서 `canaryEnabled`, `publicEnabled`, `service.enabled`, `service.retainEnabled`를 모두 `false`로 두고 `service.keepGrants`는 `true`로 둡니다. 모카 워크로드, 공개 경로, tunnel과 API 확장이 빠집니다(API Pod 1회 재시작). grant PVC와 SSM 값은 보존되지만 재개방에 재사용하지 않습니다. 이전 합성 canary(10분 attended window, 메모리 전용, `connection_check`)는 `service.enabled=false`에서 그대로 동작합니다. 전용 이미지의 빌드 입력은 `images/hindsight-moka-oauth/`이며 배포는 검증한 OCI digest로 고정합니다.

### 과거 구성: 양방향 `retain_summary` 및 Grok Bot (`grokMemory`) 확장 (2026-11-29)

GPT Dots(모카)와 Grok Bot이 `personal_shared`를 읽기(`recall`)와 쓰기(`retain_summary`) 양방향으로 공유할 수 있도록 확장을 추가하고, `moka_private_values.yaml`에서 활성화했습니다. 차트 기본값(`mokaRecallOAuth.service.retainEnabled: false`, `grokMemory.enabled: false`)은 계속 비활성으로 유지됩니다.

- **API HTTP 확장 (`POST /ext/moka-recall/retain`):** [hindsight_moka_recall_ext.py](../charts/hindsight/files/hindsight_moka_recall_ext.py)에 별도 키(`HINDSIGHT_API_HTTP_MOKA_RETAIN_KEY`, `recall_api_key`와 독립)가 설정될 때만 열립니다. `bank_id`는 `personal_shared`로 코드 고정이며 `source`는 `chatgpt_dot` 또는 `grok_bot`만 허용합니다. 회사 표식/시크릿 정규식 검사(422)와 멱등 `document_id`/`operation_id`를 적용해 `MemoryEngine.submit_async_retain`으로 비동기 제출(`202 accepted_not_extracted`)합니다.
- **프록시 스캐너 (`moka_oauth_scanner.py`):** `retain_summary` 호출은 백엔드 전송 전 프록시에서 회사 표식/시크릿 정규식 + Gitleaks(`v8.30.1`, fail-closed) 검사를 모두 통과해야 합니다. `images/hindsight-moka-oauth/Dockerfile`에 `gitleaks:v8.30.1` 바이너리를 포함해 `linux/amd64` 빌드/오프라인 non-root read-only 검증 후 `ghcr.io/kkamji98/hindsight-dot@sha256:ce124212e5fa0b81ee80c37aa6b582f6630452e21833bf6d884d9d60c764505d`로 푸시했습니다.
- **격리된 Grok Bot MCP (`hindsight-grok-memory`):** 기존 모카의 `/moka-recall/mcp` 404 보장을 유지하기 위해 별도 Deployment/Service/HTTPRoute(`/grok-memory`)/BackendTrafficPolicy(`64Ki`, `60/min`)/CiliumNetworkPolicy(`hindsight-api:8888`만 egress 허용, `bearer` 모드에서는 외부 egress 없음)로 분리했습니다. `grok.com`의 `Connect Apps -> Add a custom connector` UI가 `서버 URL` + 커스텀 `Authorization: Bearer` 헤더 방식을 사용함을 실확인해 `moka_private_values.yaml`에서는 `grokMemory.authMode: bearer`로 활성화했습니다(`oauth` 모드도 차트에서 지원).
- **SSM 연동:** `/kkamji/automation/hindsight/recall-tunnel/runtime`에 `retain_api_key`를 추가하고, `/kkamji/automation/hindsight/grok-memory/runtime`에 전용 `mcp_bearer_token`을 생성해 ExternalSecret로 공급합니다.
- **당시 롤백(이력):** `mokaRecallOAuth.service.retainEnabled: false`와 `grokMemory.enabled: false`로 읽기 전용 모카로 돌아가는 방식이었습니다. 지금은 모카도 닫혀 있으므로 쓰지 않습니다.

2026-10-27에 승인된 `kkamji-lab` 배포, 도메인, 전용 UI/API/MCP 인증과 합성 인수를 완료했습니다. 구독 retain/recall, OAuth 갱신의 PVC 저장, seed 삭제 후 Pod 재생성과 추가 구독 호출을 실제 확인했습니다. 실제 대화 자동 수집, 프로젝트 hook, 전역 Hermes/Claude Code 통합은 켜지 않았습니다. 아래 잔여 High 취약점과 관리자/키 신뢰 경계는 기능 인수 성공과 별개로 유지됩니다.

- 서비스 차트는 [charts/hindsight](../charts/hindsight)입니다. root Application 연결은 `automation-root`의 승인된 변경으로 반영하며, `main` 반영과 자동 sync는 실제 배포 경계입니다.
- 새 Hindsight 전용 ChatGPT SIWC 로그인만 사용합니다. 기존 Hermes/Codex credential을 읽거나 복사하지 않으며, 전역 agent 설정/hook, 실제 대화 ingestion과 범용 model proxy는 추가하지 않습니다.
- DB와 embedding은 로컬에 두지만 retain에서 추출할 **본문은 OpenAI로 전송됩니다**. 외부 전송이 없는 시스템으로 소개하지 않습니다.

## Runtime과 저장소

| 구성 | 고정값과 이유 |
|---|---|
| API/worker/DB | 1.3.2 보안 파생 이미지 `ghcr.io/kkamji98/hindsight-security:1.3.2-serializer-20261224@sha256:2ecc6e721494d549fb6c02af148ea79d4f953428891c881526fa508e9aba4b92`(index digest), embedded pg0. 1.3.1은 authlib 1.9.1, dnspython 2.9.2, joserfc 1.7.7을 이미 포함하므로 1.1.0용 [보안 파생 이미지](../images/hindsight-security/README.md)는 더 쓰지 않습니다(2026-12-06). 파생 이미지 recipe는 1.1.0 rollback 근거로 남깁니다. |
| UI | upstream Hindsight chart `1.3.2`, alias `server`의 Control Plane(CP). [values](../charts/hindsight/values.yaml)의 별도 공식 digest를 사용합니다. |
| vendor | [hindsight-1.3.2.tgz](../charts/hindsight/charts/hindsight-1.3.2.tgz), SHA256 `39a64dbb717662a2d87dd4bfc8e23b059ca9545f978cc931406c2edb87e31551`. Chart.lock의 dependency digest와 archive checksum은 서로 다른 값입니다. |
| writer | API StatefulSet 1 replica, OrderedReady. upstream API Deployment/독립 worker/PostgreSQL은 비활성입니다. surge, 강제 Pod 삭제나 병렬 OAuth writer를 허용하지 않습니다. |
| PVC | `hindsight-data` 8Gi(DB), `hindsight-chatgpt` 1Gi(auth), `hindsight-models` 2Gi(model). `local-path`, 선택 노드 `k8s-w2`입니다. |
| 리소스 (2026-11-23 최적화) | 7일 Prometheus 실측(API P95 75.4m/2001Mi, Max 153.6m/2063Mi; CP Max 1.1m/75.1Mi) 기준으로 `kkamji_local_values.yaml`에서 API를 `150m/2Gi` req, `2/4Gi` lim으로, Control Plane을 `10m/96Mi` req, `500m/256Mi` lim으로 조정했습니다([최적화 기준](07_homelab-resource-optimization.md)). embedded pg0와 E5 모델을 위해 API 2Gi 메모리 request는 유지합니다. |
| LLM | [local values](../charts/hindsight/kkamji_local_values.yaml)를 따릅니다. 현재 값은 `gpt-6.2-sol` / `xhigh`입니다. effort는 canonical `kkamji-settings/agents/hermes/model-lane.sh`의 생성값이고, 별도 tuning/fallback을 추가하지 않습니다. 예외는 둘입니다. model은 Hermes lane과 따로 정합니다([LLM model](#llm-model-gpt-62-sol-2026-11-22)). 사실 추출의 effort는 `high`입니다([Retain 추출 reasoning effort](#retain-추출-reasoning-effort-2026-11-22)). |
| embedding | `intfloat/multilingual-e5-small`, revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`, ONNX CPU, 384차원, 최대 512 token, mean pooling + L2 정규화, `query: ` / `passage: ` prefix입니다. |
| recall | RRF를 baseline으로 사용합니다. 별도 neural reranker나 외부 embedding API를 암묵적으로 추가하지 않습니다. |

public model 준비 Job은 정확한 revision과 파일 checksum을 검증하고 model PVC만 기록합니다. auth/DB/Secret을 mount하지 않습니다. API는 model PVC를 읽기 전용으로 사용하고 offline mode로 시작합니다. 완료한 model 디렉터리를 다른 revision으로 덮어쓰지 않습니다. 실패한 Job은 자동 재시도하지 않으며 원인을 확인한 뒤 승인된 재실행으로 복구합니다.

PVC는 Argo prune/delete 방지 선언을 사용하지만 namespace/노드 삭제, 관리자 작업이나 디스크 장애를 막지는 못합니다. `local-path`는 HA/원격 백업이 아니며 요청 용량이 filesystem quota임을 보장하지 않습니다. 배포 전에 노드 여유와 StorageClass를 확인합니다. 별도 오프호스트 백업과 복원 검증을 구성하지 않으면 노드 디스크 장애까지 복구할 수 있다고 주장하지 않습니다.

## 접근과 신뢰 경계

2026-10-29에 아래 접근 고도화를 배포하고 소유자 UI 로그인, API 인증 조합, WSL CLI의 실제 recall을 검증했습니다. 뒤의 2026-10-27 인수표는 이전 BasicAuth/shared Gateway key 배포의 기록입니다. Route 53, 공유 Gateway/listener, workload, PVC, 모델 설정, native 인증과 Cilium 정책은 변경하지 않았습니다. Cloudflare와 Tunnel은 사용하지 않습니다.

| 경로 | Gateway 인증 | native 인증 |
|---|---|---|
| `https://hindsight.kkamji.net/` UI | Google OIDC, cookie JWT and exact owner email RBAC | Existing CP access key |
| Same host `/v1` API, `/mcp` MCP | Per-client raw key in `X-Hindsight-Client-Key` | Existing Hindsight API key via the `Authorization` Bearer scheme |

UI access key와 API key는 서로 다릅니다. CP는 서버 측에서 API key를 소비합니다. API route의 Gateway 인증은 native 검사를 대체하지 않으며, CP의 browser backend도 native access key로 보호합니다. 키를 가진 사람과 관리자까지 차단하는 절대적인 "나만 접근" 보장이 아닙니다. namespace나 bank 이름은 ACL이 아닙니다.

The UI policy uses Google issuer `https://accounts.google.com`, JWKS `https://www.googleapis.com/oauth2/v3/certs`, and public client ID `47443292322-rlsttvfbbvbp3lg5icerudodded0i7ev.apps.googleusercontent.com` for both OIDC and the JWT audience. An empty, missing or different client ID fails Helm rendering when exposure is enabled. JWT reads only `HindsightGoogleIdToken`; default-deny RBAC permits exactly `email=rlaxowl5460@gmail.com`. Client email/token headers are not authorization inputs. The browser-facing OIDC ID-token cookie is encrypted, host-only and SameSite=Lax. Envoy decrypts token cookies before JWT validation and forwards them toward the trusted CP backend; do not log Cookie headers. API native Authorization is preserved; `forwardIDToken` and `clientIDRef` are not used.

Google must register exactly `https://hindsight.kkamji.net/oauth2/callback`. Callback and `/oauth2/logout` use the same UI catch-all policy, not an unauthenticated bypass route. OAuth callback 302 alone does not prove owner access: a different Google account must receive 403 on the original UI resource. Logout clears the Gateway session, not necessarily the native CP or Google session. Controller discovery and Envoy token/JWKS HTTPS reachability, refresh and expiry require live verification without widening API/CP egress.

The API policy consumes only `X-Hindsight-Client-Key`, sets `sanitize: true` to remove that header, and forwards the authenticated Secret data-key name as `X-Hindsight-Client-ID`, replacing a caller-supplied value. It neither injects nor removes native Authorization. Both credentials are required externally; CP -> API internal calls keep their existing native boundary. Per-client Gateway keys support independent rotation, not native tenant or bank isolation.

요청 본문 제한은 `1Mi`이며 초과 요청은 413으로 거절합니다. 응답 streaming은 buffer하지 않습니다. 배포한 local rate limit은 UI 300회/분, API/MCP 120회/분의 token bucket입니다. Envoy 인스턴스별 token bucket이며 사용자별 전역 quota가 아닙니다. 인증 필터에서 먼저 거절한 요청은 limiter에 도달하지 않으므로 로그인 brute-force 방어라고 주장하지 않습니다. 플랫폼 소유 CRD의 공식 `int32 -> int64` 두 줄 backport를 먼저 반영하고 18개 경계값 admission을 통과한 뒤 Hindsight를 배포했습니다.

기존 HTTPRoute response header modifier에 더해 두 route 전용 `EnvoyExtensionPolicy`의 `envoy_on_response`가 HSTS `max-age=86400`, nosniff, Referrer-Policy `no-referrer`만 replace합니다. status, Location, Set-Cookie, body, 요청과 필터 순서는 바꾸지 않습니다. `includeSubDomains`와 `preload`는 사용하지 않습니다. 임시 경로의 OAuth 302/nonce cookie, API 401과 보안 헤더, 타 앱 6개의 응답 불변을 검증했습니다. 첫 Lua slot은 공유 listener를 갱신하므로 본 배포에서 장시간 연결의 재접속도 확인합니다. route 선택 전 TLS/codec 오류까지 보장하는 설정은 아닙니다. 본 경로의 302/401/413/429 보안 헤더와 실제 MCP를 후속 인수에서 확인했습니다.

`BackendTrafficPolicy.responseOverride`는 사용하지 않습니다. header-only처럼 보여도 새 응답을 만들면서 OAuth Location/Set-Cookie를 없애는 문제가 실제 canary에서 재현됐습니다. 실패 후보와 임시 리소스는 폐기했습니다.

This design is pinned to [Envoy Gateway v1.8.1 filter ordering](https://github.com/envoyproxy/gateway/blob/v1.8.1/internal/xds/translator/httpfilters.go), its [OIDC/JWT/RBAC fixture](https://github.com/envoyproxy/gateway/blob/v1.8.1/internal/xds/translator/testdata/in/xds-ir/securitypolicy-with-oidc-jwt-authz.yaml), and [Envoy v1.38.1 OAuth2 cookie handling](https://github.com/envoyproxy/envoy/blob/v1.38.1/source/extensions/filters/http/oauth2/filter.cc). API/CRD acceptance alone does not prove runtime filter behavior. The boolean `email_verified` claim is not incorrectly treated as a string; Google `sub` is not guessed. Cookie theft and privileged administrators remain trust boundaries. Do not log Cookie, Authorization or client-key values.

공식 1.1.0의 bank transfer API는 기본 비활성입니다. 합성 자료 복원과 소유자 백업을 위해 `HINDSIGHT_API_ENABLE_DOCUMENT_IMPORT_API`와 `HINDSIGHT_API_ENABLE_DOCUMENT_EXPORT_API`를 명시적으로 켭니다. 기존 Gateway/native API key 검사는 유지하며 무인증 archive 업로드를 허용하지 않습니다.

- TLS는 기존 `Gateway/envoy-gateway-system/kkamji`의 `https` listener와 wildcard 인증서를 재사용합니다. HTTPRoute/SecurityPolicy는 Hindsight 차트 소유이며 플랫폼 차트는 바꾸지 않습니다. [라우팅 규칙](rules/gateway-api-routing.md)을 따릅니다.
- 인증된 UI와 API/MCP route의 request/backendRequest 상한은 각각 `600s`입니다. Envoy의 기본 request 제한은 15초이며 실제 구독 호출은 이를 넘을 수 있습니다. 동기 retain은 연결 종료 시 취소되므로 긴 retain은 `async: true`와 operation 조회를 우선합니다. 이 timeout은 클라이언트/LLM 자체 deadline을 늘리지 않으며 인증이나 외부 egress도 바꾸지 않습니다. [공식 timeout 문서](https://gateway.envoyproxy.io/docs/tasks/traffic/http-timeouts/)를 따릅니다.
- Cilium 설계는 API/CP를 격리하고 Gateway -> UI/API, CP -> API만 허용합니다. API의 외부 egress는 OpenAI HTTPS와 DNS로 제한하며, public model downloader의 다운로드 egress는 auth 없는 별도 경계입니다. 실제 FQDN/DNS 허용과 차단은 live 인수 항목입니다.
- DNS의 내부 검색 suffix는 `**.cluster.local`로 허용합니다. 현재 Cilium CRD에서 `*`는 한 단계만 매칭하므로 `*.cluster.local`은 `hindsight-api.hindsight.svc.cluster.local` 같은 이름을 포함하지 않습니다. 외부 FQDN/포트 허용 목록은 이 내부 DNS 규칙과 분리합니다.
- 고정 ONNX의 다운로드 metadata가 반환한 `us.aws.cdn.hf.co`를 모델 준비 Job에만 DNS와 TCP 443으로 허용합니다. 단일 단계 `*.hf.co`는 이 다중 단계 CDN 이름을 포함하지 않습니다. API/CP의 외부 허용 목록과 `world` 권한은 늘리지 않습니다.
- shared `parameter-store`, 해당 Store를 소비할 수 있는 ExternalSecret 작성자, cluster/namespace 관리자와 key 보유자는 신뢰 범위에 남습니다. 새 IAM/Store를 추가하지 않았다는 사실을 독점 접근 증명으로 해석하지 않습니다.
- 2026-10-29의 동일 Grype 0.121.0/DB v6.1.10 재검사에서 원본 AIO는 Critical 1/High 62, 파생 후보는 Critical 0/High 59입니다. Authlib/dnspython의 대상 advisory 4개를 제거했고 joserfc 의존성만 추가했습니다. OS High 59(58 wont-fix, 1 not-fixed)는 그대로이며 Debian stable 갱신 simulation도 tzdata 외 수정 패키지를 제공하지 않았습니다. CP는 별도 재스캔에서 Critical/High 0입니다. 취약점 ignore는 추가하지 않았습니다.
- 공개 GHCR 파생 digest와 로컬 검사 이미지가 일치하며 전용 로컬 key 서명을 [signing.pub](../images/hindsight-security/signing.pub)로 검증했습니다. upstream 공식 서명이나 공개 transparency-log 인증이 아닙니다. 서명과 취약점 검사는 별개이며, 기존 OS 위험과 압축된 pg0 library/PVC cache의 검증 한계는 남습니다.

## 2026-10-29 후속 보안 인수와 잔여 항목

- authlib 1.9.1, dnspython 2.9.0, 새 의존성 joserfc 1.6.8만 변경했습니다. API source/schema, Python, pg0, ONNX, CP, 모델과 provider는 유지합니다. `uv pip check`, 정상/위조 서명 회귀와 격리 pg0 재시작을 검증했습니다. 공식 원본과 승인된 파생 digest만 공통 guard로 허용합니다. 새 image는 model Job 이름도 바꾸므로 기존 공개 모델 checksum을 재확인하는 Job이 선행합니다. model Job은 DB/auth PVC에 접근하지 않습니다.
- [PR63](https://github.com/KKamJi98/helm-charts/pull/63)의 CRD 수정은 main `aa185b8ea8cd05415c0f0310aed2c56a989699de`에서 반영했습니다. CRD UID/storedVersions, Envoy Pod UID와 기존 policy spec을 유지했고 local/global 각각 허용 4개와 거절 5개, 총 18개 admission 검사가 통과했습니다.
- [PR64](https://github.com/KKamJi98/helm-charts/pull/64)의 기능 배포 revision은 `8404bc32a6427437d59607a73bd6f875bb95683c`입니다. 독립 리뷰와 수정분 재검토, exact-head CI, chart 43개 테스트 및 격리 이미지 검증을 통과했습니다. Argo Synced/Healthy와 새 API Pod의 실제 imageID를 확인했습니다. 새 model Job `hindsight-model-0b796a721cfa`는 Complete이며 PVC UID 3개, seed 부재와 단일 writer를 유지합니다.
- 기존 bank 3개를 비공개 logical ZIP으로 export하고 CRC/해시/0600을 확인했습니다. PostgreSQL physical backup이나 복원 시험을 새로 수행한 것은 아닙니다. 새 Pod가 기존 auth PVC를 사용해 실제 구독의 합성 `security_fix_20261029` retain을 완료했고, E5 recall로 문서와 Discord 사실을 조회했습니다. OAuth 파일 복사, stale seed 복원이나 실제 대화 ingestion은 하지 않았습니다.
- 인증/크기 HTTP 검사 14개 모두에서 정상 상태와 보안 헤더가 확인됐습니다. API 429를 실제 재현했고 429에도 HSTS가 있었습니다. UI/익명 API의 기존 인증은 각각 302/401을 유지했고 재충전 뒤 API 200으로 회복했습니다. token은 시험 중에도 채워지므로 capacity+1 요청만으로 포화를 가정하지 않습니다. 이 검증은 LLM 호출 없는 bank 목록 GET만 사용했습니다.
- WSL Claude Code의 실제 MCP 도구 호출과 Hermes native dispatcher가 기존 합성 `f01`을 다시 조회했습니다. 다른 공유 Gateway 앱 6개의 상태/헤더는 동일했고 임시 route/policy와 관리용 port-forward를 제거했습니다. Mac은 기존 실행 지침만 제공한 상태입니다.
- OS High 59건은 미해소입니다. 안정판 저장소는 관련 수정 패키지를 제공하지 않았으며, 자체 glibc/libstdc++ 등 핵심 OS 교체나 배포판 이전을 무검증으로 수행하지 않았습니다. 이 상태를 완전한 취약점 해소로 보고하지 않습니다. 복구는 검토한 image/config Git 역변경이며 최신 OAuth PVC와 DB는 보존합니다.
- Google 계정 보안 화면에서 소유자의 2단계 인증 활성화와 패스키 등록을 읽기 전용으로 확인했습니다. 계정 설정은 변경하지 않았습니다. 기존 Google 세션 재사용은 매 Hindsight 접속마다 MFA challenge가 발생한다는 뜻이 아닙니다. CP access key와 Google 로그인을 합쳐 MFA라고 부르지 않습니다.
- 실제 다른 개인 Google 계정의 로그인 시험은 사용자가 직접 로그인하는 단계입니다. 회사 계정은 사용하지 않았으며, 403 실제 확인 전에는 완료로 표시하지 않습니다.

## 2026-10-29 최초 접근 고도화 인수 (후속 계정 점검 이전)

- 최초 인수에서는 Google 개인 계정과 기존 CP access key로 `/dashboard` 진입을 확인했고, 다른 계정/MFA는 시험하지 않았습니다. 이후 위 후속 계정 점검에서 Google 2단계 인증 활성 상태를 읽기 전용으로 확인했습니다. 계정 설정 변경이나 매 접속 시 MFA challenge를 검증했다는 뜻은 아닙니다.
- 외부 API는 키 없음, native 키만 있음, Gateway 키만 있음, 각각 잘못된 키의 다섯 조합에서 모두 401을 반환했습니다. 네 클라이언트 키는 올바른 native 키와 함께 각각 200을 반환했습니다.
- `1Mi` 초과 요청은 413으로 차단됐습니다. HTTP 인증/크기 검사 14개를 통과했습니다. 요청 빈도 제한과 인증 응답 HSTS 누락은 위에 명시한 잔여 항목입니다.
- 실제 xDS에서 OAuth2 -> JWT -> buffer -> RBAC 순서와 API의 `X-Hindsight-Client-Key` 추출, credential 제거, 검증된 `X-Hindsight-Client-ID` 전달을 확인했습니다. admin config 원문은 저장하거나 출력하지 않았습니다.
- WSL Claude Code는 등록한 headersHelper를 사용해 실제 `mcp__hindsight__recall`을 한 번 호출했고 합성 문서 `f01`을 조회했습니다. Hermes도 native MCP registry/dispatcher에서 같은 문서를 조회했습니다. Hermes는 `tools.include: [recall]`, `tools.resources: false`, `tools.prompts: false`로 실제 노출 도구가 recall 하나임을 검증했습니다.
- 실행 중인 Hermes gateway와 기존 TUI는 재시작하지 않았습니다. 새 TUI에서 설정을 읽습니다. 자동 대화 ingestion과 retain hook은 활성화하지 않았습니다. 초기 연결 bank는 `poc_korean_a_20261026_113238`이며 실제 개인 기억의 저장 범위는 별도로 정합니다.
- Mac용 전용 키와 실행 지침을 로컬에서 준비했습니다. Mac 실기 적용은 하지 않았습니다. 지침은 `/home/kkamji/.local/share/hindsight-k8s-private/MAC-SETUP.md`이고, 비밀값 없는 helper는 같은 디렉터리의 `claude-headers.py`입니다. Mac에는 Google client secret이나 ChatGPT OAuth PVC 내용을 복사하지 않습니다.
- 임시 SSO 검증 route/policy와 관리용 port-forward는 제거했습니다. 전용 SSM과 새 OAuth client는 운영 자산으로 유지합니다.
- Kubernetes가 기본 주입하는 `clientSecret.group/kind`, `refreshToken: true`, `remoteJWKS.cacheDuration: 300s`를 소스에 명시합니다. 수정 전후 server-defaulted spec이 동일함을 확인했으며, 인증 동작 변경 없이 Argo SSA drift를 해소하는 변경입니다.

## Secret과 OAuth 소유권

Edge credentials use a separate SecureString JSON at `auth.edgeSsmKey=/kkamji/automation/hindsight/edge-auth`. `hindsight-google-oidc` maps `client-secret` from `oidc_client_secret`; `hindsight-gateway-client-keys` maps exactly `wsl_claude`, `wsl_hermes`, `mac_claude`, `mac_hermes`, `wsl_codex`, `mac_codex`, `wsl_agy`, `mac_agy` to identically named properties. Each client key must be independent and high entropy. The new ExternalSecrets render only with exposure enabled, use the existing `parameter-store`, explicit property mappings, Opaque targets and Orphan/Retain. SSM version 1 metadata, both ESO readers' Ready state, exact target/source equality without value output, and owner Google login were verified. No credential value belongs in the chart.

The original `auth.ssmKey` and all four existing ExternalSecrets stay unchanged for native consumers and rollback. The old Gateway UI/API Secrets are not referenced by the candidate SecurityPolicies. Rollback is a reviewed Git reversal, not an automatic BasicAuth fallback on OIDC failure, and must not reset native keys or the refreshed ChatGPT PVC.

To revoke one client, rotate only its edge JSON property to a new independent value and verify ESO reconciliation plus rejection of the old key. Removing a required SSM property or deleting an Orphan/Retain ExternalSecret can leave the previous Kubernetes Secret active; neither action proves revocation. Verify the other three client keys and native authentication remain valid. Do not dump Secret data during checks. Google UI OIDC is separate from the existing ChatGPT model OAuth authority below.

SSM `/kkamji/automation/hindsight/access`는 이미 존재하는 **SecureString version 2**입니다. JSON property는 `api_key`, `ui_access_key`, `ui_htpasswd`입니다. 재생성하거나 임의 초기화하지 않습니다. agent의 describe/write 권한과 Get 거부 상태에서 metadata를 확인했으며, IAM은 바꾸지 않았습니다. The four original ESO readers were verified SecretSynced/Ready with target Secrets in the previous deployment; this is not evidence for the two new edge readers. 외부 HTTPS UI/API/MCP와 native API/MCP의 무인증/오키 거절 및 소유자 성공을 확인했습니다. CP의 cookie 없는 backend 조회도 거절됩니다.

[ESO 규칙](rules/external-secrets.md)에 따라 기존 `parameter-store`를 사용하고 필요한 property만 명시적으로 매핑합니다. target은 Orphan/Retain입니다. API/CP runtime Secret과 Gateway용 Secret을 구분합니다. Legacy rollback keeps the high-entropy `{SHA}` htpasswd and raw shared API key; the candidate uses the separate edge credentials above. 사람이 외우기 쉬운 비밀번호나 다른 서비스의 htpasswd를 재사용하지 않습니다.

소유자 전달 파일은 `/home/kkamji/.local/share/hindsight-k8s-private/owner-access.json`의 mode 0600 파일입니다. 승인된 이전과 인증 검증에서는 부모 프로세스만 필요한 Hindsight 전용 값을 메모리에서 소비합니다. worker에게 전달하거나 콘솔/문서/CI/일반 로그/셸 인자에 출력하지 않습니다. 다른 앱의 credential은 읽지 않습니다. metadata 존재 확인은 property 내용이나 HTTP 인증 성공 검증이 아닙니다.

OAuth의 운영 authority는 writable auth PVC의 `/auth/chatgpt/credentials.json`과 `host_id`입니다. 다음 순서를 지킵니다.

1. 이미 로그인한 **Hindsight 전용** SIWC의 두 파일만 이전 대상으로 확정합니다. 다른 앱의 home이나 credential 디렉터리를 통째로 가져오지 않습니다.
2. WSL 로컬 writer를 먼저 정지하고 종료를 확인합니다. cluster writer와 refresh 권한을 동시에 사용하지 않습니다.
3. 승인된 보안 입력 경로로 임시 `hindsight-chatgpt-seed` Secret을 만듭니다. bootstrap은 빈 auth home에만 한 번 설치하고 directory 0700/file 0600, runtime 소유자와 필수 grant/host 일치를 검사합니다. 유효한 PVC가 있으면 이를 검증하고 재사용하며 stale seed로 덮어쓰지 않습니다. 손상된 기존 home도 자동 초기화하지 않습니다.
4. 실제 합성 호출과 재시작 후 auth/DB 지속성을 확인한 다음 seed Secret을 삭제합니다. 이후 재시작은 seed 없이 현재 PVC로 성공해야 합니다. seed 삭제 전후의 결과를 따로 기록합니다.

회전과 재로그인도 단일 writer/현재 authority 보존 원칙을 따릅니다. access key 회전은 SSM/ESO와 Pod 소비 방식, Gateway/native 인증을 함께 점검하는 별도 승인 작업입니다. SSM 변경만으로 기존 Pod 환경변수가 갱신됐다고 가정하지 않습니다.

## 로컬 검증

저장소 루트에서 실행합니다. vendored dependency를 다시 받지 않으며 출력에 credential을 넣지 않습니다.

```
helm lint charts/hindsight -n hindsight -f charts/hindsight/kkamji_local_values.yaml
helm template hindsight charts/hindsight -n hindsight --skip-tests --kube-version 1.36.1 -f charts/hindsight/kkamji_local_values.yaml > /dev/null
uv run --no-project --python 3.12 --with pyyaml python -m unittest discover -s tests -p test_hindsight_chart.py -v
python3 docs/_meta/docs_lint.py --root . --base origin/main
```

최종 source/CI의 실제 Python dependency와 Helm renderer를 맞추고, unittest가 **실제 테스트를 실행했는지** 확인합니다. 0 tests, lint/template 성공이나 probe 200은 deployment/model call/auth 성공이 아닙니다. 문서의 freshness/coupling은 최종 커밋 diff로 다시 검사해야 하며 미커밋 초안에서 완료 처리하지 않습니다. 링크/anchor 보완은 [검증 정본](operations.md#validation)을 따릅니다.

로컬 합성 PoC는 14 documents/8 queries에서 top1 6/8, top3 8/8, 재생성 후 recall 26.8ms였습니다. embedding-only 비교의 E5 8/8 대 BGE 1/8은 이 작은 fixture의 결과일 뿐 일반 품질/한국어 성능 우위의 증명이 아닙니다. 클러스터 성능이나 실제 데이터 품질로 확장하지 않습니다.

## 반영과 live 인수 조건

아래 항목은 최종 인수 조건입니다. 위 상태에 기록한 부분 성공과 아직 남은 검증을 구분합니다. 기존에 승인된 Hindsight 대상과 범위에서만 반영하며, 새 권한/대상/데이터 안전성 경계는 먼저 확인합니다. `helm install/upgrade`나 Makefile bootstrap 재실행으로 GitOps를 우회하지 않습니다.

1. `kubectl config current-context`가 `kkamji-lab`인지 확인하고 모든 조회/변경에 context와 namespace를 명시합니다. root/child Application의 실제 namespace/revision, node/storage 여유, CRD/admission, ESO와 Gateway 의존성을 확인한 뒤 대상만 diff/dry-run합니다.
2. 최종 chart/test/문서/Secret scan 결과와 변경 영향을 검토하고 이미 승인된 main 반영 범위에서 진행합니다. 자동 sync로 생성되는 route가 인증 실패 시 fail-closed인지 확인합니다. SSM version 2는 유지합니다.
3. ESO Ready와 정확한 property/target 참조, model 준비 완료, API StatefulSet 단일 writer, CP readiness와 실제 image ID를 확인합니다. OAuth 이전은 위 순서대로 진행합니다. Secret 값 dump나 Pod exec는 하지 않습니다.
4. Verify DNS/TLS, HTTPRoute Accepted/ResolvedRefs, SecurityPolicy and BackendTrafficPolicy status and final route xDS. Confirm the live Envoy version and OAuth2 -> JWT -> RBAC ordering. Requests without a UI session, including spoofed email/token headers, must not bypass OIDC; wrong/tampered/expired/audience-mismatched cookies must not reach CP. Verify owner login, wrong-account resource 403, callback state rejection, logout/refresh/expiry and native CP key denial independently. Do not treat callback 302 as owner acceptance.
5. Verify API/MCP denial with neither key, native key only, Gateway key only and either wrong key. With both valid, verify Gateway key removal, native Authorization preservation and spoofed client-ID replacement without logging values. Exercise all six client identities, bounded 413 behavior, MCP response streaming and HSTS. Test individual revocation when a key is actually rotated; no 429 acceptance is claimed while rate limiting is deferred. Use loopback port-forward for native checks; retain CP native checks and unauthorized-Pod network denial.
6. 전용 synthetic bank에서 retain 작업 완료, 의미 있는 recall과 MCP 요청을 검증합니다. 실제 OpenAI 추출 실패/계정 제한을 숨기거나 다른 model/provider로 우회하지 않습니다. readiness와 retain 접수 200만으로 합격시키지 않습니다.
7. 승인된 Pod 교체 뒤 DB/recall/auth 지속성을 검사하고 seed를 삭제합니다. seed 없는 추가 재시작 성공, refresh 후 현재 PVC 재사용과 단일 writer를 확인합니다. 실 대화 ingestion은 이 인수와 별도 승인입니다.

## 2026-10-27 live 인수 결과

기능 배포 기준은 [timeout 수정 PR 59](https://github.com/KKamJi98/helm-charts/pull/59)의 main `db8822d1cb855fc1c13f4d94a773cb6d7f5fc247`입니다. 최종 문서 커밋은 같은 manifest를 유지합니다.

| 항목 | 실제 확인 |
|---|---|
| GitOps/저장소 | Hindsight `Synced`/`Healthy`, API/CP Ready, model Job의 6개 파일 SHA 검증 완료, PVC 3개 Bound |
| DNS/TLS | 소유자 HTTPS 호출 성공, 시스템 trust와 hostname 검사 활성, TLSv1.3. 관측 인증서 만료는 2027-01-08 UTC이며 자동 갱신은 기존 Gateway 소유입니다. |
| UI HTTP 흐름 | BasicAuth 무인증/오키 401, native CP 로그인 오키 401/소유자 200, dashboard 200. 인증 cookie는 Secure/HttpOnly이며 cookie 없는 CP backend 조회는 401입니다. |
| API/MCP | 외부 Gateway와 loopback native 경로 각각 무인증/오키 401, 소유자 200. 단일 Bearer는 성공하고 이중 Bearer는 거절됩니다. |
| 내부 우회 | 승인되지 않은 Pod에서 API 8888/CP 3000 직접 접속이 차단됐고 Hubble `POLICY_DENIED`를 확인했습니다. |
| 합성 기억 | 원본 14문서를 두 bank로 복원하고 별도 인수 bank에 2문서를 추가했습니다. 3개 bank 총 16문서의 조회와 기대 document recall이 성공했습니다. 일반 품질/성능 benchmark는 아닙니다. |
| 구독 추론 | 동일 `chatgpt` provider의 실제 추출이 성공했습니다. 비동기 operation 완료 뒤 recall, seed 없는 새 Pod의 HTTPS 동기 retain 21.173초 완료와 새 document recall을 확인했습니다. |
| OAuth 지속성 | WSL 원본 writer는 정지했습니다. PVC의 access/refresh 값이 모두 초기 seed와 달라진 상태와 file 0600/home 0700을 값/해시 노출 없이 확인했습니다. seed 삭제 후 새 Pod가 Ready이고 PVC UID 3개와 기존 기억이 보존됐습니다. |
| MCP 공유 | 독립 protocol client 2개가 `2025-11-25`로 연결하고 같은 bank의 `f01`을 recall했습니다. 36개 tool 목록과 recall의 single-bank schema를 확인했으며 실제 Hermes/Claude Code 설정 활성화는 아닙니다. |
| 검증/정리 | 회귀 39개와 Helm/Ruff/strict server dry-run/source secret scan, 독립 검토와 PR/main CI를 통과했습니다. 임시 진단 Pod/정책과 이 작업의 port-forward를 정리했습니다. |

## 복구

먼저 caller를 멈추고 현재 writer, refresh authority, PVC와 마지막 정상 Git/image/config를 확인합니다. reviewed Git 역변경과 Argo sync로 복구하며 DB schema 호환성과 백업을 먼저 검토합니다. namespace/PVC를 지우거나 refreshed auth를 seed로 덮어쓰지 않습니다. 오래된 WSL OAuth snapshot을 그대로 다시 시작하지 않습니다. 로컬로 되돌려야 한다면 cluster writer 종료 후 현재 auth authority를 승인된 경로로 이전해야 합니다.

ESO 오류는 Store/ExternalSecret 상태와 property 참조부터, 401/403은 Gateway와 native 인증을 나누어, model 오류는 Job/checksum/허용 egress부터 조사합니다. auth init 실패는 seed 부재와 기존 PVC 손상을 구분합니다. 값 조회, IAM 확대, force delete나 무관한 서비스 재시작으로 우회하지 않습니다.

## Retain extraction timeout (2026-11-14)

- `runtime.retainLlmTimeoutSeconds: 600` sets `HINDSIGHT_API_RETAIN_LLM_TIMEOUT` for extraction requests only. Existing model/xhigh, recall/reflect timeouts, HTTP route 600s, authentication and storage are unchanged. Async retain acceptance is not extraction completion.
- A GitOps rollout restarts the single API/embedded PostgreSQL pod and briefly interrupts service. The worker drains for 30s within the existing 45s pod grace period, then returns unfinished claimed work to pending. Verify operation states after restart; do not blindly replay transcripts or retry completed children.
- Rollback: revert the timeout change in Git, then verify Argo reconciliation and readiness. Removing the env restores the inherited 120s default. Existing operation IDs and PVCs must be preserved. Longer timeouts can reduce deadline failures but do not prove recovery or fix upstream outages.

## LLM 동시 호출 (2026-11-21)

- `runtime.llmMaxConcurrent: 4`는 `HINDSIGHT_API_LLM_MAX_CONCURRENT`를 설정합니다. 모든 operation이 함께 쓰는 동시 LLM 호출 상한이며 chart는 1-8의 정수만 받습니다. Hindsight 1.1.0의 `engine/llm_wrapper.py`에서 이 값은 프로세스 전역 semaphore 하나의 크기이고, operation별 semaphore는 `HINDSIGHT_API_<OPERATION>_LLM_MAX_CONCURRENT`를 설정할 때만 추가로 생깁니다(이 chart는 설정하지 않습니다). model, operation별 동시 호출 상한 없음, worker 1개, replica 1개, 추출 timeout 600초는 그대로입니다. 추출의 reasoning effort만 2026-11-22부터 따로 둡니다(아래 절).
- 이전 값은 `1`이었습니다. worker는 작업을 여러 개 동시에 잡지만(1.1.0 기본 10 slot) LLM 호출은 하나씩만 나가서 나머지가 줄을 섰습니다. 2026-11-20~21의 24.8시간 동안 기록된 LLM 호출 337건을 완료 순서로 다시 계산한 값입니다: 호출 자체는 p50 68초, p90 93초였고, 대기는 p50 33초, p90 494초, 최대 1,110초였습니다. 60초 넘게 기다린 호출이 158건이었고 전체 사용률은 24%였습니다. 지연의 원인은 용량 부족이 아니라 직렬화였습니다.
- 이 값은 호출 총량을 줄이지 않습니다. ChatGPT 구독 한도는 그대로 적용됩니다. 적용 뒤 `ChatGPTRequestError`나 429가 늘면 값을 낮춥니다.
- 배포와 재시작 영향은 위 "Retain extraction timeout" 절과 같습니다. GitOps rollout이 단일 API/embedded PostgreSQL Pod를 재시작하고, 끝나지 않은 작업은 pending으로 돌아갑니다. 재시작 뒤 operation 상태를 확인하며 transcript를 다시 보내거나 완료된 child를 retry하지 않습니다.
- 확인: bank의 `GET /operations?status=failed`가 늘지 않는지 봅니다. `GET /llm-requests`의 `duration_ms`는 대기 시간을 포함합니다(상한 1일 때 기록상 최대 13건이 겹쳤고 p90은 565초였습니다). 이 p90이 호출 자체의 시간(약 93초)에 가까워졌는지 봅니다. 추출 4건이 함께 끝나면 embedding과 index 쓰기가 CPU 2 limit 안에서 recall과 겹치므로, Pod 재시작 횟수와 클라이언트 `check.py`의 recall 실패(`unavailable`)도 함께 봅니다.
- Rollback: 이 변경을 Git에서 되돌리고 Argo 재조정과 readiness를 확인합니다. `runtime.llmMaxConcurrent: 1`만 지정해도 이전 동작이 됩니다. operation ID와 PVC는 보존합니다.

## Retain 추출 reasoning effort (2026-11-22)

- `runtime.retainReasoningEffort: "high"`는 `HINDSIGHT_API_RETAIN_LLM_REASONING_EFFORT`를 설정합니다. 사실 추출(retain) 호출에만 적용됩니다. 첨부 파일 추출(VLM slot)도 retain 설정을 함께 쓰므로 같은 값이 됩니다. model은 다른 operation과 같고, reflect와 consolidation은 생성값 `xhigh`를 그대로 씁니다. recall은 이 구성(RRF)에서 LLM을 호출하지 않습니다. chart는 `low`, `medium`, `high`, `xhigh`와 빈 문자열만 받으며, 빈 문자열이면 env를 만들지 않아 생성값을 상속합니다. 값은 생성 파일 `kkamji_local_values.yaml`이 아니라 chart 기본값에 둡니다.
- 이 값은 위 "별도 tuning을 추가하지 않습니다" 원칙의 예외이며 2026-11-22에 소유자가 승인했습니다.
- 경과: 2026-11-21 08:08 UTC ChatGPT 구독 한도 도달(한도 직전 186건: input 641,334 / output 168,627 / reasoning 332,859 token, `thoughts/output` 약 2.0) 대응으로 PR #112에서 먼저 `medium`을 적용했습니다. 11-22 05:37 UTC 이후 한도가 풀리며 `gpt-6.2-sol` + `medium` + 동시 호출 4로 밀린 대기열이 `failed 0건`으로 모두 소화됐습니다(05:48 UTC 44건 표본: `thoughts/output` 0.048, 대기 포함 p90 60.1초, 07:12 UTC 기준 pending 0 / total_nodes 6,022 / total_documents 1,302). 이후 11-22 16:16 KST 소유자 지시로 추출 reasoning 깊이를 보강하기 위해 `medium`에서 `high`로 상향했습니다.
- 확인: 배포 뒤 `hindsight-api-0`의 env `HINDSIGHT_API_RETAIN_LLM_REASONING_EFFORT=high`, `GET /llm-requests?operation=retain&status=error`에 비한도 400류 error가 없는지, `GET /operations?status=failed`가 늘지 않는지 확인합니다. 이후 성공 retain 호출의 `thoughts_tokens / output_tokens` 비율과 `duration_ms` 변화를 관찰합니다.
- Rollback: `runtime.retainReasoningEffort: "medium"` 또는 `""`로 되돌리거나 이 변경을 Git에서 되돌립니다. 배포와 재시작 영향은 위 "Retain extraction timeout" 절과 같습니다.

## LLM model: gpt-6.2-sol (2026-11-22)

- `runtime.model`은 `gpt-6.2-sol`입니다. 모든 operation(retain, reflect, consolidation)이 이 model을 씁니다. provider(`chatgpt`), effort(`xhigh`, 추출만 `high`), 동시 호출(4)은 그대로입니다.
- Hermes lane과 분리: `model-lane.sh`의 `SYNC_MODEL`은 `gpt-6.1-sol` 그대로이고 Hermes는 바꾸지 않았습니다. 2026-11-22에 소유자가 Hindsight만 올리기로 정했습니다. 그래서 [local values](../charts/hindsight/kkamji_local_values.yaml)의 `model`은 더 이상 생성값이 아니며, lane을 다시 생성해도 이 값은 덮어쓰지 않습니다. `reasoningEffort`는 계속 생성값을 따릅니다.
- 근거: 같은 계정의 Codex model 목록(2026-11-21 20:58 UTC 조회)이 `gpt-6.2-sol`을 1순위로 나열하고, 지원 effort에 `medium`, `high`, `xhigh`가 있습니다. 2026-11-22 05:37 UTC 한도 해제 뒤 `chatgpt` provider 경로가 `gpt-6.2-sol`을 정상 수용함(비한도 오류 0건, 대기열 전량 소화)을 실측으로 확인했습니다.
- 확인하지 못한 것: 변경 시점에 ChatGPT 구독 한도가 걸려 있어 `chatgpt` provider 경로(`api.openai.com/v1/responses`, Sign in with ChatGPT)가 이 model을 받는지 직접 호출로 확인하지 못했습니다. Hindsight는 model 이름을 검증하지 않고 그대로 보냅니다. 추출 품질, token 사용량, 한도 소모 속도도 측정하지 못했습니다. effort `medium`과 같은 날 바꿨으므로 한도 해제 뒤의 품질 변화는 둘 중 어느 쪽 때문인지 구분되지 않습니다.
- 한도가 풀린 뒤 확인: 순서는 [Retain 추출 reasoning effort](#retain-추출-reasoning-effort-2026-11-22)의 "한도가 풀린 뒤 확인"과 같습니다. 한도 error가 아닌 error가 `GET /llm-requests?operation=retain&status=error`에 생기거나 `GET /operations?status=failed`가 늘면 먼저 이 model 변경을 Rollback합니다. 실패로 끝난 operation은 원문이 서버에 남아 있으므로 Rollback 뒤 `POST /operations/{operation_id}/retry`로 다시 돌립니다.
- Rollback: local values의 `runtime.model`을 `gpt-6.1-sol`로 되돌리거나 이 변경을 Git에서 되돌립니다. 배포와 재시작 영향은 위 "Retain extraction timeout" 절과 같습니다.

## Dedicated dot candidate

Retired 2026-11-22: the `hindsight-dot-staging` Application is disabled and ChatGPT access uses the existing Hindsight through the Moka recall OAuth path. See the retirement note in [the dot runbook](05_hindsight-dot.md). The paragraphs below are historical.

The isolated [dot gateway candidate](05_hindsight-dot.md) is disabled and has no Argo Application. Its chart contract tests do not establish live network enforcement. It adds no native route, credential, or memory change by default. The separate proxy/gateway design keeps the existing schema-wide native credential out of the proxy; gateway code and network controls constrain use, not the credential's intrinsic authority. Native mode, OAuth owner login, real dot tool availability and network acceptance remain release gates. Existing clients and the 600-second extraction configuration remain unchanged.

The candidate now uses DCR-only OAuth, explicit synthetic-only identity bootstrap with denied memory access, and an operator security-stop that advances the session epoch atomically. Local test coverage includes secret-file handling and staging fixtures. These do not replace actual Cilium, Google or dot acceptance; the feature remains disabled until those gates complete.

The isolated dot staging ASGI startup correction and its remaining live gates are recorded in [the dot runbook](05_hindsight-dot.md#initial-live-staging-finding). Existing native Hindsight is unchanged.

Public synthetic dot OAuth preparation is isolated in the optional diagnostic values overlay; see the dot runbook. It does not enable the native API key or real memory use.


The isolated dot synthetic diagnostic now tests the exact stable ChatGPT OAuth callback selected after issuer-aware metadata discovery. Native Hindsight is unchanged; see [dot connection runbook](05_hindsight-dot.md).


## Owner-positive synthetic candidate

Optional owner.fromSecret injects verified owner subject from the dedicated runtime Secret, never public values. Bound-owner mode requires a separate rate credential. Source preparation does not enable it, rotate credentials, update image digests or reopen routes. Google tokeninfo validates audience and supplies subject; the bridge additionally matches claims.sub to verified subject and claims.aud to the dedicated Google client. It never trusts a decoded unverified JWT. Native mode remains excluded from this phase.

### Supervised owner-bound synthetic window

The dedicated owner_synthetic_window_values overlay retains verified owner binding, admission quota, synthetic-only recall and no native key. It is distinct from the inactive deny-all diagnostic overlay. Private epoch3 checks passed and gate was restored disabled3 before publication. The short supervised OAuth test must end with forward security-stop epoch4 and removal of the overlay/actual route. Quota is 5 attempts/600 seconds, 32 total per epoch (2 used by private acceptance checks); do not reset counters. This is not permanent public availability or real memory consent.

Hindsight-dot synthetic DCR storage now has opt-in isolated registry contracts and regression tests. This does not change private Hindsight or native access.


## Disabled Keycloak native-UI source integration

The [consumer source plan](oidc/02_consumer-sso-plan.md) adds legacy-default native
Hindsight UI routes only. Existing API/client-key, Bearer and internal control-plane
auth remain native. No active Application overlay is selected. Hindsight-dot
Google OAuth, owner refs, private epoch/DCR and Redis AOF/PVC/ACL remain independent
and unchanged; they are not Keycloak identity or MFA evidence. Current-main legacy
object equality and canary/final machine exclusions are offline source checks only.
