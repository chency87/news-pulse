"""Decision ledger routes."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from news_pulse.api.schemas import EnrichmentDecisionResponse, PushDecisionResponse
from news_pulse.db.models import EnrichmentDecisionRecord, PushDecisionRecord
from news_pulse.db.session import get_session

router = APIRouter(prefix="/decisions", tags=["decisions"])


@router.get("/enrichment", response_model=list[EnrichmentDecisionResponse])
def list_enrichment_decisions(
    article_id: str | None = None,
    limit: int = 50,
) -> list[EnrichmentDecisionResponse]:
    with get_session() as session:
        stmt = select(EnrichmentDecisionRecord).order_by(
            EnrichmentDecisionRecord.created_at.desc()
        )
        if article_id:
            stmt = stmt.where(EnrichmentDecisionRecord.article_id == article_id)
        records = session.execute(stmt.limit(limit)).scalars().all()
        return [_enrichment_response(record) for record in records]


@router.get("/enrichment/{decision_id}", response_model=EnrichmentDecisionResponse)
def get_enrichment_decision(decision_id: str) -> EnrichmentDecisionResponse:
    with get_session() as session:
        record = session.get(EnrichmentDecisionRecord, decision_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Enrichment decision not found")
        return _enrichment_response(record)


@router.get("/push", response_model=list[PushDecisionResponse])
def list_push_decisions(
    candidate_type: str | None = None,
    candidate_id: str | None = None,
    limit: int = 50,
) -> list[PushDecisionResponse]:
    with get_session() as session:
        stmt = select(PushDecisionRecord).order_by(PushDecisionRecord.created_at.desc())
        if candidate_type:
            stmt = stmt.where(PushDecisionRecord.candidate_type == candidate_type)
        if candidate_id:
            stmt = stmt.where(PushDecisionRecord.candidate_id == candidate_id)
        records = session.execute(stmt.limit(limit)).scalars().all()
        return [_push_response(record) for record in records]


@router.get("/push/{decision_id}", response_model=PushDecisionResponse)
def get_push_decision(decision_id: str) -> PushDecisionResponse:
    with get_session() as session:
        record = session.get(PushDecisionRecord, decision_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Push decision not found")
        return _push_response(record)


def _enrichment_response(record: EnrichmentDecisionRecord) -> EnrichmentDecisionResponse:
    return EnrichmentDecisionResponse(
        id=record.id,
        article_id=record.article_id,
        action=record.action,
        allow_summary_llm=record.allow_summary_llm,
        allow_entity_llm=record.allow_entity_llm,
        should_fetch_full_content=record.should_fetch_full_content,
        summary_source=record.summary_source,
        reason=record.reason,
        field=record.field,
        duplicate_of_article_id=record.duplicate_of_article_id,
        metadata_json=record.metadata_json,
        created_at=record.created_at,
    )


def _push_response(record: PushDecisionRecord) -> PushDecisionResponse:
    return PushDecisionResponse(
        id=record.id,
        candidate_type=record.candidate_type,
        candidate_id=record.candidate_id,
        rule_id=record.rule_id,
        action=record.action,
        priority=record.priority,
        reason=record.reason,
        package_template=record.package_template,
        dedupe_key=record.dedupe_key,
        channels=record.channels,
        metadata_json=record.metadata_json,
        created_at=record.created_at,
    )
