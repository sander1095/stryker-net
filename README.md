# Stryker.NET build/analysis benchmark

Harness and raw results behind two Stryker.NET issues:

- Project analysis deletes existing build output, so the initial build is
  always a full rebuild.
- Add a `no-build` option to reuse build output from an earlier CI step.

Prototype: branch
[`perf/analysis-compile-target-and-no-build`](https://github.com/sander1095/stryker-net/tree/perf/analysis-compile-target-and-no-build)
(baseline = `master` @ `9902949d`, patched = `b5346032`).

## Results

- [`results/benchmark-report.html`](results/benchmark-report.html): open it
  locally or through
  [htmlpreview](https://htmlpreview.github.io/?https://github.com/sander1095/stryker-net/blob/perf/build-benchmark-harness/results/benchmark-report.html).
- [`results/summary.md`](results/summary.md): the same numbers as a table.
- `results/runs/<project>__<scenario>__<variant>__<rep>/result.json`: one file
  per run (phase timings, restore/pre-build time, rebuild evidence, per-mutant
  statuses, exact Stryker arguments, workload fingerprint).
- `results/compiler-inputs/summary.json`: compiler inputs captured by Stryker
  (`--diag`), baseline vs patched, for Polly and Testably.Abstractions. Htmxor
  was compared with the same script: 5/6 project/framework combinations
  identical, the remaining one differs only in test-project `/resource:`
  arguments.
- `results/integration/summary-b5346032.txt`: Stryker's own integration test
  categories on the patched commit.
- `results/machine.json`: OS, CPU, SDKs and tool commits.

## Projects

| Project | Commit | Why |
|---|---|---|
| [App-vNext/Polly](https://github.com/App-vNext/Polly/tree/786dfd36d4c6f1d5d431f1e79a48f274b5b7f6e6) | `786dfd36` | MTP, multi-targeted; CI runs restore → Stryker in 5 jobs |
| [Testably/Testably.Abstractions](https://github.com/Testably/Testably.Abstractions/tree/6fbaada25ccaf0bfb863302bf315a3964fda9453) | `6fbaada2` | MTP, `TargetFrameworks` inherited from `Directory.Build.props`; CI compiles, then runs Stryker |
| [egil/Htmxor](https://github.com/egil/Htmxor/tree/ed2f16d43336a570e211d958c98f5d221e98ecb2) | `ed2f16d4` | VSTest, `Release`; CI builds the solution, then runs Stryker |

## Method

Each run: `dotnet build-server shutdown` → `git clean -xdf` → `dotnet restore`
→ the project's CI build (scenario `prebuilt` only) → Stryker with the
project's own configuration and `--log-to-file`. The mutate scope is reduced to
one file per project; analysis and initial build do not depend on it.
Variants run interleaved in a seeded random order. Phase timings come from
Stryker's debug log. A run only counts when it is valid for the current
workload (fingerprint of repository commit, commands, configuration and tool
commit).

## Reproduce

The scripts use absolute paths (`ROOT` in `harness/bench.py`). Clone the three
projects at the commits above into `<ROOT>/repos`, publish both Stryker
versions with `dotnet publish src/Stryker.CLI/Stryker.CLI -c Release -o
<ROOT>/tools/stryker-baseline` (and `stryker-patched`), write the commit SHA to
`COMMIT.txt` next to each, then:

```powershell
python harness/bench.py --projects polly testably --reps 3
python harness/bench.py --projects htmxor --reps 2
python harness/report.py
python harness/compare_inputs.py polly testably htmxor
```

`harness/probe` is a small Buildalyzer 9.0.0 console app used to measure what
an analysis deletes or changes in the build output for a given target list.
