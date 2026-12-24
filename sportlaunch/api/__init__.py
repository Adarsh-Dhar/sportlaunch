"""Versioned JSON API (/api/v1) for the SportLaunch web frontend.

Thin, typed layer over the same Store/Engine/policy/auth code the legacy
``ui.py`` dashboard and CLI use. No business logic lives here: every endpoint
authenticates the session user, enforces tenant/programme access and reads or
acts through the existing services. The legacy HTML UI keeps working
unchanged during migration.
"""
from fastapi import APIRouter

from .routers import router as _routers

router = APIRouter(prefix="/api/v1")
router.include_router(_routers)
