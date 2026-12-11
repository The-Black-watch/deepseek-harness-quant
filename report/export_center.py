# -*- coding: utf-8 -*-
"""report/export_center.py — 数据导出中心（Excel 多表 + HTML 海报）

调用方：deck/deck_server.py 的 GET /api/export_data
    python -X utf8 report/export_center.py
产出：
    output/data_export_<ts>.xlsx   多 sheet：择时 / 持仓 / 审批记录 / 机会池 / Pitch / 牛散远期池
    output/data_poster_<ts>.html   单页海报（可截图/打印分享）

设计约束（AGENTS.md 动态化铁律）：
  · 全部数据来自 logs/ output/ 的现有产出文件（API 同源文件），不写死任何业务列表
  · 任一数据源缺失 → 该 sheet 标注「未生成」，不中断导出
"""
import glob
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUTPUT = BASE / "output"
LOGS = BASE / "logs"
TS = datetime.now().strftime("%Y%m%d_%H%M%S")


def _latest(patterns):
    """取 mtime 最新的文件（排除测试/归档残留）"""
    cands = []
    for pat in patterns:
        cands += glob.glob(str(pat))
    cands = [c for c in cands if not any(t in os.path.basename(c) for t in ("test", "done", "calib", "_old"))]
    if not cands:
        return None
    return Path(sorted(cands, key=lambda p: os.path.getmtime(p))[-1])


def _load(path):
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def collect():
    """汇总各数据源（缺失返回 None）"""
    data = {}
    data["timing"] = _load(_latest([OUTPUT / "timing_system_*.json", OUTPUT / "timing_system.json"]))
    data["regime"] = _load(_latest([OUTPUT / "dynamic_regime*.json"]))
    data["portfolio"] = _load(_latest([LOGS / "portfolio_*.json"]))
    data["decisions"] = _load(_latest([LOGS / "deck_decisions_*.json"]))
    data["pools"] = _load(_latest([LOGS / "opp_pool_*.json", LOGS / "opportunity_pool.json"]))
    data["pitch"] = _load(_latest([LOGS / "pitch_v2*.json"]))
    data["tech"] = _load(_latest([LOGS / "tech_pitch_*.json"]))
    data["track"] = _load(_latest([LOGS / "pitch_track_pool_*.json"]))
    data["report_md"] = None
    rp = _latest([BASE / "report" / "daily_report_*.md"])
    if rp:
        try:
            data["report_md"] = rp.read_text(encoding="utf-8")[:20000]
        except Exception:
            pass
    return data


def _rows_portfolio(d):
    if not d:
        return [["未生成", "logs/portfolio_*.json 不存在"]], ["代码", "名称", "状态", "入池日", "目标", "止损", "风控"]
    out = []
    for p in d.get("positions", []):
        out.append([p.get("code", ""), p.get("name", ""), p.get("status", ""),
                    p.get("entry_date", ""), p.get("target"), p.get("stop"),
                    p.get("risk_level", "")])
    if not out:
        out = [["（空仓）", "", "", "", "", "", ""]]
    return out, ["代码", "名称", "状态", "入池日", "目标", "止损", "风控"]


def _rows_decisions(d):
    head = ["日期", "代码", "动作", "备注", "目标", "止损", "环境", "环境分"]
    if not isinstance(d, list):
        return [["未生成", "logs/deck_decisions_*.json 不存在"]], head
    out = [[r.get("date", ""), r.get("code", ""), r.get("action", ""), (r.get("note") or "")[:60],
            r.get("target"), r.get("stop"), r.get("env_level", ""), r.get("env_score")] for r in d]
    return (out or [["（无审批记录）"] + [""] * 7]), head


def _rows_opps(d):
    head = ["代码", "名称", "机会类型", "评分", "涨幅%", "胜率%", "风险", "说明"]
    if not d:
        return [["未生成", "logs/opp_pool_*.json 不存在"]], head
    opps = d.get("opportunities") or []
    out = [[o.get("code", ""), o.get("name", ""), o.get("otype_name") or o.get("otype", ""),
            o.get("score"), o.get("gains"), o.get("prob") if o.get("prob") is not None else o.get("winrate"),
            o.get("risk"), (o.get("trigger_desc") or "")[:50]] for o in opps]
    return (out or [["（今日无机会）"] + [""] * 7]), head


def _rows_pitch(d):
    head = ["代码", "名称", "类型", "评分", "风控", "预估涨幅", "排名", "说明"]
    if not d:
        return [["未生成", "logs/pitch_v2*.json 不存在"]], head
    out = [[o.get("code", ""), o.get("name", ""), o.get("otype_name") or o.get("otype", ""),
            o.get("score"), o.get("risk_level", ""), o.get("upside_est"),
            o.get("rank_global"), (o.get("pitch_line") or "")[:50]]
           for o in (d.get("pitch") or [])]
    return (out or [["（今日无 Pitch 候选）"] + [""] * 7]), head


def _rows_tech(d):
    head = ["代码", "名称", "类型", "评分", "风控", "加入日"]
    if not d:
        return [["未生成", "logs/tech_pitch_*.json 不存在"]], head
    out = [[e.get("code", ""), e.get("name", ""), e.get("otype", ""), e.get("score"),
            e.get("risk_level", ""), e.get("add_date", "")] for e in (d.get("entries") or [])]
    return (out or [["（今日无科技候选）"] + [""] * 5]), head


def _rows_track(d):
    head = ["代码", "名称", "池", "决策者", "T+1", "T+5", "T+20", "状态"]
    if not d:
        return [["未生成", "logs/pitch_track_pool_*.json 不存在"]], head
    out = []
    for e in (d.get("entries") or []):
        fwd = e.get("fwd") or {}
        out.append([e.get("code", ""), e.get("name", ""), e.get("pool_type") or "",
                    e.get("persona") or "", fwd.get("t1"), fwd.get("t5"),
                    fwd.get("t20"), e.get("decided") or ""])
    return (out or [["（远期池为空）"] + [""] * 7]), head


def write_excel(sheets, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="1F2A44")
    head_font = Font(color="FFFFFF", bold=True)
    for title, (rows, head) in sheets.items():
        ws = wb.create_sheet(title=title[:28])
        ws.append(head)
        for c in ws[1]:
            c.fill = head_fill
            c.font = head_font
            c.alignment = Alignment(horizontal="center")
        for r in rows:
            # ★2026-12-11 修复：新数据结构含 dict/list 单元格（如 fwd 走势）→ JSON 序列化兜底
            def _c(v):
                if v is None:
                    return ""
                if isinstance(v, (dict, list)):
                    return json.dumps(v, ensure_ascii=False)[:200]
                return v
            ws.append([_c(v) for v in r])
        for i, h in enumerate(head, 1):
            width = max(10, min(40, len(str(h)) * 3 + 6))
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width
        ws.freeze_panes = "A2"
    wb.save(path)


def write_poster(data, path):
    t = data.get("timing") or {}
    pos = (data.get("portfolio") or {}).get("positions") or []
    pitch = ((data.get("pitch") or {}).get("pitch") or [])
    opps = ((data.get("pools") or {}).get("opportunities") or [])
    lvl = t.get("level") or "—"
    score = t.get("score")
    color = "#27ae60" if (score or 0) >= 60 else ("#f2994a" if (score or 0) >= 40 else "#eb5757")

    def card(title, rows, cols):
        body = "".join(
            "<tr>" + "".join(f"<td>{('' if c is None else c)}</td>" for c in r) + "</tr>"
            for r in rows) or f"<tr><td colspan='{len(cols)}'>（空）</td></tr>"
        return (f"<section><h2>{title}</h2><table><thead><tr>"
                + "".join(f"<th>{c}</th>" for c in cols)
                + f"</tr></thead><tbody>{body}</tbody></table></section>")

    pos_rows, pos_head = _rows_portfolio(data.get("portfolio"))
    pitch_rows, pitch_head = _rows_pitch(data.get("pitch"))
    opp_rows, opp_head = _rows_opps(data.get("pools"))
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>QuantDeck 数据海报 {TS}</title>
<style>
 body{{background:#0d1117;color:#e6edf3;font:14px/1.6 -apple-system,'Segoe UI',sans-serif;margin:0;padding:28px}}
 h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#8b949e;font-size:12px;margin-bottom:18px}}
 .kpi{{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:22px}}
 .kpi div{{background:#161b22;border:1px solid #21262d;border-radius:10px;padding:12px 18px;min-width:130px}}
 .kpi b{{display:block;font-size:22px;margin-top:2px}}
 section{{background:#161b22;border:1px solid #21262d;border-radius:10px;padding:14px 16px;margin-bottom:16px}}
 h2{{font-size:15px;margin:0 0 10px;color:#8b949e;font-weight:600}}
 table{{width:100%;border-collapse:collapse;font-size:12.5px}}
 th{{text-align:left;color:#8b949e;font-weight:500;border-bottom:1px solid #21262d;padding:6px 8px}}
 td{{padding:6px 8px;border-bottom:1px solid #1b2027}}
</style></head><body>
<h1>QuantDeck · 决策数据海报</h1>
<div class="sub">导出时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · 低频主观量化 · 非投资建议</div>
<div class="kpi">
  <div>择时档位<b style="color:{color}">{lvl}</b></div>
  <div>择时分<b style="color:{color}">{('%.1f' % score) if isinstance(score, (int, float)) else '—'}</b></div>
  <div>持仓<b>{len(pos)} 只</b></div>
  <div>Pitch 候选<b>{len(pitch)} 只</b></div>
  <div>机会池<b>{len(opps)} 条</b></div>
</div>
{card('当前持仓', pos_rows, pos_head)}
{card('Pitch 候选', pitch_rows, pitch_head)}
{card('机会池 Top', opp_rows[:15], opp_head)}
</body></html>"""
    Path(path).write_text(html, encoding="utf-8")


def main():
    data = collect()
    xlsx = OUTPUT / f"data_export_{TS}.xlsx"
    poster = OUTPUT / f"data_poster_{TS}.html"
    sheets = {
        "择时与档位": ([["档位", (data.get("timing") or {}).get("level", "未生成")],
                        ["分数", (data.get("timing") or {}).get("score")],
                        ["数据日", (data.get("timing") or {}).get("data_date", "")],
                        ["建议", (data.get("timing") or {}).get("advice", "")]],
                       ["项目", "值"]),
        "持仓": _rows_portfolio(data.get("portfolio")),
        "审批记录": _rows_decisions(data.get("decisions")),
        "机会池": _rows_opps(data.get("pools")),
        "Pitch候选": _rows_pitch(data.get("pitch")),
        "科技候选": _rows_tech(data.get("tech")),
        "远期池": _rows_track(data.get("track")),
    }
    write_excel(sheets, xlsx)
    write_poster(data, poster)
    n_rows = sum(len(r) for r, _ in sheets.values())
    print(f"导出完成: excel={xlsx.name} poster={poster.name} 行数={n_rows}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
