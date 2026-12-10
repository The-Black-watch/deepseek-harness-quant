#!/bin/bash
# ============================================================
# git_guard.sh — 代码改动监管守卫
# 2026-12-10 起生效。项目以 git 为唯一可信基线：
#   任何修改（人 / AI agent / 自动化脚本）改完必须提交版本。
#   未提交的改动会被本脚本点名，防止"改了就跑、出问题无法回滚"。
#
# 用法:
#   bash scripts/git_guard.sh          # 检查工作区，列出未提交改动
#   bash scripts/git_guard.sh --strict # 发现未提交改动时以非 0 退出
# ============================================================
cd "$(dirname "$0")/.." || exit 1

# 中文路径正常显示
export LC_ALL=C.UTF-8
git config core.quotepath false >/dev/null 2>&1

ST="$(git status --porcelain)"
COUNT=$(echo -n "$ST" | grep -c '^' 2>/dev/null || echo 0)
[ -z "$ST" ] && COUNT=0

# 受监管的关键文件（改动必须留痕，出现 diff 立即点名）
CRITICAL=(
  deck/live_api.py factors/risk/factor_risk.py
  data/build_distill_factors.py data/build_factor_health.py
  ui_v2/pages/control.html ui_v2/pages/portal.html
  deploy/nginx_runtime.conf deploy/start_all.sh
  start_all.sh serve_inner.py
)

echo "================ git_guard 监管报告 ================"
echo "时间: $(date '+%F %T')"
echo "当前基线: $(git log --oneline -1 | head -c 80)"
echo "未提交改动: ${COUNT} 项"
if [ "$COUNT" -gt 0 ]; then
  echo "---- 改动清单 ----"
  echo "$ST" | head -50
  [ "$COUNT" -gt 50 ] && echo "... 共 ${COUNT} 项"
  echo ""
  echo ">>> 处理要求: 确认改动后执行 git add -A && git commit -m '说明' 留痕"
  echo ">>> 若为污染(如 agent 乱改): 用 git checkout -- <file> 还原"
fi

echo ""
echo "---- 关键文件状态 ----"
DIRTY=0
for f in "${CRITICAL[@]}"; do
  if git diff --quiet -- "$f" 2>/dev/null; then
    echo "  [干净] $f"
  else
    echo "  [被改!] $f"
    DIRTY=1
  fi
done

echo "===================================================="
[ "${1:-}" = "--strict" ] && { [ "$COUNT" -gt 0 ] || [ "$DIRTY" -eq 1 ]; } && exit 1
exit 0
