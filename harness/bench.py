"""Benchmark harness: baseline Stryker.NET vs. patched (Compile-target analysis) vs. patched + --no-build.

Every run starts from a CI-like clean state:
  build servers shut down -> git clean -xdf -> dotnet restore -> [pre-build] -> Stryker.
Runs are interleaved across variants (shuffled per repetition) so drift on the machine affects all variants equally.
Phase timings are parsed from Stryker's debug log file (--log-to-file), wall time is measured by this harness.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(r"C:\projects\Personal\stryker-build-perf")
REPOS = ROOT / "repos"
TOOLS = {"baseline": ROOT / "tools" / "stryker-baseline" / "Stryker.CLI.dll",
         "patched": ROOT / "tools" / "stryker-patched" / "Stryker.CLI.dll"}
RUNS = ROOT / "results" / "runs"

PROJECTS = {
    "polly": {
        "repo": REPOS / "Polly",
        "env": {"MinVerSkip": "true", "SKIP_POLLY_ANALYZERS": "true"},
        "restore": ["dotnet", "restore", "Polly.slnx"],
        # Same command Stryker issues for its initial build (see "Building project" log line).
        "prebuild": [["dotnet", "build", "test/Polly.Core.Tests/Polly.Core.Tests.csproj", "-c", "Debug", "--no-restore"]],
        "cwd": "test/Polly.Core.Tests",
        # Mirrors cake.cs RunMutationTests (minus --break-at / dashboard), mutate scope reduced to one file.
        "args": ["--project", "Polly.Core.csproj", "--test-project", "Polly.Core.Tests.csproj",
                 "--config-file", "../../eng/stryker-config.json", "--mutate", "**/Retry/RetryHelper.cs"],
        "evidence": ["artifacts/obj/Polly.Core.Tests/debug_net10.0/Polly.Core.Tests.dll",
                     "artifacts/obj/Polly.Core/debug_net10.0/Polly.Core.dll"],
    },
    "testably": {
        "repo": REPOS / "Testably.Abstractions",
        "env": {},
        "restore": ["dotnet", "restore", "Testably.Abstractions.slnx"],
        "prebuild": [["dotnet", "build", "Tests/Testably.Abstractions.Testing.Tests/Testably.Abstractions.Testing.Tests.csproj", "-c", "Debug", "--no-restore"],
                     ["dotnet", "build", "Tests/Testably.Abstractions.Tests/Testably.Abstractions.Tests.csproj", "-c", "Debug", "--no-restore"]],
        # Pipeline runs from the repo root with Stryker 5.0.0; current Stryker auto-detects the .slnx there and rejects
        # test-projects in solution context, so run from the first test project directory instead (same config).
        "cwd": "Tests/Testably.Abstractions.Testing.Tests",
        # Config generated exactly like Pipeline/Build.MutationTests.cs (main branch: since disabled).
        "args": ["--config-file", str(ROOT / "harness" / "testably-stryker-config.json"), "--test-runner", "mtp",
                 "--mutate", "**/Testably.Abstractions.Testing/Helpers/FileModeHelper.cs"],
        "evidence": ["Tests/Testably.Abstractions.Testing.Tests/obj/Debug/net10.0/Testably.Abstractions.Testing.Tests.dll",
                     "Source/Testably.Abstractions.Testing/obj/Debug/net10.0/Testably.Abstractions.Testing.dll"],
        # Current Stryker (baseline and patched alike) stops at MTP test discovery after the initial build because it
        # classifies Tests/Helpers/Testably.Abstractions.TestHelpers (IsTestProject=false, but an MTP exe through
        # Tests/Directory.Build.props) as a test project. Analysis and initial build are complete before that point.
        "setup_only": True,
    },
    "htmxor": {
        "repo": REPOS / "Htmxor",
        "env": {},
        "restore": ["dotnet", "restore", "Htmxor.sln"],
        # Exact CommonPreparation step of eng/Htmxor.Quality/QualityPlan.cs.
        "prebuild": [["dotnet", "build", "Htmxor.sln", "--configuration", "Release", "--no-restore"]],
        "cwd": "test/Htmxor.Tests",
        "args": ["--config-file", "../../stryker-config.json", "--mutate", "**/Http/HtmxRequestMarkerClassifier.cs"],
        "evidence": ["test/Htmxor.Tests/obj/Release/net11.0/Htmxor.Tests.dll",
                     "src/Htmxor/obj/Release/net11.0/Htmxor.dll"],
        # Htmxor's CI always builds before Stryker; each run takes ~6 min (concurrency 1, ~1338 VSTest tests).
        "scenarios": ["prebuilt"],
    },
}

VARIANTS = {
    # scenario "prebuilt": CI job already ran restore + build (the build Stryker would do).
    ("prebuilt", "baseline"): ("baseline", []),
    ("prebuilt", "patched"): ("patched", []),
    ("prebuilt", "patched+no-build"): ("patched", ["--no-build"]),
    # scenario "cold": CI job runs restore then Stryker (like Polly's mutation-tests workflow).
    ("cold", "baseline"): ("baseline", []),
    ("cold", "patched"): ("patched", []),
}

COMMON_ARGS = ["--skip-version-check", "--log-to-file", "-r", "json", "-r", "cleartext"]


def run(cmd, cwd, env, log):
    start = time.perf_counter()
    with open(log, "a", encoding="utf-8") as out:
        out.write(f"\n$ {' '.join(map(str, cmd))}  (cwd={cwd})\n")
        out.flush()
        code = subprocess.call(cmd, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
    return code, time.perf_counter() - start


def mtimes(repo, files):
    return {f: (repo / f).stat().st_mtime_ns if (repo / f).exists() else None for f in files}


TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)")


def parse_phases(log_dir):
    logs = sorted(log_dir.glob("log-*.txt"))
    if not logs:
        return None
    marks = {}
    counts = {"builds_started": 0, "builds_succeeded": 0, "skipped_build": False, "no_build_output_missing": False, "expected_discovery_failure": False}
    for line in logs[-1].read_text(encoding="utf-8", errors="replace").splitlines():
        if "Failed to start test server for" in line:
            counts["expected_discovery_failure"] = True
        if "no-build option is set but" in line:
            counts["no_build_output_missing"] = True
        m = TS.match(line)
        if not m:
            continue
        t = dt.datetime.fromisoformat(m.group(1)[:26])
        if "[INF] Building project " in line:
            counts["builds_started"] += 1
        if "Analysis starting." in line:
            marks["analysis_start"] = t
        elif "Analysis complete." in line:
            marks["analysis_end"] = t
        elif "Initial build successful" in line or "Skipping initial build" in line:
            marks["build_end"] = t
            if "successful" in line:
                counts["builds_succeeded"] += 1
            else:
                counts["skipped_build"] = True
        elif "[INF] Time Elapsed" in line:
            marks["end"] = t
    if not {"analysis_start", "analysis_end", "end"} <= marks.keys():
        return None
    build_end = marks.get("build_end", marks["analysis_end"])
    return {"analysis": (marks["analysis_end"] - marks["analysis_start"]).total_seconds(),
            "build": (build_end - marks["analysis_end"]).total_seconds(),
            "tests_and_mutation": (marks["end"] - build_end).total_seconds(),
            "build_end_found": "build_end" in marks, **counts}


def mutant_statuses(report):
    if not report.exists():
        return None
    data = json.loads(report.read_text(encoding="utf-8"))
    statuses = {}
    for path, f in data["files"].items():
        for m in f["mutants"]:
            loc = m["location"]["start"]
            statuses[f"{Path(path).name}:{loc['line']}:{loc['column']}:{m['mutatorName']}:{m.get('replacement', '')}"] = m["status"]
    return statuses


def tool_commit(tool):
    commit_file = TOOLS[tool].parent / "COMMIT.txt"
    return commit_file.read_text().strip() if commit_file.exists() else "?"


HARNESS_VERSION = 3  # bump when measurement or parsing logic changes


def workload_fingerprint(project, scenario, variant):
    """Identifies everything that defines a measurement, so results of a changed workload are never mixed."""
    cfg = PROJECTS[project]
    tool, extra = VARIANTS[(scenario, variant)]
    config_files = [cfg["args"][i + 1] for i, a in enumerate(cfg["args"]) if a == "--config-file"]
    config_contents = [((cfg["repo"] / cfg["cwd"]) / f).read_text(encoding="utf-8") for f in config_files]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cfg["repo"], capture_output=True, text=True).stdout.strip()
    payload = json.dumps({"v": HARNESS_VERSION, "head": head, "restore": cfg["restore"], "prebuild": cfg["prebuild"] if scenario == "prebuilt" else [],
                          "args": cfg["args"], "common": COMMON_ARGS, "extra": extra, "cwd": cfg["cwd"], "env": cfg["env"],
                          "configs": config_contents, "tool": tool_commit(tool)}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def is_valid(result_file):
    """A run counts only if it measured the current workload and completed the phases being compared."""
    if not result_file.exists():
        return False
    r = json.loads(result_file.read_text(encoding="utf-8"))
    if r.get("fingerprint") != workload_fingerprint(r["project"], r["scenario"], r["variant"]) or not r["phases"]:
        return False
    p = r["phases"]
    if PROJECTS[r["project"]].get("setup_only"):
        # Every initial build must have completed (or been skipped), and the only accepted failure is the known
        # test discovery failure that happens after setup.
        setup_complete = (p["skipped_build"] and p["builds_started"] == 0) or (p["builds_started"] > 0 and p["builds_started"] == p["builds_succeeded"])
        return setup_complete and not p["no_build_output_missing"] and (r["exit_code"] == 0 or p["expected_discovery_failure"])
    return r["exit_code"] == 0 and bool(r["mutant_statuses"])


def one_run(project, scenario, variant, rep):
    cfg = PROJECTS[project]
    repo = cfg["repo"]
    run_id = f"{project}__{scenario}__{variant}__{rep}"
    out_dir = RUNS / run_id
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / "harness.log"
    env = {**os.environ, **cfg["env"], "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}
    tool, extra = VARIANTS[(scenario, variant)]

    subprocess.call(["dotnet", "build-server", "shutdown"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    subprocess.check_call(["git", "clean", "-xdfq"], cwd=repo)
    code, restore_s = run(cfg["restore"], repo, env, log)
    assert code == 0, f"restore failed for {run_id}"
    prebuild_s = 0.0
    if scenario == "prebuilt":
        for cmd in cfg["prebuild"]:
            code, secs = run(cmd, repo, env, log)
            assert code == 0, f"prebuild failed for {run_id}"
            prebuild_s += secs
    before = mtimes(repo, cfg["evidence"])
    if scenario == "prebuilt":
        missing = [f for f, m in before.items() if m is None]
        assert not missing, f"pre-build did not produce expected intermediate assemblies: {missing}"
    stryker_out = out_dir / "stryker"
    cmd = ["dotnet", str(TOOLS[tool]), *cfg["args"], *COMMON_ARGS, "-O", str(stryker_out), *extra]
    code, stryker_s = run(cmd, repo / cfg["cwd"], env, out_dir / "stryker-console.log")
    after = mtimes(repo, cfg["evidence"])
    statuses = mutant_statuses(stryker_out / "reports" / "mutation-report.json")
    result = {
        "run_id": run_id, "project": project, "scenario": scenario, "variant": variant, "rep": rep,
        "exit_code": code, "restore_s": restore_s, "prebuild_s": prebuild_s, "stryker_wall_s": stryker_s,
        "phases": parse_phases(stryker_out / "logs"),
        # None = unknown (no output before the run, i.e. scenario "cold"); never reported as "not rebuilt".
        "intermediate_assemblies_rewritten": {f: (None if before[f] is None or after[f] is None else before[f] != after[f]) for f in cfg["evidence"]},
        "tool": tool, "tool_commit": tool_commit(tool), "stryker_args": cmd[2:],
        "fingerprint": workload_fingerprint(project, scenario, variant),
        "mutant_status_counts": None if statuses is None else {s: list(statuses.values()).count(s) for s in sorted(set(statuses.values()))},
        "mutant_statuses": statuses,
        "finished_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    result["valid"] = is_valid(out_dir / "result.json")
    (out_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    phases = result["phases"] or {}
    print(f"{run_id:<45} valid={result['valid']} exit={code} wall={stryker_s:6.1f}s analysis={phases.get('analysis', float('nan')):5.1f}s "
          f"build={phases.get('build', float('nan')):5.1f}s rest={phases.get('tests_and_mutation', float('nan')):6.1f}s "
          f"prebuild={prebuild_s:5.1f}s counts={result['mutant_status_counts']}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--projects", nargs="+", default=list(PROJECTS))
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--scenarios", nargs="+", default=["prebuilt", "cold"])
    parser.add_argument("--seed", type=int, default=20261204)
    args = parser.parse_args()
    RUNS.mkdir(parents=True, exist_ok=True)
    (ROOT / "results" / "machine.json").write_text(json.dumps({
        "os": platform.platform(), "processor": platform.processor(), "cpu_count": os.cpu_count(),
        "dotnet_sdks": subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True).stdout.splitlines(),
        "tools": {k: (v.parent / "COMMIT.txt").read_text().strip() if (v.parent / "COMMIT.txt").exists() else "?" for k, v in TOOLS.items()},
    }, indent=2), encoding="utf-8")
    rng = random.Random(args.seed)
    for project in args.projects:
        for rep in range(1, args.reps + 1):
            combos = [k for k in VARIANTS if k[0] in args.scenarios and k[0] in PROJECTS[project].get("scenarios", ["prebuilt", "cold"])]
            rng.shuffle(combos)
            for scenario, variant in combos:
                if is_valid(RUNS / f"{project}__{scenario}__{variant}__{rep}" / "result.json"):
                    continue
                one_run(project, scenario, variant, rep)


if __name__ == "__main__":
    main()

