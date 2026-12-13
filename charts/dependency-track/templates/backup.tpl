{{- $phase := .Values.database.backup.phase -}}
{{- if not (has $phase (list "disabled" "credentials" "active")) }}
{{- fail "invalid backup phase: expected disabled, credentials or active" }}
{{- end }}
{{- if ne $phase "disabled" }}
{{- $store := .Values.externalSecrets.secretStoreRef }}
{{- $db := .Values.database.enabled -}}
{{- $eso := .Values.externalSecrets.enabled -}}
{{- if not (and (kindIs "bool" $db) $db (kindIs "bool" $eso) $eso (eq .Release.Namespace "security") (eq .Values.database.name "dependency-track-db") (eq $store.kind "ClusterSecretStore") (eq $store.name "parameter-store")) }}
{{- fail "backup requires security/dependency-track-db and parameter-store ExternalSecrets" }}
{{- end }}
{{- if has "dependency-track-backup-s3" (list .Values.externalSecrets.database.targetSecretName .Values.externalSecrets.kek.targetSecretName) }}
{{- fail "backup requires a target distinct from database and KEK secrets" }}
{{- end }}
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: dependency-track-backup-s3
  namespace: {{ .Release.Namespace }}
  annotations:
    argocd.argoproj.io/sync-wave: "-2"
spec:
  refreshInterval: {{ .Values.externalSecrets.refreshInterval | quote }}
  secretStoreRef:
    name: {{ $store.name }}
    kind: {{ $store.kind }}
  target:
    name: dependency-track-backup-s3
    creationPolicy: Orphan
    deletionPolicy: Retain
    template:
      engineVersion: v2
      mergePolicy: Merge
      type: Opaque
      data:
        AWS_REGION: ap-northeast-2
  data:
    - secretKey: ACCESS_KEY_ID
      remoteRef:
        key: /kkamji/security/dependency-track/backup-s3
        property: access_key_id
        conversionStrategy: Default
        decodingStrategy: None
        metadataPolicy: None
    - secretKey: ACCESS_SECRET_KEY
      remoteRef:
        key: /kkamji/security/dependency-track/backup-s3
        property: secret_access_key
        conversionStrategy: Default
        decodingStrategy: None
        metadataPolicy: None
{{- if eq $phase "active" }}
---
apiVersion: postgresql.cnpg.io/v1
kind: ScheduledBackup
metadata:
  name: dependency-track-db-backup
  namespace: {{ .Release.Namespace }}
spec:
  schedule: "0 30 18 * * *"
  backupOwnerReference: cluster
  cluster:
    name: {{ .Values.database.name }}
  method: barmanObjectStore
  immediate: false
  suspend: false
{{- end }}
{{- end }}
