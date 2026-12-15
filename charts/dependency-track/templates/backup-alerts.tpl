{{- if eq .Values.database.backup.phase "active" }}
{{- $monitor := .Values.database.monitoring }}
{{- if not (and (kindIs "bool" $monitor.enabled) $monitor.enabled (eq $monitor.releaseLabel "kube-prometheus-stack")) }}
{{- fail "backup requires database monitoring" }}
{{- end }}
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: dependency-track-db-safety
  namespace: {{ .Release.Namespace }}
  annotations:
    argocd.argoproj.io/sync-wave: "-2"
  labels:
    release: {{ .Values.database.monitoring.releaseLabel | quote }}
spec:
  groups:
    - name: dependency-track-db.safety
      rules:
        - alert: DTrackWalFailures
          expr: increase(cnpg_pg_stat_archiver_failed_count{namespace="security",job="security/dependency-track-db"}[15m]) > 0
          for: 2m
          labels: {severity: critical}
          annotations: {summary: "Dependency-Track WAL archiving failed. Check S3 access and disk space."}
        - alert: DTrackWalBacklog
          expr: cnpg_collector_pg_wal_archive_status{namespace="security",job="security/dependency-track-db",value="ready"} > 20
          for: 15m
          labels: {severity: warning}
          annotations: {summary: "More than 20 Dependency-Track WAL files await archiving."}
        - alert: DTrackBackupAge
          expr: time() - cnpg_collector_last_available_backup_timestamp{namespace="security",job="security/dependency-track-db"} > 129600
          for: 30m
          labels: {severity: critical}
          annotations: {summary: "Dependency-Track has no successful base backup within 36 hours."}
        - alert: DTrackBackupFailed
          expr: cnpg_collector_last_failed_backup_timestamp{namespace="security",job="security/dependency-track-db"} > on(namespace,job,pod,instance) cnpg_collector_last_available_backup_timestamp{namespace="security",job="security/dependency-track-db"}
          for: 2m
          labels: {severity: critical}
          annotations: {summary: "The most recent Dependency-Track base backup failed."}
        - alert: DTrackStorageLow
          expr: |
            (node_filesystem_avail_bytes{job="node-exporter",mountpoint="/"}
             / node_filesystem_size_bytes{job="node-exporter",mountpoint="/"} < 0.20)
            and on(instance) (node_uname_info{job="node-exporter"}
              and on(nodename) label_replace(kube_pod_info{job="kube-state-metrics",namespace="security",pod="dependency-track-db-1"}, "nodename", "$1", "node", "(.+)"))
          for: 5m
          labels: {severity: critical}
          annotations: {summary: "Dependency-Track local-path backing filesystem has less than 20% free."}
        - alert: DTrackMetricsMissing
          expr: |
            absent(cnpg_collector_up{namespace="security",job="security/dependency-track-db"} == 1)
            or absent(cnpg_collector_last_available_backup_timestamp{namespace="security",job="security/dependency-track-db"})
            or absent(cnpg_collector_last_failed_backup_timestamp{namespace="security",job="security/dependency-track-db"})
            or absent(cnpg_pg_stat_archiver_failed_count{namespace="security",job="security/dependency-track-db"})
            or absent(cnpg_collector_pg_wal_archive_status{namespace="security",job="security/dependency-track-db",value="ready"})
            or absent((node_filesystem_avail_bytes{job="node-exporter",mountpoint="/"}
              / node_filesystem_size_bytes{job="node-exporter",mountpoint="/"})
              and on(instance) (node_uname_info{job="node-exporter"}
                and on(nodename) label_replace(kube_pod_info{job="kube-state-metrics",namespace="security",pod="dependency-track-db-1"}, "nodename", "$1", "node", "(.+)")))
          for: 10m
          labels: {severity: warning}
          annotations: {summary: "Dependency-Track database or backing disk telemetry is missing."}
{{- end }}
