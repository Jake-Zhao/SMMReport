---
name: lithium-daily-brief
description: "锂价日报：每个工作日采集 SMM 全品类现货价（55 个品种、8 大板块）与广期所期货结算价，生成定版 2 页 A4 PDF 日报（定调 + 今日操作 + 异动 + 全品类价格表），聊天与 Gmail 邮箱双发给采购团队。含确定性定调/操作规则、基差口径、邮件发送与核查流程、定时任务定义。用于锂价日报的日常生成、发送、补发、改版与故障排查。"
metadata:
  version: "1.2.3"
  requires:
    - "python>=3.9"
    - "openpyxl"
    - "playwright（Chromium，PDF 渲染）"
    - "pypdf（A4 页数校验）"
    - "Gmail 连接器（hatch_gws_cli）"
---

# 锂价日报（Lithium Daily Brief）

给动力电池企业采购团队的每日锂价简报。立场是**买方**：我方是原材料消费者，
跌价是利好、涨价是成本压力。日报只回答三件事：今天什么调、今天怎么买、哪些品类异动。
不要写成市场评论，不要加长报告——Jake 已明确否决重型报告（深度报告只作规则底稿存档）。

## 目录布局

```
lithium-daily-brief/
├── SKILL.md              ← 本文件
├── DISTILLED.md          ← 本技能的来历：全部决策、口径与纠错记录（改版前必读）
├── runtime/              ← 现行运行包（脚本的工作目录就长这样）
│   ├── brief_pdf.py      ← 现行入口：采集 + 生成 PDF，stdout 输出三行
│   ├── daily_brief.py    ← 文本版（已被 PDF 版取代；brief_pdf 从它 import collect()）
│   ├── work/             ← lithium-daily-report 工具包工作副本
│   │   └── data/         ← facts.json、metal_prices.db（历史库）、期货结算史
│   └── briefs/           ← 产出的日报 PDF（锂价日报_<数据日>.pdf）
├── toolkit/lithium-daily-report/  ← 工具包 v1.3.4 原始版（未改动，作对照与重置用）
├── references/           ← 《锂价深度分析》PDF/HTML：操作规则的来源（第 7 章）
└── cron/                 ← 定时任务定义（时间、正文全文、投递目标）
```

运行时把 `runtime/` 整体放到工作区（现行部署在 `~/workspace/lithium-report/`，
其中 `work/`、`brief_pdf.py`、`daily_brief.py`、`briefs/` 与此一一对应），
脚本用相对路径找 `work/data/facts.json`，不要拆散。

## 早出报告与保存历史

- 当日现货未齐时，按上一个交易日的完整数据重新生成 PDF。页首及输出明确写「上一交易日版」和实际数据日；不能把两天的日频混起来，也不把昨天的操作当成今天指令。
- 提前确认价格未齐，可在持久化目录上运行 `python brief_pdf.py --previous-only --data-dir <目录>`。特殊节假日传 `--previous-trading-date YYYY-MM-DD`（事先核实）；上一交易日不全就报缺，不再向前冒用。
- PDF 趋势为截止报价日的 30 个自然日。日频按实际日期画线，已知交易日缺点断开；周频按真实报价日画点。不要拆开包后把访客遮罩或没有日期的序列拿来补空。
- `brief_archive.sqlite3` 在可写持久化目录，不入 GitHub；`brief_history.py --authorized-csv` 支持授权导出分批补数，也可用 `--legacy-db 原库 --receipt 凭证` 导入已人工核验的旧库作为趋势参考。上一交易日正式回退必须有可信快照或可追溯有效来源的完整报价，不把旧库的标签或当次采集失败的中间产物当作验证。
- 以下是 17:50 正式分发流程，使用 `--current-only`；提前生成的上一交易日版不走原群发。

### 周更报价展示

日频表仅列 48 个日频品种，7 个周更品种统一放入「周更报价」独立区。逐行展示实际报价日、最新价、较上次实报价变化和对比日期；30 天趋势只画实际报价，不逐行显示覆盖数或点数；缺价提示与采集检查保留。旧库导入的参考点不参与最新价或对比。无上一条同品种同单位的已核实报价则显示「—」，不写成持平。周频不参与日频异动。

发布前先通过独立代码复审，再由无先前对话上下文的执行者按 README 从新目录离线验收。可使用 `python tests/offline_pdf_demo.py --output-dir /tmp/smmreport-demo`，明确标注合成数据且禁止分发，不接触正式邮件或报价库。

## 每日正式分发流程

1. **生成**：`cd <runtime> && /home/hatch/workspace/puraio-it-workshop/.venv/bin/python brief_pdf.py --current-only`，约 5 分钟。
   必须用这个 venv 的 python：系统 `python3` 找不到 playwright
   （`PYTHONNOUSERSITE=1` 时连 `~/.local` 的用户包也被忽略），
   2026-11-24 至 11-26 连着三天首次运行都因此失败，改用 venv 后才跑成；
   定时任务正文已于 2026-11-27 改为 venv 命令。
   内部先跑工具包 `work/scripts/run_daily.py` 做 SMM 采集 + 广期所结算对齐 +
   `build_facts.py` 写 `work/data/facts.json`，再渲染 PDF。
   - 短版使用 `run_daily.py --facts-only`，事实包成功后退出，不经过长版叙事。
   - `--no-collect` 只用于历史预览，文件名以“预览_”开头且明确禁止发送。
   - 脚本 stdout 固定三行：定调行 / 今日操作首条 / PDF 绝对路径。
   - 脚本以非零退出或输出以「⚠️」开头 = 当日无日报：把失败行原样报 Jake、
     说明次日再试，**不许拿旧 PDF 冒充、不许发邮件**。
2. **交付前核查**：确认 48 项日频和 7 项周频均有效，并分列缺失、过期、异常。周频最多可沿用 7 个自然日且显示实际报价日。
   数据日为电池级碳酸锂当日现货报价日，PDF 文件名取它。日报不以 55 行占位冒充 55 个有效报价。
3. **聊天发送**：正文**只放定调 + 今日操作两行**，再附 PDF
   （`![锂价日报](sandbox://<PDF 绝对路径>)`）。不贴价格表文字、不加分析。
4. **邮箱发送**：见下方「邮件发送能力」。正文与聊天完全相同（两行），带 PDF 附件。
5. 正常入口按北京时间要求核心现货报价为当日，节假日无新数据不重发旧日报。仅缺期货时可产当日现货简报，但对应基差与触发提示停用。

## 定调与操作规则（确定性，代码在 runtime/brief_core.py）

规则源自深度报告第 7 章，改规则先改代码、再改这里，两处必须一致。

**定调**（按优先级）：
- 碳酸锂连跌 ≥2 日 → 「下行未止，碳酸锂连跌 N 日」
- 连涨 ≥2 日 → 「反弹中，碳酸锂连涨 N 日（待确认）」
- 当日涨幅 ≥0 但趋势仍为跌 → 「跌势暂停，止跌观察」
- 近 5 日涨跌幅绝对值 ≤1.5% → 「横盘企稳」
- 其余 → 「方向未明，震荡看待」

**今日操作**（最多 3 条，按顺序触发）：
- 碳酸锂单日跌幅 ≥3% → 不在大跌日抄底，等明日确认再动
- 近月基差率 ≥3% 且价格止跌（当日涨幅 ≥ −0.3%）→ 可小比例锁价（≤近月用量 20%），大头仍留现货
- 近月基差率 ≤1% → 现货定价权转强，适合压价谈长单公式
- 默认 → 现货按需分批买，未锁敞口保持未来 1–2 个月用量的 30%–50%；不锁固定价、不建多头套保
- 连跌 ≥4 日 → 在默认条之外补一条：分批节奏可略加密，但不一次性锁满

**基差口径**：基差额＝现货−期货结算价；基差率＝基差额÷现货，必须同日。
早于官方到期前不顺延；先确认应使用的最近交割月，再读该合约同日结算。未取到就显示缺失，不拿下一月顶替。
短版只显示已核实近月、结算日期、价与来源；不从结算价相等、成交量或持仓量猜主连。未拿到主连不丢掉已核实近月。
没有可核验近月基差时不输出相应触发操作；缺失日涨跌不作持平，不触发止跌锁价条件。

## 邮件发送能力（本技能的配置）

- **通道**：Gmail 连接器 CLI（发件账号 ericzhang4102c@gmail.com）。
  Outlook 路径已弃用——个人域名发件会被 AESC 企业网关静默拦截
  （2026-11-05、11-09 两次核实「已发出」但收件人从未收到、无退信），不要再走。
- **收件人（4 人，AESC）**：
  `yulong.zhao1@aesc-group.com, qifei.zhong@aesc-group.com, hui.liu7@aesc-group.com, ming.tang3@aesc-group.com`
- **命令**：
  ```bash
  /opt/hatch/bin/hatch_gws_cli gmail +send \
    --to 'yulong.zhao1@aesc-group.com,qifei.zhong@aesc-group.com,hui.liu7@aesc-group.com,ming.tang3@aesc-group.com' \
    --subject '锂价日报 <数据日>' \
    --body '<定调行>
  今日操作：<首条>' \
    --attach '<PDF 绝对路径>'
  ```
- **发送核查（铁律，2026-11-10 误报教训）**：发送命令中断或结果不明确时，
  **先查已发送再下结论**，不许直接判失败、不许盲目重发：
  ```bash
  /opt/hatch/bin/hatch_gws_cli gmail +triage --query 'subject:锂价日报 <数据日>' --max 3 --format json
  ```
  查到即视为成功；确实查不到，才在聊天消息末尾补一行
  「（注：今日邮箱发送失败，PDF 先在此查收）」。
- **授权实情（2026-11-16 Jake 截图 + 产品文档订正，此前说法作废）**：
  Jake 已三令「邮件发送始终授权，不用再问」——执行时不要在聊天里逐封向他确认，
  直接发。但 Gmail 发信确认卡**只有「发送 / 不发送」两个键，没有「始终允许」选项**，
  且本任务的 Gmail 常设许可至今未建立（在册的只有 yulong 单收件人许可与一条已弃用的
  Outlook 任务级许可），所以定时任务发信时仍会弹卡、需要 Jake 点一次「发送」。
  - 不许再告诉 Jake「在卡片上选始终允许」——那个选项不存在，是助手臆测，已被截图证伪。
  - 常设许可统一在「设置 > 权限」管理，助手只有只读查看权、不能代建。
  - 若某日权限状态变化（list_active 出现 Gmail + Lithium Daily Brief 任务级许可），
    以实测为准更新本节。

## 定时任务

- 工作日周一至周五 **17:50（Asia/Shanghai，钉死、不弹性）**。
  13 点档曾被否决：基差依赖当日结算价，13 点跑只能用昨日结算，口径就错了。
- 定义全文见 `cron/lithium-daily-brief-cron.md`（含任务正文六步、投递目标、
  connector 权限预测），重建任务时照抄，不要凭记忆改写。
- 任务关联目标 `lithium-daily-brief`；运行日志写当日 `~/memory/YYYY-MM-DD.md`
  （时间戳一律 UTC+8）。

## 已踩过的坑

- 两路采集进程并发写同一个 `work/data/`（服务重启导致）→ 发现时杀掉较晚启动的一路。
- 把发送命令的「中断」误报成「发送失败」（2026-11-10，实际已发出）→ 见上方核查铁律。
- facts.json 结构：`items[]`（品种/板块/均价/单位/涨跌幅_pct/报价日/
  trend{streak_dir, streak_len, chg_5obs_pct}）、`near_basis[]`（电池级碳酸锂：
  近月合约、近月目标日、实际结算日与结算来源）、`meta`（report_date、counts、futures_date）。
  改解析代码前先按这个结构核对。
- PDF 渲染依赖 Playwright Chromium；渲染失败先查 Chromium 是否可用，再查数据。
  若报 `ModuleNotFoundError: playwright`，先确认用的是 venv python
  （见上「每日流程」第 1 步），不要在系统 python3 上重装。

## 相关

- 工具包自身的说明在 `toolkit/lithium-daily-report/SKILL.md` 与 `README.md`
  （它产单页 HTML 日报 + Excel；本技能的日报 PDF 是在其 facts 之上的定版短版，
  两者不要混用）。
- 全部来历与逐日定调存档见 `DISTILLED.md`。
