"""Administration v1 endpoints: users and tenants (platform admin only for
user listing; members see their own tenant via /me)."""
from fastapi import APIRouter, Depends, HTTPException

from ..deps import current_user, get_store
from ... import auth as authn

router = APIRouter()


@router.get("/admin/users")
def users(user=Depends(current_user)):
    if not authn.is_admin(user):
        raise HTTPException(403, "platform admin only")
    rows = authn.list_users(get_store())
    for r in rows:
        r.pop("password_hash", None)
    return rows


@router.get("/admin/tenants")
def tenants(user=Depends(current_user)):
    current = user
    if not authn.is_admin(current):
        # members may see their own tenant only
        tid = current.get("tenant_id")
        all_t = authn.list_tenants(get_store())
        return [t for t in all_t if t["id"] == tid]
    return authn.list_tenants(get_store())
