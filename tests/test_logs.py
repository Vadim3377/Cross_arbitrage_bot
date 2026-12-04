"""Log fetching without a network: a fake RPC that behaves like Infura.

Checks that the adaptive range finds every log exactly once whatever the
RPC refuses, that a second run only asks for new blocks, and that API keys
in URLs never reach the log output.
"""

import logging
from pathlib import Path

import requests

from fetcher.logs import (
    LogFetcher,
    cached_last_block,
    is_size_error,
    smaller_range,
    stated_block_limit,
    suggested_range,
)
from fetcher.redact import RedactFilter, mask_url, redact, register_url

ADDRESS = "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f"
TOPIC = "0x" + "ab" * 32
RESULT_CAP = 10


class FakeEth:
    """Logs at every 7th block. Refuses ranges holding more than RESULT_CAP
    logs the way Infura does (code -32005 with a suggested range), and
    times out on ranges wider than timeout_above blocks."""

    def __init__(self, timeout_above: int) -> None:
        self.timeout_above = timeout_above
        self.span_limit = 10**9
        self.requests: list[tuple[int, int]] = []

    def get_logs(self, params: dict) -> list[dict]:
        start = params["fromBlock"]
        end = params["toBlock"]
        self.requests.append((start, end))
        if end - start + 1 > self.span_limit:
            raise ValueError({"code": -32602, "message": f"range {end - start} exceeds limit of {self.span_limit}"})
        if end - start + 1 > self.timeout_above:
            raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=20)")
        blocks = []
        for block in range(start, end + 1):
            if block % 7 == 0:
                blocks.append(block)
        if len(blocks) > RESULT_CAP:
            fit_end = blocks[RESULT_CAP - 1]
            raise ValueError({
                "code": -32005,
                "message": f"query returned more than 10000 results. Try with this block range [{hex(start)}, {hex(fit_end)}].",
            })
        logs = []
        for block in blocks:
            logs.append({"blockNumber": block, "logIndex": 0, "topics": [bytes.fromhex(TOPIC[2:])], "data": b""})
        return logs


class FakeWeb3:
    def __init__(self, timeout_above: int) -> None:
        self.eth = FakeEth(timeout_above)


def make_fetcher(w3: FakeWeb3, cache_dir: Path) -> LogFetcher:
    return LogFetcher(w3, cache_dir, initial_range=500, max_range=2000, grow_after=3, max_retries=2)


def expected_blocks(start: int, end: int) -> list[int]:
    blocks = []
    for block in range(start, end + 1):
        if block % 7 == 0:
            blocks.append(block)
    return blocks


def test_suggested_range_is_parsed_and_used():
    error = ValueError({"code": -32005, "message": "Try with this block range [0x100, 0x1ff]."})
    assert is_size_error(error)
    assert suggested_range(error) == 256
    assert smaller_range(error, 500_000) == 256


def test_halves_without_a_suggestion():
    assert smaller_range(ValueError("block range too large"), 500_000) == 250_000


def test_stated_limit_is_used():
    error = ValueError({"code": -32602, "message": "range 15623 exceeds limit of 10000"})
    assert is_size_error(error)
    assert stated_block_limit(error) == 10000
    assert smaller_range(error, 500_000) == 10000


def test_stated_limit_caps_growth(tmp_path: Path):
    """A provider with a hard span cap: after learning it, no request is wider."""
    w3 = FakeWeb3(timeout_above=10**9)
    w3.eth.span_limit = 50
    fetcher = make_fetcher(w3, tmp_path)
    logs = fetcher.update("test", ADDRESS, TOPIC, 1, 3000).load()
    assert [log["block"] for log in logs] == expected_blocks(1, 3000)
    assert fetcher.range_ceiling == 50
    refused = 0
    for start, end in w3.eth.requests:
        if end - start + 1 > 50:
            refused += 1
    assert refused == 1


def test_rate_limit_is_not_a_size_error():
    assert not is_size_error(ValueError("429 Client Error: Too Many Requests for url"))


def test_every_log_exactly_once(tmp_path: Path):
    w3 = FakeWeb3(timeout_above=10**9)
    fetcher = make_fetcher(w3, tmp_path)
    logs = fetcher.update("test", ADDRESS, TOPIC, 1, 3000).load()
    blocks = [log["block"] for log in logs]
    assert blocks == expected_blocks(1, 3000)
    stats = fetcher.sources["test"]
    assert stats["range_shrinks"] > 0
    assert stats["logs_fetched"] == len(blocks)


def test_timeouts_shrink_the_range(tmp_path: Path):
    w3 = FakeWeb3(timeout_above=40)
    fetcher = make_fetcher(w3, tmp_path)
    logs = fetcher.update("test", ADDRESS, TOPIC, 1, 1000).load()
    assert [log["block"] for log in logs] == expected_blocks(1, 1000)


def test_second_run_fetches_only_new_blocks(tmp_path: Path):
    first = FakeWeb3(timeout_above=10**9)
    make_fetcher(first, tmp_path).update("test", ADDRESS, TOPIC, 1, 2000)
    assert cached_last_block(tmp_path, "test", ADDRESS, TOPIC, 1) == 2000

    second = FakeWeb3(timeout_above=10**9)
    logs = make_fetcher(second, tmp_path).update("test", ADDRESS, TOPIC, 1, 2100).load()
    assert [log["block"] for log in logs] == expected_blocks(1, 2100)
    for start, _end in second.eth.requests:
        assert start > 2000


def test_cache_for_another_query_is_not_used(tmp_path: Path):
    make_fetcher(FakeWeb3(timeout_above=10**9), tmp_path).update("test", ADDRESS, TOPIC, 1, 500)
    assert cached_last_block(tmp_path, "test", ADDRESS, TOPIC, 2) is None


def test_api_key_is_masked_in_text_and_logs():
    url = "https://mainnet.infura.io/v3/0123456789abcdef"
    register_url(url)
    assert mask_url(url) == "https://mainnet.infura.io/***"
    message = f"403 Client Error: Forbidden for url: {url}"
    assert "0123456789abcdef" not in redact(message)

    record = logging.LogRecord("x", logging.WARNING, __file__, 1, "failed: %s", (message,), None)
    RedactFilter().filter(record)
    assert "0123456789abcdef" not in record.getMessage()
