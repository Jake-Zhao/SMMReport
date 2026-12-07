#!/usr/bin/env bash
# 锂电行业价格日报 —— 一键安装（macOS / Linux）
#
# 用法：
#   bash setup.sh              # 装依赖 + 装 chromium
#   bash setup.sh --no-browser # 只装依赖，不装 chromium（省 150MB）

set -e

cd "$(dirname "$0")"

PY=${PYTHON:-python3}
if ! command -v "$PY" >/dev/null 2>&1; then
    PY=python
fi

echo "=== 使用解释器：$PY ==="
"$PY" --version

echo ""
echo "=== 安装 Python 依赖 ==="
"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements.txt

if [ "$1" != "--no-browser" ]; then
    echo ""
    echo "=== 安装 chromium（渲染自检用，约 150MB）==="
    "$PY" -m playwright install chromium
else
    echo ""
    echo "=== 跳过 chromium 安装 ==="
    echo "如需渲染自检，可稍后执行：$PY -m playwright install chromium"
fi

echo ""
echo "=== 安装完成 ==="
echo "运行日报： $PY scripts/run_daily.py"
echo "输出位置： ./data/lithium_daily_report.html"
