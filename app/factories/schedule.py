"""Builds the scheduler from the settings; None when the service is not configured to run one."""

from app.adapters.database import create_db_engine
from app.adapters.gaia_gateway import GaiaGateway
from app.config import Settings
from app.factories.builder import build_builder
from app.factories.claims import build_chunk_embedding, build_claim_builder
from app.factories.credentials import build_secret_box
from app.factories.git import build_git_gateway
from app.factories.identity import credential_keys_set, enrollment_enabled, fixed_credential_set
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.services.maintenance import Maintenance
from app.services.poller import RepositoryPoller
from app.services.registry_sync import RegistrySync
from app.services.schedule import Scheduler
from app.services.source_sync import SourceSync


def scheduler_configured(settings: Settings) -> bool:
    """True when Gaia (a fixed credential or enrollment, D-009), the database and the credential keys are all set;
    without them nothing can be polled. The scheduler starts once the service credential exists."""
    return bool(
        settings.gaia_url
        and (fixed_credential_set(settings) or enrollment_enabled(settings))
        and settings.database_url
        and credential_keys_set(settings)
    )


def build_scheduler(settings: Settings, gaia: GaiaGateway) -> Scheduler | None:
    if not scheduler_configured(settings) or settings.database_url is None:
        return None
    git = build_git_gateway(settings)
    uow = SqlUnitOfWork(create_db_engine(settings.database_url), build_secret_box(settings), SecretRedactor())
    sources = SourceSync(gaia, settings.gaia_poll_overlap_seconds)
    maintenance = Maintenance(
        uow,
        RegistrySync(gaia),
        RepositoryPoller(git),
        build_builder(settings, git),
        sources,
        build_claim_builder(settings),
        build_chunk_embedding(settings),
    )
    return Scheduler(maintenance, settings.poll_seconds, settings.build_at)
