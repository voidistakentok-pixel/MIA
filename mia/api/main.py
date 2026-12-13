"""ASGI entry point: ``uvicorn mia.api.main:app`` or the ``mia-api`` script."""

import uvicorn

from mia.api.app import create_app

app = create_app()


def run() -> None:
    uvicorn.run("mia.api.main:app", host="127.0.0.1", port=8000, log_config=None)
