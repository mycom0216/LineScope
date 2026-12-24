# Windows PowerShell 5.1과 GitHub Actions의 pwsh에서 같은 입력 파일을 사용한다.
# 예) .\scripts\build_windows.ps1 -Python .\.venv\Scripts\python.exe -DistPath .\dist
# 의존성 설치는 호출자가 관리한다. 이 스크립트는 현재 환경을 바꾸거나 다운로드하지 않는다.
[CmdletBinding()]
param(
    [string]$Python = 'python',
    [Alias('OutputDir', 'DistDir', 'Output')]
    [string]$DistPath = '',
    [string]$WorkPath = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT') {
    throw 'Build LineScope.exe on a Windows runner.'
}

# 입력 파일은 스크립트 기준, 사용자가 명시한 경로는 호출 위치 기준으로 해석한다.
# 작업 디렉터리를 바꾸지 않으므로 상대 경로로 지정한 가상환경도 그대로 동작한다.
$root = Split-Path -Parent $PSScriptRoot
if (-not $DistPath) { $DistPath = Join-Path $root 'dist' }
if (-not $WorkPath) { $WorkPath = Join-Path $root 'build' }
$DistPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DistPath)
$WorkPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkPath)

# Uvicorn이 문자열로 선택하는 모듈은 정적 의존성 분석에서 누락될 수 있다.
# launcher.py에서 선택한 asyncio, h11, lifespan 구현을 명시적으로 포함한다.
$buildArgs = @(
    '-m', 'PyInstaller', '--onefile', '--console', '--noupx', '--noconfirm',
    '--name', 'LineScope', '--distpath', $DistPath,
    '--specpath', $WorkPath, '--workpath', (Join-Path $WorkPath 'pyinstaller'),
    '--hidden-import', 'uvicorn.loops.asyncio',
    '--hidden-import', 'uvicorn.protocols.http.h11_impl',
    '--hidden-import', 'uvicorn.lifespan.on'
)

# 검증 스크립트나 개발 도구가 같은 환경에 설치되어도 배포 파일에 포함하지 않는다.
foreach ($package in @('sklearn', 'numpy', 'scipy', 'pandas', 'matplotlib', 'playwright', 'pytest')) {
    $buildArgs += @('--exclude-module', $package)
}

# data 폴더 전체를 복사하면 개발 중 만든 SQLite 파일이나 사용자 CSV가 따라갈 수 있다.
# 앱에서 무결성을 검사하고 읽는 공용 데이터와 학습 결과 세 파일만 지정한다.
foreach ($filename in @('ai4i2020.csv', 'model.json', 'metrics.json')) {
    $source = Join-Path (Join-Path $root 'data') $filename
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing file $source" }
    $buildArgs += @('--add-data', ($source + ':data'))
}

# 웹 화면에서 내려받는 입력 예제만 포함하고, 사용자가 별도로 저장한 CSV는 제외한다.
# PyInstaller의 전달 인수를 배열로 구성해 공백이 있는 경로도 분리되지 않는다.
$web = Join-Path $root 'web'
foreach ($filename in @('index.html', 'style.css', 'app.js', 'sample.csv')) {
    $source = Join-Path $web $filename
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing file $source" }
    $buildArgs += @('--add-data', ($source + ':web'))
}

$buildArgs += (Join-Path $root 'launcher.py')
& $Python @buildArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
$exe = Join-Path $DistPath 'LineScope.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Missing executable $exe" }
Write-Output $exe
