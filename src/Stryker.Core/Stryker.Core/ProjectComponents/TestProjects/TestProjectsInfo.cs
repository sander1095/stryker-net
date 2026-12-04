using System.Collections.Generic;
using System.IO;
using System.IO.Abstractions;
using System.Linq;
using Buildalyzer;
using Microsoft.Extensions.Logging;
using Stryker.Abstractions.ProjectComponents;
using Stryker.Utilities.Buildalyzer;
using Stryker.Utilities.Logging;

namespace Stryker.Core.ProjectComponents.TestProjects;

public class TestProjectsInfo : ITestProjectsInfo
{
    private readonly IFileSystem _fileSystem;
    private readonly ILogger _logger;

    public IEnumerable<ITestProject> TestProjects { get; set; }

    public IEnumerable<ITestFile> TestFiles => TestProjects.SelectMany(testProject => testProject.TestFiles).Distinct();

    public IEnumerable<IAnalyzerResult> AnalyzerResults => TestProjects.Select(testProject => testProject.AnalyzerResult);

    public IReadOnlyList<string> GetTestAssemblies() =>
        AnalyzerResults.Select(a => a.GetAssemblyPath()).ToList();

    public TestProjectsInfo(IFileSystem fileSystem, ILogger logger = null)
    {
        _fileSystem = fileSystem ?? new FileSystem();
        _logger = logger ?? ApplicationLogging.LoggerFactory.CreateLogger<TestProjectsInfo>();
        TestProjects = [];
    }

    public static TestProjectsInfo operator +(TestProjectsInfo a, ITestProjectsInfo b) => b == null ? a :
        new TestProjectsInfo(a._fileSystem, a._logger)
        {
            TestProjects = a.TestProjects.Union(b.TestProjects)
        };

    public void RestoreOriginalAssembly(IAnalyzerResult sourceProject)
    {
        foreach (var testProject in AnalyzerResults)
        {
            var injectionPath = GetInjectionFilePath(testProject, sourceProject);
            var backupFilePath = GetBackupName(injectionPath);

            if (!_fileSystem.File.Exists(backupFilePath))
            {
                continue;
            }
            try
            {
                // Move rather than copy: a backup left on disk would later overwrite a legitimately rebuilt
                // assembly, because BackupOriginalAssembly keeps an existing backup (to survive crashed runs).
                _fileSystem.File.Move(backupFilePath, injectionPath, true);
            }
            catch (IOException ex)
            {
                _logger.LogWarning(ex, "Failed to restore output assembly {Path}. Mutated assembly is still in place.", injectionPath);
            }
        }
    }

    public void BackupOriginalAssembly(IAnalyzerResult sourceProject)
    {
        foreach (var testProject in AnalyzerResults)
        {
            var injectionPath = GetInjectionFilePath(testProject, sourceProject);
            var backupFilePath = GetBackupName(injectionPath);
            if (!_fileSystem.Directory.Exists(sourceProject.GetAssemblyDirectoryPath()))
            {
                _fileSystem.Directory.CreateDirectory(sourceProject.GetAssemblyDirectoryPath());
            }
            if (_fileSystem.File.Exists(injectionPath))
            {
                // Only create backup if there isn't already a backup
                if (!_fileSystem.File.Exists(backupFilePath))
                {
                    _fileSystem.File.Move(injectionPath, backupFilePath, false);
                }
            }
            else
            {
                _logger.LogWarning("Could not locate source assembly {injectionPath}", injectionPath);
            }
        }
    }

    public static string GetInjectionFilePath(IAnalyzerResult testProject, IAnalyzerResult sourceProject) => Path.Combine(testProject.GetAssemblyDirectoryPath(), sourceProject.GetAssemblyFileName());

    /// <summary>
    /// Backups that still exist before a run were left by a run that did not complete.
    /// </summary>
    public IReadOnlyList<string> GetLeftoverBackups(IAnalyzerResult sourceProject) =>
        AnalyzerResults.Select(testProject => GetBackupName(GetInjectionFilePath(testProject, sourceProject)))
            .Where(_fileSystem.File.Exists).ToList();

    /// <summary>
    /// Deletes leftover backups once a fresh build has replaced the output they were taken from, so they cannot
    /// later overwrite the rebuilt assembly.
    /// </summary>
    public void DiscardLeftoverBackups(IAnalyzerResult sourceProject)
    {
        foreach (var backup in GetLeftoverBackups(sourceProject))
        {
            _fileSystem.File.Delete(backup);
        }
    }

    private static string GetBackupName(string injectionPath) => injectionPath + ".stryker-unchanged";
}
