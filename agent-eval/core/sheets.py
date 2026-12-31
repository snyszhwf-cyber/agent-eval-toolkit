"""Isolated workbook runtime shared by Phase 3, 4 and 5."""
import os
from pathlib import Path
import shutil
import subprocess

from .files import require

RUNTIME = Path(os.environ.get('AGENT_EVAL_NODE_HOME',
    Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node')).resolve()
NODE = RUNTIME / 'bin' / ('node.exe' if os.name=='nt' else 'node')


def run_sheet_builder(tmp, source, *args, work=None, quiet=False):
    """Run a bundled workbook builder in an isolated directory, never in the runtime."""
    builder = tmp/source.name
    shutil.copyfile(source, builder)
    link, modules = tmp/'node_modules', RUNTIME/'node_modules'
    require((modules/'@oai/artifact-tool').is_dir() and NODE.is_file(), '缺少 Codex 表格运行时')
    if os.name=='nt':
        subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(link),str(modules)],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        link.symlink_to(modules, target_is_directory=True)
    try:
        command = [str(NODE),str(builder),str(work or tmp),*args]
        result = subprocess.run(command,stdout=subprocess.DEVNULL if quiet else None,
                                stderr=subprocess.PIPE,encoding='utf-8',errors='replace')
        if result.returncode:
            details = result.stderr.splitlines()
            message = next((s for s in details if s.startswith(('Error: ','SyntaxError: ','TypeError: '))),
                           '表格读写失败，请核对工作表和原始内容')
            raise ValueError(message)
    finally:
        if os.name=='nt':
            os.rmdir(link)
        else:
            link.unlink()
