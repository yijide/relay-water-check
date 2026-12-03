<#
.SYNOPSIS
  安装 relay-water-check 技能到用户级技能目录。

.DESCRIPTION
  默认安装到 ~/.dsh/skills（DeepSeek Harness）。
  如果检测到 ~/.claude 存在，同时装一份到 ~/.claude/skills（Claude Code）。
  再装一份到 ~/.agents/skills（通用 Agent Skills 位置）。

.EXAMPLE
  .\install.ps1
  .\install.ps1 -Targets dsh,claude
#>
[CmdletBinding()]
param(
    [string[]]$Targets = @('dsh', 'claude', 'agents')
)

$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$name = 'relay-water-check'

if (-not (Test-Path (Join-Path $src 'SKILL.md'))) {
    throw "找不到 SKILL.md，请在 relay-water-check 目录内运行本脚本。"
}

$home_ = $env:USERPROFILE
$map = @{
    dsh    = (Join-Path $home_ '.dsh\skills')
    claude = (Join-Path $home_ '.claude\skills')
    agents = (Join-Path $home_ '.agents\skills')
}

Write-Host "relay-water-check 安装程序" -ForegroundColor Cyan
Write-Host "源目录: $src`n"

$installed = @()
foreach ($t in $Targets) {
    if (-not $map.ContainsKey($t)) {
        Write-Warning "未知目标 '$t'，跳过（可选: dsh / claude / agents）"
        continue
    }
    $root = $map[$t]

    # claude / agents 只在对应软件已存在时才装，避免到处建空目录
    if ($t -ne 'dsh') {
        $parent = Split-Path $root -Parent
        if (-not (Test-Path $parent)) {
            Write-Host "  跳过 $t（未检测到 $parent）" -ForegroundColor DarkGray
            continue
        }
    }

    New-Item -ItemType Directory -Force -Path $root | Out-Null
    $dest = Join-Path $root $name
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    Copy-Item $src $dest -Recurse -Force

    # 不把安装脚本本身拷进去
    foreach ($junk in @('install.ps1', 'install.sh')) {
        $p = Join-Path $dest $junk
        if (Test-Path $p) { Remove-Item $p -Force }
    }

    Write-Host "  ✓ $dest" -ForegroundColor Green
    $installed += $dest
}

if ($installed.Count -eq 0) {
    Write-Warning "没有安装到任何位置。"
    exit 1
}

Write-Host "`n安装完成。验证：" -ForegroundColor Cyan
foreach ($d in $installed) {
    $files = Get-ChildItem $d -Recurse -File | Measure-Object
    Write-Host ("  {0}  ({1} 个文件)" -f $d, $files.Count)
}

Write-Host "`n下一步：重启会话/新建对话，然后说「帮我测一下这个中转站有没有掺水」。" -ForegroundColor Yellow
Write-Host "隐私提醒：Key 只通过 RELAY_KEY 环境变量或 --key-stdin 传入，不要写进任何文件。`n"
