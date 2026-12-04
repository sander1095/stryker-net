"""Aggregate bench.py results into an HTML report and a markdown summary."""
import html
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import bench  # noqa: E402

ROOT = Path(r"C:\projects\Personal\stryker-build-perf")
RUNS = ROOT / "results" / "runs"
PROJECT_INFO = {
    "polly": ("App-vNext/Polly", "786dfd36d4c6f1d5d431f1e79a48f274b5b7f6e6", "MTP runner, multi-targeted, project mode via --project/--test-project (cake.cs)",
              "CI mutation job: restore → Stryker (no prior build)"),
    "testably": ("Testably/Testably.Abstractions", "6fbaada25ccaf0bfb863302bf315a3964fda9453", "MTP runner, 2 multi-targeted test projects, TargetFrameworks inherited from Directory.Build.props. "
                 "SETUP-ONLY: every variant (baseline included) stops at MTP test discovery right after the initial build, because current Stryker treats "
                 "Tests/Helpers/Testably.Abstractions.TestHelpers (IsTestProject=false, MTP exe via Tests/Directory.Build.props) as a test project; "
                 "only analysis + initial build are compared and 'Stryker wall' covers just those phases",
                 "CI: Compile (Release, source projects only) → Stryker (Debug). The pre-built scenario is ADAPTED: test projects are pre-built in Debug, as a CI using --no-build would have to"),
    "htmxor": ("egil/Htmxor", "ed2f16d43336a570e211d958c98f5d221e98ecb2", "VSTest runner, configuration Release, net11.0. 2 runs per variant",
               "CI: restore → dotnet build Htmxor.sln -c Release → Stryker"),
}
VARIANT_ORDER = [("prebuilt", "baseline"), ("prebuilt", "patched"), ("prebuilt", "patched+no-build"), ("cold", "baseline"), ("cold", "patched")]
SCENARIO_TEXT = {"prebuilt": "Pre-built (restore → build → Stryker)", "cold": "Cold (restore → Stryker)"}
COLORS = {"analysis": "#6f42c1", "build": "#d73a49", "tests_and_mutation": "#2ea44f"}


def load():
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RUNS.glob("*/result.json"))]
    ok = [r for r in results if bench.is_valid(RUNS / r["run_id"] / "result.json")]
    return ok, [r for r in results if r not in ok]


def med(values):
    return statistics.median(values) if values else float("nan")


def summarize(results):
    groups = {}
    for r in results:
        groups.setdefault((r["project"], r["scenario"], r["variant"]), []).append(r)
    summary = {}
    for key, runs in groups.items():
        summary[key] = {
            "n": len(runs),
            "wall": [r["stryker_wall_s"] for r in runs],
            "wall_med": med([r["stryker_wall_s"] for r in runs]),
            "analysis": med([r["phases"]["analysis"] for r in runs]),
            "build": med([r["phases"]["build"] for r in runs]),
            "rest": 0.0 if bench.PROJECTS[key[0]].get("setup_only") else med([r["phases"]["tests_and_mutation"] for r in runs]),
            "setup": med([r["phases"]["analysis"] + r["phases"]["build"] for r in runs]),
            "prebuild": med([r["prebuild_s"] for r in runs]),
            "restore": med([r["restore_s"] for r in runs]),
            "job": med([r["restore_s"] + r["prebuild_s"] + r["stryker_wall_s"] for r in runs]),
            "rewritten": sum(any(v is True for v in r["intermediate_assemblies_rewritten"].values()) for r in runs),
            "evidence_known": sum(all(v is not None for v in r["intermediate_assemblies_rewritten"].values()) for r in runs),
            "counts": runs[0]["mutant_status_counts"],
        }
    return summary


def equivalence(results):
    """Compare every run's per-mutant statuses with the first baseline run of the same project."""
    out = {}
    for project in {r["project"] for r in results}:
        runs = [r for r in results if r["project"] == project and r["mutant_statuses"]]
        reference = next((r for r in sorted(runs, key=lambda r: r["run_id"]) if r["variant"] == "baseline"), None)
        if not reference:
            continue
        diffs = []
        for r in runs:
            d = {k: (reference["mutant_statuses"].get(k), v) for k, v in r["mutant_statuses"].items() if reference["mutant_statuses"].get(k) != v}
            missing = set(reference["mutant_statuses"]) - set(r["mutant_statuses"])
            if d or missing:
                diffs.append((r["run_id"], d, len(missing)))
        out[project] = (reference["run_id"], len(reference["mutant_statuses"]), len(runs), diffs)
    return out


def fmt(v):
    return f"{v:.1f}"


def markdown(summary):
    lines = ["| Project | Scenario | Variant | n | Stryker wall (median) | Analysis | Initial build | Tests + mutation | Δ Stryker vs baseline | CI job (restore+prebuild+Stryker) | Obj assemblies rebuilt |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for project in PROJECT_INFO:
        for scenario, variant in VARIANT_ORDER:
            s = summary.get((project, scenario, variant))
            if not s:
                continue
            base = summary.get((project, scenario, "baseline"))
            metric = "setup" if bench.PROJECTS[project].get("setup_only") else "wall_med"
            delta = "—" if variant == "baseline" or not base else f"{s[metric] - base[metric]:+.1f} s ({(s[metric] / base[metric] - 1) * 100:+.0f}%)" + (" (setup only)" if metric == "setup" else "")
            lines.append(f"| {PROJECT_INFO[project][0]} | {scenario} | {variant} | {s['n']} | {fmt(s['wall_med'])} s | {fmt(s['analysis'])} s | {fmt(s['build'])} s | "
                         f"{fmt(s['rest'])} s | {delta} | {fmt(s['job'])} s | {(str(s['rewritten']) + '/' + str(s['evidence_known'])) if s['evidence_known'] else 'n/a'} |")
    return "\n".join(lines)


def bar(s, scale):
    parts = [("analysis", s["analysis"]), ("build", s["build"]), ("tests_and_mutation", s["rest"])]
    segs = "".join(f'<div class="seg" title="{k}: {v:.1f}s" style="width:{v / scale * 100:.2f}%;background:{COLORS[k]}">{v:.1f}</div>' for k, v in parts if v > 0)
    return f'<div class="bar">{segs}</div>'


def report(summary, failures, eq):
    machine = json.loads((ROOT / "results" / "machine.json").read_text(encoding="utf-8"))
    sections = []
    for project, (name, sha, desc, ci) in PROJECT_INFO.items():
        rows = [(k, summary[(project, *k)]) for k in VARIANT_ORDER if (project, *k) in summary]
        if not rows:
            continue
        scale = max(s["analysis"] + s["build"] + s["rest"] for _, s in rows) * 1.05
        body = []
        for (scenario, variant), s in rows:
            base = summary.get((project, scenario, "baseline"))
            delta = "n/a (setup-only)" if bench.PROJECTS[project].get("setup_only") else ("" if variant == "baseline" or not base else f"{s['wall_med'] - base['wall_med']:+.1f} s ({(s['wall_med'] / base['wall_med'] - 1) * 100:+.0f}%)")
            setup_delta = "" if variant == "baseline" or not base else f"{s['setup'] - base['setup']:+.1f} s ({(s['setup'] / base['setup'] - 1) * 100:+.0f}%)"
            reps = ", ".join(f"{w:.1f}" for w in s["wall"])
            body.append(f"<tr><td>{html.escape(SCENARIO_TEXT[scenario])}</td><td><b>{variant}</b></td><td>{bar(s, scale)}</td>"
                        f"<td class=n>{s['wall_med']:.1f}</td><td class=n>{delta}</td><td class=n>{s['setup']:.1f}</td><td class=n>{setup_delta}</td>"
                        f"<td class=n>{s['prebuild']:.1f}</td><td class=n>{s['job']:.1f}</td><td class=n>{(str(s['rewritten']) + '/' + str(s['evidence_known'])) if s['evidence_known'] else 'n/a'}</td><td class=small>{reps}</td></tr>")
        ref, total, nruns, diffs = eq.get(project, (None, 0, 0, []))
        eq_text = ("n/a (setup-only project, no mutation report)" if bench.PROJECTS[project].get("setup_only") else
                   f"All {nruns} runs produced identical per-mutant statuses ({total} mutants) to {html.escape(ref or '')}." if not diffs else
                   "<br>".join(f"{html.escape(rid)}: {len(d)} status differences, {m} missing mutants: " +
                               html.escape(", ".join(f"{k}: {a}→{b}" for k, (a, b) in list(d.items())[:5])) for rid, d, m in diffs))
        sections.append(f"""
<h2>{html.escape(name)} <span class=small>@ <a href="https://github.com/{name}/tree/{sha}">{sha[:8]}</a></span></h2>
<p>{html.escape(desc)}. Real CI pattern: {html.escape(ci)}.</p>
<table><tr><th>Scenario</th><th>Variant</th><th>Stryker phases (median, s)</th><th>Stryker wall</th><th>Δ vs baseline</th><th>Setup (analysis+build)</th><th>Δ setup</th><th>Pre-build</th><th>CI job total</th><th>Obj rebuilt</th><th>Wall per rep</th></tr>
{''.join(body)}</table>
<p class=small>Result equivalence: {eq_text}</p>""")
    fail_html = "" if not failures else "<h2>Failed runs</h2><ul>" + "".join(f"<li>{html.escape(r['run_id'])} (exit {r['exit_code']})</li>" for r in failures) + "</ul>"
    legend = "".join(f'<span class="legend" style="background:{c}"></span>{k} ' for k, c in COLORS.items())
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Stryker.NET build/analysis benchmark</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:2em;max-width:1400px;color:#24292f}} table{{border-collapse:collapse;width:100%;margin-bottom:.5em}}
td,th{{border:1px solid #d0d7de;padding:4px 6px;font-size:13px;vertical-align:middle}} th{{background:#f6f8fa}} .n{{text-align:right;white-space:nowrap}}
.bar{{display:flex;width:420px;height:20px;background:#f6f8fa}} .seg{{color:#fff;font-size:11px;line-height:20px;text-align:center;overflow:hidden;white-space:nowrap}}
.small{{font-size:12px;color:#57606a}} .legend{{display:inline-block;width:12px;height:12px;margin:0 4px 0 12px;vertical-align:middle}} code{{background:#f6f8fa;padding:1px 4px}}</style></head><body>
<h1>Stryker.NET: build &amp; analysis overhead benchmark</h1>
<p>Compares <b>baseline</b> (stryker-net master <code>{machine['tools'].get('baseline', '?')[:8]}</code>), <b>patched</b> (analysis uses the <code>Compile</code> target so existing build output is kept,
commit <code>{machine['tools'].get('patched', '?')[:8]}</code>) and <b>patched+no-build</b> (additionally skips Stryker's initial build).</p>
<p>Each run: <code>dotnet build-server shutdown</code> → <code>git clean -xdf</code> → <code>dotnet restore</code> → [pre-build, scenario "pre-built" only] → Stryker. Variants are interleaved (seeded shuffle per repetition).
Phases come from Stryker's own debug log. "Obj rebuilt" = the test and/or source project's intermediate assembly in <code>obj/</code> was rewritten during the Stryker run (i.e. a recompilation happened).
Mutation scope is limited to one file per project; the analysis and build phases do not depend on the mutate scope.</p>
<p>{legend}</p>
<h2>Verification and caveats</h2>
<ul>
<li><b>Output deletion</b> (Polly, <code>test/Polly.Core.Tests</code>, already built): Buildalyzer default <code>Clean;Build</code> analysis deleted 452 of 584 files under <code>artifacts/</code>;
<code>Build</code> without <code>Clean</code> still deleted 444 of 587; the patched <code>Compile</code> analysis deleted 0.</li>
<li><b>Compiler inputs</b> captured by Stryker (<code>--diag</code> analysis dump: sources, references incl. aliases, full compiler command, key properties), baseline vs patched:
Polly 19/19 project/TFM combinations identical, Htmxor 5/6, Testably 22/27. All differences are <code>/resource:</code> arguments of <i>test</i> projects, which Stryker does not use.</li>
<li><b>Stryker integration tests</b>: 12/12 categories pass on the patched commit (pre-restored, so the new analysis path is exercised), including .NET Framework.</li>
<li><b>Htmxor</b>: one patched run had a 60 s slower test phase (369 s vs ~300 s, test-suite noise; 2 runs per variant), which inflates the patched wall median; compare its setup column instead.
Htmxor still recompiles <code>Htmxor</code> with the patched analysis because MinVer does not run in design-time builds, so the generated <code>AssemblyInformationalVersion</code> differs (<code>1.0.0</code> vs <code>1.0.0-beta.1.596+ed2f16d…</code>) and the real build regenerates <code>AssemblyInfo.cs</code>.</li>
<li><b>Testably</b> is setup-only: every variant stops at MTP discovery right after the initial build (pre-existing Stryker behaviour); its CI builds Release source projects only, so the pre-built scenario (Debug test projects) is adapted.</li>
<li>Mutation scope was reduced to one file per project; analysis and initial build do not depend on it.</li>
</ul>
{''.join(sections)}
{fail_html}
<h2>Machine</h2><pre>{html.escape(json.dumps(machine, indent=2))}</pre>
</body></html>"""


def main():
    results, failures = load()
    summary = summarize(results)
    eq = equivalence(results)
    (ROOT / "results" / "benchmark-report.html").write_text(report(summary, failures, eq), encoding="utf-8")
    md = markdown(summary)
    (ROOT / "results" / "summary.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    for project, (ref, total, nruns, diffs) in eq.items():
        print(f"{project}: reference={ref} mutants={total} runs={nruns} runs_with_differences={len(diffs)}")
        for rid, d, missing in diffs:
            print(f"   {rid}: {len(d)} diffs, {missing} missing: {list(d.items())[:5]}")
    for r in failures:
        print(f"FAILED: {r['run_id']} exit={r['exit_code']}")


if __name__ == "__main__":
    main()
