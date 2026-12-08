# 定时任务定义：lithium-daily-brief

重建定时任务时照此文件，不要凭记忆改写。

| 字段 | 值 |
|---|---|
| id | `lithium-daily-brief` |
| title | 锂价日报（短版） |
| mode | task |
| enabled | true |
| owner | `goal:lithium-daily-brief` |
| schedule | weekly，Mon–Fri，17:50:00，timezone Asia/Shanghai，flexible_time = false（钉死） |
| timeout_secs | 1200 |
| delivery | 本技能所在侧聊（SMM 日报，chat_id `1a2f2a81-8697-4b4d-a1b4-1c3a35a2e3e7`） |
| predicted_connector_permissions | `[{connector: gmail, method: users.messages.send}]` |

时间为什么是 17:50：日报基差与操作规则依赖广期所当日结算价
（15:00 收盘、傍晚才齐）；13 点档跑只能用昨日结算，Jake 2026-11-05 已否决。

## 任务正文（原文）

生成并发送今日「锂价日报」给 Jake（PDF 定版格式），聊天与邮箱双发，步骤：

1. 运行命令：`cd ~/workspace/lithium-report && /home/hatch/workspace/puraio-it-workshop/.venv/bin/python brief_pdf.py --current-only`（内部先跑 lithium-daily-report 工具包完成当日 SMM 价格采集与广期所期货结算对齐，再生成 PDF 简报；全程约 5 分钟，耐心等它结束）。必须用这个 venv 的 python：系统 `python3` 找不到 playwright（`PYTHONNOUSERSITE=1` 时连 `~/.local` 的用户包也被忽略），2026-11-24 至 11-26 连着三天首次运行都因此失败，改用 venv 后才跑成；本任务正文已于 2026-11-27 改为 venv 命令。脚本 stdout 输出三行：定调行、今日操作行、PDF 文件的绝对路径（文件名形如 锂价日报_YYYY-MM-DD.pdf，日期为数据日）。
2. 聊天发送：给 Jake 发一条消息，正文只放 stdout 的前两行（定调 + 今日操作），再把第三行的 PDF 文件作为附件附上（附件行格式：![锂价日报](sandbox://<第三行的路径>)，路径原样使用）。不要把全品类价格表贴成文字，不要加任何分析或长报告。
3. 邮箱发送：运行 `/opt/hatch/bin/hatch_gws_cli gmail +send --to 'yulong.zhao1@aesc-group.com,qifei.zhong@aesc-group.com,hui.liu7@aesc-group.com,ming.tang3@aesc-group.com' --subject '锂价日报 <数据日>' --body '<stdout 前两行>' --attach '<第三行的 PDF 路径>'`，其中 <数据日> 取 PDF 文件名中的 YYYY-MM-DD。邮件正文与聊天正文相同（两行），不要增减内容。
4. 若邮箱发送失败或结果未知（命令中断、返回不明确），不要直接判失败：先运行 `/opt/hatch/bin/hatch_gws_cli gmail +triage --query 'subject:锂价日报 <数据日>' --max 3 --format json`，若能查到这封已发送邮件，视为发送成功、不补任何失败注；确实查不到，才在聊天消息末尾补一行「（注：今日邮箱发送失败，PDF 先在此查收）」。不要反复重发邮件，也不要因此 withholding 聊天里的日报。
5. 若第 1 步脚本以非零退出码结束或输出以「⚠️」开头，把那一行失败说明原样发给 Jake，并补一句会次日再试；不要拿旧 PDF 冒充今日日报，也不要发邮件。
6. 按北京时间判断数据日。节假日无当日核心现货时，不发送旧日报；缺期货但当日现货通过校验时，只发明确标注基差未核实的现货简报。

## 备注

- 运行时目录 `~/workspace/lithium-report/` 与技能包 `runtime/` 一一对应；
  换机部署时把 `runtime/` 放到该路径即可（或改任务正文第 1 步的 cd 路径）。
- 授权实情见 SKILL.md「邮件发送能力」一节：发信仍会弹确认卡
  （只有发送/不发送），这是平台现状，不是任务配置问题。

> 源码更新说明：正式执行必须成功退出并返回三行，PDF 文件名必须是当日（北京时间）的正式文件。
> 历史预览不发送；缺核心当日现货时不重用旧附件。此文件是部署说明，不会自动修改现行调度。

> 发布前核对 48 项当日日频和 7 项有效周频；缺失、过期和异常不能计作有效。短版只报经核实的近月合约。

> 白天需要查看上一交易日版时，使用 `--previous-only`（或普通入口自动回退）；上交易日版不进 17:50 的自动群发流程。
