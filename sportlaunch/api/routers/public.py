"""Public (unauthenticated) read-only endpoints.

The tournament portal is the only public surface: it exposes whitelisted
fields behind an unguessable per-tournament token. No session, no programme
scoping — the token IS the capability, and only public data is returned.
"""
from fastapi import APIRouter, Depends, HTTPException

from ..deps import get_store
from ...matchday import portal
from ...runtime import PROGRAMME

router = APIRouter()


@router.get("/public/tournaments/{token}")
def public_tournament(token: str):
    """Shareable read-only tournament view. 404 for unknown/revoked tokens."""
    st = get_store()
    # public reads span programmes: clear any ambient scope so the lookup is
    # global, then rely on the token alone.
    tok = PROGRAMME.set(None)
    try:
        data = portal.public_tournament(token, store=st)
    finally:
        PROGRAMME.reset(tok)
    if data is None:
        raise HTTPException(404, "unknown tournament link")
    return data
