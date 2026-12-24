from fastapi import APIRouter

from . import admin, command, comms, people, programmes, resources, sports

router = APIRouter()
for mod in (programmes, command, people, sports, resources, comms, admin):
    router.include_router(mod.router)
