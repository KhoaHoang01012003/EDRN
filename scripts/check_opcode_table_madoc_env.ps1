$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = "E:\Madoc\EDRN-master (1)\.venv\Scripts\python.exe"
$config = Join-Path $repoRoot "configs\pipeline_madoc_dataset.yaml"
$outCsv = Join-Path $repoRoot "metadata\opcode_top_table.csv"
$outJson = Join-Path $repoRoot "metadata\opcode_top_table.json"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Madoc virtual environment Python not found: $python"
}

if (-not (Test-Path -LiteralPath $config)) {
    throw "Config not found: $config"
}

Set-Location -LiteralPath $repoRoot

& $python scripts\check_opcode_table.py `
    --config $config `
    --top-n 10 `
    --out-csv $outCsv `
    --out-json $outJson
