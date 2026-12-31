# Agent Eval Toolkit

面向对话 Agent 的专项评测工具。支持设计测试题和判分标准、组卷、执行、盲评校准与结果分析。

## 快速开始

在项目根目录让 Codex 读取 [SKILL.md](agent-eval/SKILL.md)，例如：

> 请使用 agent-eval 设计 5 道澄清意图测试题，给出逐题评分标准。仅设计，不执行。

[执行说明](agent-eval/references/execute.md)介绍了如何对接 Cortex Eval。真实运行前请核实本地服务、权限、预算和数据使用范围。文档中的原工作区预授权不适用于其他用户或环境。

本仓库只包含可迁移的 Skill。项目题库、真实对话、任务记录、凭证及飞书交付配置需在本地单独管理。

## 首次使用

在仓库根目录使用 Python 3.11 或以上版本。Windows 可使用 Codex 自带的 Python。下列命令均在仓库根目录运行。

### 只看报告，无需账号和题库

    python -X utf8 demo.py

打开新建的 demo-*/H1.html 和 H2.html，另有 Markdown 版。4 条合成对话使用预设回复、机评分和人评分，调用正式的报告校验与渲染模块。H1 展示纯机评，H2 展示人机分歧。演示不执行模型取答、真实评分或人工表格回收。

### 离线回归

    python -m pip install -r requirements.txt
    python -X utf8 -m unittest discover -s checks/phase5

覆盖报告、H2 统计、飞书草稿与交付校验，不向飞书发布。这里只包含原验收中的部分测试。

### 接入授权项目

1. 使用与本项目并排的 cortex-eval 完整源码，按该项目说明安装依赖。正式实跑还要准备可用的本地数据库、Cortex Main、取答端点、裁判与独立复核环境。
2. 经项目授权后将完整的 v1.1 题库放在本仓库的 评测资产库/版本/v1.1/，目录下应有文件指纹.json。内部试用包的 v1.1-internal379 属于另一版本，不要改名替代。题库和凭证不提交 Git。
3. Excel 依赖 Codex 自带的 Node 和 @oai/artifact-tool。非默认位置用 AGENT_EVAL_NODE_HOME 指向含 bin 和 node_modules 的 Node 运行时目录。飞书交付另需 lark-cli 和本人授权。
4. 运行下面第一条命令，核验题库、试组一题并生成临时 Excel。第二条额外只读检查本机 Eval 配置、Main 端口和数据库。可用 --port 指定 Eval 端口。端口可达无法证明模型身份或授权有效。

    python -X utf8 preflight.py

    python -X utf8 preflight.py --local

### 实跑验收顺序

让 Codex 读取 agent-eval/SKILL.md，先准备一个 6 题专项，首批 5 题、后续 1 题。先核实模型、接收方、用量与审核结果，再由本机用户授权。H1 检查实际回复、分数与报告是否逐题对应。H2 用独立任务检查盲评表、填写回收、人机分歧和报告。异常恢复需在隔离环境注入故障并核对调用次数。飞书交付需单独授权，核对文档回读和本地报告。历史回放另需原任务快照和相应数据库。以上步骤均不由 demo.py 或 preflight.py 自动执行。
