// Validate locally against the checked-out Cortex contracts, without importing data into the platform.
import { readFile } from "node:fs/promises";
import { createReadStream } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
const [root, file, promptFile] = process.argv.slice(2);
const contract = name => import(pathToFileURL(join(root,"packages/contracts/src",name+".ts")).href);
const {parseCaseDefinitionStream} = await import(pathToFileURL(join(root,"apps/local-server/src/case-import-json-stream.ts")).href);
const {validateCaseDefinition} = await import(pathToFileURL(join(root,"packages/domain/src/domain-evaluation.ts")).href);
const {CreateRubricPromptRequestV1Schema} = await contract("resource-api-contracts");
const read = async path => JSON.parse(await readFile(path,"utf8"));
const prompt = CreateRubricPromptRequestV1Schema.parse(await read(promptFile));
const source = await read(file);
const seen = new Set();
for await (const c of parseCaseDefinitionStream(createReadStream(file),new AbortController().signal)) {
  const original = source[seen.size];
  if (c.caseKey !== original.metadata.case_id || c.task !== original.vars.task ||
      !isDeepStrictEqual(c.requestBody,original.vars.request_body)) throw Error("导入时题号或原始输入被修改");
  if (!validateCaseDefinition(c).ok || seen.has(c.caseKey)) throw Error("无效或重复用例 "+c.caseKey);
  if (c.assertions.length !== 1 || c.assertions[0].rubricPrompt !== "prompt://"+prompt.definition.promptKey)
    throw Error("断言与提示词不一致 "+c.caseKey);
  seen.add(c.caseKey);
}
if (!seen.size || seen.size!==source.length) throw Error("导入题量不符");
console.log("Cortex 本地导入解析通过：" + seen.size + " 道用例，1 个裁判 Prompt。");
