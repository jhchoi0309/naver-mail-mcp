from __future__ import annotations

import uvicorn

from app.config import Settings
from app.server import create_app

settings = Settings.from_env()
app = create_app(settings)


def main() -> None:
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
