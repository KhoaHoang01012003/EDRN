@echo off
setlocal

set "REPO_ROOT=%~dp0.."
set "PYTHON=E:\Madoc\EDRN-master (1)\.venv\Scripts\python.exe"
set "CONFIG=%REPO_ROOT%\configs\pipeline_madoc_dataset.yaml"
set "OUT_CSV=%REPO_ROOT%\metadata\opcode_top_table.csv"
set "OUT_JSON=%REPO_ROOT%\metadata\opcode_top_table.json"

if not exist "%PYTHON%" (
  echo Madoc virtual environment Python not found: %PYTHON%
  exit /b 1
)

if not exist "%CONFIG%" (
  echo Config not found: %CONFIG%
  exit /b 1
)

cd /d "%REPO_ROOT%"
"%PYTHON%" scripts\check_opcode_table.py --config "%CONFIG%" --top-n 10 --out-csv "%OUT_CSV%" --out-json "%OUT_JSON%"
