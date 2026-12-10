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

---

# 第二轮：深度分析（静态 / 契约 / 数据边界 / 架构合规）

第一轮解决"能不能用"，第二轮回答"为什么、有没有隐患"。新增两个审计脚本：
`validation/audit_field_contract.py`（字段契约）、`validation/audit_payload_richness.py`（充盈度/新鲜度）。

## 一、前后端字段契约：0 真实缺口

36 个被页面消费的 API，逐一把「页面里 `d.xxx` 引用过的字段」与「真实响应里出现过的键」对拍：

- 检出的 20 个"缺口字段"全部是**错误分支/防御分支**（`error`、`hint`、`err`、`stale`），
  或者页面本身就写了双形态兼容（`Array.isArray(d) ? d : (d.decisions || [])`）
- 结论：API 驱动渲染的字段契约是干净的，页面不会因为字段改名而静默渲染成 `—`

## 二、接口充盈度 / 数据新鲜度：无空壳

47 个接口全部可用，**0 个空壳（充盈度 <20%）、0 个数据超期（>14 天）**。
充盈度最低的几处是业务本身如此（持仓的目标价/止损价为空、观察池样本少），不是故障。

> 这也解释了第一轮"200 但看起来没数据"的观感：接口都返回了真实结构，
> 是**演示数据体量小**导致条目少，而不是接口坏了。

## 三、静默异常审计：338 处 `except: pass`

`deck/live_api.py` 107 处、`factors/opportunities/scan.py` 31 处、`stock_check.py` 18 处……
这是"接口永远 200 + 空数据"的根因层：上游数据缺失时错误被吞掉，页面拿到空结构也无法区分
「今天没机会」和「数据没跑」。

建议（未改，避免过度重构）：关键链路（择时/持仓/机会池）至少在响应里带 `degraded` 标记，
本报告已按这个模式改造了板块研究台（`/api/sector_research/analyze` 返回 `degraded: [...]`）。

## 四、静态分析：3 个未定义名，1 个是真 bug

`pyflakes` 全仓扫描（排除 harness/）结果：128 未用导入、46 无用变量、36 无占位 f-string、
**3 处未定义名**：

| 位置 | 性质 | 处置 |
|---|---|---|
| `fetch_all_2y.py:191` `sqlite3` | **真 bug**：`import sqlite3` 只在 `already_done()` 内局部导入，`main()` 收尾汇总段调用 → 每次全量下载跑完必 `NameError` | 已补模块级导入 |
| `data/build_market_sentiment.py:36` `stats_pctile` | 死代码（`... if False else None`） | 已清理 |
| `validation/gen_backtest_charts.py:65` `cash` | 死代码（`if False` 分支引用后定义变量） | 已清理 |

## 五、数据边界体检：演示数据只覆盖 2 年全市场

`data/demo/bars.db` 的真实构成（务必知道，否则会得出错误结论）：

| 口径 | 覆盖 | 说明 |
|---|---|---|
| `adjust='none'` | 2002-01-04 ~ 2026-12-10，6049 行 | **仅 1 只股票**，只是占住了日历 |
| `adjust='qfq'` | **2024-12-10 ~ 2026-12-09，485 个有效交易日** | 全市场 5224 只 |
| 日有效股票 | 中位 5101 只；2024 年 226 天仅 57 只（爬坡期） | 2024-12-10 起才 >1000 只 |

推论（重要）：
1. **README 里的 17 年回测、ICIR/胜率数字在本检出里不可复现**——那来自作者本机全量数据
   （Tushare 协议禁止再分发），演示数据只够跑 ~2 年窗口。
2. 任何因子结论在演示数据上只代表 2024-12 之后。
3. 换手率 turn 在 `qfq` 行里从 2024 起才有效——比"2019 前缺失"这条边界更窄，报告需按实际窗口标注。

## 六、回测引擎端到端验证：修掉 2 个挡路缺陷后跑通

为绕开"缺 hist_mv.db"，用**合成市值库**（等权 circ_mv，仅测试脚手，已删除）把链路跑到底：

**发现的两个缺陷**（已在 `backtest/bt_runner.py` 修复）：
1. `_load_pool()` 把有效交易日门槛硬写 `COUNT(*)>=1000`（≈5 年），且市值库月份硬写 `'2020-12'`。
   数据窗口短于 5 年时 → **每只都被判"数据不足" → 股票池 0 只 → 下游 `KeyError: 'annual_return'`**。
   → 阈值改为按「窗口内日均 ≥100 只的交易日数 × 60%」自适应（下限 60 / 上限 1000，全量数据行为不变）；
     月份缺失时回退库内 `MAX(month)`；空池前置成可执行中文错误。
2. `run_backtest` 空池不报错，一路走到 `compute_metrics` 才崩（错误信息毫无指向性）→ 已前置拦截。

**跑通结果**（tech3 / Top5 / 300 只 / 2024-12-10~2026-12-09）：

```
年化 -2.47% | 回撤 -21.07% | 夏普 -0.08 | 胜率 50.7% | 样本 485 天 | 股票 300 只 | 超额年化 -0.63%
```

按 `backtest-acceptance` 口径：年化 ≤ 0 → **❌ 无效**（且样本仅 485 天、市值用合成值，只能证明"链路通"，不能证明策略）。
归档链路同步验证：`archive()` 写出 JSON + 4.8MB HTML → `/api/live/backtest_archive` 的 `latest/history` 正确列出
→ `/backtest` 页可读（合成结果已从归档删除，避免污染你的历史记录）。

## 七、架构铁律（AGENTS.md）合规审计：2 处违规，已改

| 铁律 | 现状 | 处置 |
|---|---|---|
| ①前端禁止硬编码业务数据 | 全站无硬编码股票代码 ✅；但 `factors.html` 把策略下拉写死成 `tech3/script1` ❌ | 改为读 `/api/live/backtest_strategies`，并自动应用 `defaults`、按 `instant` 禁用批处理策略。现在 `config/strategies.yaml` 新增策略会自动出现在下拉里（当前 5 个） |
| ②阈值必须配置化 | L0 防御期阈值 `40` 同时硬编码在 `deck_server.py`、`decide.js`、`timing_system.py` 三处 ❌ | 新增 `data/app_config.py`（全站配置读取唯一入口，缺失回退 `.example`）；阈值落到 `config/params.yaml: risk.defensive_score_min`；`/api/live/timing_dash` 下发 `gate.defensive_score_min`，前端同源读取 |

**验证**：把 `defensive_score_min` 临时改成 60 → 择时 53.1 分下买 `tech_sentiment` 被后端 403 拦截
（提示里带配置键）→ 改回 40 → 同一笔放行。阈值真正做到了"改配置即生效"。

## 八、性能画像（本机、演示数据）

| 接口 | 中位耗时 | 备注 |
|---|---|---|
| `/api/live/funnel` | 127ms | 唯一每次都重算的接口（无缓存） |
| `/api/live/ranks` | 1ms（冷启 757ms） | 结果有缓存，首个请求慢 |
| `/api/live/realtime` | 10ms / 238KB | 载荷最大 |
| 其余页面与 API | 1-9ms | 良好 |

真实全量数据下的绝对耗时会高一个量级，`funnel` 与 `ranks` 冷启动值得加预热或落盘缓存。

---

# 第三轮：静默失败改造（接口降级可见化）

第一轮把"能用的修好"，第二轮挖出根因层——**338 处 `except: pass` 让接口永远 200**，
页面分不清「今天没机会」和「数据没跑」。本轮把关键链路的静默吞异常改成**显式降级**。

## 一、机制（新增 `deck/err_hint.py`）

```python
@degraded_api                      # 装饰器：入口重置收集器 + 异常兜底 + 挂 degraded 字段
def live_holdings():
    try: ...
    except Exception as e: deg_add("持仓名称/行业补全(stock_basic)", e)   # 记一段降级，不中断
```

- 正常：响应多两个字段 `degraded: [{part, error, hint}]` / `partial: true`（健康时 `partial: false`）
- 整函数异常：返回 `{ok: false, error: <人话>, hint: <补数据指引>}`，**不再 500**
- 线程安全（`threading.local`，deck_server 是多线程 HTTP）；
  嵌套调用（门户 → 择时）时父接口自动带上子接口的降级项（递归深度计数，不互相清空）
- 报错人话化收敛到一处：14 类常见缺失（`finance_report`/`hist_mv`/`stock_basic`/`daily_close.parquet`…）
  → 具体到"跑哪个脚本"；`deck_server._sector_err` 也改为委托它，全站单一实现

## 二、改造范围（33 处静默吞 → 显式降级，覆盖择时/持仓/机会池/门户）

| 接口 | 改造点 | 段名（页面可见） |
|---|---|---|
| `/api/live/timing_dash` | 9 | 择时分位序列、情绪温度序列、行业宽度序列、拥挤度序列、月历窗口、季节性加分… |
| `/api/live/holdings` | 7+2 | 持仓底表、持仓名称/行业补全(stock_basic)、行业敞口、现价/收益回填、**实时价(新浪)**… |
| `/api/live/opp` | 6 | 机会池↔Pitch 同源标记、类型降权标记、策略标注卡片、每日信号、系统建议补位 |
| `/api/live/portal_dash` | 11 | 门户·五池/择时/决策链/简报、全球轮动防守信号、择时红绿灯、API 健康度… |

## 三、前端可见化

- `ui_v2/core/render.js` 新增 `LW.render.degradedNote(d)`（统一渲染成一行橙色提示：
  哪几段缺数据 + 人话原因 + 补数据指引）
- `ui_v2/assets/app.css` 新增 `.deg-note` 样式
- 接入 3 个关键页：**门户**（`#deg-slot`）、**Pitch 决策台**（三路数据源 `Promise.all` 的降级项合并）、**持仓页**

## 四、验证

| 验证项 | 结果 |
|---|---|
| 健康态不误报 | 4 个接口全部 `partial=false`、`degraded=[]` |
| 故障注入：机会池数据源抛 `no such table: finance_report` | `ok=false` + 人话 + `hint`（原本静默空结构） |
| 故障注入：`stock_basic` 打不开 | `partial=true`，仅「持仓名称/行业补全」一段降级，**持仓 15 条照常返回** |
| 故障注入：装饰器嵌套 | 子段降级会被父接口一并带出，互不覆盖 |
| 全量回归 | GET 127 项：通过 112 / 数据缺失降级 3 / 遗留 404 共 7；12 个页面脚本全 OK |
| 字段契约对拍 | 依然 0 真实缺口（新增的 3 个 `forEach` 是 `Promise.all` 数组方法，已在审计脚本里排除） |

## 五、未改造的部分（有意保留）

`deck/live_api.py` 其余 70+ 处、`factors/opportunities/scan.py` 31 处等**非聚合计算内部**的
`except: pass` 保持原样——它们多为可选增强（配色/排序/单因子兜底），改成降级只会刷屏。
判断标准：**数据源级依赖**（读文件、读库、取行情）才记降级；**展示级增强**保持静默。

---

# 第四轮：浅色主题（深色 → 浅色系列）

用户要求「颜色换为浅色系列」。整个 ui_v2（12 页 + 组件 + 样式）从深色科技风改为浅色商务风。

## 一、改法：语义 token 优先，色值映射兜底

1. **先改语义层**（`ui_v2/assets/ui_common.css: :root`）——所有页面引用的都是变量，改这里等于换肤：

| token | 旧（深色） | 新（浅色） | 语义 |
|---|---|---|---|
| `--bg` | `#0a0a0b` | `#f5f6fa` | 页面底 |
| `--navy` | `#f4f4f5` | `#161a22` | **文字**主色（深色主题里它是"白字"，浅色里必须变深） |
| `--muted` | `#a1a1aa` | `#6b7280` | 次级文字 |
| `--line` | `rgba(255,255,255,.08)` | `rgba(17,24,39,.10)` | 分隔线 |
| `--gold/--green/--red` | `#f2c94c/#4ade80/#eb5757` | `#b45309/#16a34a/#dc2626` | 语义色（浅底需加深才读得清） |
| 新增 | — | `--surface:#fff` / `--surface-2/3` / `--txt/--txt-2` / `--accent` | 面与文字分层 |

2. **再扫硬编码色值**（约 600 处，散落在 CSS 与 12 个页面的内联 `style="..."`）：
   按「面 / 边框 / 文字 / 语义色」四类做映射替换（`#16161a→#ffffff`、`#2a2a30→#e4e6ef`、
   `#f4f4f5→#161a22`、`rgba(255,255,255,.08)→rgba(17,24,39,.10)` …）。
   关键约束：`#ffffff`（白字）**不能盲替换**——它在渐变按钮/徽章上是正确的白字，只改压在
   深色面上的那些；靠下面的对比度审计逐个揪出来。

3. **细节收尾**：导航栏由深色渐变改白底+浅描边；卡片 `.v2-card` 从灰底 `#f1f2f7`
   改**白底+浅描边**（浅色主题里卡片应"浮起来"而不是"凹下去"）；行情滚动条的元素颜色
   （`deck/live_ticker.js` 的 `#52c41a/#38bdf8/#faad14/#ff4d4f`）全部换成浅底可读版；
   禁用按钮改灰底灰字。

## 二、验证方式：真实浏览器审计（新增脚本）

`validation/theme_contrast_audit.py`（Playwright + Chromium，真渲染）：

- **对比度**：逐元素算 前景/背景 亮度比，`< 2.2` 记为"几乎看不见"（白字压白底这类）
- **深色大块**：面积 > 5000px² 且背景亮度 < 110 的元素 = 漏改的深色面板
- **主题判定**：读 body 计算色，判断页面是否真的变浅
- 顺带按页截图到 `output/_theme/`，方便肉眼核对

```
12 个页面：body_bg = rgb(245,246,250)（浅）· 低对比元素 0 · 深色大块 0 · 深色底页面 0
```

关键元素实测（Playwright 取计算样式）：

| 元素 | 背景 | 文字 |
|---|---|---|
| body | `rgb(245,246,250)` 浅灰 | `rgb(57,64,79)` 深灰 |
| `.v2-card` 卡片 | `rgb(255,255,255)` 白 | `rgb(57,64,79)` |
| `.v2-h h1` 标题 | — | `rgb(22,26,34)` 近黑 |
| `.lt-bar` 行情条 | `rgb(241,243,249)` | `rgb(57,64,79)` |

## 三、回归

| 套件 | 结果 |
|---|---|
| 全站 GET 冒烟 | 127 项：通过 112 / 数据缺失降级 3 / 遗留 404 共 7（与换肤前一致） |
| POST 写接口 | 32/32 通过 |
| 页面脚本冒烟 | 12 个页面全 OK（0 报错） |
| 字段契约 | 无新增缺口 |
| 主题审计 | 低对比 0 / 深色块 0（换肤前基线：低对比 123、深色块多页） |

## 四、未覆盖

`deck/dashboard_*.html`（40 个旧看板模板）仍是深色——它们不在 ui_v2 路由主链路（多数已 301
到 v2 页面），本次未改。需要一并浅色化的话，同一套映射脚本可直接套用。

## 五、补丁：渐变面上的文字（用户实测反馈）

**现象**：浅色主题上线后，「市场拥挤度 2.8%」旁的说明文字、门户择时条上的"M 项滞后"看不见——
背景是品牌蓝紫渐变条（`.v2-summary`），文字却是浅色主题的**深灰**（`--muted:#6b7280`）。

**根因**：换肤时把 `--muted/--navy2/--gold` 全局改成了浅底可读的深色值，
但品牌渐变条（蓝/紫）上的文字需要**浅色**才能读——同一套 token 在两种底色上语义相反。
第一版审计脚本还**跳过了所有渐变背景**，所以这类问题完全没被检出。

**修法**（两层）：
1. **CSS 局部重定义变量**（不动任何内联 style，不外溢到渐变条以外）：

```css
.v2-summary { --muted: rgba(255,255,255,.86); --navy:#fff; --navy2:#e6e9ff;
              --gold:#fde68a; --green:#bbf7d0; --red:#fecaca; }
.v2-summary .mini, .v2-summary .tag { color: rgba(255,255,255,.88); }
```
2. **审计脚本升级**：渐变底取**第一个色标**作为近似底色算对比度；文字带 alpha 时先与底色混合；
   跳过 `background-clip:text` 的渐变文字（那是文字不是底色）与透明字。

同时修掉 `撤销` 按钮（`#9aa1b1→#d7dae4` 浅灰渐变配白字 → 改次级按钮：浅灰底+深字）。

**结果**：12 页 低对比 0 / 深色块 0；实测计算样式「市场拥挤度 2.8%」= `rgb(255,255,255)`（白字压蓝底）。

## 六、顺带修掉的真故障：数据更新期间榜单 500

排查上述问题时发现 `/api/live/ranks` 偶发 `{"error":"database disk image is malformed"}`。
根因不是数据损坏，而是**只读连接用了 `immutable=1`**：当另一个进程正在写 `bars.db`
（实测 `fetch_all_2y.py` 正在灌 600MB+ 数据、有 rollback journal 在途）时，
`immutable=1` 会读到半成品镜像 → sqlite 报 malformed。

修法（`data/rank_live.py::_ro`）：优先普通只读连接（`mode=ro` + `query_only` + 探活查询，
`timeout=15` 容忍短暂写锁），打不开才退回 `immutable=1`。修复前 3 次请求全部 500，
修复后连续 3 次 200（1.06s）。

---

# 第五轮：用户实测问题修复（搜索无数据 / 数据未更新 / 6 项滞后）

## 一、股票搜索"结果不对、没有数据"

**现象**：搜任意股票，四维里估值/风控全是空，综合评级一律 **E「回避」**（罗莱生活当天是突破类全市场第 1 名，也判回避）。

**根因**：`factors/opportunities/stock_check.py` 的评级是 `四维相加 → 80/70/60/50 绝对分档`。
但 `finance.db` / `finance_quality.db` 在本环境是 0 字节（无 Tushare 财报），
估值(15分)、风控(30分)两维**恒为 0**，分母 100 永远凑不满 → 再好的票也掉到 E 档。

**修法**（可用维度归一化 + 缺数据显式标注）：
1. 先判每维「数据是否可用」（机会池可读 / 风控有质量或 Beneish / 技术有均线 / 估值有 PE·PB·ROE）
2. 只在**可用维度**上归一化：`分 = 100 × 观测分 / 可用维度满分之和`
3. 可用维度 < 2 → 评级 `N/A`「数据不足，无法评级」，不硬给结论
4. 有维度缺失 → label 加「（数据不全）」，并返回 `data_gaps` 让前端说明缺什么

前端 `ui_v2/components/search.js` 同步：缺数据的维度不再显示「0 分」，改为
「无数据」+「未计入评级」，顶部加一行「⚠ 本次评级未计入：风控(质量/Beneish)、估值(PE/PB/ROE)」。

实测（2026-12-10 数据）：
```
002268 电科网安（当日突破类 #1） → D/E 49 分「回避（数据不全）」
       可用维度 opportunity/tech，缺 风控、估值
```

## 二、今天的数据没有更新

**排查**：
- `bars.db` 最新只到 2026-12-09；今日（12-10）无数据
- `baostock` → **黑名单用户**（`10001011`），`akshare.stock_zh_a_hist`（东财）→ 502
- 只有新浪逐股接口（`stock_zh_a_daily`，`fetch_all_2y.py` 用的）可用，
  但**一只一请求**，5000+ 只需 30 分钟~3 小时，且被并发写锁/限流打断

**修法**：新增 `data/fetch_today_bulk.py` —— 走新浪**批量行情接口**
（`hq.sinajs.cn/list=`，一次 400 只），7 次请求覆盖全市场：

```
[1/3] 股票列表 5582 只（每批 400）
[2/3] 快照日期 2026-12-10（5221 只有成交）
[3/3] 写入 bars.db（adjust=qfq / source=sina_bulk）… 写入 5221 行，用时 50.6s
```

口径说明：前复权的最新一根 = 原始价，故当日开/高/低/收按 `qfq` 写入正确；
新浪快照无流通股本 → `turn` 留空（不伪造），次日补拉即恢复。

数据入库后重跑：机会扫描（6 条机会）、择时（52.6 分 / 2026-12-10）、榜单（5004 只）、
每日信号（决策池 6 只），门户「数据日」已显示 **2026-12-10 · 今日数据已更新**。

## 三、`6 项滞后` —— 2 项是误报，4 项是真缺数据源

| 项 | 真因 | 处置 |
|---|---|---|
| `pitch_v2` | 健康检查 glob 写的是 `pitch_v2_*.json`，实际产出是固定名 `pitch_v2.json` → **永久误报** | glob 改 `pitch_v2*.json` |
| `signal` | **`report/daily_signal.py` 源码缺失**，`dev_auto` 每轮调它都静默失败 | 新写 `report/daily_signal.py`（决策池 + 仓位闸门 + 现金比例，与 L2 卡片同源） |
| `pool_layers` | 依赖 `finance.db:finance_report`（无 Tushare 财报） | 标注「未生成·缺数据源」 |
| `sim_tracks` | 同上 | 同上 |
| `beneish` | 依赖 Tushare 历史财报包 parquet | 同上 |
| `factor_pool` | 产出脚本 `report/factor_pool_backtest.py` 不存在 | 同上 |

健康面板改为**区分两种语义**（`deck/system_live._api_health` 返回 `state=missing` + `needs`）：

```
滞后: 无
未生成(缺数据源): ['beneish', 'sim_tracks', 'factor_pool', 'pool_layers']
```
门户显示「N 项未生成（缺数据源）」，悬停给出具体依赖，不再笼统报「滞后」。

## 四、顺带修掉的并发读库事故（这才是"偶发 500"的真凶）

排查中发现大量 `sqlite3.connect("...?mode=ro&immutable=1")`：
`immutable=1` 声明"文件不会变"，于是 sqlite 跳过锁与校验；但数据更新（抓取/增量）正在提交时
文件是半成品 → 读取方报 `database disk image is malformed` → 调用方大多 `except: continue`
**静默跳过** → 表现为「数据日空白」「rank 500」「扫描报行情面板为空」。

修法：
1. 新增 `data/db.py::ro_connect()` —— 普通只读连接（`query_only` + 探活 + 写锁排队）优先，
   失败再退回 `immutable=1`；busy/locked 退避重试
2. **全仓 50 处**读取点统一改用它（含 `data/cache.py` 唯一读取入口、`scan.load_panel`、
   `rank_live`、`live_api`、`system_live`、`timing_system`、`pitch_track` …）
3. `data/cache.py` 写连接加 `busy_timeout=60000`；`fetch_all_2y.py` 单只失败不再炸整批
4. 修掉 `strategy/ranking_v2.py` 的 **D 盘硬编码绝对路径**（`D:/劳威派量化数据/cache/bars.db`
   → 开源检出直接报"unable to open database file"，三层池/精选排名全挂）
5. 修掉若干"直接以脚本运行"时的 `ModuleNotFoundError: data`（守卫导入 / 补 sys.path）

## 五、回归

| 项 | 结果 |
|---|---|
| GET 冒烟 127 项 | 通过 **113**（+1：`/api/signal` 复活）/ 数据缺失降级 3 / 遗留 404 6 |
| POST 写接口 | 32/32 |
| 页面 | 12 页全 200，脚本 0 报错 |
| 数据日 | 2026-12-09 → **2026-12-10（今日数据已更新）** |
| 健康面板 | 滞后 0 项；4 项未生成且标注依赖 |

---

# 第六轮：因子页"到底哪些真在用"（用户提问）

用户问：因子页的生命周期、相关性、质量排名这些好像没啥用到？

## 一、逐区块实测（真浏览器 + 真接口）

| 区块 | 数据来源 | 本环境有数据 | 是否影响推荐 |
|---|---|---|---|
| **净化分类**（A40/B147/C89） | `factor_dash.health.rows`（`factorpool/output/health/health_*.csv`） | ✅ | ✅ **是**：C 类「不进入决策链」、B 类「动态符号」直接决定因子是否参与机会池打分 |
| **当前因子**（276 清单） | `factor_manifest_*.json` + health CSV | ✅ | ✅ **是**：ICIR120≥0.5 且 t≥4 → 自动 EXT 名单 → 强因子直通/顶级买点标注 |
| **风控层** | health CSV | ✅ | ✅ **是**：弱有效/失效因子参与机会池分数降权 |
| **生命周期** | `factor_lifecycle_*.json`（外部因子池管线） | ❌ 空 | ❌ 只渲染（页面自述"生命周期数据未接入"） |
| **相关性** | `factor_corr_*.json` | ❌ 空 | ⚠ 无自动应用；只在代码注释里有一次人工去冗余记录（相关性 0.801 的两个因子择一） |
| **推荐质量** | `factor_pitch_perf.db` | ❌ 0 行 | ❌ 只渲染（因 pitch 候选无因子归因，归因覆盖 0/8） |
| **综合排名** | `/api/live/factor_ranking` 运行时合成 | ✅ 276 条 | ❌ **纯展示**，排序不参与任何推荐 |
| **动态回测** | `bt_runner` → `output/backtest_archive/` | ⚠ 需 hist_mv.db | ❌ 结果归档供人看，不回写推荐 |
| 风格轮动（净化页内） | `factor_style_rotation_*.json` | ❌ 空 | ✅ **本应参与**（boost×1.2 / trim×0.8 改扫描权重）→ 目前增强**静默不生效** |

结论：用户直觉是对的——**8 个区块里只有 3 个真正驱动推荐**，4 个是纯展示，1 个（风格轮动）本该参与但因缺产出文件而失效且没人发现。

## 二、改动：把"用不用得到"变成页面上看得见的事实

1. 新增配置 `config/factor_ui_map.yaml`(+`.example`)：每区块声明 `source / drives_decision / needs / note`
   （★动态化铁律：判定依据放配置，代码只读不写死）
2. 新增 API `GET /api/live/factor_ui_status`：探测实际产出文件 + 库表行数，返回每区块
   `present / count / drives_decision / status（参与决策｜仅展示｜未接入）/ needs`
3. 因子页顶部新增「因子页区块用途」面板：`参与决策 3 · 仅展示 1 · 未接入 8`，点开看每项明细；
   每个 Tab 标题后加状态徽章，未接入的 Tab 直接提示「该区块尚未接入：需 X」，
   对 `drives_decision=true` 但缺数据的（风格轮动）额外警告「它本应参与决策，现在增强不生效」

当前返回：

```
参与决策: tab_purify / tab_current / tab_risk
仅展示:   tab_rank
未接入:   usage / lifecycle / corr / frc_rules / alert_rules / style_rotation(本应参与) / tab_perf / tab_backtest
```

## 三、要让"未接入"变可用，只有两条路

1. **接外部因子池管线**（产出 `factor_usage / factor_lifecycle / factor_corr / frc_mine_rules /
   factor_alert_rules / factor_style_rotation`）——一次性激活生命周期、相关性、预警、风格轮动（含打权）
2. **本地自建**：
   - 相关性：需 276 因子全量面板（`data/build_factor_panel_full.py`，当前本机跑不动）
   - 生命周期：需月度 ICIR 采样历史（health CSV 每天一份，可日积月累后用 3 月斜率判趋势）
   - 推荐质量：需 pitch 候选带 `factors` 归因（当前三重过滤后 0 只，等机会池真出候选即自动填）

## 四、回归

GET 123 有效项全部通过（113 通过 + 3 数据缺失降级 + 6 遗留 404 + 5 跳过重接口）；
12 页脚本 0 报错；`/factors` 200。

---

# 第七轮：B 方案落地 —— 相关性 / 生命周期本地自建

用户选择 B（本地自建，不接外部因子池管线）。目标：把因子页那两个**永久空白**的 Tab 用本地行情算出来。

## 一、共用数据层 `data/factor_panel_local.py`

```
load_panels()     读 bars.db（双库合并、qfq、剔除前缀式代码）→ {字段: 日期×股票 宽表}
                  · 残缺日剔除（当日股票数 <200 的日子不入面板）
                  · 实测：470 日 × 5224 只，9.5s
compute_factors() 向量化算 20 个因子（3.5s）
month_ends()      月末交易日列表
```

因子库（20 个，全部"越大越强"的定义，不预设方向）：
`mom_20/60/120`、`reversal_5`、`lowvol_60`、`downside_vol_60`、`atr_20`、`near_high_250`、
`ma_diff_50/200`、`trend_slope_20`、`vol_ratio_20`、`vol_std_20`、`amihud_20`、
`turn_20`、`turn_std_20`、`turn_mid_prox`、`max_ret_20`、`skew_20`、`kurt_20`、`rps_120`

## 二、相关性 `data/build_factor_corr.py`

日频横截面 Spearman 秩相关，取**近 N 日（默认 20）均值**（单日易受极端行情干扰），
输出与页面同构的 `factor_corr_*.json`（factors / matrix / period / method / high_pairs）。

实测（2026-12-10，20 个因子，14.2s）：

```
高冗余对(|corr|≥0.6) 29 个
  mom_60 × trend_slope_20   = 0.918   ← 同期动量的两种算法，可去其一
  atr_20 × lowvol_60        = 0.898   ← 都是波动率族
  ma_diff_200 × near_high_250 = -0.881
  turn_20 × turn_std_20     = -0.880
```

## 三、生命周期 `data/build_factor_lifecycle.py`

```
① 日频 IC  = 因子横截面 vs **次日收益**的 Spearman 秩相关（T+1，无前视）
② 月末采样：取近 120 个交易日的 IC → ICIR120 = mean(IC)/std(IC)（未年化，与因子池 health CSV 口径一致）
③ 相位：近 3 月 ICIR120 斜率 >+0.05 = 增强 / <-0.05 = 衰减 / 其余稳定
④ 输出 factor_lifecycle_*.json（factors{name:{series,latest,slope_3m,phase}}）
```

实测（486 日 × 5224 只，14 个月末，90s）：

```
相位：增强 1 / 衰减 7 / 稳定 12
ICIR120 最强：turn_std_20 0.27、turn_mid_prox 0.26、lowvol_60 0.20、atr_20 0.19
衰减最快：kurt_20 -0.14、skew_20 -0.08、vol_ratio_20 -0.07
```

> 注意：行情窗口只有 ~2 年，序列偏短，相位仅供参考（脚本会在 `caveat` 字段如实标注）。

## 四、页面与状态面板

- 两个 Tab 已从「未接入」变成「仅展示」并渲染真数据（实测抓取页面文本：
  生命周期 20 个因子各带 最新 ICIR + 近3月斜率；相关性 20×20 热力图 + 44 对 |corr|>0.4）
- 契约 `config/factor_ui_map.yaml` 同步：source 指向 `data/factorpool/output/ui_data/`（API 实际读取目录）、
  needs 改为「跑本地脚本」
- **已接入每日链**（`dev_auto.run_update` 步骤 8.675）：收盘更新后自动重建，
  不会再像外部管线那样"缺文件就永久空白"

## 五、回归

GET 123 有效项全通过（113 通过 + 3 数据缺失降级 + 6 遗留 404 + 5 跳过）；
12 页脚本 0 报错；浅色主题审计 0 低对比 / 0 深色块。

---

# 第八轮：因子页 12 个区块全部接入（用户："都补上"）

上轮结束后仍有 6 项「未接入」。本轮逐个补齐，现在 **未接入 0 项**：

```
参与决策 4 项 · 仅展示 8 项 · 未接入 0 项
```

## 一、新增本地构建器

### `data/build_factor_ui_data.py` —— 治理类 4 个文件一次生成

| 输出 | 口径（全部可溯源） | 实测结果 |
|---|---|---|
| `factor_usage_*.json` | 按因子健康表分层：EXT 决策（ICIR120≥0.5 且有效）/ 排雷（反向有效）/ 暂缓（0.2≤\|ICIR\|<0.5）/ 禁用（失效·数据不足·\|ICIR\|<0.1） | ext 4 / frc 95 / deferred 44 / disabled 101 / unknown 32 |
| `factor_alert_rules_*.json` | 红=失效或 ICIR120<−0.3；橙=\|ICIR120\|<0.3 降权；黄=60日IC转负或环比掉 >0.1 | 红 116 / 橙 135 / 黄 5 |
| `frc_mine_rules_*.json` | 反向/失效因子按严重度减分（6/12/20/30 分，减分制不硬剔除） | 189 条规则 |
| `factor_style_rotation_*.json` | **当前风格 = 近 N 日「风格代表因子」横截面 IC 最强那一类**（动量/反转/低波/量能），输出 boost ×1.2 / trim ×0.8 因子清单 | 当前 **低波**（0.054）> 反转（0.045）> 量能（−0.015）> 动量（−0.042） |

风格轮动**真的接进了决策**（实测 `scan._style_weights()`）：

```
[风格轮动] 低波期 boost 3 / trim 3 因子族加权
{'lowvol_60': 1.2, 'atr_20': 1.2, 'downside_vol_60': 1.2,
 'max_ret_20': 0.8, 'vol_ratio_20': 0.8, 'vol_std_20': 0.8}
```

### `data/build_factor_perf_local.py` —— 推荐质量（换口径）

原来 join「pitch 因子归因 × 远期池业绩」，pitch 候选为 0 时永久空。
改为 **机会池触发因子 × 实际远期收益**（`opp_pool` 每条机会自带的 `factors` 字典）：

```
机会池批次 4 个 · 样本 105 条 · 标的 9 只
near_high_250 / vol_ratio / vol_contract / ma50_up / ma200_up  各 n=21，T+1 +1.95%
```
→ 写 `factor_pitch_perf.db` → `build_unified_db.py` 迁移 → `/api/live/factor_perf` 直接可读。
（T+5 现在是「—」，因为机会池才建 1-4 天，5 个交易日后自动填充）

## 二、顺带修掉的两个真 bug

1. **`build_unified_db.py` 迁移失败**：目标表是精简 schema（6/7 列），源表是完整 16 列，
   原 `INSERT INTO tbl VALUES (16 个占位)` 直接报 `table factor_pitch has 6 columns but 16 values were supplied`
   → 改为**按列名取交集**迁移。
2. **`bt_runner._q` 仍用 `immutable=1`**：数据更新期间读库报 malformed → 回测股票池空。
   改为全站统一的 `ro_connect`。

## 三、动态回测：没有市值库也能跑

`bt_runner._load_pool` 增加**流动性宇宙回退**：缺 `hist_mv.db` 时用「近 90 日累计成交额 TopN」近似，
并在返回参数里披露口径（`params.universe / universe_note`）。

实测（2025-01-02 ~ 2026-12-09）：

| 策略 | 年化 | 回撤 | 夏普 | 样本 | 口径 |
|---|---|---|---|---|---|
| tech3 | +14.49% | −26.49% | 0.81 | 469 天 | amount(近90日成交额) |
| turn_low | +16.70% | −11.30% | 0.99 | 469 天 | 同上 |

同时把**结论分级改成验收口径**：有效=年化>0 且夏普>0.5；观察=年化>0 但夏普≤0.5；无效=年化≤0
（原来只看年化≥0 就给"有效"，与 `backtest-acceptance` 不一致）。

## 四、流水线接入

`dev_auto.run_update` 新增/扩展两步：
- `8.675` 相关性（~15s）+ 生命周期（~90s）
- `8.676` 治理 4 件套（~15s）+ 推荐质量（~5s）+ 随后 unified.db 迁移

## 五、回归

GET 123 有效项全通过（113 通过 + 3 数据缺失降级 + 6 遗留 404 + 5 跳过）；POST 32/32；
12 页脚本 0 报错；7 个 Tab 逐一点击实测全部渲染真数据（净化/当前/风控/生命周期/相关性/推荐质量/综合排名）。
