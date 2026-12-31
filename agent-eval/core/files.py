"""Stable JSON encoding, IDs and fingerprints shared by all protocols."""
import hashlib
import json
from pathlib import Path


def require(condition, msg):
    if not condition:
        raise ValueError(msg)

def load(p):
    return json.loads(Path(p).read_bytes())

def dump(p, value):
    with Path(p).open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')

def digest(value):
    if not isinstance(value,str):
        value=json.dumps(value,ensure_ascii=False,separators=(',',':'),sort_keys=True)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def index(rows, key):
    result={}
    for row in rows:
        k=key(row)
        require(isinstance(k,str) and k and k.strip()==k and k not in result, f'缺失、含首尾空格或重复 ID：{k}')
        result[k]=row
    return result


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()
