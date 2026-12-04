using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Buildalyzer;
using Buildalyzer.Environment;
using Microsoft.Extensions.Logging;
using Stryker.Utilities.Buildalyzer;

namespace Stryker.Core.Initialisation;

/// <summary>
/// Encapsulates the context of a project analysis, including the project analyzer, the last analysis results
///  for said project. It also provides reference discovery methods
/// </summary>
public class ProjectSimulatedBuildWrapper
{
    private readonly IProjectAnalyzer _analyzer;
    private readonly ProjectsTracker _projectsTracker;
    private readonly string _msBuildPath;
    private readonly string _configuration;
    private readonly string _platform;
    private readonly string? _framework;
    private readonly ILogger _logger;
    private readonly StringWriter _buildLogger;
    private string[] _targetFrameworks=[];
    private const string solutiondir = "SolutionDir";
    private const string NonExistentFileProperty = "NonExistentFile";
    private static readonly string CrossTargetingCompileTargets =
        Path.Combine(AppContext.BaseDirectory, "Initialisation", "Stryker.CrossTargeting.targets");

    public ProjectSimulatedBuildWrapper(IBuildalyzerProvider buildalyzerProvider,
        string projectFile,
        string msBuildPath,
        string? solutionDir,
        (string configuration, string platform, string framework) target,
        ILogger logger,
        ProjectsTracker projectsTracker)
    {
        _buildLogger = new StringWriter();
        var manager = buildalyzerProvider.Provide(new AnalyzerManagerOptions{LogWriter = TextWriter.Synchronized(_buildLogger)});
        var analyzer = manager.GetProject(projectFile);

        _analyzer = analyzer;
        ProjectFileName = projectFile;
        _projectsTracker = projectsTracker;
        _msBuildPath = msBuildPath;
        _configuration = target.configuration;
        _platform = target.platform;
        _framework = target.framework;
        _logger = logger;
        if (string.IsNullOrEmpty(solutionDir))
        {
            analyzer.RemoveGlobalProperty(solutiondir);
        }
        else
        {
            analyzer.SetGlobalProperty(solutiondir, solutionDir);
        }
    }

    public IAnalyzerResults AnalyzerLastResults { get; private set; } = new AnalyzerResults();

    public string LastBuildLog => _buildLogger.ToString();

    public string ProjectFileName { get; }

    public IAnalyzerResults Analyze(bool withRestore = false, bool forceFramework = false)
    {
        if (forceFramework && string.IsNullOrEmpty(_framework))
        {
            throw new InvalidOperationException("Cannot force framework when no framework is specified in options.");
        }

        if (withRestore && AnalyzerLastResults.Any(ar => ar.TargetsDesktop()))
        {
            _projectsTracker.RestoreSolution(AnalyzerLastResults);
            withRestore = false;
        }
        var useLegacyTargets = withRestore || forceFramework;
        AnalyzerLastResults = RunAnalysis(withRestore, forceFramework, useLegacyTargets);
        if (!useLegacyTargets && !IsCompleteCompileAnalysis(AnalyzerLastResults))
        {
            _logger.LogDebug("Analysis of {ProjectFilePath} using the Compile target was incomplete, retrying with the Clean;Build targets.", ProjectFileName);
            AnalyzerLastResults = RunAnalysis(withRestore, forceFramework, useLegacyTargets: true);
        }

        InitializeTargetFrameworks();
        return AnalyzerLastResults;
    }

    /// <summary>
    /// A design-time Compile reports success on a project that has not been restored, silently dropping its
    /// package references. Clean;Build fails instead, which triggers the existing retry-with-restore logic.
    /// </summary>
    private static bool IsCompleteCompileAnalysis(IAnalyzerResults results) =>
        results.Any(result => result.Succeeded) && results.All(result =>
        {
            var assetsFile = result.GetProperty("ProjectAssetsFile");
            return string.IsNullOrEmpty(assetsFile) || File.Exists(assetsFile);
        });

    private IAnalyzerResults RunAnalysis(bool withRestore, bool forceFramework, bool useLegacyTargets)
    {
        _buildLogger.GetStringBuilder().Clear();
        var env = new EnvironmentOptions
        {
            Restore = withRestore
        };
        if (!useLegacyTargets)
        {
            // Buildalyzer's default Clean;Build targets delete the existing build output, which forces
            // the initial build to recompile everything. Compile is all the analysis needs (it is what
            // Visual Studio design-time builds and MSBuildWorkspace use). NonExistentFile makes
            // CoreCompile always out of date so Csc still reports its command line on up-to-date projects.
            env.TargetsToBuild.Clear();
            env.TargetsToBuild.Add("Compile");
            env.GlobalProperties[NonExistentFileProperty] = Path.Combine("__NonExistentSubDir__", "__NonExistentFile__");
            if (File.Exists(CrossTargetingCompileTargets))
            {
                // Lets the outer build of a multi-targeted project dispatch Compile to its inner builds in one process.
                env.GlobalProperties["CustomAfterMicrosoftCommonCrossTargetingTargets"] = CrossTargetingCompileTargets;
            }
        }
        if (!string.IsNullOrEmpty(_msBuildPath))
        {
            // we need to forward this path to buildalyzer
            env.EnvironmentVariables[EnvironmentVariables.MSBUILD_EXE_PATH] = _msBuildPath;
        }
        if (!string.IsNullOrEmpty(_configuration))
        {
            env.GlobalProperties["Configuration"] = _configuration;
        }
        if (!string.IsNullOrEmpty(_platform))
        {
            env.GlobalProperties["Platform"] = _platform;
        }

        if (forceFramework)
        {
            return _analyzer.Build(_framework, env);
        }
        if (useLegacyTargets)
        {
            return _analyzer.Build(env);
        }

        var results = _analyzer.Build(env);
        if (results.Any(result => result.Succeeded))
        {
            return results;
        }
        // Safety net when the cross-targeting dispatch is unavailable: the outer build of a multi-targeted project
        // then has no Compile target and fails, but still reports the evaluated TargetFrameworks (including values
        // inherited from Directory.Build.props or set conditionally), used to schedule one inner build per framework.
        var evaluatedTargetFrameworks = results.Select(result => result.GetProperty("TargetFrameworks"))
            .FirstOrDefault(value => !string.IsNullOrWhiteSpace(value))?
            .Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries) ?? [];
        return evaluatedTargetFrameworks.Length > 0 ? _analyzer.Build(evaluatedTargetFrameworks, env) : results;
    }

    private void InitializeTargetFrameworks()
    {
        var projectFileTargetFrameworks = _analyzer.ProjectFile.TargetFrameworks;
        if (projectFileTargetFrameworks.Length > 0)
        {
            _logger.LogDebug("Project {ProjectFilePath} supported frameworks: {FrameworkList}.", ProjectFileName, string.Join(',', projectFileTargetFrameworks));
        }
        else
        {
            if (!string.IsNullOrEmpty(_framework))
            {
                projectFileTargetFrameworks=[_framework];
                _logger.LogWarning("Failed to identify target frameworks for project {ProjectFilePath}. Assuming selected framework ({Framework}) is present.", ProjectFileName, _framework);
            }
            else
            {
                projectFileTargetFrameworks = AnalyzerLastResults.Select(br => br.TargetFramework).ToArray();
                _logger.LogWarning("Failed to identify target frameworks for project {ProjectFilePath}. Using analysis results: {Frameworks}", ProjectFileName, string.Join(',', projectFileTargetFrameworks));
            }
        }

        _targetFrameworks = projectFileTargetFrameworks;
    }

    public bool IsNetFramework => _analyzer.ProjectFile.RequiresNetFramework;

    public IEnumerable<string> FailedFrameworks => _targetFrameworks?.Where(tf =>
        !AnalyzerLastResults.Any( ar => ar.TargetFramework == tf && ar.IsValid())) ?? [];

    public bool IsTest => AnalyzerLastResults.IsTestProject();

    public bool HasValidResults() => AnalyzerLastResults.IsValidFor(_targetFrameworks);

    public bool IsTestProject() => AnalyzerLastResults.IsTestProject();

    public bool BuildsAnAssembly() => AnalyzerLastResults.Any(p => p.BuildsAnAssembly());

    public IEnumerable<string> GetProjectReferences() => AnalyzerLastResults.SelectMany(r => r.ProjectReferences).Distinct();

    private static readonly HashSet<string> ImportantProperties =
        ["Configuration", "Platform", "AssemblyName", "Configurations", "TargetPath", "OS", "SolutionDir", "TargetFramework",
            "TargetFrameworks", "OutputPath", "OutputType"];

    public void LogAnalyzerResult()
    {
        var log = new StringBuilder();
        try
        {
            log.AppendLine("**** Buildalyzer result ****");
            log.AppendLine($"Project: {ProjectFileName}");
            if (AnalyzerLastResults.Count == 0)
            {
                _logger.LogTrace("No analyzer results to log. This indicates an early failure in analysis, check build log for details.");
                return;
            }
            // dump all properties as it can help diagnosing build issues for user project.
            foreach (var analyzerResult in AnalyzerLastResults)
            {
                DumpTestAnalyzerResult(log, analyzerResult);
            }
        }
        finally
        {
            log.AppendLine("**** End Buildalyzer result ****");
            _logger.LogDebug(log.ToString());
        }
    }

    private void DumpTestAnalyzerResult(StringBuilder log, IAnalyzerResult analyzerResult)
    {
        log.AppendLine($"TargetFramework: {analyzerResult.TargetFramework}");
        log.AppendLine($"Simulated build: {(analyzerResult.Succeeded ? "succeeded": "failed")}");
        log.AppendLine($"Stryker analysis: {(analyzerResult.IsValid() ? "succeeded": "failed")}");

        var properties = analyzerResult.Properties;
        foreach (var property in ImportantProperties)
        {
            log.AppendLine($"Property {property}={properties.GetValueOrDefault(property) ?? "\"'undefined'\""}");
        }
        DumpSourceFiles(log, analyzerResult);
        DumpReferences(log, analyzerResult);

        log.AppendLine($"Compiler command: {analyzerResult.Command}");

        if (_logger.IsEnabled(LogLevel.Trace))
        {
            // dumps all other properties as well, as they can be useful for diagnosing build issues
            var propertiesString = string.Join(", ", properties.
                Where(p => !ImportantProperties.Contains(p.Key)).
                Select(p => $"{p.Key}={p.Value.Replace(Environment.NewLine, "\\n")}"));
            log.AppendLine($"Other properties: {propertiesString}.");
        }

        log.AppendLine();
    }

    private static void DumpSourceFiles(StringBuilder log, IAnalyzerResult analyzerResult)
    {
        if (analyzerResult.SourceFiles.Length == 0)
        {
            log.AppendLine("** No source files identified **");
        }
        else
        {
            log.AppendLine(
                $"{analyzerResult.SourceFiles.Length} source files: {string.Join(',', analyzerResult.SourceFiles)}");
        }
    }

    private static void DumpReferences(StringBuilder log, IAnalyzerResult analyzerResult)
    {
        if (analyzerResult.References.Length == 0)
        {
            log.AppendLine("** No references identified **");
        }
        else
        {
            foreach (var reference in analyzerResult.References)
            {
                var aliasText = string.Empty;
                if (analyzerResult.ReferenceAliases.TryGetValue(reference, out var aliases) && aliases.Length > 0)
                {
                    aliasText = $" aliases: {string.Join(", ", aliases)}";
                }
                log.AppendLine($"References: {Path.GetFileName(reference)}{aliasText} (in {Path.GetDirectoryName(reference)})");
            }
        }
    }

    public bool FindMatchingVariant(string assemblyPath, out IAnalyzerResult? analyzerResult)
    {
        analyzerResult= AnalyzerLastResults.FirstOrDefault( r=> r.BuildsAnAssembly() &&
                            (string.Compare(assemblyPath, r.GetAssemblyPath(), StringComparison.OrdinalIgnoreCase) == 0
                || string.Compare(assemblyPath, r.GetReferenceAssemblyPath(), StringComparison.OrdinalIgnoreCase) == 0));
        return analyzerResult != null;
    }
}
