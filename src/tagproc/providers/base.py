"""Provider protocol and registry for booru tag sources."""

from dataclasses import dataclass
from typing import Protocol

import pandas as pd


@dataclass(frozen=True)
class ProviderCapabilities:
    """Capabilities supported by a tag source provider."""

    supports_aliases: bool = True
    supports_implications: bool = False
    supports_raw_mode: bool = False
    supports_keyset: bool = False


class BaseProvider(Protocol):
    """Contract implemented by each booru tag provider."""

    name: str
    capabilities: ProviderCapabilities

    def fetch_tags(self, settings: dict) -> pd.DataFrame:
        """Fetch and normalize tags into [name, category, post_count, aliases]."""
        ...
