#!/usr/bin/env bash
# 安装 relay-water-check 技能到用户级技能目录。
# 用法:
#   ./install.sh              # 自动装到 ~/.dsh，并在 ~/.claude / ~/.agents 存在时各装一份
#   ./install.sh dsh claude   # 只装指定目标
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAME="relay-water-check"

if [[ $# -gt 0 ]]; then
  TARGETS=("$@")
else
  TARGETS=(dsh claude agents)
fi

if [[ ! -f "$SRC/SKILL.md" ]]; then
  echo "错误：找不到 SKILL.md，请在 relay-water-check 目录内运行本脚本。" >&2
  exit 1
fi

echo "relay-water-check 安装程序"
echo "源目录: $SRC"
echo

installed=()

install_to() {
  local root="$1"
  mkdir -p "$root"
  local dest="$root/$NAME"
  rm -rf "$dest"
  cp -R "$SRC" "$dest"
  rm -f "$dest/install.ps1" "$dest/install.sh"
  echo "  ✓ $dest"
  installed+=("$dest")
}

for t in "${TARGETS[@]}"; do
  case "$t" in
    dsh)
      install_to "$HOME/.dsh/skills"
      ;;
    claude)
      if [[ -d "$HOME/.claude" ]]; then
        install_to "$HOME/.claude/skills"
      else
        echo "  跳过 claude（未检测到 ~/.claude）"
      fi
      ;;
    agents)
      if [[ -d "$HOME/.agents" ]]; then
        install_to "$HOME/.agents/skills"
      else
        echo "  跳过 agents（未检测到 ~/.agents）"
      fi
      ;;
    *)
      echo "  未知目标 '$t'，跳过（可选: dsh / claude / agents）" >&2
      ;;
  esac
done

if [[ ${#installed[@]} -eq 0 ]]; then
  echo "没有安装到任何位置。" >&2
  exit 1
fi

echo
echo "安装完成。验证："
for d in "${installed[@]}"; do
  echo "  $d  ($(find "$d" -type f | wc -l | tr -d ' ') 个文件)"
done

echo
echo "下一步：重启会话/新建对话，然后说「帮我测一下这个中转站有没有掺水」。"
echo "隐私提醒：Key 只通过 RELAY_KEY 环境变量或 --key-stdin 传入，不要写进任何文件。"
