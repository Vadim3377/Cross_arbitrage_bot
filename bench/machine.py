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


# Microsoft's fixed GUIDs for the built-in power plans and the Windows 11
# power-mode overlays (Settings > Power > Power mode).
POWER_PLANS = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": "Balanced",
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "High performance",
    "a1841308-3541-4fab-bc81-f71556f20b4a": "Power saver",
    "e9a42b02-d5df-448d-aa00-03f14749eb61": "Ultimate performance",
}
POWER_MODES = {
    "00000000-0000-0000-0000-000000000000": "Balanced",
    "ded574b5-45a0-4f42-8737-46345c09c238": "Best performance",
    "961cc777-2547-4f9d-8174-7d86181b8a7a": "Best power efficiency",
}
AC_LINE = {0: "battery", 1: "plugged in"}


def named(table: dict[str, str], guid: str) -> str:
    if guid.lower() in table:
        return f"{table[guid.lower()]} ({guid})"
    return guid


def windows_power() -> dict:
    """AC line and energy saver from GetSystemPowerStatus; plan and power
    mode from the registry. SystemStatusFlag is 1 while energy (battery)
    saver is on."""
    import ctypes
    import winreg

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    status = SystemPowerStatus()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
    power_source = AC_LINE.get(status.ACLineStatus, "unknown")
    key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                         r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes")
    plan, _type = winreg.QueryValueEx(key, "ActivePowerScheme")
    mode_key = "ActiveOverlayDcPowerScheme"
    if status.ACLineStatus == 1:
        mode_key = "ActiveOverlayAcPowerScheme"
    mode, _type = winreg.QueryValueEx(key, mode_key)
    return {
        "power_source": power_source,
        "energy_saver": status.SystemStatusFlag == 1,
        "power_plan": named(POWER_PLANS, plan),
        "power_mode": named(POWER_MODES, mode),
        "battery_percent": status.BatteryLifePercent,
    }


def power_state() -> dict | None:
    """Power conditions that change CPU clocks; None off Windows (not read)."""
    if platform.system() != "Windows":
        return None
    return windows_power()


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
