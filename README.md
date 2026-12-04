# Multi-Hop DeFi Arbitrage Bot
Vadim Pankov

## Summary

TODO

## Findings

TODO

## How it works

TODO

## Pool discovery

TODO

## Path finding

TODO

## Trade sizing

TODO

## Optimisations & benchmarks

TODO

## Assumptions

TODO

## Language choice

TODO

## How to reproduce

Requirements: Python 3.11+, a C++17 compiler on PATH (GCC or Clang), CMake 3.16+
and Ninja. CMake and Ninja can also be installed with `pip install cmake ninja`.

With `make`:

```
make setup        # create .venv and install requirements
make fetch        # needs .env with RPC_URL (copy .env.example)
make build
make test
./solver/build/solver data/snapshot_<block>.json
```

Without `make`, the same steps by hand (on Windows use `.venv\Scripts\python`):

```
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m fetcher.discover
cmake -S solver -B solver/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build solver/build
.venv/bin/python -m pytest tests
./solver/build/solver data/snapshot_<block>.json
```

Snapshots in `data/` are committed, so the build, the tests and the solver
run without any RPC access.

TODO

## References

TODO
