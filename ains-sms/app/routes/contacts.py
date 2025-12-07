from fastapi import APIRouter, Query, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from app.database import get_db
import re

router = APIRouter(prefix="/contacts", tags=["contacts"])

# ---------- Models ----------

class ContactBase(BaseModel):
    id: Optional[str] = None      # may be empty/omitted; we'll auto-generate
    name: str
    phone: Optional[str] = None
    email: Optional[str] = None


class ContactOut(ContactBase):
    id: str                       # always present when reading


class ImportPayload(BaseModel):
    items: List[ContactBase]


# ---------- ID generation helpers ----------

ID_PREFIX = "PPA-"
ID_WIDTH = 5
ID_PATTERN = re.compile(r"^PPA-(\d+)$")


def _next_client_id(db) -> str:
    """
    Find the highest PPA-xxxxx in clients and return the next one.
    Example: if max is PPA-00007 -> returns PPA-00008.
    """
    row = db.execute(
        """
        SELECT client_code
        FROM clients
        WHERE client_code LIKE 'PPA-%'
        ORDER BY client_code DESC
        LIMIT 1
        """
    ).fetchone()

    last_num = 0
    if row and row.get("client_code"):
        m = ID_PATTERN.match(row["client_code"])
        if m:
            last_num = int(m.group(1))

    next_num = last_num + 1
    return f"{ID_PREFIX}{next_num:0{ID_WIDTH}d}"


# ---------- Routes ----------

@router.get("", response_model=List[ContactOut])
def list_contacts():
    """
    Return all contacts as:
      { id, name, phone, email }
    """
    with get_db() as db:
        rows = db.execute(
            """
            SELECT
              client_code AS id,
              name,
              phone,
              email
            FROM clients
            ORDER BY client_code
            """
        ).fetchall()
        return rows


@router.post("/import")
def import_contacts(
    payload: ImportPayload,
    mode: str = Query("append", pattern="^(append|replace)$"),
):
    """
    Import contacts from CSV via frontend.

    - mode=replace: clear table, then insert items (all treated as new).
    - mode=append: upsert items by id; if id is blank, auto-generate PPA-xxxxx.
    """
    items = payload.items or []
    if not items:
        return {"replaced": 0, "inserted": 0, "updated": 0}

    with get_db() as db:
        replaced = 0

        if mode == "replace":
            # how many existed before clearing?
            cur = db.execute("SELECT COUNT(*) AS c FROM clients")
            replaced = cur.fetchone()["c"]
            db.execute("DELETE FROM clients")

        inserted = 0
        updated = 0

        for item in items:
            # 1) get/auto-generate client id
            cid = (item.id or "").strip()
            if not cid:
                cid = _next_client_id(db)

            # 2) check if this ID already exists
            exists = (
                db.execute(
                    "SELECT 1 FROM clients WHERE client_code = ?",
                    (cid,),
                ).fetchone()
                is not None
            )

            # 3) upsert row
            db.execute(
                """
                INSERT INTO clients (client_code, name, phone, email)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(client_code) DO UPDATE SET
                  name  = excluded.name,
                  phone = excluded.phone,
                  email = excluded.email
                """,
                (cid, item.name, item.phone, item.email),
            )

            if exists:
                updated += 1
            else:
                inserted += 1

        db.commit()

    if mode == "replace":
        return {"replaced": replaced, "inserted": inserted, "updated": updated}
    else:
        return {"inserted": inserted, "updated": updated}


# ---------- NEW: Create / Delete single contact ----------

class ContactCreate(ContactBase):
    """
    Used for creating/updating a single contact from the UI.
    id is optional; if omitted, PPA-xxxxx will be auto-generated.
    """
    pass


@router.post("", response_model=ContactOut, status_code=201)
def create_contact(payload: ContactCreate):
    """
    Create or update a single contact.
    - If id is provided and exists: update that contact.
    - If id is blank: auto-generate PPA-xxxxx and insert new.
    """
    name = (payload.name or "").strip()
    email = (payload.email or "").strip()
    phone = (payload.phone or "").strip() if payload.phone else None
    cid = (payload.id or "").strip()

    if not name or not email:
        raise HTTPException(status_code=400, detail="Name and Email are required")

    with get_db() as db:
        # auto-generate ID if needed
        if not cid:
            cid = _next_client_id(db)

        # upsert row
        db.execute(
            """
            INSERT INTO clients (client_code, name, phone, email)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(client_code) DO UPDATE SET
              name  = excluded.name,
              phone = excluded.phone,
              email = excluded.email
            """,
            (cid, name, phone, email),
        )
        db.commit()

        return ContactOut(
            id=cid,
            name=name,
            phone=phone,
            email=email,
        )


@router.delete("/{client_id}")
def delete_contact(client_id: str):
    """
    Delete a single contact by client_code (Client ID).
    """
    cid = client_id.strip()
    if not cid:
        raise HTTPException(status_code=400, detail="Client ID is required")

    with get_db() as db:
        cur = db.execute(
            "DELETE FROM clients WHERE client_code = ?",
            (cid,),
        )
        db.commit()

        deleted = cur.rowcount or 0
        return {"deleted": bool(deleted)}
