"""Test doubles that implement the protocols with contract types. Shipped so tests never mock internals."""

from chatlpt.testing.fakes import (
    FixedClock,
    MemoryImageFiles,
    MemoryStore,
    PlainHasher,
    ScriptedBackend,
    ScriptedImageBackend,
    StaticImagePrices,
    StaticPrices,
)
from chatlpt.testing.voice import FakeClientSocket, FakeVoiceBackend, FakeVoiceLink, StaticVoicePrices

__all__ = [
    "FakeClientSocket",
    "FakeVoiceBackend",
    "FakeVoiceLink",
    "FixedClock",
    "MemoryImageFiles",
    "MemoryStore",
    "PlainHasher",
    "ScriptedBackend",
    "ScriptedImageBackend",
    "StaticImagePrices",
    "StaticPrices",
    "StaticVoicePrices",
]
