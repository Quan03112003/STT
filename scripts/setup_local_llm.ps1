# Cài model local sửa transcript (chạy sau khi Ollama đã cài).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\setup_local_llm.ps1

$ErrorActionPreference = "Stop"

$ollama = $null
foreach ($p in @(
    "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
    "$PSScriptRoot\..\tools\ollama\ollama.exe",
    "ollama"
)) {
    if ($p -eq "ollama") {
        $cmd = Get-Command ollama -ErrorAction SilentlyContinue
        if ($cmd) { $ollama = $cmd.Source; break }
    } elseif (Test-Path $p) {
        $ollama = $p
        break
    }
}

if (-not $ollama) {
    Write-Host "Chua tim thay ollama.exe. Cai Ollama tu https://ollama.com/download roi chay lai script nay."
    exit 1
}

Write-Host "Ollama: $ollama"
Write-Host "Pull qwen2.5:3b (phu hop RTX 2050 4GB)..."
& $ollama pull qwen2.5:3b
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$modelfile = Join-Path $PSScriptRoot "ollama\Modelfile.asr-fixer"
Write-Host "Create asr-fixer tu $modelfile"
& $ollama create asr-fixer -f $modelfile
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Xong. Trong .env:"
Write-Host "  LLM_PROVIDER=ollama"
Write-Host "  MODEL_NAME=asr-fixer"
Write-Host ""
Write-Host "Test:"
Write-Host "  .venv\Scripts\python.exe scripts\test_stt.py data\test.mp3"
