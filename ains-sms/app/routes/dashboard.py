# app/routes/dashboard.py
from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Literal
from app.database import get_db

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

StatusLiteral = Literal["success", "error", "info"]


class DashboardCounts(BaseModel):
    scheduled: int
    totalSent: int
    receivedToday: int
    failed: int


class ActivityItem(BaseModel):
    time: str          # ISO timestamp from DB
    action: str        # human readable description
    status: StatusLiteral


class SystemStatus(BaseModel):
    gsmConnected: bool
    gsmSignal: str | None = None
    dbOk: bool
    queueStatus: str


class DashboardSummary(BaseModel):
    counts: DashboardCounts
    recent: List[ActivityItem]
    system: SystemStatus


@router.get("/summary", response_model=DashboardSummary)
def get_dashboard_summary():
    """
    Aggregated stats + recent activity for the Dashboard page.
    - Uses messages_sent for sent/failed/recent.
    - Uses scheduled_messages for scheduled queue.
    - Uses incoming_messages (if present) for receivedToday.
    """
    with get_db() as db:
        # ---- scheduled messages from scheduled_messages table ----
        try:
            row = db.execute(
                "SELECT COUNT(*) AS c FROM scheduled_messages WHERE status = 'scheduled'"
            ).fetchone()
            scheduled = row["c"]
        except Exception:
            # If table doesn't exist yet, show 0 instead of crashing
            scheduled = 0

        # ---- total sent / failed from messages_sent ----
        total_sent = db.execute(
            "SELECT COUNT(*) AS c FROM messages_sent WHERE status = 'sent'"
        ).fetchone()["c"]

        failed = db.execute(
            "SELECT COUNT(*) AS c FROM messages_sent WHERE status = 'error'"
        ).fetchone()["c"]

        # ---- Messages received today (if incoming_messages exists) ----
        try:
            row = db.execute(
                """
                SELECT COUNT(*) AS c
                FROM incoming_messages
                WHERE date(received_at) = date('now','localtime')
                """
            ).fetchone()
            received_today = row["c"]
        except Exception:
            # if table doesn't exist yet, just show 0
            received_today = 0

        # ---- Recent activity from messages_sent ----
        rows = db.execute(
            """
            SELECT id, client_code, channel, content, status, created_at
            FROM messages_sent
            ORDER BY id DESC
            LIMIT 5
            """
        ).fetchall()

        recent: List[ActivityItem] = []
        for r in rows:
            raw_status = (r.get("status") or "").lower()
            if raw_status == "sent":
                status: StatusLiteral = "success"
            elif raw_status == "error":
                status = "error"
            else:
                status = "info"

            action = f"Message via {r.get('channel') or 'SMS'} to {r.get('client_code') or 'Unknown'}"
            recent.append(
                ActivityItem(
                    time=r["created_at"],
                    action=action,
                    status=status,
                )
            )

        # ---- System status (stub for now – GSM will be wired later) ----
        system = SystemStatus(
            gsmConnected=True,     # change later when GSM check is real
            gsmSignal="Unknown",
            dbOk=True,             # if we reached here, DB works
            queueStatus="Idle",    # change later when you add a real queue
        )

        counts = DashboardCounts(
            scheduled=scheduled,
            totalSent=total_sent,
            receivedToday=received_today,
            failed=failed,
        )

        return DashboardSummary(counts=counts, recent=recent, system=system)
