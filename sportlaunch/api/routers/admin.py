"""Administration v1 endpoints: users, tenants and the capability matrix
(platform admin only for writes; members may read their own tenant)."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..deps import current_user, get_store
from ... import auth as authn

router = APIRouter()


def _admin(user):
    if not authn.is_admin(user):
        raise HTTPException(403, "platform admin only")
    return user


def _public(u: dict) -> dict:
    u = dict(u)
    u.pop("password_hash", None)
    return u


@router.get("/admin/users")
def users(user=Depends(current_user)):
    _admin(user)
    return [_public(r) for r in authn.list_users(get_store())]


class CapabilitiesIn(BaseModel):
    capabilities: list[str]


@router.post("/admin/users/{uid}/capabilities")
def set_capabilities(uid: str, body: CapabilitiesIn, user=Depends(current_user)):
    """Grant or revoke granular capabilities (e.g. 'safeguarding').
    Platform admin only; validated against authn.KNOWN_CAPABILITIES."""
    _admin(user)
    try:
        return _public(authn.set_user_capabilities(
            get_store(), uid, body.capabilities))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class TenantIn(BaseModel):
    name: str


@router.post("/admin/tenants")
def create_tenant(body: TenantIn, user=Depends(current_user)):
    """Create a club / organisation (tenant). Platform admin only."""
    _admin(user)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "name is required")
    return authn.create_tenant(get_store(), name)


class UserIn(BaseModel):
    email: str
    password: str
    display_name: str = ""
    tenant_id: Optional[str] = None
    role: str = "member"
    capabilities: list[str] = []


@router.post("/admin/users")
def create_user(body: UserIn, user=Depends(current_user)):
    """Create a user. Platform admin only. Members always require a
    tenant_id; only admins may have tenant_id NULL (platform-wide access)."""
    _admin(user)
    try:
        return _public(authn.create_user(
            get_store(), email=body.email, password=body.password,
            display_name=body.display_name, tenant_id=body.tenant_id,
            role=body.role, capabilities=body.capabilities))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class UserPatchIn(BaseModel):
    display_name: Optional[str] = None
    tenant_id: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    capabilities: Optional[list[str]] = None


@router.patch("/admin/users/{uid}")
def update_user(uid: str, body: UserPatchIn, user=Depends(current_user)):
    """Update a user's display name, organisation (tenant), role or
    password. Platform admin only. A member can never be moved to a null
    tenant — that would grant platform-wide programme access."""
    _admin(user)
    changes = {}
    if body.display_name is not None:
        changes["display_name"] = body.display_name
    if body.tenant_id is not None:
        changes["tenant_id"] = body.tenant_id
    if body.password is not None:
        changes["password"] = body.password
    if body.role is not None:
        changes["role"] = body.role
    if body.capabilities is not None:
        changes["capabilities"] = body.capabilities
    try:
        return _public(authn.update_user(get_store(), uid, **changes))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/admin/capabilities")
def capabilities(user=Depends(current_user)):
    """The full capability matrix: every grantable permission and its
    description. Platform admin only."""
    _admin(user)
    return [{"id": c, "label": authn.CAPABILITY_LABELS.get(c, c)}
            for c in sorted(authn.KNOWN_CAPABILITIES)]


@router.get("/admin/tenants")
def tenants(user=Depends(current_user)):
    current = user
    if not authn.is_admin(current):
        # members may see their own tenant only
        tid = current.get("tenant_id")
        all_t = authn.list_tenants(get_store())
        return [t for t in all_t if t["id"] == tid]
    return authn.list_tenants(get_store())
