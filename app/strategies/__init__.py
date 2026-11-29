"""Strategies package."""
from app.strategies.base import Strategy, parse_hhmmss  # noqa: F401
from app.strategies.scheduled import ScheduledStrategy  # noqa: F401
from app.strategies.manual import ManualStrategy  # noqa: F401
from app.strategies.price_condition import PriceConditionStrategy  # noqa: F401
from app.strategies.volume_condition import VolumeConditionStrategy  # noqa: F401
from app.strategies.time_condition import TimeConditionStrategy  # noqa: F401

STRATEGY_NAMES = (
    "scheduled", "manual", "price_condition", "volume_condition", "time_condition",
)


def build_strategy(name: str, **kwargs) -> Strategy:
    """Factory for the configurable strategy framework."""
    name = (name or "scheduled").lower()
    if name == "scheduled":
        return ScheduledStrategy()
    if name == "manual":
        return ManualStrategy()
    if name == "price_condition":
        return PriceConditionStrategy(price_provider=kwargs.get("price_provider"))
    if name == "volume_condition":
        return VolumeConditionStrategy(volume_provider=kwargs.get("volume_provider"),
                                       default_min_volume=kwargs.get("default_min_volume", 0))
    if name == "time_condition":
        return TimeConditionStrategy(default_window=kwargs.get("default_window"))
    raise ValueError(f"unknown strategy: {name!r} (available: {', '.join(STRATEGY_NAMES)})")
