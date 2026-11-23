from abc import ABC, abstractmethod
from decimal import Decimal


class BasePriceFetcher(ABC):
    """Abstract base for fetching current price from an external link/source."""

    @abstractmethod
    def fetch_price(self) -> Decimal | None:
        """Fetch and return the current price, or None on failure."""
        pass

    def adjust_for_item(self, price: Decimal, item) -> Decimal:
        """Turn the fetched unit price into this item's price (e.g. a car's mileage). Default: as is."""
        return price

    @property
    @abstractmethod
    def url(self) -> str:
        """The link/URL used to fetch the price."""
        pass
