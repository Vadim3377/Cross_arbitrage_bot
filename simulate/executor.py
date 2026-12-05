"""The compiled executor: python -m simulate.executor rebuilds it.

simulate/CycleExecutor.sol is compiled with a pinned solc (SOLC_VERSION,
installed by py-solc-x) and the result is committed as
simulate/CycleExecutor.json, so simulating needs no compiler. load()
refuses an artifact whose source hash differs from the .sol file, so the
bytecode that runs is always the reviewed source.
"""

import hashlib
import json
from pathlib import Path

SOLC_VERSION = "0.8.28"
OPTIMIZER_RUNS = 200
HERE = Path(__file__).resolve().parent
SOURCE = HERE / "CycleExecutor.sol"
ARTIFACT = HERE / "CycleExecutor.json"


def source_text() -> str:
    """The source with LF line endings (a Windows checkout may have CRLF)."""
    return SOURCE.read_bytes().decode("utf-8").replace("\r\n", "\n")


def source_hash() -> str:
    return hashlib.sha256(source_text().encode("utf-8")).hexdigest()


def compile_executor() -> dict:
    import solcx
    solcx.install_solc(SOLC_VERSION)
    output = solcx.compile_source(source_text(), output_values=["abi", "bin-runtime"],
                                  solc_version=SOLC_VERSION, optimize=True, optimize_runs=OPTIMIZER_RUNS)
    contract = output["<stdin>:CycleExecutor"]
    return {"solc": SOLC_VERSION, "optimizer_runs": OPTIMIZER_RUNS, "source_sha256": source_hash(),
            "abi": contract["abi"], "bin_runtime": "0x" + contract["bin-runtime"]}


def load() -> dict:
    artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    if artifact["source_sha256"] != source_hash():
        raise RuntimeError("simulate/CycleExecutor.json is out of date: run python -m simulate.executor")
    return artifact


def main() -> None:
    artifact = compile_executor()
    ARTIFACT.write_text(json.dumps(artifact, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {ARTIFACT.name}: {(len(artifact['bin_runtime']) - 2) // 2} bytes of runtime code, solc {SOLC_VERSION}")


if __name__ == "__main__":
    main()
