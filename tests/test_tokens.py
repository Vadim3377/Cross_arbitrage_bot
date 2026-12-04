"""Token metadata cache: read each token once, retry the ones that failed."""

from pathlib import Path

from eth_abi import encode

from fetcher import abi
from fetcher.multicall import Call, CallResult
from fetcher.tokens import cached_metadata, load_token_cache

GOOD = "0x" + "aa" * 20
OTHER = "0x" + "bb" * 20
BROKEN = "0x" + "cc" * 20
DECIMALS_SELECTOR = abi.encode_call(abi.ERC20_DECIMALS, [], [])


class FakeClient:
    """Answers symbol()/decimals() like a Multicall3 client; BROKEN's
    decimals() reverts. Records which tokens were asked about."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def run(self, calls: list[Call]) -> list[CallResult]:
        results = []
        for call in calls:
            self.asked.append(call.target)
            if call.data == DECIMALS_SELECTOR:
                if call.target == BROKEN:
                    results.append(CallResult(False, b""))
                else:
                    results.append(CallResult(True, encode(["uint8"], [6])))
            else:
                results.append(CallResult(True, encode(["string"], ["TKN"])))
        return results


def test_second_run_reads_only_new_and_failed_tokens(tmp_path: Path):
    cache_path = tmp_path / "tokens.json"
    first = FakeClient()
    tokens, failed, stats = cached_metadata(first, [GOOD, BROKEN], cache_path, read_all=False)
    assert tokens[GOOD].decimals == 6 and tokens[GOOD].symbol == "TKN"
    assert BROKEN in failed
    assert stats == {"from_cache": 0, "read": 2}
    assert set(load_token_cache(cache_path)) == {GOOD}

    second = FakeClient()
    tokens, failed, stats = cached_metadata(second, [GOOD, OTHER, BROKEN], cache_path, read_all=False)
    assert set(second.asked) == {OTHER, BROKEN}
    assert stats == {"from_cache": 1, "read": 2}
    assert set(tokens) == {GOOD, OTHER}


def test_read_all_ignores_the_cache(tmp_path: Path):
    cache_path = tmp_path / "tokens.json"
    cached_metadata(FakeClient(), [GOOD], cache_path, read_all=False)
    client = FakeClient()
    _, _, stats = cached_metadata(client, [GOOD], cache_path, read_all=True)
    assert set(client.asked) == {GOOD}
    assert stats == {"from_cache": 0, "read": 1}
