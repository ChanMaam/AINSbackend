from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import os
from dotenv import load_dotenv

from app.security import is_valid_session

load_dotenv()

API_KEY = os.getenv("API_KEY")
ALLOWED = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]

app = FastAPI(title="AINS Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

PUBLIC_PATHS = {
    "/",  # keep root public (still needs API key)
    "/auth/login",
    "/auth/signup",
    "/auth/forgot-password",
}

@app.middleware("http")
async def verify_key_and_session(request: Request, call_next):
    path = request.url.path

    # Allow CORS preflight
    if request.method == "OPTIONS":
        return await call_next(request)

    # Allow docs/openapi without API key
    if path.startswith("/docs") or path.startswith("/openapi") or path.startswith("/redoc"):
        return await call_next(request)

    # Require X-API-Key for everything else
    if request.headers.get("X-API-Key") != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")

    # Require SESSION for everything except public auth endpoints
    if path not in PUBLIC_PATHS:
        token = request.cookies.get("ains_session")
        if not token or not is_valid_session(token):
            raise HTTPException(status_code=401, detail="Not authenticated")

    return await call_next(request)

@app.get("/")
def root():
    return {"ok": True, "service": "ains-backend"}

# ---- routes ----
from app.routes import (
    contacts,
    messaging,
    reports,
    settings,
    rules,
    incoming,
    auth,
    dashboard,
)  # type: ignore

app.include_router(contacts.router)
app.include_router(messaging.router)
app.include_router(reports.router)
app.include_router(settings.router)
app.include_router(rules.router)
app.include_router(incoming.router)
app.include_router(auth.router)
app.include_router(dashboard.router)

@app.on_event("startup")
async def startup_event():
    messaging.start_scheduler()
