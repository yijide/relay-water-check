# 一键发布脚本（需要先安装 Git：https://git-scm.com/download/win）
# 用法：装好 Git 后，右键此文件 → 使用 PowerShell 运行
# 运行前：先在 GitHub 网页上建好空仓库（不要勾选 README / .gitignore / license）

param(
    [string]$Folder = "$PSScriptRoot",
    [string]$RepoUrl = ""
)

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "没有找到 git，请先安装：https://git-scm.com/download/win" -ForegroundColor Red
    exit 1
}

if ([string]::IsNullOrWhiteSpace($RepoUrl)) {
    $RepoUrl = Read-Host "粘贴你刚建好的仓库地址（形如 https://github.com/用户名/relay-water-check.git）"
}

if ([string]::IsNullOrWhiteSpace($RepoUrl)) {
    Write-Host "仓库地址为空，已退出" -ForegroundColor Red
    exit 1
}

Set-Location -LiteralPath $Folder

if (Test-Path -LiteralPath (Join-Path $Folder ".git")) {
    Write-Host "当前目录已经是 git 仓库，跳过 init" -ForegroundColor Yellow
} else {
    git init
}

git add .
git -c user.name="Li Xuehao" -c user.email="2748812342@qq.com" commit -m "初始提交：项目源码与说明文档"
git branch -M main
git remote remove origin 2>$null
git remote add origin $RepoUrl
git push -u origin main

Write-Host ""
Write-Host "完成。仓库地址：$($RepoUrl -replace '\.git$','')" -ForegroundColor Green
