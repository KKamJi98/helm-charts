"""Fail-closed privacy and secret scanner for cloud-agent Hindsight proxies."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path

MAX_SUMMARY_CHARS = 4000
MIN_SUMMARY_CHARS = 6
MAX_SUMMARY_BYTES = 16384
DEFAULT_SCANNER_PATH = "/usr/local/bin/gitleaks"
DEFAULT_GITLEAKS_TOML = "[extend]\nuseDefault = true\n"

# ASCII boundaries on purpose: \b treats Hangul and "_" as word characters, so a
# Korean particle right after an identifier would hide it.
COMPANY_AND_SECRET_BLOCK = re.compile(
    r"bunjang|(?<![a-z0-9])(?:bgzt|quicket)(?![a-z0-9])|"
    r"(?<![가-힣])번장|번개\s*장터|"
    r"code-work|vault-company|bunjang\.co\.kr|ethan\.kim@|"
    r"(?<![a-z0-9])(?:DAC|TECH|INFRA|DEVOPS|SECOPS|SRE)-[0-9]{3,6}(?![a-z0-9])|"
    r"(?:password|secret|token|api[_ -]?key|비밀번호|인증번호|복구코드)\s*[:=]|"
    r"authorization\s*:|cookie\s*:|-----BEGIN|"
    r"(?<![a-z0-9])gh[pousr]_[A-Za-z0-9]{20,}|"
    r"(?<![a-z0-9])sk-[A-Za-z0-9_-]{20,}|"
    r"(?<![a-z0-9])AKIA[0-9A-Z]{16}(?![a-z0-9])|"
    r"(?<![a-z0-9])xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"CONTEXT COMPACTION|ASYNC DELEGATION|INTERNAL NOTIFICATION",
    re.IGNORECASE,
)


# Cover at least the private-memory bridge's PRIVATE rule. The HTTP
# extension and OAuth proxy both load this file, including on read-only routes.
RECALL_PRIVATE = re.compile(
    r"(?<![0-9a-z])\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6}(?![0-9a-z])|"
    r"(?<![0-9a-z])01[016789][- ]?\d{3,4}[- ]?\d{4}(?![0-9a-z])|"
    r"(?<![a-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|A[KS]IA[A-Z0-9]{16}|"
    r"ya29\.[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{12,})|"
    r"(?<![a-z0-9])(?:authorization|cookie|set-cookie)\s*:|"
    r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:password|passwd|secret|api[ _-]?key|access[ _-]?token|refresh[ _-]?token|"
    r"비밀번호|인증번호|복구코드|otp)\s*[:=]\s*\S{4,}|"
    r"(?:postgres(?:ql)?|mysql|mongodb)://[^\s/]+:[^\s/]+@",
    re.IGNORECASE,
)


# Digest-only pins from wiki_fact_projection.recall_pins. Rotate with the reviewed catalog,
# never from recall data. A rephrased extraction is not the approved policy text.
WIKI_PINS = frozenset(
    {
        "7db3eed63602358254912201295eba8931cf6ba3b53cf171e4b12dbec4f66ae5",
        "cba9736bf2ecd47f2d9628a641af86a84430b9f84d82a710a261113378807161",
    }
)
WIKI_FIELDS = ("event_id", "goal_id", "revision", "source_commit", "source_blob", "locator")


def wiki_proof(meta, document, text):
    if not isinstance(text, str) or not isinstance(document, str):
        return None
    proof = {name: meta.get(name) for name in WIKI_FIELDS}
    if not all(isinstance(v, str) for v in proof.values()):
        return None
    if document != "wiki-" + proof["event_id"] or meta.get("document_id", document) != document:
        return None
    try:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return None
    if meta.get("content_sha256", digest) != digest:
        return None
    fields = [
        proof["event_id"],
        proof["goal_id"],
        document,
        proof["revision"],
        proof["source_commit"],
        proof["source_blob"],
        proof["locator"],
        digest,
    ]
    pin = hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
    if pin not in WIKI_PINS:
        return None
    return dict(proof, document_id=document, content_sha256=digest)


def wiki_claim(meta, document):
    if meta.get("origin") == "wiki_git" or any(
        field in meta for field in (*WIKI_FIELDS, "content_sha256", "derived")
    ):
        return True
    return any(
        value is not None and (not isinstance(value, str) or value.startswith("wiki-"))
        for value in (document, meta.get("document_id"))
    )


# The API extension and OAuth relay ship the same policy. Validate before flattening
# and again on the wire, even for trusted personal summaries.
FACT_TYPES = frozenset({"world", "experience", "observation"})
TIME_FIELDS = ("mentioned_at", "occurred_start", "occurred_end")
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def public_scalars(row):
    if "type" in row and (not isinstance(row["type"], str) or row["type"] not in FACT_TYPES):
        return False
    for field in TIME_FIELDS:
        value = row.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
            return False
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
    return True


def personal_bank_matches(row):
    """Check both native object responses and the flattened HTTP relay."""
    get = row.get if isinstance(row, dict) else lambda key, default: getattr(row, key, default)
    meta = get("metadata", {})
    return isinstance(meta, dict) and all(
        get(field, "personal") == meta.get(field, "personal") == "personal"
        for field in ("bank_id", "bank")
    )


def _blocked(text: str, *rules: re.Pattern) -> bool:
    """Check the raw text and a folded form: folding reveals full-width, decomposed or
    split identifiers, but can also join neighbours and hide a raw match."""
    visible = "".join(c for c in text if unicodedata.category(c) != "Cf")
    forms = (text, unicodedata.normalize("NFKC", visible))
    return any(rule.search(form) for rule in rules for form in forms)


def allows_recall_text(text: str) -> bool:
    # Queries may be shorter than a retain summary. Never include input in an error.
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        return False
    try:
        if len(text.encode("utf-8")) > 65536:
            return False
    except UnicodeError:
        return False
    return not _blocked(text, RECALL_PRIVATE, COMPANY_AND_SECRET_BLOCK)


def passes_policy_regex(text: str) -> bool:
    if not isinstance(text, str) or "\x00" in text:
        return False
    clean = text.strip()
    if not MIN_SUMMARY_CHARS <= len(clean) <= MAX_SUMMARY_CHARS:
        return False
    try:
        raw = clean.encode("utf-8", errors="strict")
    except UnicodeError:
        return False
    if len(raw) > MAX_SUMMARY_BYTES:
        return False
    return not _blocked(clean, COMPANY_AND_SECRET_BLOCK)


def _ensure_gitleaks_config(config_path: str | None) -> str | None:
    if config_path is not None:
        p = Path(config_path)
        return str(p) if p.is_absolute() and p.is_file() else None
    tmp_cfg = Path("/tmp/hindsight-gitleaks.toml")
    try:
        if (
            not tmp_cfg.is_file()
            or tmp_cfg.read_text(encoding="utf-8") != DEFAULT_GITLEAKS_TOML
        ):
            tmp_cfg.write_text(DEFAULT_GITLEAKS_TOML, encoding="utf-8")
    except OSError:
        return None
    return str(tmp_cfg)


def safe_summary_text(
    text: str,
    *,
    scanner_path: str = DEFAULT_SCANNER_PATH,
    config_path: str | None = None,
) -> bool:
    """Fail-closed check: policy regex + Gitleaks stdin scan."""
    if not passes_policy_regex(text):
        return False
    if not isinstance(scanner_path, str) or not Path(scanner_path).is_absolute():
        return False
    cfg = _ensure_gitleaks_config(config_path)
    if cfg is None:
        return False
    raw = text.strip().encode("utf-8", errors="strict")
    try:
        result = subprocess.run(
            [
                scanner_path,
                "stdin",
                "--config",
                cfg,
                "--gitleaks-ignore-path",
                "/dev/null",
                "--ignore-gitleaks-allow",
                "--redact",
                "--no-banner",
                "--exit-code",
                "17",
            ],
            input=raw,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            env={"PATH": os.defpath},
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0
