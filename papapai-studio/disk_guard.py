"""Local storage checks before accepting or executing expensive image work."""
import shutil
from pathlib import Path
GB=1024**3

class StorageError(ValueError):pass

def status(root,count=1):
    root=Path(root)
    free=shutil.disk_usage(root).free
    required=max(2*GB,256*1024**2+max(1,int(count))*64*1024**2)
    return {'free_bytes':free,'required_bytes':required,'ready':free>=required,'drive':root.anchor}

def ensure(root,count=1):
    value=status(root,count)
    if not value['ready']:
        raise StorageError(f'成品存储盘空间不足：当前仅剩{value["free_bytes"]/GB:.2f}GB，至少需预留{value["required_bytes"]/GB:.1f}GB。请先整理{value["drive"]}空间；原任务和回执保留，未提交新的生图请求。')
    return value['free_bytes']
