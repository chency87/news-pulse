"""Alert routes."""

from fastapi import APIRouter, HTTPException

from news_pulse.api.schemas import AlertResponse, AlertStatusUpdate
from news_pulse.db.models import Alert, AlertStatus
from news_pulse.db.session import get_session

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertResponse])
def list_alerts(
    status: str | None = None,
    severity: str | None = None,
    limit: int = 50,
):
    with get_session() as session:
        from sqlalchemy import select

        stmt = select(Alert)
        if status:
            stmt = stmt.where(Alert.status == status)
        if severity:
            stmt = stmt.where(Alert.severity == severity)

        alerts = session.execute(stmt).scalars().all()[:limit]
        return [
            AlertResponse(
                id=a.id,
                title=a.title,
                summary=a.summary,
                severity=a.severity,
                confidence=a.confidence,
                status=a.status,
                created_at=a.created_at,
            )
            for a in alerts
        ]


@router.patch("/{alert_id}/status", response_model=AlertResponse)
def update_alert_status(alert_id: str, status_update: AlertStatusUpdate):
    with get_session() as session:
        alert = session.get(Alert, alert_id)
        if not alert:
            raise HTTPException(status_code=404, detail="Alert not found")

        status = status_update.status
        if status not in [s.value for s in AlertStatus]:
            raise HTTPException(status_code=400, detail="Invalid status")

        alert.status = status
        session.commit()

        return AlertResponse(
            id=alert.id,
            title=alert.title,
            summary=alert.summary,
            severity=alert.severity,
            confidence=alert.confidence,
            status=alert.status,
            created_at=alert.created_at,
        )