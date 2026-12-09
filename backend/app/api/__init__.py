"""FastAPI routers and dependency-injection hooks for SARF AI."""

from . import areas, operations, reports, weather

__all__ = ["areas", "weather", "reports", "operations"]
