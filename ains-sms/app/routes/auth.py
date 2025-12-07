from fastapi import APIRouter, HTTPException, Request, Response, Depends
from pydantic import BaseModel, EmailStr
from typing import Optional, List
import os
import smtplib
from email.message import EmailMessage
import secrets
import hashlib
import hmac
import base64

from app.database import get_db
from app.security import create_session_token, decode_session_token, cookie_max_age

router = APIRouter(prefix="/auth", tags=["auth"])

# Admin code for signup security
ADMIN_CODE = (os.getenv("ADMIN_CODE") or "012317").strip()

# ✅ Admin credential (only ONE admin account, from .env)
ADMIN_EMAIL = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
ADMIN_PASSWORD = (os.getenv("ADMIN_PASSWORD") or "").strip()

# Gmail SMTP settings
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS")
FROM_EMAIL = os.getenv("FROM_EMAIL") or SMTP_USER

PBKDF2_ITERS = 200_000
COOKIE_NAME = "ains_session"


# -----------------------
# Password hashing (PBKDF2)
# -----------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
    return base64.b64encode(salt + dk).decode("utf-8")

def verify_password(password: str, stored: str) -> bool:
    try:
        raw = base64.b64decode(stored.encode("utf-8"))
        salt = raw[:16]
        old = raw[16:]
        new = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
        return hmac.compare_digest(old, new)
    except Exception:
        return False


# -----------------------
# Email helper
# -----------------------

def send_email(to_email: str, subject: str, body: str) -> None:
    if not (SMTP_USER and SMTP_PASS):
        raise RuntimeError("SMTP_USER / SMTP_PASS not configured in .env")

    msg = EmailMessage()
    msg["From"] = FROM_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)


# -----------------------
# Request/Response Models
# -----------------------

class SignupRequest(BaseModel):
    adminCode: str
    email: EmailStr
    password: str
    fullName: Optional[str] = None

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class LoginResponse(BaseModel):
    ok: bool
    role: str

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class MeResponse(BaseModel):
    ok: bool
    email: str
    role: str

class UserRow(BaseModel):
    id: int
    email: str
    full_name: Optional[str] = None
    created_at: str


# -----------------------
# Session helpers
# -----------------------

def set_session_cookie(response: Response, *, email: str, role: str) -> None:
    token = create_session_token(email=email, role=role)

    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=False,        # set True when using HTTPS
        samesite="lax",
        max_age=cookie_max_age(),
        path="/",
    )

def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")

def get_current_session(request: Request) -> Optional[dict]:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    try:
        return decode_session_token(token)
    except Exception:
        return None

def require_admin(session: dict = Depends(lambda request: get_current_session(request))):  # type: ignore
    # FastAPI can't inject Request into lambda easily in strict typing,
    # so we do a small workaround below in get_admin_session dependency.
    return session

def get_admin_session(request: Request) -> dict:
    s = get_current_session(request)
    if not s or s.get("role") != "admin":
        raise HTTPException(status_code=401, detail="Admin session required")
    return s


# -----------------------
# Routes
# -----------------------

@router.post("/signup")
def signup(payload: SignupRequest):
    if (payload.adminCode or "").strip() != ADMIN_CODE:
        raise HTTPException(status_code=403, detail="Invalid admin code")

    pw = payload.password or ""
    if len(pw) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    email = payload.email.lower().strip()
    full_name = (payload.fullName or "").strip() or None
    pw_hash = hash_password(pw)

    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              email TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              full_name TEXT,
              created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
            )
            """
        )

        exists = db.execute(
            "SELECT 1 FROM auth_users WHERE email = ?",
            (email,),
        ).fetchone()

        if exists:
            raise HTTPException(status_code=409, detail="Email already registered")

        db.execute(
            """
            INSERT INTO auth_users (email, password_hash, full_name)
            VALUES (?, ?, ?)
            """,
            (email, pw_hash, full_name),
        )
        db.commit()

    return {"ok": True}


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, response: Response):
    email = payload.email.lower().strip()
    password = payload.password or ""

    # ✅ ADMIN LOGIN (ONLY ONE account from .env)
    if ADMIN_EMAIL and ADMIN_PASSWORD and email == ADMIN_EMAIL:
        if password != ADMIN_PASSWORD:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        set_session_cookie(response, email=email, role="admin")
        return {"ok": True, "role": "admin"}

    # ✅ NORMAL USER LOGIN (DB)
    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              email TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              full_name TEXT,
              created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
            )
            """
        )

        row = db.execute(
            "SELECT email, password_hash FROM auth_users WHERE email = ?",
            (email,),
        ).fetchone()

        if not row or not verify_password(password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password")

    set_session_cookie(response, email=email, role="user")
    return {"ok": True, "role": "user"}


@router.get("/me", response_model=MeResponse)
def me(request: Request):
    s = get_current_session(request)
    if not s:
        raise HTTPException(status_code=401, detail="Not logged in")
    return {
        "ok": True,
        "email": str(s.get("sub") or ""),
        "role": str(s.get("role") or "user"),
    }


@router.post("/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest):
    """
    Creates a TEMP password and emails it IF the email exists.
    Always returns ok for security.
    (Admin password reset is NOT supported here; admin is from .env only.)
    """
    email = payload.email.lower().strip()

    # don't reset admin via email
    if ADMIN_EMAIL and email == ADMIN_EMAIL:
        return {"ok": True}

    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              email TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              full_name TEXT,
              created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
            )
            """
        )

        row = db.execute(
            "SELECT id, email FROM auth_users WHERE email = ?",
            (email,),
        ).fetchone()

        if not row:
            return {"ok": True}

        temp_password = secrets.token_urlsafe(8)
        new_hash = hash_password(temp_password)

        db.execute(
            "UPDATE auth_users SET password_hash = ? WHERE id = ?",
            (new_hash, row["id"]),
        )
        db.commit()

    body = (
        "You requested password help for the AINS dashboard.\n\n"
        f"Email: {email}\n"
        f"Temporary password: {temp_password}\n\n"
        "After logging in, please change your password (feature can be added next).\n"
        "Keep this information inside the PPA office only."
    )

    try:
        send_email(
            to_email=email,
            subject="AINS – Temporary Password",
            body=body,
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to send email")

    return {"ok": True}


# -----------------------
# ✅ Admin-only: list/delete signups
# -----------------------

@router.get("/users", response_model=List[UserRow])
def list_users(request: Request):
    s = get_admin_session(request)

    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              email TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              full_name TEXT,
              created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
            )
            """
        )

        rows = db.execute(
            "SELECT id, email, full_name, created_at FROM auth_users ORDER BY id DESC"
        ).fetchall()

    return [
        UserRow(
            id=int(r["id"]),
            email=str(r["email"]),
            full_name=r.get("full_name"),
            created_at=str(r["created_at"]),
        )
        for r in rows
    ]


@router.delete("/users/{user_id}")
def delete_user(user_id: int, request: Request):
    s = get_admin_session(request)

    with get_db() as db:
        cur = db.execute("DELETE FROM auth_users WHERE id = ?", (user_id,))
        db.commit()

    if (cur.rowcount or 0) == 0:
        raise HTTPException(status_code=404, detail="User not found")

    return {"ok": True, "deleted": True}
