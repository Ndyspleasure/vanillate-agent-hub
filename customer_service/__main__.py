import uvicorn

from .config import Settings

s = Settings.from_env()
uvicorn.run(
    "customer_service.app:build",
    factory=True,
    host=s.host,
    port=s.port,
    access_log=False,
)
