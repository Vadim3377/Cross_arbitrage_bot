"""The machine and build a benchmark ran on: CPU, OS, compiler and flags.

Compiler and flags come from the CMake build directory, so they describe
the binary that was actually timed, not what the CMakeLists asks for.
"""

import os
import platform
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "solver" / "build"


def cpu_name() -> str:
    """Marketing name of the CPU, from the OS (platform.processor() on
    Windows only gives the family and stepping)."""
    system = platform.system()
    if system == "Windows":
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        name, _type = winreg.QueryValueEx(key, "ProcessorNameString")
        return name.strip()
    if system == "Linux":
        with open("/proc/cpuinfo", encoding="utf-8") as file:
            for line in file:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    if system == "Darwin":
        completed = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                   capture_output=True, text=True)
        return completed.stdout.strip()
    return platform.processor()


def cmake_cache_value(name: str) -> str | None:
    cache = BUILD_DIR / "CMakeCache.txt"
    if not cache.is_file():
        return None
    for line in cache.read_text(encoding="utf-8").splitlines():
        if line.startswith(name + ":"):
            return line.split("=", 1)[1]
    return None


def compiler_version(compiler: str | None) -> str | None:
    if compiler is None:
        return None
    completed = subprocess.run([compiler, "--version"], capture_output=True, text=True)
    lines = completed.stdout.splitlines()
    if not lines:
        return None
    return lines[0]


def build_flags() -> dict[str, list[str]]:
    """Distinct compile and link flag lines from build.ninja (Ninja
    generator), i.e. what the solver was really built with."""
    ninja = BUILD_DIR / "build.ninja"
    found: dict[str, list[str]] = {"compile": [], "link": []}
    if not ninja.is_file():
        return found
    for line in ninja.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s+(FLAGS|LINK_FLAGS) = (.*)", line)
        if match is None:
            continue
        kind = "compile"
        if match.group(1) == "LINK_FLAGS":
            kind = "link"
        if match.group(2) not in found[kind]:
            found[kind].append(match.group(2))
    return found


def describe() -> dict:
    compiler = cmake_cache_value("CMAKE_CXX_COMPILER")
    return {
        "cpu": cpu_name(),
        "logical_cpus": os.cpu_count(),
        "os": platform.platform(),
        "python": platform.python_version(),
        "compiler": compiler,
        "compiler_version": compiler_version(compiler),
        "build_type": cmake_cache_value("CMAKE_BUILD_TYPE"),
        "flags": build_flags(),
    }
