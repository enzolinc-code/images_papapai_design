"""Opt-in snapshot for new tasks, safe local cleanup with replay protection."""
import json,hashlib
from pathlib import Path
from PIL import Image

def plan(tasks,body):
 if body.get('mode')=='continue_sample':return tasks
 enabled=body.get('auto_visible_clean',True)
 if type(enabled) is not bool:raise ValueError('自动清理开关无效')
 for t in tasks:t['auto_visible_clean']=enabled and t.get('kind') in ('scene','cutout')
 return tasks

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def apply(source,folder,runner):
 source=Path(source);folder=Path(folder);receipt=folder/'auto-visible.json';out=folder/'auto-visible.png'
 try:
  sha=digest(source)
  if receipt.exists():
   r=json.loads(receipt.read_text(encoding='utf-8'))
   if r.get('source_hash')!=sha:return source,{'status':'error','message':'原始生成文件已变化，保留原结果'}
   if r['status']=='cleaned':
    if out.exists() and digest(out)==r.get('output_hash'):return out,r
    return source,{'status':'error','message':'清理结果已变化，保留原结果'}
   return source,r
  if out.exists():return source,{'status':'error','message':'存在未确认处理文件，保留原结果'}
  r=runner(source,out);r={k:r[k] for k in ('status','labels') if k in r};r['source_hash']=sha
  if r.get('status')=='cleaned':
   if not out.is_file():raise ValueError('没有取得清理结果')
   with Image.open(source) as a,Image.open(out) as b:
    if a.size!=b.size or a.convert('RGBA').getchannel('A').tobytes()!=b.convert('RGBA').getchannel('A').tobytes():raise ValueError('尺寸或透明通道不一致')
   r['output_hash']=digest(out)
  elif r.get('status') not in ('no_watermark','partial','unvalidated'):raise ValueError('本地处理状态不明')
 except Exception as exc:r={'status':'error','message':str(exc)[:180]}
 try:
  tmp=receipt.with_suffix('.tmp');tmp.write_text(json.dumps(r,ensure_ascii=False),encoding='utf-8');tmp.replace(receipt)
 except OSError:pass
 return (out if r.get('status')=='cleaned' else source),r

def message(report):
 s=report.get('status')
 return 'AI标识已自动清理，待检查' if s=='cleaned' else ('未检测到目标AI标识' if s=='no_watermark' else '自动清理未确认，已保留原结果，请检查')