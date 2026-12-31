# Agent Eval Toolkit

面向对话 Agent 的专项评测工具。支持设计测试题和判分标准、组卷、执行、盲评校准与结果分析。

## 快速开始

在项目根目录让 Codex 读取 [SKILL.md](agent-eval/SKILL.md)，例如：

> 请使用 agent-eval 设计 5 道澄清意图测试题，给出逐题评分标准。仅设计，不执行。

[执行说明](agent-eval/references/execute.md)介绍了如何对接 Cortex Eval。真实运行前请核实本地服务、权限、预算和数据使用范围。文档中的原工作区预授权不适用于其他用户或环境。

本仓库只包含可迁移的 Skill。项目题库、真实对话、任务记录、凭证及飞书交付配置需在本地单独管理。
