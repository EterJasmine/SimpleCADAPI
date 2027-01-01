param([switch]$Verify)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$python = '.\.venv-plan\Scripts\python.exe'
if (!(Test-Path $python)) {
    uv venv --python 3.12 .venv-plan
    if ($LASTEXITCODE) { throw 'Python setup failed' }
    uv pip install --python .venv-plan -r course_project/requirements.lock.txt
    if ($LASTEXITCODE) { throw 'Install failed' }
}
$oldKey = $env:DEEPSEEK_API_KEY
$oldAI = $env:AI_MODE
$oldCAD = $env:CAD_MODE
try {
    if (!$oldKey) {
        $path = Join-Path $HOME '.simplecad-deepseek.enc'
        $secure = if (Test-Path $path) { Get-Content $path | ConvertTo-SecureString } else { Read-Host 'DeepSeek API Key' -AsSecureString }
        $env:DEEPSEEK_API_KEY = [Net.NetworkCredential]::new('', $secure).Password
    }
    $env:AI_MODE = 'real'
    $env:CAD_MODE = 'real'
    if ($Verify) {
        & $python -X utf8 -m course_project.verify_plan
    } else {
        Write-Host 'http://127.0.0.1:8013/plan'
        & $python -m uvicorn course_project.backend:app --host 127.0.0.1 --port 8013
    }
    if ($LASTEXITCODE) { throw 'Planner failed' }
} finally {
    $env:DEEPSEEK_API_KEY = $oldKey
    $env:AI_MODE = $oldAI
    $env:CAD_MODE = $oldCAD
}
