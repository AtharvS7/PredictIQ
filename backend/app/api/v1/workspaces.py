"""Invitation-only workspaces. Personal resources never become shared by joining."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.database import get_db
from app.core.security import CurrentUser, get_current_user, require_role
from app.services.history import membership

router = APIRouter(prefix="/workspaces")


class Workspace(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00]+$")


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["viewer", "editor", "admin"]


class Invitation(Role):
    user_id: str = Field(min_length=1, max_length=128, pattern=r"^[^/\x00]+$")


async def event(conn, workspace_id, actor, subject, action):
    await conn.execute(
        """INSERT INTO workspace_events(workspace_id, actor_id, subject_id, action)
           VALUES ($1, $2, $3, $4)""",
        workspace_id, actor, subject, action,
    )


@router.post("", status_code=201)
async def create_workspace(body: Workspace, user: CurrentUser = Depends(require_role("editor"))):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        workspace_id = await conn.fetchval(
            "INSERT INTO workspaces(name, owner_id) VALUES ($1,$2) RETURNING id",
            body.name, user.id,
        )
        await conn.execute(
            """INSERT INTO workspace_members(workspace_id,user_id,role,accepted_at)
               VALUES ($1,$2,'admin',NOW())""",
            workspace_id, user.id,
        )
        await event(conn, workspace_id, user.id, user.id, "created")
    return {"id": workspace_id, "name": body.name, "role": "admin"}


@router.get("")
async def list_workspaces(user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    rows = await pool.fetch(
        """SELECT w.id, w.name, w.owner_id=$1 AS is_owner, m.role, m.accepted_at
           FROM workspaces w JOIN workspace_members m ON w.id=m.workspace_id
           WHERE m.user_id=$1 ORDER BY w.created_at DESC,w.id""",
        user.id,
    )
    return [dict(row) for row in rows]


@router.post("/{workspace_id}/invitations", status_code=201)
async def invite(workspace_id: UUID, body: Invitation, user: CurrentUser = Depends(require_role("editor"))):
    """Invite by exact Firebase UID. No automatic external notifications."""
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        admin = await membership(conn, workspace_id, user.id, manage=True)
        if body.role == "admin" and admin["owner_id"] != user.id:
            raise HTTPException(403, "Only the owner may invite administrators")
        result = await conn.execute(
            """INSERT INTO workspace_members(workspace_id,user_id,role)
               VALUES ($1,$2,$3) ON CONFLICT DO NOTHING""",
            workspace_id, body.user_id, body.role,
        )
        if result == "INSERT 0 0":
            raise HTTPException(409, "Member already joined or invited")
        await event(conn, workspace_id, user.id, body.user_id, f"invited_{body.role}")
    return {"pending": True}


@router.post("/{workspace_id}/accept", status_code=204)
async def accept_invitation(workspace_id: UUID, user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        result = await conn.execute(
            """UPDATE workspace_members SET accepted_at=NOW()
               WHERE workspace_id=$1 AND user_id=$2 AND accepted_at IS NULL""",
            workspace_id, user.id,
        )
        if result == "UPDATE 0":
            raise HTTPException(404, "No pending invitation")
        await event(conn, workspace_id, user.id, user.id, "accepted")


@router.get("/{workspace_id}/members")
async def members(workspace_id: UUID, user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        await membership(conn, workspace_id, user.id, manage=True)
        rows = await conn.fetch(
            """SELECT user_id, role, invited_at, accepted_at FROM workspace_members
               WHERE workspace_id=$1 ORDER BY invited_at,user_id""", workspace_id,
        )
    return [dict(row) for row in rows]


async def change_member(workspace_id, target, actor, role=None):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        # Serialize concurrent role edits, then re-read the actor's current authority.
        await conn.fetchval("SELECT id FROM workspaces WHERE id=$1 FOR UPDATE", workspace_id)
        admin = await membership(conn, workspace_id, actor, manage=True)
        if target == admin["owner_id"] or target == actor:
            raise HTTPException(403, "Cannot change the owner or yourself")
        current = await conn.fetchval(
            "SELECT role FROM workspace_members WHERE workspace_id=$1 AND user_id=$2",
            workspace_id, target,
        )
        if current is None:
            raise HTTPException(404, "Member not found")
        if "admin" in (current, role) and actor != admin["owner_id"]:
            raise HTTPException(403, "Only the owner may manage administrators")
        if role is None:
            await conn.execute("DELETE FROM workspace_members WHERE workspace_id=$1 AND user_id=$2",
                               workspace_id, target)
        else:
            await conn.execute("UPDATE workspace_members SET role=$3 WHERE workspace_id=$1 AND user_id=$2",
                               workspace_id, target, role)
        await event(conn, workspace_id, actor, target, f"role_{role}" if role else "removed")


@router.patch("/{workspace_id}/members/{user_id}", status_code=204)
async def change_role(workspace_id: UUID, user_id: str, body: Role,
                      user: CurrentUser = Depends(require_role("editor"))):
    await change_member(workspace_id, user_id, user.id, body.role)


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
async def remove_member(workspace_id: UUID, user_id: str,
                        user: CurrentUser = Depends(require_role("editor"))):
    await change_member(workspace_id, user_id, user.id)


@router.get("/{workspace_id}/events")
async def events(workspace_id: UUID, limit: int = Query(50, ge=1, le=200),
                 user: CurrentUser = Depends(get_current_user)):
    pool = await get_db()
    async with pool.acquire() as conn, conn.transaction():
        await membership(conn, workspace_id, user.id, manage=True)
        rows = await conn.fetch(
            """SELECT id, actor_id, subject_id, action, created_at FROM workspace_events
               WHERE workspace_id=$1 ORDER BY id DESC LIMIT $2""", workspace_id, limit,
        )
    return [dict(row) for row in rows]
