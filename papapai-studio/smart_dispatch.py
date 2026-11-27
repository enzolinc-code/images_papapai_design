"""Trial routing: preserve model families, never resubmit uncertain requests."""
import banana_only
def image26_route(channel,model,cfg):
 if banana_only.enabled(cfg):return False
 return (channel=='3' and model=='gpt-image-2.6') or (channel=='5' and cfg.get('channel5_auto_enabled',True) and cfg.get('channel5_provider')=='xingqi' and model in ('tt-image-2.6','gpt-image-2.6'))

def image26_channels(cfg,model,key):
 return [c for c in ('3','5') if key(c) and image26_route(c,model(c),cfg)]

def apply(tasks,mode,cfg,model,key):
 if banana_only.enabled(cfg):
  regular=[]
  for task in tasks:
   if task.get('kind') in ('local','fidelity'):continue
   innovation_three=(mode=='innovate' and task.get('generation_policy')=='innovation-image26-v1' and str(task.get('channel'))=='3' and task.get('model_family')!='banana')
   if innovation_three:
    if not key('3'):raise ValueError('通道3未配置，二次创新未提交')
    task.update(channel='3',model='gpt-image-2.6',dispatch_routes=[{'channel':'3','model':'gpt-image-2.6'}],dispatch_policy='innovation-channel3-fixed',dispatch_assigned=False)
   else:regular.append(task)
  if regular:banana_only.apply(regular,cfg,model,key)
  return tasks
 if mode=='continue_sample' or (not cfg.get('smart_dispatch_trial') and not any(t.get('model_family')=='banana' for t in tasks)):return tasks
 for t in tasks:
  if t['kind']=='local' or t['kind']=='fidelity':continue
  banana=mode in ('poses','rebuild') or t.get('model_family')=='banana'
  routes=[]
  if banana:
   for channel in ('4','5'):
    m=model(channel)
    if 'banana' in m.lower() and key(channel):routes.append({'channel':channel,'model':m})
  else:
   for channel in image26_channels(cfg,model,key):routes.append({'channel':channel,'model':model(channel)})
   # Honor an explicitly selected compatible channel on equal load; never change family.
   if t.get('channel')=='5':routes.sort(key=lambda r:r['channel']!='5')
   if mode=='innovate' and any(r['channel']=='5' for r in routes):t['generation_policy']='innovation-image26-v2'
  if not routes:raise ValueError('没有可用的'+('Banana' if banana else 'image2.6')+'通道，请检查本机配置')
  t.update(channel=routes[0]['channel'],model=routes[0]['model'],dispatch_routes=routes,dispatch_policy='smart-trial-v1')
 return tasks

def quarantine_pending(job,channel):
 """Remove a rejected provider only from unsubmitted, unfrozen work."""
 handled=0
 for task in job.get('tasks',[]):
  if task.get('status')!='pending' or task.get('dispatch_assigned') or task.get('dispatch_policy')!='smart-trial-v1':continue
  routes=task.get('dispatch_routes',[])
  if not any(r['channel']==channel for r in routes):continue
  viable=[r for r in routes if r['channel']!=channel];handled+=1
  if viable:task.update(dispatch_routes=viable,channel=viable[0]['channel'],model=viable[0]['model'])
  else:task.update(status='cancelled',message='没有其他符合模型要求的可用通道，未继续提交')
 return handled
