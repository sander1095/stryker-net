"""Compare the compiler inputs captured by baseline (Clean;Build analysis) and patched (Compile analysis) Stryker.

Runs each tool once per project with --diag from the CI-like "prebuilt" state, then diffs the
"**** Buildalyzer result ****" dumps (source files, references incl. aliases, compiler command, key properties)
per project and target framework. Also smoke-tests patched --no-build.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import bench  # noqa: E402

OUT = bench.ROOT / "results" / "compiler-inputs"
TS = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+[+-]\d\d:\d\d\s+(\[\w+\]\s+)?")


def run_variant(project, tool, extra, label):
    cfg = bench.PROJECTS[project]
    repo = cfg["repo"]
    out_dir = OUT / f"{project}__{label}"
    env = {**bench.os.environ, **cfg["env"]}
    subprocess.call(["dotnet", "build-server", "shutdown"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.check_call(["git", "clean", "-xdfq"], cwd=repo)
    log = out_dir / "harness.log"
    if out_dir.exists():
        bench.shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    assert bench.run(cfg["restore"], repo, env, log)[0] == 0
    for cmd in cfg["prebuild"]:
        assert bench.run(cmd, repo, env, log)[0] == 0
    cmd = ["dotnet", str(bench.TOOLS[tool]), *cfg["args"], *bench.COMMON_ARGS, "--diag", "-O", str(out_dir / "stryker"), *extra]
    code, secs = bench.run(cmd, repo / cfg["cwd"], env, out_dir / "stryker-console.log")
    statuses = bench.mutant_statuses(out_dir / "stryker" / "reports" / "mutation-report.json")
    return code, secs, statuses, out_dir / "stryker" / "logs"


def parse_dumps(log_dir):
    """Return {(project file, tfm): {"sources", "references", "command", "properties"}} from the last dump per key."""
    text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(log_dir.glob("log-*.txt")))
    results = {}
    for block in text.split("**** Buildalyzer result ****")[1:]:
        block = block.split("**** End Buildalyzer result ****")[0]
        lines = [TS.sub("", l) for l in block.splitlines()]
        project = next((l[len("Project: "):].strip() for l in lines if l.startswith("Project: ")), "?")
        current = None
        for line in lines:
            if line.startswith("TargetFramework: "):
                current = {"sources": set(), "references": set(), "command": set(), "properties": {}}
                results[(Path(project).name, line[len("TargetFramework: "):].strip())] = current
            elif current is None:
                continue
            elif line.startswith("Property "):
                k, _, v = line[len("Property "):].partition("=")
                current["properties"][k] = v
            elif " source files: " in line:
                current["sources"] = set(line.split(" source files: ", 1)[1].split(","))
            elif line.startswith("References: "):
                current["references"].add(line[len("References: "):].strip())
            elif line.startswith("Compiler command: "):
                current["command"] = set(line[len("Compiler command: "):].split())
    return results


def diff(base, patched):
    report = []
    for key in sorted(set(base) | set(patched)):
        if key not in patched:
            report.append({"key": key, "only_in": "baseline"})
            continue
        if key not in base:
            report.append({"key": key, "only_in": "patched"})
            continue
        b, p = base[key], patched[key]
        entry = {"key": key, "sources": len(b["sources"]), "references": len(b["references"]), "command_args": len(b["command"])}
        for field in ("sources", "references", "command"):
            missing, extra = sorted(b[field] - p[field]), sorted(p[field] - b[field])
            if missing or extra:
                entry[f"{field}_missing_in_patched"] = missing[:10]
                entry[f"{field}_extra_in_patched"] = extra[:10]
        prop_diffs = {k: (b["properties"].get(k), p["properties"].get(k)) for k in set(b["properties"]) | set(p["properties"])
                      if b["properties"].get(k) != p["properties"].get(k)}
        if prop_diffs:
            entry["property_differences"] = prop_diffs
        report.append(entry)
    return report


def main():
    if sys.argv[1:2] == ["--diff-only"]:
        for project in sys.argv[2:]:
            d = diff(parse_dumps(OUT / f"{project}__baseline" / "stryker" / "logs"), parse_dumps(OUT / f"{project}__patched" / "stryker" / "logs"))
            for e in d:
                if set(e) - {"key", "sources", "references", "command_args"}:
                    other = {k: v for k, v in e.items() if not k.endswith("_in_patched") or not k.startswith("command_")}
                    cmd = {k: [x for x in v if not x.startswith("/resource:")] for k, v in e.items() if k.startswith("command_") and k.endswith("_in_patched")}
                    print(project, json.dumps(other, default=list), "non-resource command diffs:", json.dumps(cmd))
                else:
                    print(project, e["key"], "identical")
        return
    projects = sys.argv[1:] or list(bench.PROJECTS)
    summary_file = OUT / "summary.json"
    summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.exists() else {}
    for project in projects:
        base = run_variant(project, "baseline", [], "baseline")
        patched = run_variant(project, "patched", [], "patched")
        nobuild = run_variant(project, "patched", ["--no-build"], "patched-no-build")
        d = diff(parse_dumps(base[3]), parse_dumps(patched[3]))
        same = lambda a, b: a is not None and a == b
        summary[project] = {
            "exit_codes": {"baseline": base[0], "patched": patched[0], "patched+no-build": nobuild[0]},
            "wall_s": {"baseline": round(base[1], 1), "patched": round(patched[1], 1), "patched+no-build": round(nobuild[1], 1)},
            "mutants": len(base[2] or {}),
            "statuses_equal_patched": same(base[2], patched[2]),
            "statuses_equal_no_build": same(base[2], nobuild[2]),
            "compiler_input_diff": d,
        }
        clean = all(set(e) <= {"key", "sources", "references", "command_args"} for e in d if "only_in" not in e)
        print(f"{project}: exit={summary[project]['exit_codes']} wall={summary[project]['wall_s']} mutants={summary[project]['mutants']} "
              f"statuses_equal(patched)={summary[project]['statuses_equal_patched']} statuses_equal(no-build)={summary[project]['statuses_equal_no_build']} "
              f"keys={len(d)} identical_inputs={clean} only_in={[(e['key'], e['only_in']) for e in d if 'only_in' in e]}", flush=True)
        for e in d:
            if set(e) - {"key", "sources", "references", "command_args", "only_in"}:
                print("   DIFF", json.dumps(e, default=list)[:1500])
    summary_file.write_text(json.dumps(summary, indent=2, default=lambda o: sorted(o) if isinstance(o, set) else str(o)), encoding="utf-8")


if __name__ == "__main__":
    main()
