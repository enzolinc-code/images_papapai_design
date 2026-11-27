"""Only resume uncertain generation when a complete local raw already exists."""
from PIL import Image
import json

def valid_raw(folder):
    path=folder/"raw.png"
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            image.load()
            return image.width>0 and image.height>0
    except (OSError, ValueError, SyntaxError):
        return False

def resumable(task,folder):
    status=task.get("status")
    if status in ("pending","cancelled"):
        return True
    if status=="failed" and task.get("kind")=="local":
        return True
    return status in ("failed","uncertain") and (valid_raw(folder) or receipt_ready(folder))


def receipt_ready(folder):
    try:
        for channel in ('4','5'):
            p=folder/('channel'+channel+'-task.json')
            if p.exists():
                x=json.loads(p.read_text('utf-8'))
                if x.get('phase') in ('submitted','completed','downloaded') and x.get('request_hash') and (x.get('task_id') or x.get('result_url')):return True
        for p in folder.glob('channel*-response.json'):
            attempt=p.with_name(p.name.replace('-response.json','-submit.json'))
            x=json.loads(p.read_text('utf-8'));proof=json.loads(attempt.read_text('utf-8'))
            data=x.get('data')
            if proof.get('fingerprint') and isinstance(data,list) and len(data)==1 and isinstance(data[0],dict) and (data[0].get('url') or data[0].get('b64_json')):return True
    except (OSError,ValueError,TypeError,KeyError):return False
    return False
