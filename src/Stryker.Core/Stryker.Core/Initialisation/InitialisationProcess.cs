using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;
using Stryker.Abstractions.Exceptions;
using Stryker.Abstractions.Options;
using Stryker.Abstractions.Testing;
using Stryker.Core.MutationTest;
using Stryker.Core.ProjectComponents.SourceProjects;
using Stryker.Core.ProjectComponents.TestProjects;
using Stryker.Utilities.Buildalyzer;

namespace Stryker.Core.Initialisation;

public interface IInitialisationProcess
{
    /// <summary>
    /// Gets all projects to mutate based on the given options
    /// </summary>
    /// <param name="options">stryker options</param>
    /// <returns>an enumeration of <see cref="SourceProjectInfo"/>, one for each found project (if any).</returns>
    RelatedSourceProjectsInfo GetMutableProjectsInfo(IStrykerOptions options);

    void BuildProjects(IStrykerOptions options, RelatedSourceProjectsInfo projects);

    Task<IReadOnlyCollection<MutationTestInput>> GetMutationTestInputsAsync(IStrykerOptions options,
        RelatedSourceProjectsInfo projects, ITestRunner runner);
}

public class InitialisationProcess(
    IInputFileResolver inputFileResolver,
    IInitialBuildProcess initialBuildProcess,
    IInitialTestProcess initialTestProcess,
    ILogger<InitialisationProcess> logger = null)
    : IInitialisationProcess
{
    private const string NoMatchingTestsMessage =
        "No test cases matched `test-case-filter`. Skipping this project. Change your configuration and try again.";
    private const string NoMatchingProjectsMessage =
        "No projects have test cases matching `test-case-filter`. Change your configuration and try again.";

    private interface IProjectPreparation
    {
    }
    private sealed record ReadyProject(MutationTestInput Input) : IProjectPreparation;
    private sealed record SkippedByTestCaseFilter : IProjectPreparation;

    private readonly IInputFileResolver _inputFileResolver = inputFileResolver ?? throw new ArgumentNullException(nameof(inputFileResolver));
    private readonly IInitialBuildProcess _initialBuildProcess = initialBuildProcess ?? throw new ArgumentNullException(nameof(initialBuildProcess));
    private readonly IInitialTestProcess _initialTestProcess = initialTestProcess ?? throw new ArgumentNullException(nameof(initialTestProcess));
    private readonly ILogger _logger = logger ?? throw new ArgumentNullException(nameof(logger));

    /// <inheritdoc/>
    public RelatedSourceProjectsInfo GetMutableProjectsInfo(IStrykerOptions options)
    {
        _logger.LogInformation("Analysis starting.");
        try
        {
            // project mode
            return _inputFileResolver.ResolveSourceProjectInfos(options);
        }
        finally
        {
            _logger.LogInformation("Analysis complete.");
        }
    }

    /// <inheritdoc/>
    public void BuildProjects(IStrykerOptions options, RelatedSourceProjectsInfo projects)
    {
        if (options.NoBuild)
        {
            _logger.LogInformation("Skipping initial build (no-build). Using existing build output.");
            EnsureBuildOutputIsAvailable(projects);
        }
        else
        {
            // ensure test projects are built
            projects.BuildTestProjects(_initialBuildProcess);
            foreach (var project in projects.SourceProjectInfos)
            {
                (project.TestProjectsInfo as TestProjectsInfo)?.DiscardLeftoverBackups(project.AnalyzerResult);
            }
        }
        // perform post build update (to capture some content files in C# project for example)
        foreach (var project in projects.SourceProjectInfos)
        {
            project.OnProjectBuilt?.Invoke();
        }
    }

    /// <summary>
    /// With no-build, the user is responsible for the build. Fail early with an actionable message when
    /// the output Stryker relies on is missing, and warn when it looks older than the sources.
    /// </summary>
    private void EnsureBuildOutputIsAvailable(RelatedSourceProjectsInfo projects)
    {
        var fileSystem = _inputFileResolver.FileSystem;
        var missingFiles = new List<string>();
        foreach (var project in projects.SourceProjectInfos)
        {
            var sourceProject = project.AnalyzerResult;
            if (project.TestProjectsInfo is TestProjectsInfo testProjectsInfo && testProjectsInfo.GetLeftoverBackups(sourceProject) is { Count: > 0 } leftovers)
            {
                // The test output may still contain a mutated assembly from that run.
                throw new InputException(
                    "The no-build option is set but a previous Stryker run did not complete, so the build output may contain a mutated assembly. Run Stryker once without no-build, or rebuild the projects and delete the leftover backup files.",
                    $"Leftover backups:{Environment.NewLine}{string.Join(Environment.NewLine, leftovers)}");
            }
            var requiredFiles = project.TestProjectsInfo.AnalyzerResults
                .SelectMany(testProject => new[] { testProject.GetAssemblyPath(), TestProjectsInfo.GetInjectionFilePath(testProject, sourceProject) })
                .Concat(sourceProject.References);
            missingFiles.AddRange(requiredFiles.Where(file => !fileSystem.File.Exists(file)));

            var newestSource = sourceProject.SourceFiles.Where(fileSystem.File.Exists)
                .Select(fileSystem.File.GetLastWriteTimeUtc).DefaultIfEmpty(DateTime.MinValue).Max();
            foreach (var testProject in project.TestProjectsInfo.AnalyzerResults)
            {
                var injectionPath = TestProjectsInfo.GetInjectionFilePath(testProject, sourceProject);
                if (fileSystem.File.Exists(injectionPath) && fileSystem.File.GetLastWriteTimeUtc(injectionPath) < newestSource)
                {
                    _logger.LogWarning("no-build: {Assembly} is older than the source files of {ProjectFilePath}. The build output may be stale.",
                        injectionPath, sourceProject.ProjectFilePath);
                }
            }
        }

        if (missingFiles.Count == 0)
        {
            return;
        }

        var distinctMissingFiles = missingFiles.Distinct().ToList();
        throw new InputException(
            "The no-build option is set but the build output is missing. Restore and build the projects first using the same configuration, platform and target framework, or remove the no-build option.",
            $"Missing files ({distinctMissingFiles.Count}):{Environment.NewLine}{string.Join(Environment.NewLine, distinctMissingFiles.Take(20))}");
    }

    public async Task<IReadOnlyCollection<MutationTestInput>> GetMutationTestInputsAsync(IStrykerOptions options,
        RelatedSourceProjectsInfo projects,
        ITestRunner runner)
    {
        var prepareProjects = projects.SourceProjectInfos.Select(info =>
            PrepareProjectAsync(options, info, runner, projects.SourceProjectInfos.Count == 1));
        var preparations = await Task.WhenAll(prepareProjects);
        var inputs = preparations.OfType<ReadyProject>().Select(project => project.Input).ToList();
        if (preparations.Length > 0 && preparations.All(project => project is SkippedByTestCaseFilter))
        {
            throw new InputException(NoMatchingProjectsMessage);
        }

        return inputs;
    }

    private async Task<IProjectPreparation> PrepareProjectAsync(IStrykerOptions options, SourceProjectInfo projectInfo,
        ITestRunner testRunner, bool throwIfFails)
    {
        var hasDiscoveredTests = await DiscoverTestsAsync(options, projectInfo, testRunner);
        var hasTestCaseFilter = !string.IsNullOrWhiteSpace(options.TestCaseFilter);
        if (!hasDiscoveredTests && hasTestCaseFilter && projectInfo.TestProjectsInfo.AnalyzerResults.Any())
        {
            LogFilteredProject(projectInfo);
            return new SkippedByTestCaseFilter();
        }

        // initial test
        var foundTests = testRunner.GetTests(projectInfo).Count;
        _logger.LogInformation(
            "Number of tests found: {TestCount} for project {ProjectFilePath}. Initial test run started.",
        foundTests,
        projectInfo.AnalyzerResult.ProjectFilePath);

        var result = await _initialTestProcess.InitialTestAsync(options, projectInfo, testRunner);

        if (result.Result.SessionTimedOut || result.Result.SessionHadRuntimeIssue || !result.Result.TimedOutTests.IsEmpty)
        {
            throw new InputException("Initial test run could not be completed.", result.Result.ResultMessage);
        }

        if (result.Result.ExecutedTests.IsEmpty && hasTestCaseFilter &&
            result.Result.FailingTests.IsEmpty && hasDiscoveredTests)
        {
            LogFilteredProject(projectInfo);
            return new SkippedByTestCaseFilter();
        }

        if (!result.Result.FailingTests.IsEmpty)
        {
            AnalyzeTestFailures(options, throwIfFails, result, foundTests);
        }

        if (!result.Result.ExecutedTests.IsEmpty || !throwIfFails)
        {
            return new ReadyProject(new MutationTestInput
            {
                SourceProjectInfo = projectInfo,
                TestRunner = testRunner,
                InitialTestRun = result
            });
        }

        var runnerName = testRunner.RunnerType switch
        {
            Abstractions.Options.TestRunner.MicrosoftTestPlatform => "Microsoft Testing Platform",
            Abstractions.Options.TestRunner.VsTest => "VsTest",
            _ => "Unknown Test Runner"
        };

        var message = $"No test result reported. Make sure your test project contains tests and is compatible with {runnerName}.";
        throw new InputException(string.Join(Environment.NewLine, projectInfo.Warnings.Prepend(message)));
    }

    private void AnalyzeTestFailures(IStrykerOptions options, bool throwIfFails, InitialTestRun result, int foundTests)
    {
        var failingTestsCount = result.Result.FailingTests.Count;
        if (options.BreakOnInitialTestFailure)
        {
            throw new InputException("Initial testrun has failing tests.", result.Result.ResultMessage);
        }

        if (result.Result.ExecutedTests.Count != 0)
        {
            foundTests = result.Result.ExecutedTests.Count;
        }

        if (throwIfFails && (double)failingTestsCount / foundTests >= .5)
        {
            throw new InputException("Initial testrun has 50% or more failing tests.",
                result.Result.ResultMessage);
        }

        _logger.LogWarning(
            "{FailingTestsCount} tests are failing. Stryker will continue but outcome will be impacted.",
            failingTestsCount);
    }

    private void LogFilteredProject(SourceProjectInfo projectInfo) =>
        _logger.LogWarning("{Message} Project: {ProjectFilePath}", NoMatchingTestsMessage, projectInfo.AnalyzerResult.ProjectFilePath);

    private static readonly Dictionary<string, (string assembly, string package)> TestFrameworks = new()
    {
        ["xunit.core"] = ("xunit.runner.visualstudio", "xunit.runner.visualstudio"),
        ["nunit.framework"] = ("NUnit3.TestAdapter", "NUnit3TestAdapter"),
        ["Microsoft.VisualStudio.TestPlatform.TestFramework"] =
                ("Microsoft.VisualStudio.TestPlatform.MSTest.TestAdapter", "MSTest.TestAdapter")
    };

    private async Task<bool> DiscoverTestsAsync(IStrykerOptions options, SourceProjectInfo projectInfo, ITestRunner testRunner)
    {
        var hasDiscoveredTests = false;
        foreach (var testProject in projectInfo.TestProjectsInfo.AnalyzerResults)
        {
            if (await testRunner.DiscoverTestsAsync(testProject.GetAssemblyPath()))
            {
                hasDiscoveredTests = true;
                continue;
            }

            if (!string.IsNullOrWhiteSpace(options.TestCaseFilter))
            {
                continue;
            }

            var causeFound = false;
            foreach (var (framework, (adapter, package)) in
                     TestFrameworks.Where(t => options.TestRunner == Abstractions.Options.TestRunner.VsTest &&
                         testProject.References.Any(r => r.Contains(t.Key))))
            {
                if (testProject.References.Any(r => r.Contains(adapter)))
                {
                    continue;
                }

                causeFound = true;
                var message =
                    $"Project '{testProject.ProjectFilePath}' did not report any test.";
                if (testProject.PackageReferences?.ContainsKey(package) == true)
                {
                    message += $" This may be because the test adapter package, {package}, failed to deploy or run. " +
                             "Check if any dependency is missing or there is a version conflict, check the testdiscovery logs or explore with VsTest.console.";
                }
                else
                {
                    message +=
                        $" This may be because it is missing an appropriate VsTest adapter for '{framework}'. " +
                         $"Adding '{adapter}' to this project references may resolve the issue.";
                }

                projectInfo.LogError(message);
                _logger.LogWarning(message);
            }

            if (causeFound)
            {
                continue;
            }

            var messageForNoReason = $"No test detected for project '{testProject.ProjectFilePath}'. No cause identified.";
            projectInfo.LogError(messageForNoReason);
            _logger.LogWarning(messageForNoReason);
        }

        return hasDiscoveredTests;
    }
}
