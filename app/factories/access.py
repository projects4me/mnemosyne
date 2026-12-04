"""Builds the caller resolver from the settings."""

from app.adapters.gaia_gateway import GaiaGateway
from app.config import Settings
from app.services.access import CallerResolver


def build_caller_resolver(settings: Settings, gateway: GaiaGateway) -> CallerResolver:
    return CallerResolver(gateway, ttl_seconds=settings.access_cache_seconds)
