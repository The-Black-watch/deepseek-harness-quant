# -*- coding: utf-8 -*-
"""DeepSeek HARNESS Quant · 主入口（CLI）

用法：
    python main.py update      数据更新（盘后增量：审计→因子池→信号→看板→增量行情）
    python main.py validate    P0.5 因子可行性验证（入场券，强制先做）
    python main.py screen      每日机会扫描 + 三池更新（--pitch 输出 Pitch 候选）
    python main.py backtest    回测（科技三因子 / 大市值三因子，自动归档 output/backtest_archive/）
    python main.py report      生成日报（report/daily_report_<date>.md，Web 日报页数据源）

设计：本入口只做「参数装载 + 委派」，各能力实现在对应包内，避免第二套逻辑：
    update   → dev_auto.py --update
    validate → validation/test_feasibility.py（P0.5 可行性对照）
    screen   → factors/opportunities/scan.py
    backtest → backtest/bt_runner.py
    report   → data/daily_report_auto.py
多余参数原样透传给被委派的脚本（例：python main.py screen --types value）。
"""
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 子命令 → 被委派脚本（相对仓库根）
COMMANDS = {
    "update": ("dev_auto.py", "--update"),
    "validate": ("validation/test_feasibility.py",),
    "screen": ("factors/opportunities/scan.py",),
    "backtest": ("backtest/bt_runner.py",),
    "report": ("data/daily_report_auto.py",),
}


def load_config():
    """读配置：params.yaml 优先，缺失回退 params.yaml.example（干净检出/演示模式不崩溃）"""
    try:
        import yaml
    except Exception:
        return {}, None
    for name in ("params.yaml", "params.yaml.example"):
        p = BASE_DIR / "config" / name
        if not p.exists():
            continue
        try:
            cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as e:
            print(f"[警告] 配置 {name} 解析失败：{e}")
            continue
        if name.endswith(".example"):
            print(f"[提示] 未找到 config/params.yaml，已回退模板 {name}"
                  f"（复制为 params.yaml 后可填自己的数据源凭据）")
        return cfg, name
    print("[警告] 未找到任何配置文件（config/params.yaml[.example]），使用内置默认")
    return {}, None


def main():
    argv = sys.argv[1:]
    cmd = argv[0] if argv else "help"
    passthrough = argv[1:]
    print(f"[DeepSeek HARNESS Quant v2.5] 命令: {cmd}")

    cfg, cfg_name = load_config()
    if cfg:
        sources = (cfg.get("data") or {}).get("sources") or {}
        print(f"配置已加载（{cfg_name}）: 数据源={list(sources.values())}"
              if sources else f"配置已加载（{cfg_name}）")

    if cmd not in COMMANDS:
        print(__doc__)
        return 0 if cmd in ("help", "--help", "-h") else 2

    script, *default_args = COMMANDS[cmd]
    target = BASE_DIR / script
    if not target.exists():
        print(f"[错误] 委派脚本不存在：{script}（仓库不完整？）")
        return 1
    args = list(default_args) + passthrough
    print(f">>> 执行 {script} {' '.join(args)}")
    r = subprocess.run([sys.executable, "-X", "utf8", str(target), *args])
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
