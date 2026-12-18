from typing import Protocol


class LanguageGenerator(Protocol):
    async def generate(self, prompt: str, *, max_output_tokens: int) -> str: ...


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, *, media_type: str, request_id: str | None = None) -> str: ...
