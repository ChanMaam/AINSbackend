# app/routes/rules.py
from typing import List, Optional
import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.database import get_db

router = APIRouter(prefix="/rules", tags=["rules"])


# --------- Models (aligned with lib/types/api.ts) ---------

class Match(BaseModel):
    clientId: Optional[str] = None
    channel: Optional[str] = None  # we ignore this for now (SMS only)
    contains: Optional[str] = None


class Reply(BaseModel):
    template: Optional[str] = None
    channel: Optional[str] = None  # we ignore this for now (SMS only)


class Rule(BaseModel):
    id: str
    name: str
    enabled: bool = True
    match: Match
    reply: Reply


class RulePartial(BaseModel):
    name: Optional[str] = None
    enabled: Optional[bool] = None
    match: Optional[Match] = None
    reply: Optional[Reply] = None


# --------- Helpers ---------

def _row_to_rule(row: dict) -> Rule:
    return Rule(
        id=row["id"],
        name=row["name"],
        enabled=bool(row["enabled"]),
        match=Match(
            clientId=row.get("match_client_id"),
            contains=row.get("match_contains"),
        ),
        reply=Reply(
            template=row.get("reply_template"),
            channel="SMS",
        ),
    )


# --------- Endpoints ---------

@router.get("", response_model=List[Rule])
def list_rules():
    with get_db() as db:
        rows = db.execute(
            "SELECT id, name, enabled, match_client_id, match_contains, reply_template "
            "FROM auto_reply_rules ORDER BY id"
        ).fetchall()
    return [_row_to_rule(r) for r in rows]


@router.post("", status_code=201)
def create_rule(rule: Rule):
    if not rule.reply or not rule.reply.template:
        raise HTTPException(status_code=400, detail="Reply template is required.")

    with get_db() as db:
        try:
            db.execute(
                """
                INSERT INTO auto_reply_rules
                  (id, name, enabled, match_client_id, match_contains, reply_template, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ','now'))
                """,
                (
                    rule.id,
                    rule.name,
                    1 if rule.enabled else 0,
                    rule.match.clientId if rule.match else None,
                    rule.match.contains if rule.match else None,
                    rule.reply.template,
                ),
            )
            db.commit()
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="Rule with this ID already exists.")

    return {"ok": True}


@router.patch("/{rule_id}")
def update_rule(rule_id: str, patch: RulePartial):
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM auto_reply_rules WHERE id = ?", (rule_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Rule not found")

        name = patch.name if patch.name is not None else row["name"]
        enabled = int(patch.enabled) if patch.enabled is not None else row["enabled"]
        match_client_id = (
            patch.match.clientId
            if patch.match and patch.match.clientId is not None
            else row["match_client_id"]
        )
        match_contains = (
            patch.match.contains
            if patch.match and patch.match.contains is not None
            else row["match_contains"]
        )
        reply_template = (
            patch.reply.template
            if patch.reply and patch.reply.template is not None
            else row["reply_template"]
        )

        db.execute(
            """
            UPDATE auto_reply_rules
            SET name = ?,
                enabled = ?,
                match_client_id = ?,
                match_contains = ?,
                reply_template = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')
            WHERE id = ?
            """,
            (name, enabled, match_client_id, match_contains, reply_template, rule_id),
        )
        db.commit()

    return {"ok": True}


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: str):
    with get_db() as db:
        cur = db.execute(
            "DELETE FROM auto_reply_rules WHERE id = ?", (rule_id,)
        )
        db.commit()

    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Rule not found")

    # 204 has no body
