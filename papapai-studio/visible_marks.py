"""Visible AI marks: preview first, commit a new copy, never replace originals."""
import json,threading,subprocess,hashlib,time,re
from pathlib import Path
from uuid import uuid4
from PIL import Image
class Service:
 def __init__(self,root,asset_path,assets,deleted,commit,runner=None):
  self.root=Path(root);self.base=self.root/'data/visible-marks';self.base.mkdir(parents=True,exist_ok=True)
  self.asset_path=asset_path;self.assets=assets;self.deleted=deleted;self.commit_callback=commit;self.runner=runner or self.process
  self.lock=threading.RLock();self.work_lock=threading.Lock();self.runs={}
 def persist(self,r):
  f=self.base/r['id']/'run.json';tmp=f.with_suffix('.tmp');tmp.write_text(json.dumps(r,ensure_ascii=False),encoding='utf-8');tmp.replace(f)
 def start(self,b):
  ids=b.get('assets');nonce=b.get('nonce','')
  if not isinstance(ids,list) or not 1<=len(ids)<=20 or any(not isinstance(x,str) for x in ids) or len(set(ids))!=len(ids):raise ValueError('每批请选择1至20张不同图片')
  if not isinstance(nonce,str) or not re.fullmatch('[a-zA-Z0-9-]{12,100}',nonce):raise ValueError('提交标识无效，请重新打开')
  with self.lock:
   for r in self.runs.values():
    if r['nonce']==nonce:
     if [x['asset'] for x in r['items']]!=ids:raise ValueError('提交标识冲突')
     return self.public(r['id'])
   if sum(x["status"]=="running" for x in self.runs.values())>=3:raise ValueError("本地清理队列已满，请稍后再试")
   items=[]
   for aid in ids:
    if aid not in self.assets or aid in self.deleted():raise ValueError('图片不存在或已删除')
    p=self.asset_path(aid);items.append({'asset':aid,'name':self.assets[aid]['name'],'hash':hashlib.sha256(p.read_bytes()).hexdigest(),'status':'pending'})
   r={'id':uuid4().hex,'nonce':nonce,'status':'running','created':time.time(),'items':items};(self.base/r['id']).mkdir();self.runs[r['id']]=r;self.persist(r)
   threading.Thread(target=self.work,args=(r,),daemon=True).start();return self.public(r['id'])
 def public(self,rid):
  with self.lock:
   if rid not in self.runs:raise ValueError('处理记录不存在，请重新打开')
   r=self.runs[rid];return {'id':rid,'status':r['status'],'job':r.get('job'),'items':[{k:v for k,v in x.items() if k not in ('hash','output')}|({'url':f'/visible-result/{rid}/{i}'} if x.get('output') else {}) for i,x in enumerate(r['items'])]}
 def process(self,source,output):
  python=__import__("sys").executable
  p=subprocess.run([python,'-B','-X','utf8',str(self.root/'tools/visible_marks_worker.py'),str(source),str(output)],capture_output=True,text=True,encoding='utf-8',timeout=120)
  try:data=json.loads(p.stdout.strip().splitlines()[-1])
  except (ValueError,IndexError):raise ValueError('本地处理模块运行失败')
  if p.returncode or data.get('error'):raise ValueError(data.get('error','本地处理失败'))
  return data
 def work(self,r):
  with self.work_lock:
   for i,item in enumerate(r['items']):
    try:
     with self.lock:item['status']='running';self.persist(r)
     if item['asset'] in self.deleted():raise ValueError('原图已删除，已跳过')
     source=self.asset_path(item['asset']);out=self.base/r['id']/(str(i)+'.png');report=self.runner(source,out)
     if report.get('output') and out.is_file():
      with Image.open(source) as a,Image.open(out) as b:
       if a.size!=b.size or a.convert('RGBA').getchannel('A').tobytes()!=b.convert('RGBA').getchannel('A').tobytes():raise ValueError('尺寸或透明通道校验不通过，未提供成品')
      item.update(status=report['status'],labels=report.get('labels',[]),output=str(out))
     else:item.update(status='no_watermark',labels=[])
    except Exception as exc:item.update(status='error',message=str(exc)[:180])
    with self.lock:self.persist(r)
   with self.lock:r['status']='done';self.persist(r)
 def output(self,rid,index):
  with self.lock:
   if rid not in self.runs or not 0<=index<len(self.runs[rid]['items']):raise ValueError('结果不存在')
   p=self.runs[rid]['items'][index].get('output')
   if not p:raise ValueError('此图没有可用处理结果')
   return Path(p)
 def commit(self,b):
  with self.lock:
   r=self.runs.get(b.get('run'))
   if not r or r['status']!='done':raise ValueError('请等待处理完成')
   if r.get('job'):return {'job':r['job']}
   items=[x for x in r['items'] if x.get('output')]
   if not items:raise ValueError('未检测到目标标识或处理失败，没有可另存的图片')
   for x in items:
    if x['asset'] in self.deleted() or hashlib.sha256(self.asset_path(x['asset']).read_bytes()).hexdigest()!=x['hash']:raise ValueError('原图已变化或已删除，请重新检查')
   r['job']=self.commit_callback(items);self.persist(r);return {'job':r['job']}