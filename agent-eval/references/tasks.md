# 任务档案｜P0-2

**P0-3 衔接**：完整新专项走[自动准备](prepare.md)，不要把它的分层试卷绕回旧 `create`。以下旧版独立建档、历史导入、恢复方式仍有效。自动准备另有 `review_pending`、`needs_revision`、`pm_needed`、`design_only` 四种状态；未满足条件不得执行。

一个任务一个目录。**查档、恢复和执行是三件事。** 由 Codex 操作[任务脚本](../scripts/task.py)，PM 不用写 JSON。仅有设计需求时不用强行建档。新会话先定位，再回读平台；任务目录、历史快照和原始表格属于个人材料，不默认共享。

## 继续任务

在工作区根目录使用带 openpyxl 的 Python 3.11+，Phase 4 旧表导入还需要原有的 Codex 表格运行时。以下均为 PowerShell：

```powershell
$py = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
$env:PYTHONUTF8 = '1'
$t = 'Agent-Eval-Skill/agent-eval/scripts/task.py'
& $py -B $t list --project Loona
& $py -B $t resume loona-1225-retest15
```

- `list` 是上次保存的索引，不是平台当前状态。可用 `resume --run <RunID>` 或 `resume --project <项目>`，只有唯一匹配才继续。优先用户明确指定的任务和批次，再看当前绑定；不要靠时间、名称相近或短编号猜测。
- `resume` 不落盘。查到新状态后需记录时用 `sync <ID> --rev <revision>`。平台不可读、文件变化或核验失败时停下；对照实际差异，不修写原记录、不把缓存当最新结果。写操作要求当前修订号；出现 `.task.pending` 时先核实是否有未结束或中断的写入。
- 统一查看 `评测任务/<ID>/task.json`。专项按 `plan.sections` 找原卷、锚点、版本、Prompt、评测包与分批题号，按 `progress[批次].runs` 查 Run，原表在 `history.form`，已有交付在 `artifacts`。文件路径相对**任务目录**。任务根目录可在命令前用 `--root <目录>` 指定；引用文件和根目录需在同一盘。
- `planned` 待审核；`confirmed` 有本计划确认但不等于允许重发；`unknown` 提交未明；`bound` 已知 Run 待查；`blocked` 异常暂停；`partial` 已跑完但有单题隔离；`verified` 核验已完成。看 `counts` 区分有效、异常与未核回。旧双维用独立投票口径。核验通过不代表评分通过、试评通过、已校准或可上线。
- `awaiting_remaining` 仅首批已核验，余量未授权；`closed` 表示 PM 已明确放弃余量，`counts.skipped` 是本轮不执行的题数，不是异常、待办或零分。只查档复盘，不恢复执行。见[执行与结项](execute.md)。

## 历史导入

```powershell
$db = 'cortex-eval/.cortex-eval/db/cortex-eval.sqlite3'
& $py -B $t import <新ID> <运行清单.json> --project Loona --db $db
& $py -B $t import <另一新ID> <同题复测清单.json> --project Loona --db $db --origin <原ID>
& $py -B $t import <双维新ID> 'Agent-Eval-Skill/评测资产库/Loona-历史复核.json' --project Loona
```

- 尖括号是占位符；有档案直接恢复，不重复导入。专项清单为「别名 → source、anchors、可选 pilot、run、version、可选 form 等」。清单内相对路径默认以工作区根目录为起点，可用 `--base` 指定。支持完整评分指纹；旧联调的 P4 短编号必须另有 cases_hash 和 promptKey，重建完整版本并逐题核对平台快照。可用 `--report <已有报告>` 记录文件引用，不代表脚本核实了报告观点。
- 旧双维只按原配置文件解析相对路径、来源 Run 和多轮投票，沿用[旧协议](cortex.md)。专项则用 [Phase 4](../phase4/README.md) 的逐题量表。旧表只读核对，记录文件指纹，不存另一套分数。表格回收完再做历史导入；旧轮人评不得用在新回复上。
- 历史导入不是执行授权。历史未记录的产品原则、原计划模型和确认信息不事后编造。`previous_run` 是对照轮，不等于平台复用回复的 `source_run`。

## 新专项归档

拿到 Phase 3 全卷与 Phase 4 完整 TSV 后，由 Codex 准备以下最小方案（路径替换为实际位置）。文件内路径按 `--base` 解析，省略时同上。

```json
{
  "kind": "new",
  "mode": "quick",
  "human": "none",
  "sections": {
    "上下文": {
      "source": "工作材料/专项测试集.json",
      "anchors": "工作材料/边界.tsv",
      "smoke": 5
    }
  }
}
```

```powershell
& $py -B $t create <新ID> <方案.json> --project Loona
```

- 可加顶层 `context` 和专项 `card`，均为本地 Markdown。原卷、边界和所用材料在 `snapshots/` 冻结，脚本重建 Prompt 和平台包。改共享素材不影响旧版；修改冻结副本会被拦截。工作资料放 `work/`；交付物放 `deliverables/`，再用 `attach <ID> report|workbook|candidates <文件> --rev <修订号>` 记录引用，不能覆盖。
- `mode` 为 quick / standard，`human` 为 none / planned。同题新取答用 `kind: retest` 加 `--origin`，按原卷、规则和题号核验。冻结回答校准仍走 Phase 4。单独的旧试评抽样用 `pilot`；全卷分批用 `smoke`，只给分批卷追加互斥标签。冒烟检查不是人机校准。样本数按相同请求体去重，评分项按题号和协议分别计数，不承诺跨专项自动复用回复。
- **不含 scope 的档案只能用于设计。** 获得真实配置后另建执行版。scope 包含 model、judge 名称，endpoint_hash、evaluator_hash 完整平台指纹，max_calls、max_retries 非负整数，以及 destinations 目标主机名列表。可选 adapter、isolate_one 依实际模式填写。本机自动路径用 [policy 命令](auto.md)生成含 resume_preflight 和 H1 的 max_judge_repairs 的新卡，旧卡不追加字段。不可填密钥、请求头或原始配置。按每评分项至少一次取答和一次评分检查预算，详见[执行与交付](execute.md)。

### 纯机评执行与本地动作

正常路径：确认后使用[执行与交付](execute.md)，由适配器自动登记、绑定和回收；**不要提前手工 pending**。下列为 `task.py` 的本地能力，不等于执行适配器的能力。

全部仅写本地档案，不向平台发请求。以下是调用约束，不是自动执行指令。

1. 仅在 PM 明确确认对应方案后，`confirm <ID> --rev <修订号> --hash <完整计划指纹> --record <确认记录编号>`。记录是对原授权的引用，不代替真人确认。改变题目、判据、模型、去向或范围，另建版本重新确认。发布和入库另行确认。
2. 仅在确实准备提交时先 `pending <ID> <批次标签> --rev <修订号>`，将提交标成未知。中断后先查平台，不得重复提交；没有确证时停在未知。已知对应 Run 才用 `bind <ID> <批次标签> <RunID> --db <数据库> --rev <修订号>`，不可拿其他同卷旧 Run 补位。
3. `resume` 核查实际状态。分批分别核对题号、题面、量表、平台配置及结果；同专项的分卷哈希允许不同。失败、无法配对、模型变化或缺评分不得自动进入下一批。回看已完成的结果用原始来源，不编辑 task.json。`task.py` 只读本地 SQLite，不向平台提交请求。
4. 后续分析仍遵守 [Phase 5](phase5.md) 的模式限制。原始 pilot 带表才做人机校准；纯机评小样本不伪装为正式全卷。档案不是 Phase 5 清单，也不修改旧 CLI 的输入格式。
