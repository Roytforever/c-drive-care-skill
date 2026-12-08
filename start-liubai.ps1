$ErrorActionPreference = 'Stop'
$liubaiPython = Join-Path $PSScriptRoot 'python\python.exe'
if (-not (Test-Path -LiteralPath $liubaiPython -PathType Leaf)) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'package.json') -PathType Leaf)) {
        throw '请先完整解压 Windows 便携包，再从解压后的文件夹启动留白。'
    }
    $liubaiPython = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
$launchArgs = if ($args.Count) { $args } else { '--open' }
& $liubaiPython -B -X utf8 (Join-Path $PSScriptRoot 'scripts\launch_report.py') @launchArgs
exit $LASTEXITCODE
