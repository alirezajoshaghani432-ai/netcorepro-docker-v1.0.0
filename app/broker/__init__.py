"""Broker integration package."""
import logging

from app.broker.base import (  # noqa: F401
    BrokerAdapter, BrokerAuthError, BrokerBalance, BrokerError, BrokerHealth,
    BrokerNetworkError, BrokerOrderRequest, BrokerOrderResult, BrokerOrderState,
    BrokerOrderStatus, BrokerPosition, BrokerRateLimitError, OrderSide,
)
from app.broker.generic import GenericBrokerAdapter, parse_generic_config_from_env  # noqa: F401
from app.broker.mofid import MofidAdapter, MofidAdapterConfig, MofidMTSClient  # noqa: F401
from app.broker.mofid_market import MofidMarketData  # noqa: F401
from app.broker.rate_limiter import AsyncRateLimiter  # noqa: F401
from app.broker.simulator import SimulatorBroker  # noqa: F401

logger = logging.getLogger(__name__)


def build_broker(settings) -> BrokerAdapter:
    """Factory: choose adapter from configuration.

    Providers:
    * ``simulator`` (default) - fully functional, never touches the market.
    * ``mofid`` - complete EasyTrader MTS protocol adapter; needs a session
      JWT via MOFID_JWT / MOFID_JWT_FILE (see docs/MOFID_INTEGRATION.md).
    * ``generic`` - configuration-driven REST adapter for any broker with an
      officially documented HTTP API (Agah / Farabi / future providers).
    """
    if settings.broker_provider == "mofid":
        from app.broker.mofid import MofidAdapterConfig
        config = MofidAdapterConfig(
            jwt=getattr(settings, "mofid_jwt", ""),
            jwt_file=getattr(settings, "mofid_jwt_file", ""),
            api_base_url=getattr(settings, "mofid_api_base_url",
                                 "https://api-mts.orbis.easytrader.ir"),
            web_origin=getattr(settings, "mofid_web_origin", "https://d.easytrader.ir"),
            allow_outside_window=getattr(settings, "mofid_allow_outside_window", False),
            enforce_min_notional=getattr(settings, "mofid_enforce_min_notional", True),
            timeout_sec=settings.broker_timeout_sec,
            rate_limit_per_sec=settings.broker_rate_limit_per_sec,
        )
        adapter = MofidAdapter(config)
        if not config.jwt and not config.jwt_file:
            logger.warning(
                "mofid adapter inactive - no JWT configured. "
                "Set MOFID_JWT (or MOFID_JWT_FILE); see docs/MOFID_INTEGRATION.md. "
                "Falling back to a refused-auth state until a token is provided."
            )
        return adapter
    if settings.broker_provider == "generic":
        import os
        config = parse_generic_config_from_env(os.environ)
        config["rate_limit_per_sec"] = settings.broker_rate_limit_per_sec
        config["timeout_sec"] = settings.broker_timeout_sec
        adapter = GenericBrokerAdapter(**config)
        missing = adapter.missing_configuration()
        if missing:
            logger.warning(
                "generic broker adapter inactive - missing configuration: %s "
                "(fill GENERIC_* variables from the official API docs)",
                ", ".join(missing))
        return adapter
    # default: simulator (never touches the market)
    return SimulatorBroker()
