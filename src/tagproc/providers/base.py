"""Provider capability metadata for booru tag sources."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderCapabilities:
    """Capabilities supported by a tag source provider."""

    supports_implications: bool = False
    supports_tag_groups: bool = False
