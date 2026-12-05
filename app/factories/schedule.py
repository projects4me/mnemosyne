"""Builds the scheduler from the settings; None when the service is not configured to run one."""

from app.adapters.database import create_db_engine
from app.adapters.gaia_gateway import GaiaGateway
from app.config import Settings
from app.factories.builder import build_builder
from app.factories.credentials import build_secret_box
from app.factories.git import build_git_gateway
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.services.maintenance import Maintenance
from app.services.poller import RepositoryPoller
from app.services.registry_sync import RegistrySync
from app.services.schedule import Scheduler


def scheduler_configured(settings: Settings) -> bool:
    """True when Gaia, the database and the credential keys are all set; without them nothing can be polled."""
    return bool(
        settings.gaia_url
        and settings.gaia_client_id
        and settings.gaia_client_secret.get_secret_value()
        and settings.database_url
        and settings.credential_keys is not None
        and settings.credential_keys.get_secret_value().strip()
        and settings.credential_key_id
    )


def build_scheduler(settings: Settings, gaia: GaiaGateway) -> Scheduler | None:
    if not scheduler_configured(settings) or settings.database_url is None:
        return None
    git = build_git_gateway(settings)
    uow = SqlUnitOfWork(create_db_engine(settings.database_url), build_secret_box(settings), SecretRedactor())
    maintenance = Maintenance(uow, RegistrySync(gaia), RepositoryPoller(git), build_builder(settings, git))
    return Scheduler(maintenance, settings.poll_seconds, settings.build_at)
