from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api.sessions import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(timeout=12) as client:
        app.state.http = client
        yield


app = FastAPI(title="Hearth Voice", lifespan=lifespan)
app.include_router(router)
