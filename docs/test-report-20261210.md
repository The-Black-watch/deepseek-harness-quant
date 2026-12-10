# 全功能测试报告（2026-12-10）

> 范围：DSHQuant 全站功能走读 —— 页面 / API / 写接口 / 引擎 / CLI / 模块导入。
> 环境：Linux（pyenv 3.11.1），数据目录 `data/demo`（演示数据），实例 <http://127.0.0.1:8787>
> （nginx → `serve_inner.py:8788`）。
> 结论：**核心链路全部可用**；发现 9 类缺陷，已修复 8 类并回归通过，1 类（缺失源码）需人工补回。

---

## 一、测试方法与新增脚本

| 脚本 | 作用 | 用法 |
|---|---|---|
| `validation/smoke_test_all.py` | 全量 GET 路由冒烟（页面 + `/api/*` + 静态资源），JSON 合法性 / NaN / 未替换占位 / 数据缺失分级 | `python validation/smoke_test_all.py [--base URL] [--heavy]` |
| `validation/smoke_test_post.py` | 写接口功能测试 + 副作用校验 + **自动备份/回滚**（logs/output/report/subj_quant.db） | `python validation/smoke_test_post.py` |
| `validation/smoke_test_import.py` | 243 个 Python 模块逐个**隔离子进程 import**（超时保护） | `python validation/smoke_test_import.py` |
| `validation/ui_smoke.js` | 页面内联脚本运行冒烟（本报告顺带补齐 DOM 桩） | `node validation/ui_smoke.js ui_v2/pages/pitch.html` |

回归基线（修复后）：

```
GET 冒烟   127 项 → 通过 112 / 数据缺失降级 3 / 遗留路由 404 共 7 / 跳过(重接口) 5
POST 测试   32 项 → 全部通过（审批/撤回/卖出/标签/否决/AI 入池/牛散记录/导入/反代）
模块 import 243 项 → 失败 20（明细见 §四）
页面        12 个 ui_v2 页面 + 40 个旧看板 → 全部 200，资源引用 0 个 404
```

---

## 二、已修复缺陷（8 类，均有回归验证）

### 1. `strategy/portfolio.py` CLI 全不可用（崩溃）
`nargs="+"` 配 `metavar=("CODE","PRICE","REASON")` 元组 → argparse 直接抛
`ValueError: length of metavar tuple does not match nargs`，`--sync / --status / --sell` 全部失效。
→ 改为 `metavar="CODE PRICE [REASON]"`。验证：`--status` 正常打印持仓 3/5。

### 2. 板块研究台板块名错乱（数据错误）
`data/sector_research.py::_load_sector_detail` 把行业名硬切成 `(ind[:3], ind[3:])`：
`交通运输` → `交通运 / 输`，`开发区` → `开发区 / ""`，前端显示 "交通运 · 输"。
→ 代码与名称同取行业全名（join key 一致，前端无需改动）。验证：48 个板块名全部正确。

### 3. 板块研究台缺数据时整页 500
`_daily()` 缺 `output/daily_close.parquet`、或有 `finance.db` 无 `finance_report` 表时，
`/api/sector_research/stock`、`/analyze` 直接 500，连只依赖日线的「板块择时」也看不到。
→ ① 新增数据通道 `data/build_daily_close_pivot.py`（本地行情库 → 收盘价宽表，
711 交易日 × 5210 只，3.7s）；② `/analyze` 五段计算各自 try，返回 `degraded` 列表分块降级；
③ 底层 sqlite/文件报错翻译成可执行中文提示（`_sector_err`）。

### 4. `main.py` 五个子命令是空壳 + 缺配置直接崩
README 写的 `update/validate/screen/backtest/report` 实际只打印"模块开发中——当前为骨架"；
且 `config/params.yaml` 缺失时 `FileNotFoundError` 直接崩（违反"缺失不崩溃"）。
→ 重写为「装载配置 + 委派」：`update→dev_auto.py --update`、`validate→validation/test_feasibility.py`、
`screen→factors/opportunities/scan.py`、`backtest→backtest/bt_runner.py`、`report→data/daily_report_auto.py`，
多参数原样透传；配置缺失自动回退 `params.yaml.example` 并提示。

### 5. `/api/export_data` 永久失败（日报页导出按钮）
路由调用 `report/export_center.py`，该文件在仓库中不存在 → 恒返回 `ok:false`。
→ 新增 `report/export_center.py`：Excel 7 个 sheet（择时/持仓/审批/机会池/Pitch/科技/远期池）+ HTML 海报，
数据全部来自现有产出文件，缺失的分块标注「未生成」。验证：接口与 POST 均返回 `ok:true`。

### 6. `.gitignore` 误伤源码（缺模块的根因）
`report/` 整目录被忽略 → `report/*.py` 源码（`daily_signal`、`export_center`）进不了版本库，
干净检出后 `/api/signal`、导出、`strategy/paper_tracker.py` 永久缺模块。
→ 改为 `report/*` + `!report/*.py`（只忽略运行产物，保留源码）。

### 7. Windows 硬编码缓存路径（跨平台不可用）
`backtest/bt_runner.py`、`backtest/backtest_script1.py`、`data/backfill_delisted.py`、
`data/fix_st_flags.py` 用 `r"data\cache"` → Linux/macOS 下指向不存在的目录。
→ 统一走 `data.cache.CACHE_DIR`（`LWQUANT_CACHE_DIR` > `params.yaml` > 默认）。

### 8. 回测缺库时报错不可诊断 + 单实例锁静默失效
- `bt_runner._q()` 缺库只报 `unable to open database file` → 前置成
  "缺少数据文件 …/hist_mv.db —— 先跑 data/build_hist_mv.py"。
- `data/bulk_loader.py`：`data/logs` 不存在时写锁抛异常被吞成"放行"；`_pid_alive` 只有 Windows
  `tasklist`（Linux 恒 False）→ 补 `mkdir(parents=True)` + POSIX `os.kill(pid, 0)` 分支。

（附：`validation/arch_check.py` 的 detail 在通过项上也打印"缺失: xxx"，已修；`validation/ui_smoke.js`
补 `querySelector/classList/location.search/sessionStorage` 等桩，页面误报从 10 个降到 0。）

---

## 三、需要人工处理（未改代码）

### A. `report/daily_signal.py` 缺失（唯一真缺的源码）
`strategy/paper_tracker.py`、`/api/signal`、`validation/stress_same_source.py`、
`stress_pitch_aggregation.py` 都依赖它，本仓库（含 `dist/`）内无任何副本。
`.gitignore` 已修好，恢复该文件即可一次性复活上述 4 处。

### B. 数据缺席导致的功能不可用（非代码缺陷）
| 功能 | 依赖 | 现状 |
|---|---|---|
| 回测（`/backtest` 动态回测） | `hist_mv.db`（流通市值，2020-06 起） | 缺库 → 已给中文提示 |
| 板块研究台强因子 / 个股诊断 | `finance.db:finance_report`（Tushare 财报） | finance.db 为 0 字节 → 分块降级 |
| 竞价因子 `/api/live/auction` | 供应商分钟线 | 无数据 → 降级提示 |
| Pitch 候选 0 只 | 演示数据仅 5219 只中的少量 + 无财报 | `pitch_v2` 无候选属数据侧 |

补齐路径：接 Tushare token → `python main.py update`（全链），或 `data/build_hist_mv.py` /
`data/build_unified_db.py` / `data/build_daily_close_pivot.py` 单独补。

### C. 7 个遗留 404 接口（当前无前端消费）
`/api/beneish`、`/api/winrates`、`/api/signal`、`/api/audit`、`/api/sim`、`/api/pool_hist`、`/api/take_profit`
—— 已全站检索确认 ui_v2/deck 的 JS 均未调用，属旧链路残留。建议删除或返回空结构。

### D. 缺失依赖 / 失效脚本（模块 import 失败 20 项归类）
| 类别 | 数量 | 说明 |
|---|---|---|
| `py7zr` 未安装 | 4 | 7z 分钟线管道（`data/*_7z*.py`），requirements 未声明 |
| `report.daily_signal` 缺失 | 3 | 见 §三-A |
| `No module named 'core'` | 4 | `validation/cta_*.py`、`gen_backtest_charts.py`、`retail_hot_verdict.py` 引用不存在的顶层 `core` |
| import 期就干重活 | 2 | `data/build_factor_panel_full.py`、`data/build_market_sentiment.py` 无 `__main__` 保护 |
| 端口占用 | 2 | `serve.py` / `serve_inner.py` 启动即 import 场景（预期） |
| 数据依赖 | 5 | `delisted_list.csv`、`hist_mv`、日期类型比较等，均需真实数据 |

### E. 测试脚本腐化（数据变了测试没跟）
`validation/stress_decide_api.py` 硬编码 `603929.SH(revalue)`、`603163.SH(tech_sentiment)`，
当前 pitch 池里已无这些代码 → C2a/C2b 误判"L0 门控失效"。
实测门控本身正常：防御期（score=30）对 `tech_sentiment` 严格 403 + `gate.defensive`，
恢复期放行。建议改成从 `/api/pitch_v2`、`/api/live/tech` 动态取代码（符合动态化铁律）。

---

## 四、功能走读结论（逐模块）

| 模块 | 结论 | 证据 |
|---|---|---|
| 门户 / 决策页 / 持仓 / 因子 / 日报 / 数据 / 回测 / 控制台 / ETF / 多池 / 主观量化 / 说明 | ✅ 200 + 脚本运行无异常 | 12 个 ui_v2 页面全通过；旧看板 40 个全 200 |
| 审批链 `/api/decide` | ✅ buy/drop/undo/L0 门控/并发 | POST 32 项全过；并发 10/10 不丢记录 |
| 持仓 `/api/portfolio` + `/sell` | ✅ | 卖出不存在标的不崩溃（404 + 中文原因） |
| 主观量化 标签/否决 | ✅ 写入→读取→撤销 | `add_tag`/`add_veto`/`remove_veto` 往返一致 |
| AI 选股 / 牛散决策入池 | ✅ | `ai_select` 入池 + `skip_reason` 今日不选；林园记录解析 1 条 |
| 因子池 / 机会扫描 / 择时 / 风控 | ✅ | scan 产出 5 条 breakout；`risk_agent` Kelly/ATR 正常；`timing` 793 天状态切换 |
| 回测引擎 + 归档 | 🟡 | `bt_report.archive` 正常（JSON+HTML+列表）；`run_backtest` 缺 hist_mv.db |
| ETF 映射 | ✅ 页面 + `/api/etf_map` | 17.6KB 相关性/pitch 结果可读；重算需外网 ETF 行情 |
| 数据导出 | ✅（本次补齐） | `/api/export_data` → xlsx 10.8KB + poster 3.1KB |
| HARNESS 控制台 / 反代 | ✅ | `/control` 200；`/api/proxy/` 反代 3080 通 |
| CLI `main.py` | ✅（本次重写） | help/委派/配置兜底均验证 |
| 数据更新链 `dev_auto.py --update` | ✅ | 11 步全链跑完（审计→因子池→信号→看板→增量→择时→扫描→巡检） |

---

## 五、复现命令

```bash
# 全站 GET 冒烟（含重接口）
python validation/smoke_test_all.py --base http://127.0.0.1:8787 --heavy

# 写接口功能测试（自动备份 + 回滚）
python validation/smoke_test_post.py

# 全模块 import
python validation/smoke_test_import.py --json output/_smoke/import_smoke.json

# 页面脚本冒烟
node validation/ui_smoke.js ui_v2/pages/pitch.html

# 本仓补数据通道（板块研究台/主观量化依赖）
python data/build_daily_close_pivot.py
```
