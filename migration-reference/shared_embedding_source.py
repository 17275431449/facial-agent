import math

from .common import HttpModelClient, ModelUnavailable
from .source_privacy import assert_public_sources, assert_no_identifiers

# The provider occasionally answers 200 with a malformed embedding body. The
# request is idempotent, so a batch is re-sent at most twice within its
# deadline; a wrong vector dimension is configuration and is never retried.
INVALID_RESPONSE_RETRIES = 2


def _vectors(body, count):
    """Return vectors in input order; raise ValueError on any shape fault."""
    rows = body["output"]["embeddings"]
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError
    indexes = [row["text_index"] for row in rows]
    if any(type(i) is not int for i in indexes) or sorted(indexes) != list(range(count)):
        raise ValueError
    output = []
    for row in sorted(rows, key=lambda row: row["text_index"]):
        vector = row["embedding"]
        if not isinstance(vector, list):
            raise ValueError
        if len(vector) != 1024:
            raise ModelUnavailable("EMBEDDING_DIMENSION_MISMATCH")
        if any(type(n) not in {int, float} or not math.isfinite(n) for n in vector):
            raise ValueError
        output.append(vector)
    return output


class EmbeddingClient(HttpModelClient):
    async def embed_documents(
        self, texts: list[str], *, timeout: float | None = 20
    ) -> list[list[float]]:
        return await self._embed(texts, "document", timeout)

    async def embed_query(self, text: str, *, timeout: float | None = 20) -> list[float]:
        return (await self._embed([text], "query", timeout))[0]

    async def _embed(self, texts, text_type, timeout):
        if not isinstance(texts, list) or any(
            not isinstance(text, str) or not text.strip() for text in texts
        ):
            raise ValueError("EMBEDDING_TEXT_REQUIRED")
        if self.settings.embedding_dimension != 1024:
            raise ModelUnavailable("EMBEDDING_DIMENSION_MISMATCH")
        if text_type == "document":
            assert_public_sources(texts)
        else:
            assert_no_identifiers(texts)
        size = self.settings.embedding_batch_size
        if not 1 <= size <= 20:
            raise ValueError("EMBEDDING_BATCH_SIZE_INVALID")
        output = []
        for start in range(0, len(texts), size):
            batch = texts[start : start + size]
            parameters = {
                "dimension": 1024,
                "text_type": text_type,
                "output_type": "dense",
            }
            if text_type == "query":
                parameters["instruct"] = self.settings.embedding_query_instruct
            output.extend(await self.http.post(
                self.settings.embedding_base_url.rstrip("/")
                + "/services/embeddings/text-embedding/text-embedding",
                api_key=self.settings.embedding_api_key,
                model=self.settings.embedding_model,
                capability="embedding",
                payload={
                    "model": self.settings.embedding_model,
                    "input": {"texts": batch},
                    "parameters": parameters,
                },
                timeout=timeout,
                retries=3,
                validate=lambda body, count=len(batch): _vectors(body, count),
                invalid_retries=INVALID_RESPONSE_RETRIES,
            ))
        return output
