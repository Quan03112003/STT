# Install git pre-push hook for AI log submission (Windows PowerShell).

# Run once after cloning:
# powershell -ExecutionPolicy Bypass -File scripts\setup_hooks.ps1

$ErrorActionPreference = 'Stop'

$HookFile = '.git/hooks/pre-push'

# Git on Windows runs hooks via Git Bash,
# so the hook body must be bash.

$HookBody = @'
#!/usr/bin/env bash

# Pre-push: sweep recent IDE prompts, then submit AI logs.

bash scripts/_pyrun.sh scripts/log_antigravity.py --auto || true
bash scripts/_pyrun.sh scripts/log_codex_vscode.py --auto || true
bash scripts/_pyrun.sh scripts/submit_log.py || true
exit 0
'@

# ASCII để tránh UTF-8 BOM ở đầu shell hook.
Set-Content `
    -Path $HookFile `
    -Value $HookBody `
    -Encoding ASCII `
    -NoNewline

Write-Host "[ai-log] Git pre-push hook installed."

if (-not (Test-Path '.ai-log')) {
    New-Item `
        -ItemType Directory `
        -Path '.ai-log' |
        Out-Null
}

if (-not (Test-Path '.ai-log/.gitkeep')) {
    New-Item `
        -ItemType File `
        -Path '.ai-log/.gitkeep' |
        Out-Null
}

Write-Host "[ai-log] Setup complete. Configure AI_LOG_SERVER in your .env file."
