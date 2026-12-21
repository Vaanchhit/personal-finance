"""Vercel Python entry point: the whole FastAPI app as one serverless function
(backend/vercel.json rewrites every path here). Locally nothing changes:
`uvicorn app.main:app` still runs the same app."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app  # noqa: E402

__all__ = ["app"]
