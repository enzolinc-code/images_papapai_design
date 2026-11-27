from pathlib import Path
import json,os,threading,queue,subprocess,sys,uuid,time,zipfile,hashlib,shutil
from PIL import Image,ImageOps
class Service:
 def __init__(self,root,asset_path,assets):
  self.root=Path(root);self.folder=self.root/'data/live-jobs';self.folder.mkdir(parents=True,exist_ok=True);self.asset_path=asset_path;self.assets=assets;self.lock=threading.RLock();self.q=queue.Queue();self.jobs={}
  self.ffmpeg=shutil.which('ffmpeg') or 'ffmpeg';self.ffprobe=shutil.which('ffprobe') or 'ffprobe'
  full=next((self.root/'tools/ffmpeg-full').glob('*/bin/ffmpeg.exe'),None)
  if full:self.ffmpeg=str(full);self.ffprobe=str(full.with_name('ffprobe.exe'))
  self.engine=self.root/'tools/livecanvas-engine'
  for p in self.folder.glob('*/job.json'):
   try:
    j=json.loads(p.read_text('utf-8'))
    if j['status'] in ('queued','running'):j.update(status='interrupted',message='服务重启，可继续本地处理，不涉及远端费用')
    self.jobs[j['id']]=j;self.save(j)
   except (OSError,ValueError,KeyError):pass
  threading.Thread(target=self.worker,daemon=True).start()
 def save(self,j):
  p=self.folder/j['id']/'job.json';p.parent.mkdir(exist_ok=True);t=p.with_suffix('.writing');t.write_text(json.dumps(j,ensure_ascii=False,indent=2),'utf-8');t.replace(p)
 def delivery_enabled(self):
  p=self.root/'live-delivery.json'
  if not p.exists():return False
  try:return json.loads(p.read_text('utf-8')).get('mode')=='video'
  except (ValueError,OSError):return False
 def state(self):
  with self.lock:return {'jobs':list(reversed(list(self.jobs.values()))),'engine':'livecanvas-remotion','delivery_enabled':self.delivery_enabled(),'delivery_reason':'网页图文暂不支持原生Live；格式验证中，不生成实况包','ready':Path(self.ffmpeg).is_file() and Path(self.ffprobe).is_file() and self.engine_ready()}
 def engine_ready(self):
  try:
   cfg=json.loads((self.engine/'runtime.json').read_text('utf-8'))
   return all(Path(cfg[k]).is_file() for k in ('node','browser')) and (self.engine/'node_modules/remotion/package.json').is_file()
  except (OSError,ValueError,KeyError):return False
 def create(self,b):
  if not self.delivery_enabled():raise ValueError("原生Live网页分发尚未接通，已暂停新建；不会生成实况包或以视频冒充Live图")
  ids=b.get('assets');motion=b.get('motion');ratio=b.get('ratio');rid=b.get('request_id')
  if not isinstance(ids,list) or not 1<=len(ids)<=10 or len(set(ids))!=len(ids):raise ValueError('请选择1至10张不同场景图')
  if motion not in ('push','pan') or ratio not in ('3:4','9:16'):raise ValueError('动态或比例无效')
  if not isinstance(rid,str) or not 8<=len(rid)<=100:raise ValueError('缺少请求标识')
  digest=hashlib.sha256(json.dumps([ids,motion,ratio],sort_keys=True).encode()).hexdigest()
  with self.lock:
   for j in self.jobs.values():
    if j['request_id']==rid:
     if j['request_hash']!=digest:raise ValueError('同一请求内容不同')
     return j
   if sum(j['status'] in ('queued','running') for j in self.jobs.values())>=10:raise ValueError('待处理批次过多，请稍后添加')
   for aid in ids:
    a=self.assets.get(aid,{})
    if a.get('trashed') or a.get('kind') not in ('result_scene','scene','fidelity_preview'):raise ValueError('只支持场景图，透明人物请先合成场景')
    with Image.open(self.asset_path(aid)) as im:
     if im.mode=='RGBA' and im.getchannel('A').getextrema()[0]<255:raise ValueError('场景含透明区域，请先合成背景')
   if not self.engine_ready():raise ValueError('LiveCanvas运行环境未就绪，请检查本机依赖')
   j={'engine':'livecanvas-remotion','id':uuid.uuid4().hex,'created':time.time(),'status':'queued','request_id':rid,'request_hash':digest,'motion':motion,'ratio':ratio,'message':'等待本地处理','tasks':[{'asset':a,'name':self.assets[a]['name'],'status':'pending'} for a in ids]}
   self.jobs[j['id']]=j;self.save(j);self.q.put(j['id']);return j
 def resume(self,b):
  if not self.delivery_enabled():raise ValueError("Live分发格式尚未确认，暂不继续生成实况包")
  with self.lock:
   j=self.jobs.get(b.get('job'))
   if not j or j['status'] in ('queued','running'):raise ValueError('任务不存在或仍在处理中')
   for t in j['tasks']:
    if t['status']!='done':t['status']='pending'
   j.update(status='queued',message='继续本地处理');self.save(j);self.q.put(j['id']);return j
 def command(self,cmd,folder):
  env=dict(os.environ);env['PATH']=str(Path(self.ffmpeg).parent)+os.pathsep+str(Path(self.ffprobe).parent)+os.pathsep+env.get('PATH','');env['TEMP']=env['TMP']=str(folder);env['PYTHONDONTWRITEBYTECODE']='1';env['PYTHONUTF8']='1';env['PYTHONIOENCODING']='utf-8'
  p=subprocess.run(cmd,capture_output=True,timeout=300,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
  if p.returncode:
   (folder/'error.log').write_bytes(p.stderr);raise ValueError('本地媒体处理失败，详情已保存；可继续本地处理')
 def render(self,j,t,n):
  f=self.folder/j['id']/str(n);f.mkdir(exist_ok=True);w,h=(1080,1440) if j['ratio']=='3:4' else (720,1280)
  if j.get('engine')=='livecanvas-remotion':
   if not ((f/'motion.mp4').exists() and (f/'cover.jpg').exists() and (f/'render.json').exists()):
    media=f/'media';media.mkdir(exist_ok=True)
    with Image.open(self.asset_path(t['asset'])) as im:
     im=ImageOps.exif_transpose(im).convert('RGB');im.save(media/'scene.jpg',quality=98)
    request=f/'render-request.json';request.write_text(json.dumps({'motion':j['motion'],'width':w,'height':h,'output':str(f.resolve())}),encoding='utf-8')
    runtime=json.loads((self.engine/'runtime.json').read_text('utf-8'))
    self.command([runtime['node'],str(self.engine/'render.mjs'),str(request)],f)
  else:
   if not (f/'motion.mp4').exists():
    with Image.open(self.asset_path(t['asset'])) as im:
     im=ImageOps.fit(ImageOps.exif_transpose(im).convert('RGB'),(w*2,h*2),method=Image.Resampling.LANCZOS);im.save(f/'input.jpg',quality=96)
    z='1.08+0.08*on/89' if j['motion']=='push' else '1.12'
    x='iw/2-iw/zoom/2' if j['motion']=='push' else '(iw-iw/zoom)*on/89'
    filt=f"zoompan=z='{z}':x='{x}':y='ih/2-ih/zoom/2':d=90:s={w}x{h}:fps=30,format=yuv420p"
    tmp=f/'rendering.mp4';self.command([self.ffmpeg,'-y','-i',str(f/'input.jpg'),'-vf',filt,'-frames:v','90','-an','-c:v','libx264','-preset','fast','-crf','19','-movflags','+faststart',str(tmp)],f);tmp.replace(f/'motion.mp4')
   self.command([self.ffmpeg,'-y','-i',str(f/'motion.mp4'),'-ss','1.5','-frames:v','1',str(f/'cover.jpg')],f)
  self.command([self.ffmpeg,'-v','error','-i',str(f/'motion.mp4'),'-f','null','-'],f)
  return {'video':f'/live-file/{j["id"]}/{n}/motion.mp4','download':f'/live-file/{j["id"]}/{n}/motion.mp4','cover':f'/live-file/{j["id"]}/{n}/cover.jpg','size':[w,h],'metadata':'not_generated','phone_import':'not_tested','engine':j.get('engine','ffmpeg-legacy'),'delivery':'video_test_only'}

 def worker(self):
  while True:
   jid=self.q.get();j=self.jobs[jid]
   try:
    with self.lock:j.update(status='running',message='本地渲染与配对中');self.save(j)
    for n,t in enumerate(j['tasks'],1):
     if t['status']=='done':continue
     try:
      with self.lock:t['status']='running';self.save(j)
      result=self.render(j,t,n)
      with self.lock:t.update(result,status='done',message='已生成测试视频，非图文Live素材');self.save(j)
     except Exception as e:
      with self.lock:t.update(status='failed',message=str(e)[:200]);self.save(j)
    with self.lock:j.update(status='done' if all(t['status']=='done' for t in j['tasks']) else 'partial',message='测试视频已生成，非原生Live图' if all(t['status']=='done' for t in j['tasks']) else '本地处理部分失败，可继续' );self.save(j)
   except Exception:
    with self.lock:j.update(status='interrupted',message='本地处理中断，可继续');self.save(j)
   finally:self.q.task_done()
 def file(self,path):
  bits=path.strip('/').split('/')
  if len(bits)!=4 or len(bits[1])!=32 or any(c not in '0123456789abcdef' for c in bits[1]) or not bits[2].isdigit() or bits[3] not in ('motion.mp4','live.zip','cover.jpg'):raise ValueError('文件路径无效')
  p=self.folder/bits[1]/bits[2]/bits[3]
  if not p.is_file():raise ValueError('文件尚未生成')
  return p
