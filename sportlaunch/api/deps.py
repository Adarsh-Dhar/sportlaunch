"""Shared FastAPI dependencies for the v1 API.

These wrap the helpers in ``sportlaunch.ui`` so the v1 routers enforce exactly
the same session auth and tenant/programme authorization as the legacy UI.
Imports are lazy to avoid a circular import (``ui`` mounts this router).
"""
from fastapi import Depends, HTTPException, Request

from .. import auth as authn


def get_store():
    from .. import ui
    return ui.store()


def current_user(request: Request):
    from .. import ui
    return ui.current_user(request)


def scoped(pid):
    from .. import ui
    return ui.scoped(pid)


def engine_for(pid):
    from .. import ui
    return ui.engine_for(pid)


def programme_or_404(pid):
    from .. import ui
    return ui.programme_or_404(pid)


def programme_for_user(pid, user):
    from .. import ui
    return ui.programme_for_user(pid, user)


def approval_context(engine, approval):
    from .. import ui
    return ui.approval_context(engine, approval)


def running_programmes():
    from .. import ui
    return ui.running


def launch(pid, coro_factory):
    from .. import ui
    return ui.launch(pid, coro_factory)


def require_capability(capability: str):
    """FastAPI dependency enforcing the granular capability matrix.

    Platform admins implicitly hold every capability; tenant members need the
    capability explicitly granted by an admin. This is enforced here, not by
    hiding controls in the UI.
    """
    def dep(user=Depends(current_user)):
        if not authn.has_capability(user, capability):
            raise HTTPException(403, f"missing capability: {capability}")
        return user
    return dep
