using Buildalyzer;
using Buildalyzer.Environment;
// args: project targets watchDir [tfms]
var project = Path.GetFullPath(args[0]);
var targets = args[1].Split(';');
var watch = Path.GetFullPath(args[2]);
var tfms = args.Length > 3 ? args[3].Split(';') : null;
Dictionary<string, DateTime> Snap() => Directory.GetFiles(watch, "*", SearchOption.AllDirectories)
    .Where(f => f.EndsWith(".dll") || f.EndsWith(".exe") || f.EndsWith(".json") || f.EndsWith(".pdb"))
    .ToDictionary(f => f, File.GetLastWriteTimeUtc);
var before = Snap();
var analyzer = new AnalyzerManager().GetProject(project);
var env = new EnvironmentOptions { Restore = false };
env.TargetsToBuild.Clear(); foreach (var t in targets) env.TargetsToBuild.Add(t);
if (!targets.Contains("Clean")) env.GlobalProperties["NonExistentFile"] = Path.Combine("__NonExistentSubDir__", "__NonExistentFile__");
env.GlobalProperties["Configuration"] = Environment.GetEnvironmentVariable("CONFIG") ?? "Debug";
if (Environment.GetEnvironmentVariable("CT_TARGETS") is { Length: > 0 } ct) env.GlobalProperties["CustomAfterMicrosoftCommonCrossTargetingTargets"] = ct;
var sw = System.Diagnostics.Stopwatch.StartNew();
var results = tfms is null ? analyzer.Build(env) : analyzer.Build(tfms, env);
Console.WriteLine($"targets={args[1]} elapsed={sw.ElapsedMilliseconds}ms overall={results.OverallSuccess}");
foreach (var r in results)
    Console.WriteLine($"  TFM='{r.TargetFramework}' ok={r.Succeeded} src={r.SourceFiles.Length} refs={r.References.Length} analyzers={r.AnalyzerReferences.Length} TFs='{r.GetProperty("TargetFrameworks")}'");
var after = Snap();
var deleted = before.Keys.Where(k => !after.ContainsKey(k)).ToList();
var modified = before.Keys.Where(k => after.ContainsKey(k) && after[k] != before[k]).ToList();
Console.WriteLine($"  watched={before.Count} deleted={deleted.Count} modified={modified.Count}");
foreach (var f in deleted.Concat(modified).Take(8)) Console.WriteLine($"    {(deleted.Contains(f) ? "DEL" : "MOD")} {Path.GetRelativePath(watch, f)}");


