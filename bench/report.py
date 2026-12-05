"""Markdown tables from bench/results.json: python -m bench.report

Prints the tables README "Optimisations & benchmarks" uses, so every
number there can be regenerated from the results file.
"""

import json
import sys
from pathlib import Path

RESULTS_PATH = Path(__file__).resolve().parent / "results.json"


def fmt_ms(value: float) -> str:
    """Milliseconds with three significant decimals, seconds above 10 s."""
    if value >= 10000:
        return f"{value / 1000:.1f} s"
    if value >= 100:
        return f"{value:,.0f} ms"
    if value >= 1:
        return f"{value:.2f} ms"
    return f"{value:.3f} ms"


def fmt_n(n: int, synthetic: bool) -> str:
    text = f"{n:,}"
    if synthetic:
        text += " (synthetic)"
    return text


def fmt_count(value) -> str:
    if value is None:
        return "–"
    return f"{round(value):,}"


def spread_text(point: dict) -> str:
    if "spread_min_ms" not in point:
        return "–"
    return f"{fmt_ms(point['spread_min_ms'])} – {fmt_ms(point['spread_max_ms'])}"


def solver_table(results: dict, k: str) -> list[str]:
    """One row per N: median (p99) per solver, then spread of the pruned
    and dfs medians over the robustness subsets."""
    by_solver = results["summary"][k]
    names = list(by_solver)
    counts = []
    for name in names:
        for point in by_solver[name]:
            if (point["n"], point["synthetic"]) not in counts:
                counts.append((point["n"], point["synthetic"]))
    counts.sort()
    header = "| N | " + " | ".join(names) + " | negative cycles | nodes dfs → pruned |"
    lines = [header, "|" + "---|" * (len(names) + 3)]
    for n, synthetic in counts:
        cells = []
        negative = None
        nodes = {}
        for name in names:
            point = find_point(by_solver[name], n)
            if point is None:
                cells.append("not run")
                continue
            if point["status"] != "ok":
                cells.append(point["status"])
                continue
            cells.append(f"{fmt_ms(point['median_ms'])} ({fmt_ms(point['p99_ms'])})")
            if name in ("dfs", "pruned"):
                negative = point["negative_cycles"]
                nodes[name] = point["nodes_visited"]
        node_text = f"{fmt_count(nodes.get('dfs'))} → {fmt_count(nodes.get('pruned'))}"
        lines.append(f"| {fmt_n(n, synthetic)} | " + " | ".join(cells) +
                     f" | {fmt_count(negative)} | {node_text} |")
    return lines


def find_point(points: list[dict], n: int) -> dict | None:
    for point in points:
        if point["n"] == n:
            return point
    return None


def spread_table(results: dict, k: str) -> list[str]:
    by_solver = results["summary"][k]
    names = list(by_solver)
    lines = ["| N | " + " | ".join(names) + " |", "|" + "---|" * (len(names) + 1)]
    counts = []
    for point in by_solver["dp"]:
        counts.append((point["n"], point["synthetic"]))
    for n, synthetic in counts:
        cells = []
        for name in names:
            point = find_point(by_solver[name], n)
            if point is None or point["status"] != "ok":
                cells.append("not run")
                continue
            cells.append(spread_text(point))
        lines.append(f"| {fmt_n(n, synthetic)} | " + " | ".join(cells) + " |")
    return lines


def degradation_table(results: dict) -> list[str]:
    lines = ["| solver | k | first N over 100 ms | first N over 12 s |", "|---|---|---|---|"]
    for k, by_solver in results["degradation"].items():
        for name, budgets in by_solver.items():
            cells = []
            for budget in ("100 ms", "12000 ms"):
                crossing = budgets[budget]
                cells.append(crossing_text(crossing))
            lines.append(f"| {name} | {k} | " + " | ".join(cells) + " |")
    return lines


def crossing_text(crossing: dict) -> str:
    if crossing["first_n_over"] is None:
        return f"not crossed (largest N run: {fmt_count(crossing['last_n_under'])})"
    text = f"{crossing['first_n_over']:,}"
    if "median_ms_at_first_over" in crossing:
        text += f" ({fmt_ms(crossing['median_ms_at_first_over'])})"
    text += f"; under at {fmt_count(crossing['last_n_under'])}"
    return text


def refresh_table(results: dict) -> list[str]:
    section = results["state_refresh"]
    by_n = {}
    for run in section["runs"]:
        by_n.setdefault(run["n"], []).append(run)
    lines = ["| N | median | min – max | calls | RPC requests |", "|---|---|---|---|---|"]
    for row in section["summary"]:
        runs = by_n[row["n"]]
        lines.append(f"| {row['n']:,} | {row['median_s']:.2f} s | {row['min_s']:.2f} – {row['max_s']:.2f} s"
                     f" | {runs[0]['calls']:,} | {runs[0]['rpc_requests']} |")
    return lines


def path_finding_table(section: dict) -> list[str]:
    """README Path finding table: plain vs pruned DFS per filter and k."""
    lines = ["| Filter | k | Negative cycles | Exhaustive DFS | Pruned DFS (table) | Speed-up |"
             " Nodes visited, exhaustive → pruned |",
             "|---|---|---|---|---|---|---|"]
    for row in section["table"]:
        lines.append(f"| {row['filter']} | {row['k']} | {row['negative_cycles']:,} | "
                     f"{row['plain_median_ms']:,.3f} ms | {row['pruned_median_ms']:,.3f} ms "
                     f"({row['best_back_median_ms']:.3f}) | {row['speed_up']:.1f}× | "
                     f"{row['plain_nodes']:,} → {row['pruned_nodes']:,} |")
    return lines


def crossover_table(section: dict) -> list[str]:
    lines = ["| Filter | k | Plain (median) | Pruned (median) | Plain / pruned | Pruned faster |",
             "|---|---|---|---|---|---|"]
    for row in section["crossover"]:
        lines.append(f"| {row['filter']} | {row['k']} | {row['plain_median_ms']:.3f} ms | "
                     f"{row['pruned_median_ms']:.3f} ms | {row['ratio_plain_over_pruned']:.2f} | "
                     f"{row['pruned_faster_pairs']} of {row['pairs']} |")
    return lines


def main() -> None:
    # Tables contain "→" and "≥", which Windows code pages cannot print.
    sys.stdout.reconfigure(encoding="utf-8")
    results = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    if "path_finding" in results:
        print("\n### Path finding\n")
        print("\n".join(path_finding_table(results["path_finding"])))
        print("\n### Crossover\n")
        print("\n".join(crossover_table(results["path_finding"])))
    for k in results["summary"]:
        print(f"\n### k = {k}: median (p99)\n")
        print("\n".join(solver_table(results, k)))
        print(f"\n### k = {k}: range of medians over the 5 random subsets / seeds\n")
        print("\n".join(spread_table(results, k)))
    print("\n### Degradation\n")
    print("\n".join(degradation_table(results)))
    if "state_refresh" in results:
        print(f"\n### State refresh ({results['state_refresh']['endpoint']})\n")
        print("\n".join(refresh_table(results)))
    print("\n### Machine\n")
    print(json.dumps(results["machine"], indent=1))
    print(json.dumps(results["synthetic"]["real"], indent=1))
    for graph in results["synthetic"]["graphs"]:
        print(json.dumps(graph))


if __name__ == "__main__":
    main()
