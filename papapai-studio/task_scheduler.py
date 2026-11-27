"""Bounded, per-channel task dispatch. No retries or model switching."""
import threading,time

class Scheduler:
 def __init__(self,jobs,lock,save,execute,limit=2):
  self.jobs=jobs;self.lock=lock;self.save=save;self.execute=execute;self.limit=limit
  self.active={};self.turn={};self.serial=0;self.threads=[]
 def resource(self,t):
  if t.get('resume_local_only') or t.get('kind')=='local' or (t.get('kind')=='fidelity' and not t.get('automatic')):return 'local'
  return '3' if t.get('generation_policy')=='innovation-image26-v1' else str(t.get('channel','3'))
 def finish(self,j):
  statuses=[t['status'] for t in j['tasks']]
  if j.get('stop'):
   for t in j['tasks']:
    if t['status']=='pending':t['status']='cancelled'
   statuses=[t['status'] for t in j['tasks']]
  j['status']='queued' if 'pending' in statuses else ('done' if all(s=='done' for s in statuses) else 'partial')
  self.save(j)
 def tick(self):
  with self.lock:
   self.threads=[t for t in self.threads if t.is_alive()]
   for j in self.jobs.values():
    if j.get('status') in ('queued','running') and j['id'] not in self.active:
     if j.get('stop') or not any(t['status']=='pending' for t in j['tasks']):self.finish(j)
   # Unserved batches get a turn before a previously served batch takes its next image.
   candidates=sorted((j for j in self.jobs.values() if j.get('status')=='queued' and not j.get('stop') and j['id'] not in self.active),key=lambda j:(self.turn.get(j['id'],0),float(j.get('created',0)),j['id']))
   for j in candidates:
    found=next(((i,t) for i,t in enumerate(j['tasks']) if t['status']=='pending'),None)
    if not found:continue
    i,t=found;r=self.resource(t);used=list(self.active.values())
    if r in used or (r!='local' and sum(x!='local' for x in used)>=self.limit):continue
    self.active[j['id']]=r;self.serial+=1;self.turn[j['id']]=self.serial
    t['status']='running';t['phase']='抠图' if r=='local' else '生成';j['status']='running'
    try:self.save(j)
    except Exception:
     self.active.pop(j['id'],None);t['status']='pending';j['status']='queued';raise
    thread=threading.Thread(target=self.run,args=(j,i,t),daemon=True,name='image-'+j['id'][:8]);self.threads.append(thread);thread.start()
 def run(self,j,i,t):
  try:self.execute(j,i,t)
  except Exception as exc:
   with self.lock:t.update(status='uncertain',message='本地执行异常；请核对结果，不自动重复提交：'+str(exc)[:180])
  finally:
   with self.lock:
    # An unexpectedly incomplete callback may never be claimed again automatically.
    if t['status']=='running':t.update(status='uncertain',message='执行状态未确认，请核对结果，不自动重复提交')
    self.active.pop(j['id'],None);self.finish(j)
 def snapshot(self):
  with self.lock:return {'generation_limit':self.limit,'active':dict(self.active),'per_channel_limit':1,'local_limit':1}
class TrialScheduler(Scheduler):
 """Per-image claims, including concurrent images within one batch."""
 def __init__(self,*args,channel_limits=None,ready=None,**kwargs):
  super().__init__(*args,**kwargs);self.claims={};self.cooldowns={};self.failures={};self.channel_limits=channel_limits;self.ready=ready or (lambda j,i,t:True)
 def capacities(self):
  return self.channel_limits() if callable(self.channel_limits) else (self.channel_limits or {'3':2,'4':1,'5':1})
 def release_generation(self,j,i):
  """Raw is durable; keep task ownership but free the remote channel slot."""
  with self.lock:
   claim=(j['id'],i);r=self.claims.get(claim)
   if r not in (None,'local','post'):
    j['tasks'][i].update(phase='等待本地处理',generation_stage='postprocess')
    self.save(j)
    self.claims[claim]='post';self.failures[r]=0
 def tick(self):
  with self.lock:
   self.threads=[t for t in self.threads if t.is_alive()]
   for j in self.jobs.values():
    if j.get('status') in ('queued','running') and not any(k[0]==j['id'] for k in self.claims):
     if j.get('stop') or not any(t['status']=='pending' for t in j['tasks']):self.finish(j)
   candidates=sorted((j for j in self.jobs.values() if j.get('status') in ('queued','running') and not j.get('stop')),key=lambda j:(self.turn.get(j['id'],0),float(j.get('created',0)),j['id']))
   # Round robin across batches, then fill spare slots from the same batch.
   for _ in range(3):
    for j in candidates:
     used=list(self.claims.values());choice=None
     for i,t in enumerate(j['tasks']):
      if t['status']!='pending' or not self.ready(j,i,t):continue
      local=self.resource(t)=='local'
      if local:routes=[{'channel':'local','model':None}]
      else:
       if sum(r not in ('local','post') for r in used)>=self.limit:continue
       routes=([{'channel':self.resource(t),'model':t.get('model')}] if t.get('dispatch_assigned') else t.get('dispatch_routes')) or [{'channel':self.resource(t),'model':t.get('model')}]
      free=[r for r in routes if used.count(r['channel'])<(self.capacities().get(r['channel'],1) if t.get('dispatch_policy')=='smart-trial-v1' else 1) and self.cooldowns.get(r['channel'],0)<=time.monotonic()]
      if not free:
       if any(self.cooldowns.get(route['channel'],0)>time.monotonic() for route in routes) and t.get('phase')!='等待兼容通道恢复':
        t.update(phase='等待兼容通道恢复',message='兼容通道暂时冷却，恢复后继续；已提交图片不会重复生图。');self.save(j)
       continue
      route=min(free,key=lambda r:used.count(r['channel']))
      choice=(i,t,local,route);break
     if not choice:continue
     i,t,local,route=choice;claim=(j['id'],i);old=(t.get('channel'),t.get('model'),t.get('dispatch_assigned',False))
     if t.get('dispatch_routes') and not local:t.update(channel=route['channel'],model=route['model'],dispatch_assigned=True)
     self.claims[claim]=route['channel'];self.active[j['id']]=route['channel'];self.serial+=1;self.turn[j['id']]=self.serial
     t.update(status='running',phase='抠图' if local else '生成',message='');j['status']='running'
     try:self.save(j)
     except Exception:
      self.claims.pop(claim,None);self.active.pop(j['id'],None);t.update(channel=old[0],model=old[1],dispatch_assigned=old[2],status='pending');j['status']='running' if any(k[0]==j['id'] for k in self.claims) else 'queued';raise
     th=threading.Thread(target=self.run,args=(j,i,t),daemon=True);self.threads.append(th);th.start()
 def run(self,j,i,t):
  try:self.execute(j,i,t)
  except Exception as exc:
   with self.lock:t.update(status='uncertain',message='状态未确认，不自动重发：'+str(exc)[:180])
  finally:
   with self.lock:
    if t['status']=='running':t.update(status='uncertain',message='状态未确认，不自动重发')
    r=self.claims.pop((j['id'],i),None)
    if r and r not in ('local','post'):
     if t['status'] in ('failed','uncertain') and t.get('failure_class')!='local_processing':
      self.failures[r]=self.failures.get(r,0)+1
      self.cooldowns[r]=time.monotonic()+(600 if self.failures[r]>=3 else 60)
     elif t['status']=='done':self.failures[r]=0
    if j.get('stop'):
     for pending in j['tasks']:
      if pending['status']=='pending':pending['status']='cancelled'
    if any(k[0]==j['id'] for k in self.claims):j['status']='running';self.save(j)
    else:self.active.pop(j['id'],None);self.finish(j)
 def snapshot(self):
  with self.lock:return {'generation_limit':self.limit,'active':dict(self.active),'per_channel_limit':self.capacities(),'local_limit':1,'trial':True,'active_images':len(self.claims),'generation_active':sum(r not in ('local','post') for r in self.claims.values()),'postprocess_active':list(self.claims.values()).count('post'),'channel_active':{c:list(self.claims.values()).count(c) for c in self.capacities()},'channel_health':{c:{'consecutive_failures':self.failures.get(c,0),'paused_seconds':max(0,round(until-time.monotonic()))} for c,until in self.cooldowns.items()}}

def read_limits(path):
 import json
 try:
  cfg=json.loads(path.read_text(encoding='utf-8'));value=cfg.get('smart_channel_limits',{})
  limits={c:max(1,min(maximum,int(value.get(c,default)))) for c,maximum,default in [('3',2,2),('4',2,1),('5',1,1)]}
  return limits
 except (OSError,ValueError,TypeError,AttributeError):return {'3':2,'4':1,'5':1}
