# 锂电行业价格日报 · 工具包

给电池厂采购/期现团队用的**单页 HTML 日报**生成器。
采集 SMM 现货 + 期货行情，产出与总部同格式的日报。

## 30 秒上手

```bash
# 1. 装依赖（只需一次）
pip install openpyxl

# 2. 跑（一条命令出全套）
python scripts/run_daily.py

# 3. 看结果
#    输出在 ./data/lithium_daily_report.html，双击用浏览器打开
```

## 产出什么

| 文件 | 内容 |
|---|---|
| `data/lithium_daily_report.html` | **日报本体**（单页，浏览器直接看） |
| `data/lithium_daily.csv` | 55 品种当日报价宽表 |
| `data/lithium_daily.xlsx` | 汇总 + 8 个板块 sheet + 近 5 日走势矩阵 |
| `data/lithium_daily.json` | 结构化数据（含日期一致性、期货、基差） |

日报的版面固定为：
**结论首屏 → 价格明细表（分组折叠）→ 基线链条图 → 三个论点 → 期现操作 → 页脚**

每个论点后带「采购部操作建议」，期现操作章节含基差表与可切入点。

## 关于走势图历史

`seed/metal_prices.db` 是随包分发的**种子历史库**（最近 30 个交易日，1.4MB）。
首次运行时会自动复制到输出目录并初始化，
**所以你第一次跑就能看到完整的 5 日走势图**，不用等数据攒几天。

之后每天运行会持续往这个库里累积，历史越跑越厚。
删掉 `data/metal_prices.db` 即可重置（不影响单日报表）。

## 环境要求

- **Python 3.9+**（推荐 3.11/3.12）
- **openpyxl** —— 生成 Excel（必需）
  ```bash
  pip install openpyxl
  ```
- **playwright + chromium** —— 渲染自检（可选，但强烈建议）
  ```bash
  pip install playwright
  python -m playwright install chromium
  ```
  装不上不影响出报告，只是少了自动的图表越界检查。
  首次安装 chromium 约需下载 150MB。

Windows / macOS / Linux 均可，脚本不含任何平台相关代码。

## 常用命令

```bash
python scripts/run_daily.py                       # 完整流程（推荐）
python scripts/run_daily.py --no-visual           # 跳过渲染自检（没装 playwright 时）
python scripts/run_daily.py --out-dir D:/out      # 指定输出目录
python scripts/run_daily.py --no-exact            # 跳过逐品种精确取数（快，但可能跨日）
```

分步执行：

```bash
python scripts/collect_lithium_daily.py          # 只采集
python scripts/build_facts.py data/lithium_daily.json data/facts.json   # 只生成事实包
python scripts/narrative_lib.py --stamp data/facts.json data/narrative.json   # 叙事写完后绑定事实包指纹
python scripts/verify_narrative.py data/facts.json data/narrative.json   # 叙事校验
python scripts/generate_lithium_daily_report.py   # 只生成 HTML（需要有效的 narrative.json）
python scripts/verify_layout.py data/lithium_daily_report.html   # 版式自检
python scripts/mutation_test.py data/lithium_daily.json   # 变异测试（数字取自事实包、方向写反/沿用旧叙事会被拦）
```

## 流水线做了什么

```
采集（SMM 现货 + 新浪期货）
  → 外部基准交叉校验（与 iFinD / Mysteel / 东营发改委等公开报价比对）
  → 事实包 facts.json（只做确定性计算，不下结论）
  → 叙事 narrative.json（agent 读事实包撰写：标题、导语、论点、建议；数字只能用占位符）
  → 叙事校验（指纹、手写数字、方向、claims、跨日声明）
  → 生成日报 HTML（版式、图表、表格由脚本负责，文字全部取自叙事）
  → 变异测试（数字取自事实包；方向写反、手写数字、沿用旧叙事都被拦）
  → 版式自检（区块顺序 / 必备元素 / 禁止项）
  → 渲染自检（图表越界 / 标签重叠）
```

**采集后若叙事缺失或针对旧事实包，流水线以退出码 3 停下（NEED_NARRATIVE）——这是预期行为**：
由 agent 读取 `data/facts.json` 撰写 `data/narrative.json`，运行 `--stamp` 绑定后重跑。
标题和结论每天由当天数据分析得出，脚本里没有写死的标题或结论。

**各步退出码全为 0 才算成功。** 任何一项非 0 都会在末尾汇总里标出。
外部基准校验退出码 4 表示「基准日期不对齐，未比对」：不是失败，但也不算通过，只代表内部一致性通过。

## 常见问题

### 报「行情分类页连续失败，判定为限流」

SMM 行情页有频率限制。被限流时脚本会降级到列表页取数，
此时 `date_consistency` 里「非最新报价日占比」会升高。

**先看输出里的这行**：
```
[INFO] 日期一致性检查通过：48/55 行为最新报价日 (2026-10-26)
```
若占比低于 80%，横截面对比是可靠的；若明显偏低，
**等 10–30 分钟再跑一次**，或用 `--no-exact` 换更快的模式。

### 期现操作章节是空的 / 显示「本次无日期对齐的期货数据」

期货与现货必须同一天才能算基差。早上开盘后期货已进新交易日、
SMM 现货还没刷新，脚本会用期货的「昨结算价」（上一交易日收盘）对齐。
v1.3.4 补充：日 K 线比实时行情滞后一天时（如碳酸锂），若实时行情已是基准日且已出结算价，则直接用实时行情；SMM 限流返回的是验证码页（HTTP 200），采集会等待后重试，完整采集约 10–15 分钟，请一天只跑一次。

v1.3.3 起结算价取自新浪日 K 线接口，按现货基准日直接取当天和前一交易日的结算价，周末、节假日、补跑旧日期都适用；
基准日当天尚未结算（盘中）时**宁缺毋错，不出期现结论**。日 K 线不可用时才退回「昨结算」推算（只认次日或周五→周一）。

基差用期货主连**结算价**计算（不用盘中收盘价），碳酸锂另外拆成「近月基差 + 月差」：
月差是期限结构，不是套保机会，判断套保时看近月基差。其他品种暂未拆解。
等现货刷新后重跑即可。

### 渲染自检报「疑似双 Y 轴」但我确认没有双轴

这是启发式误判：小倍数图每格都有数字，最右列会越过阈值线。
本项目已通过「纵轴指数化 + 标签移到格底 + 网格收窄」规避。
若仍报，检查是否改过 `svg_sparklines` 的布局参数。

### 数据会不会被污染 / 数据库在哪

历史库在输出目录下的 `metal_prices.db`（SQLite）。
删掉它即可从零重建，不影响单日报表。
可用环境变量 `SMM_DB_PATH` 指定到别处。

### 网络访问

需要能访问：`www.smm.com.cn`、`new-energy.smm.cn`、`hq.smm.cn`、
`hq.sinajs.cn`。公司网络如有限制，需放行这几个域名。

## 目录结构

```
lithium-daily-report/
├── README.md                 ← 本文件
├── SKILL.md                  ← 完整方法论与规范（改版式前必读）
├── requirements.txt
├── setup.sh / setup.bat      ← 一键装依赖
├── scripts/
│   ├── run_daily.py          ← 一键流水线（入口）
│   ├── collect_lithium_daily.py
│   ├── build_facts.py        ← 事实包（确定性计算）
│   ├── narrative_lib.py      ← 叙事占位符渲染 + 指纹绑定
│   ├── verify_narrative.py   ← 叙事校验
│   ├── generate_lithium_daily_report.py
│   ├── verify_layout.py      ← 版式自检
│   ├── mutation_test.py      ← 变异测试
│   ├── verify_external_benchmark.py
│   ├── make_seed_db.py       ← 裁剪历史库（维护者用）
│   ├── smm_futures.py        ← 期货行情与基差
│   ├── smm_newenergy.py
│   ├── a1.py
│   ├── database.py
│   └── export_excel.py
├── seed/
│   └── metal_prices.db       ← 种子历史库（30 个交易日，首次运行自动用）
└── vendor/
    ├── verify_visual.py      ← 渲染自检（来自 huashu-excel，MIT）
    └── LICENSE.huashu-excel
```

## 给 AI 助手用

把整个目录解压到任意位置（路径可含空格和中文），
然后告诉助手「读 `SKILL.md`，按里面的流程生成日报」。
`SKILL.md` 里有完整的执行提示词模板，
以及「为什么每条规则都这么写」的说明——**改之前先读那份文档**。

## 第三方许可

`vendor/verify_visual.py` 来自 [huashu-excel](https://github.com/alchaincyf/huashu-excel)，
MIT 许可，见 `vendor/LICENSE.huashu-excel`。
其余脚本为本项目自有。
