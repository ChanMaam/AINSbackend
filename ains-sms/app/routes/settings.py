# app/routes/settings.py
from fastapi import APIRouter
from pydantic import BaseModel, EmailStr
from app.database import get_db
import os

# pyserial (already installed in your venv)
try:
    import serial  # type: ignore
except ImportError:
    serial = None

router = APIRouter(prefix="/settings", tags=["settings"])


# ----- Models -----

class GsmStatus(BaseModel):
    connected: bool
    signal: str | None = None
    port: str | None = None
    baud: int | None = None
    network: str | None = None


class EmailSettings(BaseModel):
    admin_email: EmailStr
    email_alerts: bool


# ----- Helpers -----

def _default_admin_email() -> str:
    """
    Prefer ADMIN_EMAIL from .env, else fallback to SMTP_USER,
    else use a generic placeholder.
    """
    return (
        os.getenv("ADMIN_EMAIL")
        or os.getenv("SMTP_USER")
        or "admin@example.com"
    )


# ----- GSM / system status -----

@router.get("/status", response_model=GsmStatus)
def get_status():
    """
    Return **real** GSM connectivity based on SERIAL_PORT / BAUD in .env.
    If the port can't be opened (or pyserial is missing), we say disconnected.
    """
    port = os.getenv("SERIAL_PORT") or ""
    baud = int(os.getenv("BAUD", "9600"))

    connected = False

    if port and serial is not None:
        try:
            # Just open and close – if it works, module is reachable
            with serial.Serial(port, baudrate=baud, timeout=1):
                connected = True
        except Exception:
            connected = False

    return GsmStatus(
        connected=connected,
        signal=None,          # you can fill this later with AT commands
        port=port or None,
        baud=baud,
        network=None,         # same here
    )


@router.post("/test-connection")
def test_connection():
    """
    Endpoint used by the "Test Connection" button in the frontend.
    Always returns HTTP 200, with ok=true/false in JSON instead of 404.
    """
    status = get_status()
    if status.connected:
        return {
            "ok": True,
            "message": "GSM module is connected.",
            "status": status,
        }
    else:
        return {
            "ok": False,
            "message": "GSM module is NOT connected.",
            "status": status,
        }


# ----- Email settings -----

@router.get("/email", response_model=EmailSettings)
def get_email_settings():
    """
    Load email settings from DB.
    If no row yet, use defaults based on .env (ADMIN_EMAIL / SMTP_USER).
    """
    default_email = _default_admin_email()

    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS email_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                admin_email TEXT NOT NULL,
                email_alerts INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        row = db.execute(
            "SELECT admin_email, email_alerts FROM email_settings WHERE id = 1"
        ).fetchone()

        if not row:
            # no record yet -> return default from .env
            return EmailSettings(
                admin_email=default_email,
                email_alerts=True,
            )

        return EmailSettings(
            admin_email=row["admin_email"],
            email_alerts=bool(row["email_alerts"]),
        )


@router.post("/email", response_model=EmailSettings)
def save_email_settings(payload: EmailSettings):
    """
    Upsert email settings into the table.
    """
    with get_db() as db:
        db.execute(
            """
            INSERT INTO email_settings (id, admin_email, email_alerts)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              admin_email = excluded.admin_email,
              email_alerts = excluded.email_alerts
            """,
            (payload.admin_email, int(payload.email_alerts)),
        )
        db.commit()
    return payload
