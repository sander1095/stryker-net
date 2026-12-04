$ErrorActionPreference = 'Continue'
$repo = 'C:\projects\Personal\stryker-net'
$out = 'C:\projects\Personal\stryker-build-perf\integration'
New-Item -ItemType Directory -Force $out | Out-Null
$env:GITHUB_ACTIONS = 'true'; $env:GITHUB_RUN_NUMBER = '1'; $env:GITHUB_WORKSPACE = $repo
$cats = @(
  @('SingleTestProject','netcore'), @('MultipleTestProjects','netcore'), @('MSTestMTP','netcore'), @('XUnitMTP','netcore'),
  @('NUnitMTP','netcore'), @('TUnit','netcore'), @('MTPSolution','netcore'), @('WebApiWithOpenApi','netcore'),
  @('Solution','netcore'), @('InitCommand','netcore'), @('SingleTestProject','netframework'), @('Solution','netframework'))
foreach ($c in $cats) {
  $env:CATEGORY = $c[0]; $env:RUNTIME = $c[1]
  $log = Join-Path $out "$($c[0])-$($c[1]).log"
  git -C $repo clean -xdfq -- integrationtest
  if ($c[1] -eq 'netcore') { dotnet restore "$repo\integrationtest\TargetProjects\NetCore\IntegrationTestApp.sln" -v q | Out-Null; dotnet restore "$repo\integrationtest\TargetProjects\MicrosoftTestPlatform.slnx" -v q | Out-Null }
  $sw = [Diagnostics.Stopwatch]::StartNew()
  pwsh -NoProfile -File "$repo\integration-tests.ps1" *> $log
  $code = $LASTEXITCODE
  $fallback = (Select-String -Path $log -Pattern 'retrying with the Clean;Build' | Measure-Object).Count
  $passed = (Select-String -Path $log -Pattern 'Passed!|Failed!' | Select-Object -Last 1).Line
  "{0,-22} {1,-13} exit={2} {3:n0}s fallback={5} {4}" -f $c[0], $c[1], $code, $sw.Elapsed.TotalSeconds, $passed, $fallback | Tee-Object -Append (Join-Path $out 'summary-b5346032.txt')
}

