"""Run the lookup smoke test or --definitions to compare raw and scoped CLI output on a clean clone."""

import ast
import os
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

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


def tools():
    exe = shutil.which("codegraph")
    if not exe or not (ROOT / ".codegraph").is_dir():
        raise SystemExit("Requires CodeGraph and an existing index in this checkout.")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(ROOT / "work-products/tests/.tmp/task-cost-encoding")
    return exe, tiktoken.get_encoding("o200k_base")


def definitions():
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "Codex", "OpenClaw", "scripts"],
        cwd=ROOT, encoding="utf8",
    )
    for path in files.split("\0"):
        if not path.endswith((".js", ".py")):
            continue
        source = (ROOT / path).read_text(encoding="utf8")
        if path.endswith(".py"):
            for node in ast.parse(source).body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield path, node.name, node.lineno, node.end_lineno
        else:
            # A closing brace in a template literal does not end the function.
            lines = source.splitlines()
            for start, line in enumerate(lines, 1):
                match = re.match(r"^(?:async )?function ([\w$]+)\(", line)
                if match:
                    end = start
                    while True:
                        end = lines.index("}", end) + 1
                        check = subprocess.run(["node", "--check"], input="\n".join(lines[start - 1:end]),
                                               encoding="utf8", capture_output=True, timeout=10)
                        if not check.returncode:
                            break
                    yield path, match[1], start, end


def compare_definition(exe, encoder, case):
    path, symbol, start, end = case
    script = ROOT / "Codex/skills/using-uxucode/scripts/one-definition.js"
    raw = subprocess.check_output([exe, "node", symbol, "--file", path], cwd=ROOT, timeout=30)
    output = subprocess.check_output(["node", str(script), symbol, path], input=raw, cwd=ROOT, timeout=10)
    before, after = (data.decode("utf8").replace("\r\n", "\n") for data in (raw, output))
    source = (ROOT / path).read_text(encoding="utf8").splitlines()
    target = f"**Location:** {path}:{start}\n"
    block = after.partition(target)[2].split("\n---\n")[0]
    found = {int(n): line for n, line in re.findall(r"^(\d+)\t(.*)$", block, re.M)}
    missing = [i for i in range(start, end + 1) if found.get(i) != source[i - 1]]
    old, new = (len(encoder.encode_ordinary(text)) for text in (before, after))
    if new > old:
        raise ValueError(f"Output grew for {case}")
    if output != raw:
        blocks = before.partition("\n\n")[2].split("\n\n---\n\n")
        matches = [part.rstrip("\n") for part in blocks if target in part]
        if missing or len(matches) != 1 or after.partition("\n\n")[2] != matches[0] + "\n":
            raise ValueError(f"Lost source or call evidence for {case}")
    return dict(file=path, symbol=symbol, original=old, filtered=new,
                multiple=len(re.findall(r"^\*\*Location:\*\* ", before, re.M)) > 1,
                changed=raw != output, missingLines=len(missing))


def measure_definitions():
    exe, encoder = tools()
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda case: compare_definition(exe, encoder, case), definitions()))
    repeated = [r for r in rows if r["multiple"]]
    return dict(version=subprocess.check_output([exe, "--version"], encoding="utf8").strip(),
                encoding=encoder.name, rows=rows, total=len(rows), changed=sum(r["changed"] for r in rows),
                complete=sum(not r["missingLines"] for r in rows),
                multiple=len(repeated), multipleOriginal=sum(r["original"] for r in repeated),
                multipleFiltered=sum(r["filtered"] for r in repeated),
                original=sum(r["original"] for r in rows), filtered=sum(r["filtered"] for r in rows))


def measure():
    exe, encoder = tools()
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
    if sys.argv[1:] == ["--definitions"]:
        print(json.dumps(measure_definitions(), indent=2))
        raise SystemExit(0)
    if sys.argv[1:]:
        raise SystemExit("Usage: measure-codegraph.py [--definitions]")
    rows = measure()
    print(json.dumps(rows, indent=2))
    if any(not row["complete"] for row in rows if row["method"] in ("bounded", "node")):
        raise SystemExit("A scoped lookup missed current source. Check the index and CodeGraph version.")
