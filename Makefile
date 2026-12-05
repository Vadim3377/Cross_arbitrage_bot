# Windows venvs put executables in Scripts/, Unix venvs in bin/.
ifeq ($(OS),Windows_NT)
    PYTHON_BOOT := python
    VENV_BIN := .venv/Scripts
else
    PYTHON_BOOT := python3
    VENV_BIN := .venv/bin
endif

PYTHON := $(VENV_BIN)/python

# Ninja behaves the same on Windows, Linux and macOS. Without it, CMake on
# Windows picks a Visual Studio generator. Override: make build CMAKE_GENERATOR=...
CMAKE_GENERATOR ?= Ninja

.PHONY: setup fetch build test bench bench-quick findings findings-fresh validate validate-fresh lifetime simsize

setup:
	$(PYTHON_BOOT) -m venv .venv
	$(PYTHON) -m pip install -r requirements.txt

fetch:
	$(PYTHON) -m fetcher.discover

build:
	cmake -S solver -B solver/build -G "$(CMAKE_GENERATOR)" -DCMAKE_BUILD_TYPE=Release
	cmake --build solver/build

test:
	$(PYTHON) -m pytest tests

# Solver and state-refresh benchmarks (state refresh needs RPC_URL in .env).
bench:
	$(PYTHON) -m bench.run

# The main trend in a few minutes (real pools up to 5,000, k = 4); writes bench/quick/.
bench-quick:
	$(PYTHON) -m bench.run --quick

# Trade sizing and the findings funnel from the committed snapshot, charging the
# gas measured by simulated execution (data/gas_simulated_26558577.json).
findings:
	$(PYTHON) -m sizing.run --gas-file data/gas_simulated_26558577.json

# The same for the committed fresh snapshot (block 26564177, gzipped), with the
# gas measured by simulated execution at that block. No RPC.
findings-fresh:
	$(PYTHON) -m sizing.run --snapshot data/snapshot_26564177.json.gz --gas-file data/gas_simulated_26564177.json

# Simulated execution at block 26558577 (needs LOGS_RPC_URL, an archive endpoint).
validate:
	$(PYTHON) -m validate

# A new snapshot now, then solve -> size -> simulate at its block (needs RPC_URL and LOGS_RPC_URL).
validate-fresh:
	$(PYTHON) -m validate --fresh

# Opportunity lifetime: the top 20 loops of block 26564177 re-simulated over
# the next 10 blocks (needs LOGS_RPC_URL, an archive endpoint).
lifetime:
	$(PYTHON) -m validate.lifetime

# Simulation-based sizing at both blocks (needs LOGS_RPC_URL).
simsize:
	$(PYTHON) -m validate.simsize --block 26558577
	$(PYTHON) -m validate.simsize --block 26564177
