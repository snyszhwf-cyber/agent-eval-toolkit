"""One local task per directory. Only task.json is mutable; inputs are content-pinned."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from .files import digest, dump, file_hash, require

SCHEMA = 'agent-eval.task.v1'


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def unique_json(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(pairs) == len(result), 'JSON 有重名字段或专项')
        return result
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def directory(root, task_id):
    require(isinstance(task_id, str) and re.fullmatch(r'[\w-]{1,80}', task_id)
            and not re.fullmatch(r'CON|PRN|AUX|NUL|COM\d|LPT\d', task_id, re.I),
            '无效任务 ID，只用文字、数字、下划线或短横线')
    path = root.resolve() / task_id
    require(path.resolve() == path, '任务目录不能是重定向链接')
    return path


def reference(folder, path):
    path = Path(path).resolve(strict=True)
    require(path.is_file(), '引用必须是文件')
    return dict(path=Path(os.path.relpath(path, folder)).as_posix(), sha256=file_hash(path))


def snapshot(folder, source, name):
    dest = folder/'snapshots'/name
    require(dest.parent == folder/'snapshots' and not dest.exists(), '快照文件名冲突')
    require(source.suffix.lower() == dest.suffix, '快照只接收对应类型的原卷 JSON、边界 TSV 和说明 Markdown')
    shutil.copyfile(source, dest)
    return reference(folder, dest)


def checked(folder, ref, *, internal=False):
    rel = Path(ref['path'])
    require(not rel.anchor, '档案只接受相对路径')
    path = (folder/rel).resolve(strict=True)
    require(not internal or path.parent == folder/'snapshots', '快照路径越界')
    require(file_hash(path) == ref['sha256'], f'文件版本已变化：{rel}')
    return path


def validate(doc, task_id):
    require(doc['schema'] == SCHEMA and doc['plan']['id'] == task_id, '任务版本或目录 ID 不符')
    require(doc['plan_hash'] == digest(doc['plan']), '计划已变更，原确认失效，需另建任务')
    if doc['approval']:
        require(doc['plan']['kind'] != 'review' and doc['approval']['plan_hash'] == doc['plan_hash'],
                '授权不属于此计划')
    require(doc['checksum'] == digest({k:v for k,v in doc.items() if k != 'checksum'}),
            '任务档案内容不符，请核对原始记录，不要手改档案')


def read(folder):
    doc = unique_json(folder/'task.json')
    validate(doc, folder.name)
    return doc


def seal(doc):
    doc['updated'] = now()
    doc.pop('checksum', None)
    doc['checksum'] = digest(doc)
    validate(doc, doc['plan']['id'])


def create(root, task_id, build):
    """Build and check everything in private staging before publishing the directory."""
    dest = directory(root, task_id)
    require(not dest.exists(), '任务 ID 已存在，请另建任务或恢复原任务')
    dest.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest.parent, prefix='.stage-') as tmp:
        stage = Path(tmp)/'draft'
        for name in ('snapshots', 'work', 'deliverables'):
            (stage/name).mkdir(parents=True)
        doc = dict(schema=SCHEMA, revision=1, created=now(), approval=None, artifacts={},
                   progress={}, database=None)
        build(doc, stage, dest)
        require(doc['plan']['id'] == task_id, '任务 ID 冲突')
        doc['plan_hash'] = digest(doc['plan'])
        seal(doc)
        dump(stage/'task.json', doc)
        stage.rename(dest)
    return doc


def save(folder, doc):
    """Compare-and-replace a revision. An interrupted write never replaces a good file."""
    temp = folder/'.task.pending'
    try:
        stream = temp.open('x', encoding='utf-8')
    except FileExistsError:
        raise ValueError('存在并行或中断写入，请核查 .task.pending 后继续') from None
    try:
        with stream:
            saved = read(folder)
            require((saved['revision'],saved['checksum']) == (doc['revision'],doc['checksum']),
                    '任务已更新，请重新读取')
            require(saved['plan_hash'] == doc['plan_hash'], '不得替换已冻结计划')
            doc['revision'] += 1
            seal(doc)
            json.dump(doc, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(folder/'task.json')
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def candidates(root, task_id=None, project=None, run=None):
    folders = [directory(root, task_id)] if task_id else [
        directory(root, p.parent.name) for p in sorted(root.glob('*/task.json'))
        if not p.parent.name.startswith('.')]
    for folder in folders:
        doc = read(folder)
        if project and doc['plan']['project'] != project:
            continue
        if run and not any(run in entry.get('runs', []) for entry in doc['progress'].values()):
            continue
        yield folder, doc


def select(root, task_id=None, project=None, run=None):
    matches = list(candidates(root, task_id, project, run))
    require(matches, '没有匹配的任务，请核对任务 ID、项目或 Run')
    require(len(matches) == 1, '匹配到多个任务，请指定任务 ID：'+'、'.join(f.name for f,_ in matches))
    return matches[0]
