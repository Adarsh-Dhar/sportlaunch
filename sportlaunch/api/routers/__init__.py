from fastapi import APIRouter

from . import admin, command, comms, matchday, people, programmes, public, resources, sports

router = APIRouter()
for mod in (programmes, command, people, sports, resources, comms, admin,
            matchday, public):
    router.include_router(mod.router)
