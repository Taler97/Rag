<#
RAG 开发入口（PowerShell 5+）

用法：
    .\scripts\dev.ps1 setup     建 venv 并安装依赖
    .\scripts\dev.ps1 test      跑测试
    .\scripts\dev.ps1 lint      ruff + mypy
    .\scripts\dev.ps1 migrate   执行 SQL 迁移
    .\scripts\dev.ps1 config    查看生效配置
    .\scripts\dev.ps1 report    生成日报告
#>
param(
    [ValidateSet('setup', 'test', 'lint', 'migrate', 'config', 'report', 'help')]
    [string]$Task = 'help'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONPATH = (Join-Path $root 'src')

$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (Test-Path $venvPy) {
    $py = $venvPy
} else {
    $py = 'python'
}

switch ($Task) {
    'setup' {
        if (-not (Test-Path $venvPy)) {
            python -m venv .venv
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        & $venvPy -m pip install -U pip
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $venvPy -m pip install -e ".[dev]"
    }
    'test' {
        & $py -m pytest
    }
    'lint' {
        & $py -m ruff check src tests
        & $py -m mypy
    }
    'migrate' {
        & $py -m tracerag.cli migrate
    }
    'config' {
        & $py -m tracerag.cli config show
    }
    'report' {
        & $py -m tracerag.cli report daily
    }
    default {
        Write-Host '用法: .\scripts\dev.ps1 <setup|test|lint|migrate|config|report>'
    }
}
