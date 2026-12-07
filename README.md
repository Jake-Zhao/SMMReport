# 锂价日报 Skill（lithium-daily-brief）

每天工作日 17:50 采集 SMM 全品类现货价（55 个品种、8 大板块）与广期所期货结算价，
生成定版 2 页 A4 PDF 日报（定调 + 今日操作 + 异动 + 全品类价格表），
聊天与 Gmail 邮箱双发给采购团队。

## 用法

```bash
cd runtime
/home/hatch/workspace/puraio-it-workshop/.venv/bin/python brief_pdf.py
# stdout 三行：定调行 / 今日操作行 / PDF 绝对路径
```

必须用带 playwright 的 Python（系统 `python3` 找不到 playwright）。
详见 `SKILL.md`（每日流程、定调/操作规则、基差口径、邮件发送配置）。

## 目录

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 技能本体：流程、规则、邮件配置、踩过的坑 |
| `DISTILLED.md` | 来历档案：决策、口径、纠错记录、逐日定调存档 |
| `runtime/` | 现行运行包：`brief_pdf.py`、`daily_brief.py`、工具包工作副本、最新日报样例 |
| `toolkit/lithium-daily-report/` | 工具包 v1.3.4 原始版（未改动） |
| `references/` | 《锂价深度分析》PDF/HTML（操作规则来源） |
| `cron/` | 定时任务定义（工作日 17:50，任务正文全文） |
| `lithium-daily-brief-skill-v1.1.0.zip` | 打包版：本目录全部内容（含历史库与 PDF，见下） |

## 二进制文件说明

历史价格库（`runtime/work/data/metal_prices.db`）、种子库、深度报告 PDF 与日报 PDF
是二进制文件，不随文本快照进仓库——它们都在随附的 zip 包里。
直接用 zip 部署即可获得完整运行包。

## 版本

- v1.1.0（2026-12-07）：运行命令改用 venv python；蒸馏档案续记至 12-04；
  价格获取频率分类（48 每日 / 7 每周）。
- v1.0.0（2026-11-18）：首次蒸馏成包。
