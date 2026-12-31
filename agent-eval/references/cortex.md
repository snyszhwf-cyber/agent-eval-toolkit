# Cortex 双维工具｜只读运行数据，不发请求

从 Skill 目录运行 Python 3.10+，命令行只接收本地文件路径。运行时仅旧版 Excel 输入需要 `openpyxl`；本地 HTML 和 JSON 流程使用标准库。若命令行 Python 缺库，优先使用工作区现有的带 openpyxl 的 Python，不自动改环境。输入输出都按敏感数据处理，若有 Excel 公式不得把公式结果列当原始分。

```text
python -B scripts/evaluate.py check <配置.json>
python -B scripts/evaluate.py prepare <配置.json> <新直跑草案.json>
python -B scripts/evaluate.py analyze <配置.json> <尚不存在的结果目录>
python -B scripts/evaluate.py compare <旧结果目录> <新结果目录> <新对比.json>
```

路径相对**配置文件**解析，输出相对当前工作目录。先复制项目配置，另存新名，保持相对路径有效。没有现成配置可按下例填写，尖括号为待替换内容。

```json
{
  "database":"<Cortex Eval 的 SQLite 路径>",
  "dataset":"<含 conversation 的输入集.json>",
  "source_run":"<获取本体回复的 Run ID>",
  "judge_runs":[],"human":"",
  "min_valid":1,"pass_votes":1,
  "rubrics":{"共情达标":"loona.empathy.zh.v3","自然口语化达标":"loona.natural.zh.v2"}
}
```

## 运行步骤

1. `check` 检查 ID、场景、角色、正文和断言存在性，输出输入分布、重复上下文数、实际提示词键。它不是平台导入验证。键与配置不一致时先查用途。回放集不允许当直跑输入。
2. `prepare` 仅用于把原输入与同一题库的双维断言重组。`input_template` 指向旧直跑集（未填则用 dataset），`assertion_template` 指向含本题锚点的双维定义，`extra_anchors` 是缺失 ID → 三个锚点对象的 JSON。只有已审查的可信模板才可复用，需检查 `transform` 代码、提示词注册内容和请求映射；脚本不执行这些代码。输出保留原请求体，不含回放哈希。先审批、抽查小样，再决定导入。若只分析已有数据，跳过本步。
3. `analyze` 必须显式指定 `source_run`。用 SQLite `mode=ro` 读 `run_log / case_result / eval_result`。源 Run 需匹配 dataset 的 ID 和请求体；**源 Run 自带旧分不会默认进入分析**。正文只取请求成功、`ok=true`、`parsed_output.llm_intent=CHAT` 的 `reply_frames[].text` 顺序拼接并去首尾空白。非聊天、空正文和服务异常另列。
4. 未指定 `judge_runs` 可以先生成盲评。传入每轮真实 ID 才统计机评；如果同次直跑已按所需双维打分，可在此重复使用源 ID **一次**。一轮设 1/1；历史九轮用 `min_valid=7, pass_votes=5`，不是任何任务的默认规则。换轮数先约定固定门槛，缺票不自动降线。仅经人工核准、报告阶段失败且评分齐全的特定 Run 可加到 `approved_report_failures`。不跨批照搬此列表。
5. 逐轮检查上下文、回复内容、断言、提示词快照、裁判模型。共情 `assert.value` 是含“对话”的 JSON，口语化是对话数组。独立 `reason` 逐行 `代码=分数｜证据｜判据`，支持中英文分隔符。分项不全、总判矛盾、服务缺失剔出有效票，未找到原文证据另标。数据库结构或协议不同就停止，不猜字段。
6. 分发 `blind.html`，用浏览器本地打开，逐条独立打分并导出进度。复制配置，把导出的盲评 JSON 或约定的逐条盲评 Excel 路径填入 `human`，再 `analyze` 到**新目录**。空白分不计零分；只接收一份人评参照，多人分别跑。
7. `compare` 只比较两轮机评。对比实际提示词、裁判模型及主要设置、轮数、规则、聚合；按同 ID、同请求体和同断言配对，逐维排除未决。不能自动证明其他运行条件和缓存相同；对比前手动核实。更换裁判的实验应以相同人工参照分别看两次可靠性，而不是用此命令推算产品提升。

## 结果文件

|文件|用途|
|---|---|
|`blind.html`|从原文新建的空白离线盲评台，不含历史分和模型名；需手动导出保存|
|`blind.json`|仅含编号、上下文和原回复的盲评输入|
|`records.json`|原文和哈希、排除原因、有效票证据、无效原因、人评；只给分析者|
|`review.json`|人评或机评未通过、裁判分歧、票数不足等候选，不是已确认 Bad Case|
|`summary.json`、`report.md`|统计明细与摘要；分项数组顺序是 0、1、2。不能当成人工签批|

若没有 SQLite，只在用户提供的明细里按同等字段核对后计算；无对话或原文不能做内容归因，无逐条票不能复算投票。脚本不直接支持任意平台导出格式，不改数据库去适配。
