# app/routes/reports.py

from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import List
from app.database import get_db

router = APIRouter(prefix="/reports", tags=["reports"])


# ---------- Pydantic models ----------

class ReportSummary(BaseModel):
    totalSent: int
    deliveryRate: float   # percentage, e.g. 98.2
    autoReplyRate: float  # placeholder for now
    failedCount: int


class FailedLog(BaseModel):
    id: int
    clientId: str
    message: str
    reason: str
    timestamp: str


# ---------- Helpers ----------

def _month_totals(db):
    """
    Returns (total_sent, failed_count) for the current month
    based on messages_sent.created_at and status='error'.
    """
    row = db.execute(
        """
        SELECT
          COUNT(*) AS total,
          SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS failed
        FROM messages_sent
        WHERE strftime('%Y-%m', created_at) = strftime('%Y-%m','now')
        """
    ).fetchone()

    total = row["total"] or 0
    failed = row["failed"] or 0
    return int(total), int(failed)


# ---------- Endpoints ----------


@router.get("/summary", response_model=ReportSummary)
def get_summary():
    """
    Aggregated stats for the Reports page header cards.

    - totalSent: messages_sent in the current month
    - deliveryRate: (sent - failed) / sent * 100
    - failedCount: failed for current month
    - autoReplyRate: placeholder until inbox/auto-replies are implemented
    """
    with get_db() as db:
        total, failed = _month_totals(db)

    if total > 0:
        delivered = total - failed
        delivery_rate = round((delivered * 100.0) / total, 1)
    else:
        delivery_rate = 0.0

    # For now we don't track auto replies yet -> return 0.0
    auto_reply_rate = 0.0

    return ReportSummary(
        totalSent=total,
        deliveryRate=delivery_rate,
        autoReplyRate=auto_reply_rate,
        failedCount=failed,
    )


@router.get("/failed", response_model=List[FailedLog])
def get_failed(limit: int = Query(50, ge=1, le=500)):
    """
    Returns the most recent failed messages from messages_sent
    (status='error') for the Failed Message Logs table.
    """
    with get_db() as db:
        rows = db.execute(
            """
            SELECT
              id,
              client_code,
              content,
              COALESCE(error, 'Unknown error') AS reason,
              created_at
            FROM messages_sent
            WHERE status = 'error'
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [
        FailedLog(
            id=row["id"],
            clientId=row["client_code"],
            message=row["content"],
            reason=row["reason"],
            timestamp=row["created_at"],
        )
        for row in rows
    ]
