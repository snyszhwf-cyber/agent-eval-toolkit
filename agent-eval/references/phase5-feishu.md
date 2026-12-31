# Phase 5.1｜飞书整合报告

本机 Loona [自动路径](auto.md)中，auto --live 已含预授权的个人文档交付。只读其回执，不按下文手工重建。离线回放绝不发布。下面为非自动路径。

H1 与 H2 统一在 `execute.py finish` 交付时生成本地 XML、图表和预检结果，不必重复制稿。先看交付目录的《飞书草稿状态.json》，status=passed 才可进入授权环节。仅在用户明确许可创建时，读 lark-doc 创建规范，核对脱敏与接收范围；以交付目录为 cwd、原 draft 路径再次本地 parse，检查后沿用下方发布与回读步骤。不能上传 Excel、整卷对话或另行分享。缺工具或未通过预检时重做本地交付即可，绝不重跑模型。

以下旧版及人机联合报告只在明确要飞书版时使用。复用 [Phase 5](phase5.md) 的运行清单、只读数据库、盲评表、原题和版本绑定的分析 JSON，不根据 Excel 显示值反推等级，也不重调模型。盲评尚未结束时不发布机评。缺源材料时说明缺口，不能把手工抄录的数据标作已校验。

## 生成草稿

1. 读本机 `lark-doc` 的创建工作流。按实际读者与数据完成 Presentation Decision，用 `lark-cli docs +script --command init-draft` 取得独占工作区和 `data.draft_path`，保留决策基线。读取 XML 参考。创建文档和发布是两步，草稿不联网。
2. 复核分析、分母、引文和可分享范围。默认在本次工作区另存同一指纹的详版分析，用 `--depth detail`；仅要摘要用 `--depth brief`。旧脚本调用不指定 depth 时，有 review 走详报，无则按原版输出。不要上传原表、整批对话、未筛选反馈、内部地址或配置。
3. 在 CLI 返回的 cwd 运行 [草稿生成器](../phase5/feishu.py)。下例变量沿用 Phase 5；`$draft` 是本次初始化返回的相对路径，`$notes` 是复核后的新分析 JSON。脚本只生成文件，不调用飞书。任一专项两侧有效样本不匹配、专项过多或缺绘图依赖时保留原生数值表。最多 20 条且配对完整、画面容纳得下时增加逐题图。不论正文选几例，跟进表仍收录全部问题候选。

```powershell
$tool = 'Agent-Eval-Skill/agent-eval/phase5/feishu.py'
python -B $tool $batch --db $db --mode $mode --project $project --notes $notes --draft $draft --depth detail
lark-cli docs +script --command parse --content "@./$draft" --format json
```

须检查 `data.assessment.status == passed`、诊断信息、文字、图像、表格和实际引用路径。若用户仅要草稿，到此停止。没有飞书 CLI 时不自装或改账号，原本地报告照常使用。

## 详版分析协议

Codex 读本批原文后补写，不让 PM 写 JSON。[详报生成器](../phase5/feishu_review.py) 负责核对引用、算数和拼版。试评重点是边界和漏判，正式批次先写体验与复测。不要追求固定字数，没有对照不写趋势，没有人评不写人机结论。

- 保留 Phase 5 分析中的 snapshot、decision、findings、cases、actions 等。新增 `review` 对象：`lead` 给一句决策依据，`objective` 说明本批要验证什么，`sources` 为实际入选的 provenance.source 代码到简短出处的映射（改编注明原作者、来源和适用许可，勿填原始路径）。数量从入选题号统计，不用原卷素材总量。
- `review.insights` 至少一项，结构为 `{"codes":["Q001"],"title":"观察","observation":"原文事实与局限","test":"怎样证伪或复测"}`。编号按本批 Excel 顺序。区分优势、产品问题候选和判据假设。不要用 1～2 条样本做排名。
- 可选 `review.highlights` 是 1～3 个 `{label,text}`；`reference` 只写提前约定的临时参考线；`rubric` 为裁判指令摘要；小批次可用 `labels` 提供所有 Q 编号对应的脱敏场景短名。未核对不写。
- 每条 cases 在原有 title、quote、why、fix 等字段基础上，增加 `impact`（潜在影响）、`hypothesis`（可检验假设）、`test`（复测验收）。用 `target` 指明优先检查环节，`example` 给建议改写。小样尽量覆盖全部争议和共同低分，正式批次挑代表。先检查题面、评分边界和人评不确定性，再判断是否调整裁判。
- 可选 `context` 为概述；`question`、`human_quote`、`judge_quote` 分别必须是末轮用户、原人评依据、原机评依据中的连续原文。确认可发布才设 `show_bounds:true` 引用本题评分条件。未经审核禁止默认复制全部原文；缺人工理由不猜，不把原评审的犹豫写成定论。

## 发布和回读

明确要求在飞书生成报告即授权新建这一篇，不包括分享、原始附件、提醒、建任务或改已有文档。读 `lark-doc` 的 create / fetch 参考，以用户身份操作。先 dry-run，只在确认是目标账号、同一份已审草稿、预期资源且本次未创建过时执行写入。授权不足按 `lark-shared` 处理，不能改用 bot 绕过。

```powershell
lark-cli docs +create --as user --doc-format xml --content "@./$draft" --dry-run
# 核实后只执行一次，立即在本次独占工作区记录链接与版本号
lark-cli docs +create --as user --doc-format xml --content "@./$draft"
# $url 为本次返回的 data.document.url
lark-cli docs +fetch --as user --doc $url --doc-format xml --detail with-ids
```

核对 `ok`、warnings、tips、正文、图片、矩阵方向、Q 编号、跟进数量和待办。若只读失败，重试回读即可；发布结果不明先查已有文档，严禁盲目重建。只修复本次新文档，保留用户改动。

详版补上案例跳转：先读 lark-doc 的 update 参考，用 `--detail full` 回读本次新文档，核实文档与回执相同。把 data.document.content 原样存入独占工作区的 UTF-8 文本，运行 [只读核对](../phase5/feishu_check.py)：

```powershell
python -B Agent-Eval-Skill/agent-eval/phase5/feishu_check.py $draft $remote --url $url
```

仅在内容一致、回读版本未变且返回 navigation 时，将该段 XML 用 stdin 送给 `docs +update --as user --doc $url --command block_replace --block-id $id --revision-id $rev --doc-format xml --content -`。仅使用本次返回的 block_id 与最新回读版本号；先 dry-run。再回读到新文件重跑核对，确认 verified_links 与所选案例数相符。不猜链接，不覆盖正文。交付可打开的文档链接及未核实项。飞书跟进表与本地 Excel 是独立快照，非双向同步。
