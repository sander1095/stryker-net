param([string]$Tool, [string]$Out, [string]$Wd = 'C:\projects\Personal\stryker-net\integrationtest\TargetProjects\NetCore\NetCoreTestProject.XUnit', [string[]]$Extra = @())
git -C C:\projects\Personal\stryker-net clean -xdfq -- integrationtest; dotnet restore $Wd -v q | Out-Null
Push-Location $Wd
dotnet $Tool --diag -r json --skip-version-check -O $Out @Extra *> "$Out.console.log"
Pop-Location
$j = Get-Content "$Out\reports\mutation-report.json" -Raw | ConvertFrom-Json
$s = @{}; foreach($f in $j.files.PSObject.Properties){ foreach($m in $f.Value.mutants){ $s[$m.status] = 1 + [int]$s[$m.status] } }
($s.GetEnumerator() | Sort-Object Name | % { "$($_.Name)=$($_.Value)" }) -join ' '
