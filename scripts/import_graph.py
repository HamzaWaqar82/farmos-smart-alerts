"""Import analysis: which package of smart_alerts imports which (coupling evidence).

Usage:  python scripts/import_graph.py
Prints a package dependency matrix, fan-in/fan-out (efferent/afferent coupling),
instability I = Ce / (Ca + Ce), and checks the layering rules of the design.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "smart_alerts"
PACKAGES = ["config", "ai", "rules", "data", "services", "web"]
FORBIDDEN = {  # (importer, imported): reason
    ("ai", "data"): "AI must not read the database",
    ("ai", "services"): "AI must not know the workflow",
    ("ai", "rules"): "AI must not know business rules",
    ("rules", "data"): "rules are pure functions",
    ("rules", "services"): "rules are pure functions",
    ("data", "ai"): "data layer must not depend on a model",
}


def package_of(module: str) -> str | None:
    """Return the sub-package name for an absolute smart_alerts import."""
    parts = module.split(".")
    if len(parts) >= 2 and parts[0] == "smart_alerts" and parts[1] in PACKAGES:
        return parts[1]
    return None


def main() -> None:
    """Print the dependency matrix and layering check."""
    edges: dict[str, set[str]] = defaultdict(set)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    loc: dict[str, int] = defaultdict(int)
    for path in sorted(ROOT.rglob("*.py")):
        src_pkg = path.relative_to(ROOT).parts[0]
        if src_pkg not in PACKAGES:
            continue
        text = path.read_text()
        loc[src_pkg] += sum(1 for line in text.splitlines() if line.strip())
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ImportFrom) and node.module:
                dst = package_of(node.module)
                if dst and dst != src_pkg:
                    edges[src_pkg].add(dst)
                    counts[(src_pkg, dst)] += 1
    print("importer -> imported (number of import statements)")
    for src in PACKAGES:
        row = ", ".join(f"{d}({counts[(src, d)]})" for d in sorted(edges[src])) or "-"
        print(f"  {src:9s} -> {row}")
    print("\npackage   LOC  Ce(out) Ca(in) instability")
    for p in PACKAGES:
        ce = len(edges[p])
        ca = sum(1 for q in PACKAGES if p in edges[q])
        inst = ce / (ca + ce) if ca + ce else 0.0
        print(f"  {p:8s} {loc[p]:4d}  {ce:5d}  {ca:5d}   {inst:.2f}")
    violations = [f"{a} -> {b}: {why}" for (a, b), why in FORBIDDEN.items() if b in edges[a]]
    print("\nlayering violations:", violations or "none")


if __name__ == "__main__":
    main()
