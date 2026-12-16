"""Start the API: python -m app"""
import uvicorn

from app.config import Settings
from app.logging import configure_logging
from app.main import create_app


def main() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None, access_log=False)


if __name__ == "__main__":
    main()
