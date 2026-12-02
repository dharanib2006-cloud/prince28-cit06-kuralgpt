from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kuralgpt.workers.main import shutdown


@pytest.mark.asyncio
async def test_shutdown_closes_fetcher_and_embedder():
    fetcher = SimpleNamespace(__aexit__=AsyncMock())
    embedder = SimpleNamespace(aclose=AsyncMock())

    await shutdown({"fetcher": fetcher, "embedder": embedder})

    fetcher.__aexit__.assert_awaited_once_with(None, None, None)
    embedder.aclose.assert_awaited_once_with()
