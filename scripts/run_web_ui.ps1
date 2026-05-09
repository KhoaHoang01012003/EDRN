param(
    [string]$Checkpoint = "",
    [string]$W2VModel = "data/processed/word2vec.model",
    [string]$Config = "configs/pipeline.yaml",
    [string]$StorageDir = "web_runtime_click",
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 5000,
    [double]$Threshold = 0.5,
    [ValidateSet("auto", "cpu", "cuda")]
    [string]$Device = "auto",
    [switch]$PickCheckpoint,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Resolve-Python {
    param([string]$RepoRoot)
    $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        return $venvPython
    }
    $madocVenvPython = "E:\Madoc\EDRN-master (1)\.venv\Scripts\python.exe"
    if (Test-Path $madocVenvPython) {
        return $madocVenvPython
    }
    $sharedVenvPython = "E:\venv\Scripts\python.exe"
    if (Test-Path $sharedVenvPython) {
        return $sharedVenvPython
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "Python was not found. Install Python or create .venv first."
}

function Resolve-Checkpoint {
    param(
        [string]$RepoRoot,
        [string]$CheckpointArg,
        [bool]$ShouldPick
    )

    if ($CheckpointArg) {
        $candidate = $CheckpointArg
        if (-not [System.IO.Path]::IsPathRooted($candidate)) {
            $candidate = Join-Path $RepoRoot $candidate
        }
        $resolved = [System.IO.Path]::GetFullPath($candidate)
        if (-not (Test-Path $resolved)) {
            throw "Checkpoint not found: $resolved"
        }
        return $resolved
    }

    if ($ShouldPick) {
        Add-Type -AssemblyName System.Windows.Forms | Out-Null
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = "Select EDRN checkpoint (.pt)"
        $dialog.Filter = "PyTorch checkpoint (*.pt)|*.pt|All files (*.*)|*.*"
        $dialog.InitialDirectory = (Join-Path $RepoRoot "runs")
        $result = $dialog.ShowDialog()
        if ($result -eq [System.Windows.Forms.DialogResult]::OK -and $dialog.FileName) {
            return [System.IO.Path]::GetFullPath($dialog.FileName)
        }
        throw "No checkpoint selected."
    }

    $runsDir = Join-Path $RepoRoot "runs"
    if (-not (Test-Path $runsDir)) {
        throw "Runs directory not found: $runsDir"
    }

    $candidates = Get-ChildItem -Path $runsDir -Recurse -File -Filter *.pt |
        Where-Object { $_.Name -match "^best(_\d+)?\.pt$" } |
        Sort-Object LastWriteTime -Descending

    if (-not $candidates) {
        throw "No checkpoint file matching best*.pt found under $runsDir"
    }

    return $candidates[0].FullName
}

function Ensure-Path {
    param(
        [string]$RepoRoot,
        [string]$RelativeOrAbsolute,
        [string]$Label
    )
    $candidate = $RelativeOrAbsolute
    if (-not [System.IO.Path]::IsPathRooted($candidate)) {
        $candidate = Join-Path $RepoRoot $candidate
    }
    $resolved = [System.IO.Path]::GetFullPath($candidate)
    if (-not (Test-Path $resolved)) {
        throw "$Label not found: $resolved"
    }
    return $resolved
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $scriptDir ".."))

$python = Resolve-Python -RepoRoot $repoRoot
$ckptPath = Resolve-Checkpoint -RepoRoot $repoRoot -CheckpointArg $Checkpoint -ShouldPick $PickCheckpoint.IsPresent
$w2vPath = Ensure-Path -RepoRoot $repoRoot -RelativeOrAbsolute $W2VModel -Label "Word2Vec model"
$configPath = Ensure-Path -RepoRoot $repoRoot -RelativeOrAbsolute $Config -Label "Config"

$args = @(
    "web_app.py",
    "--ckpt", $ckptPath,
    "--w2v-model", $w2vPath,
    "--config", $configPath,
    "--storage-dir", $StorageDir,
    "--host", $BindAddress,
    "--port", [string]$Port,
    "--threshold", [string]$Threshold,
    "--device", $Device
)

Write-Host "Repo root : $repoRoot"
Write-Host "Python    : $python"
Write-Host "Checkpoint: $ckptPath"
Write-Host "W2V model : $w2vPath"
Write-Host "Config    : $configPath"
Write-Host "Threshold : $Threshold"
Write-Host "URL       : http://$BindAddress`:$Port"
Write-Host ""

if ($DryRun) {
    Write-Host "Dry run command:"
    Write-Host "$python $($args -join ' ')"
    exit 0
}

Push-Location $repoRoot
try {
    & $python @args
}
finally {
    Pop-Location
}
