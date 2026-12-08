# 锂价日报 Skill（lithium-daily-brief）

工作日 17:50 采集 SMM 全品类现货价（55 个品种、8 大板块）与广期所期货结算价，
生成定版 2 页 A4 PDF 日报（定调 + 今日操作 + 异动 + 全品类价格表）。
生成脚本只输出文件和摘要；仓库内的定时示例仅向已配置的聊天投递。

## 用法

```bash
# 首次安装（在仓库根目录）
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r runtime/work/requirements.txt
python -m playwright install chromium

# 正式入口：只生成当天通过校验的日报
python runtime/brief_pdf.py --current-only
# stdout 三行：定调行 / 今日操作行 / PDF 绝对路径
```

已有虚拟环境时，直接使用已安装上述依赖的 Python 即可。
详见 `SKILL.md`（每日流程、定调/操作规则、基差口径）。

## 目录

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 技能本体：流程、规则、踩过的坑 |
| `DISTILLED.md` | 来历档案：决策、口径、纠错记录、逐日定调存档 |
| `runtime/` | 现行运行包：`brief_pdf.py`、`daily_brief.py`、工具包工作副本、最新日报样例 |
| `toolkit/lithium-daily-report/` | 工具包 v1.3.4 原始版（未改动） |
| `references/` | 《锂价深度分析》HTML（操作规则来源） |
| `cron/` | 聊天定时投递示例（工作日 17:50） |

## 二进制文件说明

历史价格库（`runtime/work/data/metal_prices.db`）、种子库、深度报告 PDF 与日报 PDF
由运行端单独保存，不随源码分发。更新现有部署时，
从 main 同一提交同步整个 runtime 源码（含新模块和 scripts），保留原有 work/data 与历史库；
不要用旧版打包文件或仓库样例数据覆盖运行数据。仓库提交本身不会替换现有定时任务工作目录。

## 版本

- v1.2.4（2026-12-08）：日频和周频趋势均按实际报价顺序连线；仓库中的投递示例仅保留聊天。
- v1.1.0（2026-12-07）：运行命令改用 venv python；蒸馏档案续记至 12-04；
  价格获取频率分类（48 每日 / 7 每周）。
- v1.0.0（2026-11-18）：首次蒸馏成包。

## 日报正确性更新

- PDF 和文本共用定调、异动及基差逻辑。短版只显示核实的近月结算、合约代码、日期和来源，不显示未能证实身份的主连。
- 先选近月、后找报价。按[广期所合约规则](https://www.gfex.com.cn/gfex/sytslqhhy/202307/9ad927b8ec4c458594e172fd1ada2a9b.shtml)，
  当前交割月第 10 个交易日收盘后才到期；报表在次日或其后才滚动。
  以当前合约 10 个不同且已完成的当月结算交易日作为到期证据；历史不足就不提前跳月。
  若所选合约缺同日结算，显示缺失且不触发操作；主连数据缺失不影响已核实的近月。
- 按配置核验 48 个日频和 7 个周频的产品名称、分组、适用的 SMM ID、非空单位和报价。
  日频必须为同一数据日，周频允许最多 7 个自然日。缺失、过期、重复或错配均有单独统计；正式入口不发送不完整的现货报价。
  仅缺期货时可产合格现货日报，并暂停对应提示。历史预览显式标识，不走发送。
- 短版只跑到事实包，不再依赖长版叙事；直接的数据校验失败会阻止短版。
  当外部人工基准日期不匹配时，状态是未比对，不当成外部验证通过。

离线检查：

```bash
python -m unittest discover -s tests -v
python runtime/work/scripts/run_daily.py --demo --facts-only --out-dir "$(mktemp -d)"
cd runtime
python brief_pdf.py --no-collect   # 需已安装 Playwright Chromium；只读现有事实包生成预览
```

## 采购市场证据 Agent

独立只读 CLI 和本地 MCP，不改变现行日报定时任务、不写采购单据。
[试运行方法、RAG 与采购上下游对接设计](docs/procurement-market-agent.md)。

### 未齐先出：上一交易日版与价格趋势

- `python runtime/brief_pdf.py`：当天 48 项日频与 7 项有效周频均通过校验时用当天；否则用上一交易日的完整快照。两类文件命名不同，不把上日行情写成今日操作。
- 已提前确认当日未齐时，可用 `python runtime/brief_pdf.py --previous-only --data-dir <持久化数据目录>`，不联网。节假日等特殊日历请传已核实的 `--previous-trading-date YYYY-MM-DD`；不会用更老的记录冒充。
- 仓库内的 17:50 聊天投递示例用 `--current-only`，只允许投递当日齐全版。仓库改动不会自动更换现行任务的部署。
- PDF 趋势仍查截至数据日的 30 个自然日。日频与周频均按实际报价顺序连接有效工作日报价，横向不为无报价日留位；不补休市日或缺失价格，不按日重复周报价。
- `brief_archive.sqlite3` 保存在 `--data-dir`（缺省 `runtime/work/data`），保存日期、品种、单位、来源与凭证。持久化目录应放在部署目录之外定期备份，数据与原始导出**不要上传到公开仓库**。旧库只经人工核对和显式 `--legacy-db 原库 --receipt 凭证` 导入作为历史趋势参考，不自动当作完整日报。采集失败的中间文件不会进入历史库。
- SMM 对外页面有历史报价，但访客受登录/权限遮罩的内容、没有明确日期的图表序列不入库。优先使用已归档日报与 SMM 授权下载的数据。授权 CSV 可按批增量导入：
  ```sh
  python runtime/brief_history.py --archive /path/brief_archive.sqlite3 --authorized-csv /path/history.csv
  ```
  UTF-8 表头为 `name,product_id,spec,date,unit,price,receipt`；基础金属 ID 和规格留空，其他品种严格匹配 `runtime/work/scripts/product_catalog.py`。实际报价日期为 YYYY-MM-DD。重复品种/单位/报价日不增计。也可用 `--verified-facts FILE --receipt SOURCE` 引入已核实的完整事实包。

### 周更版式、报价来源与独立验收

日频主表只放 48 个日频品种；7 个周更品种单列，显示**实际报价日、最新价、较上次实报变化、30 天趋势**。两表均不逐行显示覆盖数或点数，数据核验不变。较上次按同品种同单位计算，旁边标明对比日；旧库参考点只保留在趋势图，不用于最新价或对比；没有上一条已核实报价则显示「—」，不写成日涨跌或补出日价格。

新的工作目录用 `python -m pip install -r runtime/work/requirements.txt` 准备依赖，再运行 `python -m playwright install chromium`。若已有可执行的 Chromium，可设 `SMM_CHROMIUM_EXECUTABLE`；系统应有 Noto Sans CJK SC 或同等中文字体，用 Poppler `pdfinfo`、`pdftotext` 核查成品。

```bash
python -m unittest discover -s tests -q
python runtime/brief_pdf.py --previous-only --data-dir /path/to/quotes --output-dir /path/to/pdfs
```

离线验收（只用合成数据，不连接报价源或定时任务）：

```bash
python tests/offline_pdf_demo.py --output-dir /tmp/smmreport-demo
```

demo 在目标目录中写入**不可当作实际行情**的历史预览 PDF（可加 `--stress-movers` 验证 48 项全部异动时仍为两页），不写正式档案。验收时检查 A4 两页、日频 48 与周频 7 行、实际报价点连线、周更对比日期和历史预览标识；挂起或失败不能算通过。
