"""Builds the git gateway from the settings."""

from app.adapters.git_subprocess import SubprocessGitGateway
from app.config import Settings


def build_git_gateway(settings: Settings) -> SubprocessGitGateway:
    """The gateway keeping its mirrors under MNEMOSYNE_DATA_DIR."""
    return SubprocessGitGateway(settings.data_dir, timeout_seconds=settings.git_timeout_seconds)
