"""Measure retrieval for known symbols in an existing CodeGraph index. No installation or indexing."""

import ast
import os
import json
from pathlib import Path
import re
import shutil
import subprocess

import tiktoken


ROOT = Path(__file__).resolve().parents[2]
CASES = [
    ("Codex/hooks/hook-state.js", "hasCodeGraph"),
    ("Codex/hooks/hook-state.js", "readStateStatus"),
    ("Codex/hooks/mode-policy.js", "resolveMode"),
    ("Codex/hooks/uxu-statusline.js", "statusSnapshot"),
    ("OpenClaw/scripts/install-profile.js", "inspectManagedBlock"),
    ("OpenClaw/scripts/install-profile.js", "installProfile"),
    ("OpenClaw/scripts/validate-profile.js", "validateProfile"),
    ("Codex/skills/stats/scripts/compare-usage.js", "summarize"),
    ("Codex/mcp/GPUBackfill/server.js", "validate"),
    ("Codex/mcp/GPUBackfill/worker.py", "_host_budget"),
    ("Codex/mcp/GPUBackfill/worker.py", "_plan_queue"),
    ("Codex/mcp/GPUBackfill/worker.py", "_estimated_gpu_mib"),
]


def body(source, name, python):
    lines = source.splitlines()
    if python:
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
        return node.lineno, node.end_lineno
    # Selected JS fixtures are top-level functions with an unindented closing brace.
    first = next(i for i, line in enumerate(lines, 1) if line.startswith("function " + name + "("))
    return first, lines.index("}", first) + 1


def measure():
    exe = shutil.which("codegraph")
    if not exe or not (ROOT / ".codegraph").is_dir():
        raise SystemExit("Requires CodeGraph and an existing index in this checkout.")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(ROOT / "work-products/tests/.tmp/task-cost-encoding")
    encoder = tiktoken.get_encoding("o200k_base")
    results = []
    for path, symbol in CASES:
        source = (ROOT / path).read_text(encoding="utf8")
        start, end = body(source, symbol, path.endswith(".py"))
        expected = {i: line for i, line in enumerate(source.splitlines(), 1) if start <= i <= end}
        for method, args in (
            ("explore", ["explore", path, symbol]),
            ("bounded", ["explore", "--max-files", "1", path, symbol]),
            ("node", ["node", symbol, "--file", path]),
        ):
            text = subprocess.check_output([exe, *args], cwd=ROOT, encoding="utf8", timeout=30)
            header = f"**`{path}`**"
            if method == "node":
                block = text.partition(f"**Location:** {path}:{start}\n")[2].split("\n**Location:**")[0]
            else:
                block = text.partition(header)[2].split("\n**`")[0]
            actual = {int(i): line for i, line in re.findall(r"^(\d+)\t(.*)$", block, re.M)}
            results.append(dict(symbol=symbol, method=method, tokens=len(encoder.encode_ordinary(text)),
                                complete=all(actual.get(i) == line for i, line in expected.items())))
    return results


if __name__ == "__main__":
    rows = measure()
    print(json.dumps(rows, indent=2))
    if any(not row["complete"] for row in rows if row["method"] in ("bounded", "node")):
        raise SystemExit("A scoped lookup missed current source. Check the index and CodeGraph version.")
