"""Default Uvicorn application, created only when the ASGI entrypoint is used."""
from .main import create_app

app = create_app()
