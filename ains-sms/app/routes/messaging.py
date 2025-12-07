from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal, List, Optional

from app.database import get_db

import os
import smtplib
from email.message import EmailMessage
from datetime import datetime
import asyncio
import html

router = APIRouter(prefix="/messaging", tags=["messaging"])

Channel = Literal["SMS", "Gmail", "Both"]


class SendMessageRequest(BaseModel):
    channel: Channel
    content: str
    recipients: List[str] = Field(default_factory=list)  # client IDs
    subject: Optional[str] = None                        # optional subject


class ScheduleMessageRequest(SendMessageRequest):
    """
    For scheduling we reuse the same fields plus a timestamp
    when the message should be sent by the server.

    Frontend sends: "scheduledFor"
    Example value: "2025-11-21T19:30" (server local time)
    """
    scheduled_for: str = Field(..., alias="scheduledFor")


class MessageOut(BaseModel):
    id: int
    clientId: str
    channel: Channel
    content: str
    createdAt: str
    status: str | None = None


# ---------- SMTP (Gmail) configuration ----------

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS")
FROM_EMAIL = os.getenv("FROM_EMAIL") or SMTP_USER

# Default subject template (can be overridden in .env)
EMAIL_SUBJECT_TEMPLATE = os.getenv(
    "EMAIL_SUBJECT_TEMPLATE",
    "AINS Notification",
)

# ---------- EMAIL TEMPLATES ----------

EMAIL_TEXT_TEMPLATE = (
    "Good day {client_name},\n\n"
    "{message}\n\n"
    "Client ID: {client_code}\n"
    "Parole and Probation Administration - Misamis Oriental\n"
    "Automated Inquiry and Notification System (AINS)\n\n"
    "This is an automated message. Please do not reply."
)

# Clean, styled HTML WITHOUT logo
EMAIL_HTML_TEMPLATE = """
<html>
  <body style="margin:0; padding:0; background:#f3f5f9; font-family: Arial, sans-serif; line-height: 1.5; color: #0C1D40;">
    <div style="max-width: 680px; margin: 0 auto; padding: 24px;">
      <div style="border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px rgba(0,0,0,0.08); background: #ffffff;">
        
        <!-- Header -->
        <div style="background:#0C1D40; padding: 18px 22px;">
          <div style="color:#E8B86D; font-size: 22px; font-weight: 800; letter-spacing: .5px;">
            AINS Notification
          </div>
          <div style="color:#d6deee; font-size: 13px; margin-top: 2px;">
            Parole and Probation Administration – Misamis Oriental
          </div>
        </div>

        <!-- Body -->
        <div style="padding: 22px;">
          <div style="font-size: 18px; margin-bottom: 14px;">
            Good day <strong>{client_name}</strong>,
          </div>

          <!-- Message box (forced left align) -->
          <div style="background:#f6f9ff; border: 1px solid #e3ecff; border-radius: 14px; padding: 16px;">
            <div style="font-size: 15px; color:#0C1D40; text-align:left; line-height:1.6;">
              {message_html}
            </div>
          </div>

          <div style="margin-top: 18px; font-size: 14px; color:#2b3b5c;">
            <strong>Client ID:</strong> {client_code}<br/>
            Automated Inquiry and Notification System (AINS)
          </div>

          <div style="margin-top: 18px; font-size: 12px; color:#6f7f9b;">
            This is an automated message from the PPA Office system. Please do not reply to this email.
          </div>
        </div>
      </div>
    </div>
  </body>
</html>
"""


def build_email_bodies(client_name: str, client_code: str, message: str) -> tuple[str, str]:
    """
    Builds the text and HTML bodies.
    Escapes message for HTML and preserves line breaks.
    """
    text_body = EMAIL_TEXT_TEMPLATE.format(
        client_name=client_name,
        client_code=client_code,
        message=message,
    )

    safe_client_name = html.escape(client_name or "")
    safe_client_code = html.escape(client_code or "")

    safe_msg = html.escape(message or "").replace("\r\n", "\n").replace("\r", "\n")
    message_html = safe_msg.replace("\n", "<br/>")

    html_body = EMAIL_HTML_TEMPLATE.format(
        client_name=safe_client_name,
        client_code=safe_client_code,
        message_html=message_html,
    )

    return text_body, html_body


def send_email(to_email: str, subject: str, text_body: str, html_body: str | None = None) -> None:
    """
    Send a text + HTML email using Gmail SMTP (STARTTLS).
    """
    if not (SMTP_USER and SMTP_PASS):
        raise RuntimeError("SMTP_USER / SMTP_PASS not configured in .env")

    msg = EmailMessage()
    msg["From"] = FROM_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject

    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)


def send_sms(phone: str, text: str) -> None:
    """
    TODO: integrate your SIM900A module here.
    For now this is just a stub so the endpoint works.
    """
    return


def _send_to_clients(
    db,
    *,
    channel: Channel,
    content: str,
    recipients: list[str],
    subject: str | None = None,
) -> None:
    """
    Sends a message to the given client IDs, and logs into messages_sent.
    Expects an open DB connection (inside a `with get_db()`).
    """
    if not recipients:
        raise HTTPException(status_code=400, detail="No recipients provided")

    placeholders = ",".join("?" for _ in recipients)
    rows = db.execute(
        f"""
        SELECT client_code, name, email, phone
        FROM clients
        WHERE client_code IN ({placeholders})
        """,
        recipients,
    ).fetchall()

    clients_by_id = {r["client_code"]: r for r in rows}

    for cid in recipients:
        client = clients_by_id.get(cid)
        if not client:
            db.execute(
                """
                INSERT INTO messages_sent
                  (client_code, channel, email, phone, content, status, error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, channel, None, None, content, "error", "Unknown client ID"),
            )
            continue

        email = client.get("email")
        phone = client.get("phone")
        client_name = client.get("name") or cid

        status = "sent"
        error = None

        try:
            subject_template = subject or EMAIL_SUBJECT_TEMPLATE
            final_subject = subject_template.format(
                client_name=client_name,
                client_code=cid,
            )

            if channel in ("Gmail", "Both") and email:
                text_body, html_body = build_email_bodies(
                    client_name=client_name,
                    client_code=cid,
                    message=content,
                )
                send_email(
                    to_email=email,
                    subject=final_subject,
                    text_body=text_body,
                    html_body=html_body,
                )

            if channel in ("SMS", "Both") and phone:
                send_sms(phone, content)

        except Exception as e:
            status = "error"
            error = str(e)[:500]

        db.execute(
            """
            INSERT INTO messages_sent
              (client_code, channel, email, phone, content, status, error)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (cid, channel, email, phone, content, status, error),
        )


@router.post("/send", status_code=202)
def send_message(payload: SendMessageRequest):
    if not payload.recipients:
        raise HTTPException(status_code=400, detail="No recipients provided")

    with get_db() as db:
        _send_to_clients(
            db,
            channel=payload.channel,
            content=payload.content,
            recipients=payload.recipients,
            subject=payload.subject,
        )
        db.commit()

    return {"ok": True}


@router.post("/schedule", status_code=202)
def schedule_message(payload: ScheduleMessageRequest):
    if not payload.recipients:
        raise HTTPException(status_code=400, detail="No recipients provided")

    try:
        datetime.fromisoformat(payload.scheduled_for)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid scheduled_for format")

    with get_db() as db:
        db.execute(
            """
            INSERT INTO scheduled_messages
              (channel, content, subject, recipients, scheduled_for, status)
            VALUES (?, ?, ?, ?, ?, 'scheduled')
            """,
            (
                payload.channel,
                payload.content,
                payload.subject,
                ",".join(payload.recipients),
                payload.scheduled_for,
            ),
        )
        db.commit()

    return {"ok": True}


@router.get("/recent", response_model=list[MessageOut])
def recent_messages(limit: int = 10):
    with get_db() as db:
        rows = db.execute(
            """
            SELECT id, client_code, channel, content, created_at, status
            FROM messages_sent
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [
        MessageOut(
            id=row["id"],
            clientId=row["client_code"],
            channel=row["channel"],
            content=row["content"],
            createdAt=row["created_at"],
            status=row["status"],
        )
        for row in rows
    ]


@router.delete("/recent")
def clear_recent_messages():
    """
    Clears ALL rows from messages_sent (used by the 'Clear All' button on Messaging page).
    """
    with get_db() as db:
        row = db.execute("SELECT COUNT(*) AS c FROM messages_sent").fetchone()
        deleted = int(row["c"] if row else 0)

        db.execute("DELETE FROM messages_sent")
        db.commit()

    return {"ok": True, "deleted": deleted}


# ---------- Background scheduler ----------

_scheduler_started = False


async def _scheduler_loop():
    while True:
        try:
            now = datetime.now()
            now_iso = now.isoformat(timespec="minutes")

            with get_db() as db:
                rows = db.execute(
                    """
                    SELECT id, channel, content, subject, recipients, scheduled_for
                    FROM scheduled_messages
                    WHERE status = 'scheduled'
                      AND scheduled_for <= ?
                    ORDER BY scheduled_for ASC
                    LIMIT 20
                    """,
                    (now_iso,),
                ).fetchall()

                for row in rows:
                    recips = [
                        r.strip()
                        for r in (row["recipients"] or "").split(",")
                        if r.strip()
                    ]
                    try:
                        _send_to_clients(
                            db,
                            channel=row["channel"],
                            content=row["content"],
                            recipients=recips,
                            subject=row["subject"],
                        )
                        db.execute(
                            """
                            UPDATE scheduled_messages
                            SET status='sent',
                                sent_at=(strftime('%Y-%m-%dT%H:%M:%SZ','now')),
                                error=NULL
                            WHERE id=?
                            """,
                            (row["id"],),
                        )
                    except Exception as e:
                        db.execute(
                            """
                            UPDATE scheduled_messages
                            SET status='failed',
                                error=?
                            WHERE id=?
                            """,
                            (str(e)[:500], row["id"]),
                        )

                db.commit()
        except Exception as e:
            print("Scheduler error:", e)

        await asyncio.sleep(30)


def start_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    loop = asyncio.get_event_loop()
    loop.create_task(_scheduler_loop())
