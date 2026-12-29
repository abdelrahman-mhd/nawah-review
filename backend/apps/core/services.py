"""Audit chain + outbox writers (called inside the business transaction)."""
import hashlib
import json

from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditChain, AuditLog, OutboxEvent


def canonical_json(payload) -> str:
    """Deterministic JSON for hashing (V3.2 §11.2): sorted keys, no spaces,
    numbers already normalised to strings by the caller, NFC text."""
    import unicodedata

    def normalise(value):
        if isinstance(value, str):
            return unicodedata.normalize("NFC", value)
        if isinstance(value, dict):
            return {k: normalise(v) for k, v in sorted(value.items())}
        if isinstance(value, (list, tuple)):
            return [normalise(v) for v in value]
        if isinstance(value, float):
            return f"{value:.4f}"
        return value

    return json.dumps(normalise(payload), ensure_ascii=False, separators=(",", ":"))


def write_audit(
    *,
    company_id,
    actor_id,
    action,
    entity_type,
    entity_id,
    before=None,
    after=None,
    request_id="",
    scope="company",
):
    """Append an audit row inside the caller's transaction, serialising the
    chain with a row lock on its own chain row (per company / per system)."""
    with transaction.atomic():
        if scope == "company":
            chain = AuditChain.objects.select_for_update().get(scope_type="company", company_id=company_id)
        else:
            chain = AuditChain.objects.select_for_update().get(scope_type="system", company__isnull=True)
        seq = chain.last_seq + 1
        payload = {
            "company_id": company_id,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "before": before,
            "after": after,
            "request_id": request_id,
        }
        body = canonical_json(payload)
        digest = hashlib.sha256(
            f"{chain.last_hash}|sha256-v1|{scope}|{seq}|{body}".encode("utf-8")
        ).hexdigest()
        row = AuditLog.objects.create(
            chain=chain,
            chain_seq=seq,
            company_id=company_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=before,
            after=after,
            request_id=request_id,
            prev_hash=chain.last_hash,
            row_hash=digest,
        )
        chain.last_seq = seq
        chain.last_hash = digest
        chain.save(update_fields=["last_seq", "last_hash"])
        return row


def queue_event(*, company_id, event_type, entity_type, entity_id, payload=None):
    return OutboxEvent.objects.create(
        company_id=company_id,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=str(entity_id),
        payload=payload or {},
    )
