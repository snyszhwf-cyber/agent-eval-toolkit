"""Phase 4 offline entry point. Run with -B; see README.md for PM examples."""
import argparse
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from rubric import HERE, load, require, prepare, manual, prompt_doc
from calibration import excel, blind_rows, from_run, report
from core.files import dump
from core.sheets import NODE, RUNTIME, run_sheet_builder

DEFAULT_EVAL = HERE.parents[2]/'cortex-eval'


def form_name(bundle, has_replies):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', '_', bundle['title']).strip(' ._')[:60]
    return (title or '专项') + ('_人工盲评表.xlsx' if has_replies else '_空白模板.xlsx')


def publish(bundle, out, cortex=DEFAULT_EVAL, run=None, db=None, filled=None, *, preview=False, strict=False):
    out = out.resolve()
    require(not out.exists(), '输出目录已存在，请使用新版本目录')
    require(not filled or run, '校准需要原 Run')
    require(not preview or not (run or db or filled), '预览不读取运行数据')
    require(preview or bundle['tailored'], '缺少逐题边界，不能交付评测包或盲评；仅看草稿请用 preview')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as td:
        tmp = Path(td)
        dest = tmp/'deliver'
        dest.mkdir()
        if preview:
            (dest/'评分预览.md').write_text('> 仅供核对，不可导入或评分。\n\n'+manual(bundle,strict=strict),encoding='utf-8')
            dest.rename(out)
            print('仅预览评分规则：',out)
            return
        if run:
            info = dict(recovery_only=True)
            replies, invalid, grades = from_run(bundle, db, run, compare=bool(filled), metadata=info)
            rows = blind_rows(bundle['cases'],replies)
            print(f'有效回复 {len(replies)}，异常 {len(invalid)}。')
        else:
            rows = blind_rows(bundle['cases'])
            file = dest/'Cortex Eval评测包.json'
            dump(file, bundle['cases'])
            dump(tmp/'prompt.json', bundle['prompt'])
            subprocess.run([str(NODE),'--experimental-transform-types',str(HERE/'verify.mjs'),str(cortex.resolve()),str(file),
                            str(tmp/'prompt.json')],check=True)
            (dest/'人工评分标准.md').write_text(manual(bundle,strict=strict),encoding='utf-8')
            (dest/'机评Prompt.md').write_text(prompt_doc(bundle),encoding='utf-8',newline='\n')
        response = excel(tmp,rows,filled,title=bundle['title'],scope=bundle['scope'],
                         version='P4-'+bundle['version'][:12],strict=strict)
        if filled:
            result = report(bundle,run,replies,invalid,grades,response['marks'],
                            strict=strict or response['strict'], recovered=info.get('recovered'))
            (dest/'试评校准.md').write_text(result,encoding='utf-8')
        else:
            (tmp/'人工盲评表.xlsx').rename(dest/form_name(bundle, bool(run)))
        dest.rename(out)
    print('已另存：',out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('preview','build','blind','compare'))
    parser.add_argument('source',type=Path,help='Phase 3 的专项测试集.json')
    parser.add_argument('out',type=Path,help='不存在的新目录')
    parser.add_argument('--anchors',type=Path,help='Codex 逐题边界 TSV，首行为原卷指纹')
    parser.add_argument('--pilot',type=int,help='按观察点轮流抽取 N 道校准题，省略时为全卷')
    parser.add_argument('--cortex',type=Path,default=DEFAULT_EVAL)
    parser.add_argument('--db',type=Path)
    parser.add_argument('--run')
    parser.add_argument('--human',type=Path)
    parser.add_argument('--strict',action='store_true',help='严格人评：有效等级须附逐字证据和理由。默认轻量，仅要求等级')
    args = parser.parse_args()
    if args.action!='preview':
        require(args.anchors, '请用 --anchors 指定逐题评分边界；仅查看结构请用 preview')
    else:
        require(not args.anchors, 'preview 仅查看无逐题边界的结构，已有边界请用 build')
    if args.action in ('build','preview'):
        require(not (args.db or args.run or args.human), '生成材料不读数据库，获取回复请使用 blind')
    else:
        require(args.run and args.db and bool(args.human)==(args.action=='compare'),
                '盲评需要 --db 和 --run，校准还需要 --human')
    bundle = prepare(load(args.source),args.anchors,args.pilot)
    if bundle['tailored']:
        print('全卷逐题边界结构检查通过。评分版本 P4-'+bundle['version'][:12]+'，仍须复核判分语义。')
    publish(bundle,args.out,args.cortex,args.run,args.db,args.human,preview=args.action=='preview',strict=args.strict)


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error,subprocess.CalledProcessError) as e:
        sys.exit('停止：'+str(e))
