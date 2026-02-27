from abc import ABC, abstractmethod
from decimal import Decimal


class BasePriceFetcher(ABC):
    """Abstract base for fetching current price from an external link/source."""

    @abstractmethod
    def fetch_price(self) -> Decimal | None:
        """Fetch and return the current price, or None on failure."""
        pass

    @property
    @abstractmethod
    def url(self) -> str:
        """The link/URL used to fetch the price."""
        pass
