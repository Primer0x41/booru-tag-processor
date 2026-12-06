"""Provider registry."""

from tagproc.providers.danbooru import DanbooruProvider
from tagproc.providers.dapi import DapiProvider
from tagproc.providers.e621 import E621Provider
from tagproc.providers.moebooru import MoebooruProvider

PROVIDERS = {
    "danbooru": DanbooruProvider(),
    "e621": E621Provider(),
    "gelbooru": DapiProvider("gelbooru"),
    "rule34": DapiProvider("rule34"),
    "yandere": MoebooruProvider("yandere"),
    "konachan": MoebooruProvider("konachan"),
}


def get_provider(name: str):
    key = name.strip().lower()
    if key not in PROVIDERS:
        raise KeyError(f"Unknown provider '{name}'. Available: {list(PROVIDERS.keys())}")
    return PROVIDERS[key]
