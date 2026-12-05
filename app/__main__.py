"""Entry point (`python -m app`): reads the settings once, configures logging, serves the app."""

import uvicorn

from app.config import Settings
from app.log_setup import configure_logging
from app.main import create_app


def main() -> None:
    """Runs the service on MNEMOSYNE_HOST (default localhost), port 8000."""
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(create_app(settings), host=settings.host, port=8000, log_level=settings.log_level)


if __name__ == "__main__":
    main()
