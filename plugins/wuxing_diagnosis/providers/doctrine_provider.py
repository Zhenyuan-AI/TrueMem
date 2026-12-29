#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3-S7 师门心法与知识包原子热加载参考实现（plugins/wuxing_diagnosis/providers/doctrine_provider.py）。
严格实现 core.contracts.wuxing.IDoctrineProvider，覆盖 Conformance C7 与 C8：
1) 原子热加载：先校 corpus_sha256 与 schema → 全通才切换指针；损坏包拒载并保留旧版；
2) reload 幂等：同 SHA 不重载；
3) 确定性检索：按 (score 降序, doctrine_id 升序) 稳定排序，零网络；
4) C8 机密剥离：license != 'public' 的记录经对外网关出口由 strip_private_for_external 剥离原文/摘录。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.contracts.wuxing import (
    CONTRACT_VERSION,
    DoctrineHit,
    DoctrineManifest,
    DoctrineQuery,
    DoctrineRecord,
    WuxingContractError,
)


def _canonical_records_sha256(records_raw: list[dict[str, Any]]) -> str:
    payload = json.dumps(records_raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def strip_private_for_external(hit: DoctrineHit) -> dict[str, Any]:
    """C8 canary gate: never leak text/excerpt for non-public (inner/licensed) doctrine records."""
    rec = hit.record
    is_pub = rec.license == "public"
    return {
        "doctrine_id": rec.doctrine_id,
        "version": rec.version,
        "license": rec.license,
        "tags": list(rec.tags),
        "weight": rec.weight,
        "score": hit.score,
        "matched_rules": list(hit.matched_rules),
        "text": rec.text if is_pub else "",
        "excerpt": hit.excerpt if is_pub else "",
        "redacted": not is_pub,
    }


class FileDoctrineProvider:
    """Deterministic rule-weighted RAG doctrine provider with atomic SHA-verified reload."""

    provider_id: str = "o3-file-doctrine-rag"
    provider_version: str = "1.0.0"
    contract_version: str = CONTRACT_VERSION

    def __init__(self, pack_path: Path | str) -> None:
        self._path = Path(pack_path)
        self._records: dict[str, DoctrineRecord] = {}
        self._manifest: DoctrineManifest | None = None
        self._last_reload_at: str = ""
        self._last_error: str = ""
        self._reload_count: int = 0
        self._closed: bool = False
        self.reload(str(self._path))

    def mode(self) -> str:
        return "rule_weighted_rag"

    def manifest(self) -> DoctrineManifest:
        if self._manifest is None:
            raise WuxingContractError("doctrine provider not initialized")
        return self._manifest

    def health(self) -> dict[str, Any]:
        return {
            "ok": (not self._closed) and (self._manifest is not None) and (not self._last_error),
            "record_count": len(self._records),
            "last_reload_at": self._last_reload_at,
            "reload_count": self._reload_count,
            "detail": self._last_error or "ok",
        }

    def get(self, doctrine_id: str) -> DoctrineRecord | None:
        return self._records.get(str(doctrine_id or "").strip())

    def search(self, q: DoctrineQuery) -> list[DoctrineHit]:
        if self._closed:
            return []
        q_tokens = {t.strip().lower() for t in str(q.text or "").split() if t.strip()}
        q_tags = {t.strip().lower() for t in (q.tags or []) if t.strip()}
        q_wx = {w.strip().lower() for w in (q.wuxing or []) if w.strip()}
        hits: list[DoctrineHit] = []
        for rec in self._records.values():
            if q.max_weight is not None and rec.weight > float(q.max_weight):
                continue
            r_tags = {t.lower() for t in rec.tags}
            matched: list[str] = []
            score = 0.0
            for tg in sorted(q_tags & r_tags):
                matched.append(f"tag:{tg}")
                score += 0.5
            for wx in sorted(q_wx & r_tags):
                matched.append(f"wuxing:{wx}")
                score += 0.4
            low_text = rec.text.lower()
            for tok in sorted(q_tokens):
                if tok in low_text or tok in r_tags:
                    matched.append(f"term:{tok}")
                    score += 0.3
            if not matched and (q_tokens or q_tags or q_wx):
                continue
            final_score = round((score + 0.1) * rec.weight, 6)
            hits.append(DoctrineHit(record=rec, score=final_score, matched_rules=matched, excerpt=rec.text[:120]))
        hits.sort(key=lambda h: (-h.score, h.record.doctrine_id))
        return hits[: max(1, int(q.top_k or 10))]

    def reload(self, path: str | None = None) -> DoctrineManifest:
        target = Path(path) if path else self._path
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise WuxingContractError("doctrine pack must be JSON object")
            recs_raw = raw.get("records")
            if not isinstance(recs_raw, list):
                raise WuxingContractError("doctrine pack missing records list")
            computed_sha = _canonical_records_sha256(recs_raw)
            declared_sha = str(raw.get("corpus_sha256") or "").strip()
            if declared_sha and declared_sha != computed_sha:
                raise WuxingContractError(f"corpus_sha256 mismatch: expected {declared_sha}, got {computed_sha}")
            # Idempotent reload: identical SHA does not reload
            if self._manifest is not None and self._manifest.corpus_sha256 == computed_sha:
                self._last_error = ""
                return self._manifest
            staged: dict[str, DoctrineRecord] = {}
            for item in recs_raw:
                if not isinstance(item, dict):
                    raise WuxingContractError("record entry must be object")
                rec = DoctrineRecord(
                    doctrine_id=str(item.get("doctrine_id") or ""),
                    source=str(item.get("source") or ""),
                    text=str(item.get("text") or ""),
                    tags=[str(t) for t in (item.get("tags") or [])],
                    weight=float(item.get("weight", 0.5)),
                    license=str(item.get("license") or "inner"),
                    version=str(item.get("version") or "1.0.0"),
                    updated_at=str(item.get("updated_at") or ""),
                )
                rec.validate()
                if rec.doctrine_id in staged:
                    raise WuxingContractError(f"duplicate doctrine_id: {rec.doctrine_id}")
                staged[rec.doctrine_id] = rec
            new_manifest = DoctrineManifest(
                provider_id=self.provider_id,
                doctrine_version=str(raw.get("doctrine_version") or "1.0.0"),
                corpus_sha256=computed_sha,
                record_count=len(staged),
                schema_version=str(raw.get("schema_version") or CONTRACT_VERSION),
                built_at=str(raw.get("built_at") or ""),
                signer=str(raw.get("signer") or ""),
            )
            # Atomic pointer swap
            self._path = target
            self._records = staged
            self._manifest = new_manifest
            self._last_reload_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._last_error = ""
            self._reload_count += 1
            return new_manifest
        except Exception as exc:
            self._last_error = str(exc)
            raise WuxingContractError(f"doctrine reload rejected: {exc}") from exc

    def close(self) -> None:
        self._closed = True
