from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.account_routes import router as account_router
from .api.flat_routes import router as flat_router
from .api.public_routes import router as public_router
from .api.purchases_routes import router as purchases_router
from .api.routes import router
from .api.sync_routes import router as sync_router
from .config import get_settings
from .hardening import SecurityHeaders
from .db import ensure_bootstrapped


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_bootstrapped()
    yield


# the interactive docs list every endpoint: useful on your own machine, a map for strangers when deployed
_docs = {} if get_settings().dev_auth_refusal is None else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Ledger — personal finance API", version="0.2.0", lifespan=lifespan, **_docs)
app.add_middleware(SecurityHeaders)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_methods=["*"],
                   allow_headers=["*"])
app.include_router(router)
app.include_router(purchases_router)
app.include_router(account_router)
app.include_router(sync_router)
app.include_router(flat_router)
app.include_router(public_router)


@app.get("/health")
def health():
    return {"ok": True}
