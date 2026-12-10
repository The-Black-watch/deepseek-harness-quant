# data/inbox/ — 外部文件导入收件箱

把**已经下载好的**数据文件复制到本目录，然后在 GUI「数据 → 外部文件导入」点「扫描并导入」，
或命令行：

```bash
python data/import_external.py --inbox --check   # 预览（不写库）
python data/import_external.py --inbox --apply   # 真正写入
```

支持格式：`.csv .tsv .txt .xlsx .xls .parquet .json`
（编码/分隔符/工作表自动嗅探；中文表头、ts_code、trade_date 等写法都能认）

## 能自动识别的 6 类目标表（见 config/import_targets.yaml）

| 目标 | 写入 | 需要列（最少） | 导入后解锁 |
|---|---|---|---|
| `daily_bar` | bars.db · daily_bar | code, date, close | 机会池扫描 / 动态回测 / 因子横截面 |
| `quality` | finance_quality.db · quality | code, period + 财务指标 | Beneish 风控 / F-Score / sim_tracks / pool_layers |
| `finance_report` | finance.db · finance_report | code, period + 利润表摘要 | 基础池 ROE 过滤 / 三池架构 |
| `valuation` | finance.db · valuation | code, trade_date + pe/pb/市值 | 个股评级「估值」维度 |
| `stock_basic` | stock_basic.db · stock_basic | code | 代码→名称 / 行业 / ST 过滤 |
| `hist_mv` | hist_mv.db · hist_mv | month, code, circ_mv | 回测按真实市值分层 |

## 说明

- 代码写法随便：`600519.SH` / `600519 / sh.600519 / 600519.XSHG` 都会统一成 `600519.SH`
- 日期写法随便：`20261209 / 2026-12-09 / 2026/12/9` 都会统一成 `2026-12-09`
- 百分数与小数自动换算（例如 ROE 写 `8.5`(百分数) 或 `0.085`(小数) 都能入库到同一口径）
- 成交量若单位是「手」，导入时勾选/加 `--volume-unit lot`（×100 转股）
- 重复导入幂等：按主键 `INSERT OR REPLACE`，不会产生重复行
- 本目录内容已加入 `.gitignore`：**用户自带数据不会进版本库**（数据边界，见 AGENTS.md）

详细契约与列名别名见 `config/import_targets.yaml`。
