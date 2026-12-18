# Builds build\runtime: a portable CPython 3.12 with computer-use (and its Windows helper) and the
# bridge's dependencies installed into it. build-exe.ps1 puts it into the installer, so the installed
# app runs the agent without a checkout.
# Usage: scripts\bundle-runtime.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
# The computer-use commit openSkydive is tested with, and its repository: scripts\computer-use.ref.
function CuValue([string]$key) {
  ((Get-Content (Join-Path $PSScriptRoot "computer-use.ref")) | Where-Object { $_ -match "^$key=" }) -replace "^$key=", ""
}
$CuRepo = CuValue "repo"
$CuRef = CuValue "ref"
$Build = Join-Path $Root "build"
$CuDir = Join-Path $Build "computer-use"
$Runtime = Join-Path $Build "runtime"
$Wheels = Join-Path $Build "wheels"

function Run([string]$what) {
  if ($LASTEXITCODE) { throw "$what failed with exit code $LASTEXITCODE." }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is needed: https://docs.astral.sh/uv/" }
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw "Rust is needed: https://rustup.rs" }

$head = if (Test-Path "$CuDir\.git") { git -C $CuDir rev-parse HEAD } else { "" }
if ($head -ne $CuRef) {
  if (Test-Path $CuDir) { Remove-Item -Recurse -Force $CuDir }
  git init -q $CuDir; Run "git init"
  git -C $CuDir fetch -q --depth 1 $CuRepo $CuRef; Run "Fetching computer-use"
  git -C $CuDir checkout -q FETCH_HEAD; Run "Checking out computer-use"
}

Write-Host "Building the computer-use wheel (its C# helper and Rust reader)."
if (Test-Path $Wheels) { Remove-Item -Recurse -Force $Wheels }
Push-Location $CuDir
try {
  uv venv -q --clear --python 3.12 .build\venv; Run "Creating the build environment"
  uv pip install -q --python .build\venv --group build -r pyproject.toml; Run "Installing build tools"
  uv run -q --no-project --python .build\venv python -m build --wheel --no-isolation --outdir $Wheels
  Run "Building the computer-use wheel"
} finally {
  Pop-Location
}
$wheel = (Get-ChildItem "$Wheels\*.whl" | Select-Object -First 1).FullName
if (-not $wheel) { throw "The computer-use build produced no wheel in $Wheels." }

Write-Host "Installing it into a portable Python."
uv python install -q 3.12; Run "Installing Python 3.12"
$python = uv python find --managed-python 3.12; Run "Finding Python 3.12"
if (Test-Path $Runtime) { Remove-Item -Recurse -Force $Runtime }
Copy-Item -Recurse (Split-Path -Parent $python) $Runtime
uv pip install -q --python "$Runtime\python.exe" --break-system-packages `
  -r "$Root\bridge\pyproject.toml" --extra mcp "$wheel[agent]" opentelemetry-exporter-otlp-proto-common
Run "Installing computer-use into the runtime"
# Windows never bundles the local model's MLX backend, so the packages only it needs go too.
$leftOut = "$PSScriptRoot\left-out-packages.txt", "$PSScriptRoot\left-out-unless-mlx.txt"
uv pip uninstall --python "$Runtime\python.exe" --break-system-packages -r $leftOut[0] -r $leftOut[1]
Run "Leaving out the packages the app never imports"
# Deletes what nothing the app runs reads: test suites, pip, headers, Tcl/Tk and more (see the script).
& "$Runtime\python.exe" -B -s "$Root\scripts\prune_runtime.py" $Runtime; Run "Pruning the runtime"
# Hash-checked bytecode stays valid after copies reset file times, so Python never rewrites it in the app.
& "$Runtime\python.exe" -m compileall -q -f -j 0 --invalidation-mode unchecked-hash "$Runtime\Lib"
Run "Compiling the runtime's bytecode"

$userPath = $env:PYTHONPATH
$env:PYTHONPATH = "$Root\bridge"
try {
  & "$Runtime\python.exe" -B -s "$PSScriptRoot\check_left_out.py" @leftOut "$Runtime\Lib\site-packages"
  Run "Checking the packages left out"
  & "$Runtime\python.exe" -B -s "$Root\scripts\check_runtime.py"; Run "Checking the runtime"
}
finally { $env:PYTHONPATH = $userPath }
Write-Host "Runtime: $Runtime"
