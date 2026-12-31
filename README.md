# Agent Eval Toolkit

在 Codex 中设计对话专项评测，使用 Cortex Eval 取答和评分，再复核问题、生成报告和归档。首次体验可用合成数据，全程留在本机。

## 一分钟体验

Windows 解压后双击 **start.cmd**。它优先使用 Codex 自带 Python，也可以直接在项目根目录用 Python 3.11+ 执行以下命令，无需安装第三方包。

    python -X utf8 toolkit.py --sample-joint

打开新建的 demo-*/H1.html 和 H2.html。H1 使用本地关键词规则，H2 追加模拟人评分。每次使用新目录，另有 Markdown、CSV、飞书 XML 预览和快照。已安装 openpyxl 时还会生成 Excel。不会调用模型、修改业务数据或发布文档。demo.py 保留最初的四题静态示例。

也可以直接把这段话交给 Codex。

> 读取 agent-eval/SKILL.md，使用离线演示跑 10 题共情，生成 H1、H2 两版，解释一条分歧并给我看板链接。

## 换题、盲评和回放

examples/topics.json 提供共情、意图澄清和自然收尾，每组 6 个模板与 10 个场景组合。每次从一个专项抽取 1–60 题，--seed 可改变抽题顺序。演示使用正式题库校验、抽题、输入组卷、补评资格判断、报告校验和渲染模块。取答由输入指纹选择模板，规则分为两个关键词的命中数。演示分数不代表模型能力。

    python -X utf8 toolkit.py --topic 共情 --count 60 --repair
    python -X utf8 toolkit.py --topic 意图澄清 --count 20 --blind
    python -X utf8 toolkit.py --topic 自然收尾 --count 45

- --repair 模拟首题裁判超时，检查补评预算并沿用原回复。snapshot.json 保存事件记录。
- --blind 只把 blind.csv 给评分人。E 列填写整数 0、1、2，保留其余列和 UTF-8 CSV 格式。执行终端打印的回收命令获得 H2。快照含机评分，请勿发给盲评人。
- 回放时使用下面的命令，将路径替换为真实目录。仅接收自己生成的合成快照。完整性校验只能检测意外改动。

    python -X utf8 toolkit.py --replay "demo-示例/snapshot.json"
    python -X utf8 toolkit.py --replay "demo-示例/snapshot.json" --form "demo-示例/blind.csv"

## 正式环境

1. 将完整的 cortex-eval 源码与本仓库并排放置，按该项目说明安装依赖。Windows 使用 Codex 表格运行时，非默认位置用 AGENT_EVAL_NODE_HOME 指向含 bin 和 node_modules/@oai/artifact-tool 的 Node 目录。
2. 使用相同的 Python 解释器执行下面两条命令。自检会在临时目录用合成题库试组一题，验证实际 Cortex 导入格式及 Excel 审核表。没有 Cortex 的电脑仍可使用前面的演示。

        python -m pip install -r requirements.txt
        python -X utf8 preflight.py --synthetic

3. 获得授权后将完整 v1.1 题库放到 评测资产库/版本/v1.1/，应含文件指纹.json。v1.1-internal379 是另一版本，请勿改名替代。启动本机 Eval、Main，配置实际取答端点、裁判、数据库和独立复核环境。飞书交付另需本人授权的 lark-cli。运行下面的只读自检。未显式指定 --synthetic 时缺少授权题库会停止。--local 检查默认 Main 端口、数据库、取答端点和裁判配置，缺项时返回失败。端口可达不能证明模型可用。

        python -X utf8 preflight.py --local

4. 在 Codex 中读取 [Skill](agent-eval/SKILL.md) 和 [执行说明](agent-eval/references/execute.md)。核对模型、服务方、预算、题目、审核和接收范围后再授权。首次建议使用下方请求。

> 先检查本机实际部署与题库。准备 6 题自然口语化专项，选 H2，先 5 题后 1 题。独立复核后列出模型、裁判、外发数据、调用上限和费用风险，等我确认。只交付本地，不发布飞书。

正式 H2 使用 Excel 盲评表，按表内判据评分，原名保存回收。历史任务回放需要原始快照、相应数据库与匹配的复核记录。使用 execute.py auto --offline，输出目录应与任务同盘。禁止复制旧授权或凭证。详见 [验收范围与复测方法](ACCEPTANCE.md)。
