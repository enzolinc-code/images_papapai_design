"""Channel5 Image2.6 / Banana media adapter: one POST, durable id, GET resume."""
from pathlib import Path
import argparse,hashlib,json,os,sys,time,urllib.request,urllib.error,urllib.parse,uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import image_transfer
from xingqi_bridge import reference_data_url,ratio as banana_ratio

RATIOS=('1:1','16:9','9:16','4:3','3:4','3:2','2:3','5:4','4:5','2:1','1:2','21:9','9:21')
def payload(a):
 import math,re
 size=a.size.replace('x',':');parts=size.split(':')
 if len(parts)!=2 or min(map(float,parts))<=0:raise ValueError('画幅无效')
 r=float(parts[0])/float(parts[1]);ratio=min(RATIOS,key=lambda s:abs(math.log(r/(float(s.split(':')[0])/float(s.split(':')[1])))))
 resolution=getattr(a,'resolution','4K')
 if resolution not in ('1K','2K','4K'):raise ValueError('分辨率无效')
 banana='banana' in a.model.lower()
 params={'aspectRatio':banana_ratio(a.size),'imageSize':resolution} if banana else {'aspect_ratio':ratio,'resolution':resolution,'quality':'auto'}
 limit=14 if banana else 16
 if len(a.image)>limit:raise ValueError('该模型最多'+str(limit)+'张参考图')
 if a.image:params['images']=[reference_data_url(p) for p in a.image]
 if not banana and re.fullmatch(r'\d{3,4}x\d{3,4}',a.size):params['size']=a.size
 return {'model':a.model,'prompt':__import__('photo_render_guard').render_prompt(a),'params':params}

def result_url(x):
 if isinstance(x,str):return x if x.startswith(('http://','https://')) else ''
 if isinstance(x,list):
  for v in x:
   hit=result_url(v)
   if hit:return hit
 if isinstance(x,dict):
  for k in ('result_url','resultUrl','url','result','images','data'):
   hit=result_url(x.get(k))
   if hit:return hit
 return ''

def unwrap(x):return x['data'] if isinstance(x,dict) and isinstance(x.get('data'),dict) else x

def run(a,opener=None,sleep=time.sleep,clock=time.monotonic):
 out=Path(a.out);out.parent.mkdir(parents=True,exist_ok=True)
 if image_transfer.valid(out):return out
 body=payload(a);digest=hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
 receipt=out.parent/'channel5-task.json';state=out.parent/'channel5-transfer.json'
 record=json.loads(receipt.read_text('utf-8')) if receipt.exists() else None
 if record and record.get('request_hash')!=digest:raise ValueError('原请求内容已变化，不重复提交')
 key=os.environ.get('CODEX_API_KEY','');base=os.environ.get('CODEX_API_URL','').rstrip('/')
 if base.endswith('/v1'):base=base[:-3]
 if not key or not base.startswith('https://'):raise ValueError('通道5配置不可用')
 if record and record.get('endpoint',base)!=base:raise ValueError('原请求服务地址已变化，不重新提交或查询其他服务')
 opener=opener or urllib.request.build_opener(urllib.request.ProxyHandler({}));headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}
 if record and record.get('phase') in ('rejected','failed'):raise ValueError(record.get('error') or '原任务已终止，请核实结果与费用')
 deadline=clock()+a.timeout
 if not record:
  record={'phase':'submitting','request_hash':digest,'endpoint':base,'model':a.model,'idempotency_key':str(uuid.uuid4())};image_transfer.write(receipt,record)
  request=urllib.request.Request(base+'/v1/media/generate',data=json.dumps(body,ensure_ascii=False).encode(),headers={**headers,'Idempotency-Key':record['idempotency_key']},method='POST')
  try:
   with opener.open(request,timeout=min(a.timeout,180)) as response:x=json.load(response)
  except urllib.error.HTTPError as exc:
   raw=exc.read(10000).decode('utf-8','replace').replace(key,'[redacted]')
   message='通道5请求被拒绝（HTTP '+str(exc.code)+'）'
   try:
    e=json.loads(raw);detail=e.get('msg') or e.get('message') or e.get('error',{})
    if isinstance(detail,dict):detail=detail.get('message','')
    if isinstance(detail,str):message+='：'+detail[:600]
   except ValueError:pass
   record.update(phase='rejected' if exc.code in (400,401,402,403,404,413,422,429) else 'submission_uncertain',http_status=exc.code,error=message);image_transfer.write(receipt,record);raise RuntimeError(message) from None
  except Exception:
   record['phase']='submission_uncertain';image_transfer.write(receipt,record);raise RuntimeError('通道5提交结果未确认，未再次提交') from None
  data=unwrap(x);task=data.get('task_id') if isinstance(data,dict) else None;url=result_url(x)
  if task:record.update(phase='submitted',task_id=str(task))
  elif url:record.update(phase='completed',result_url=url)
  else:record['phase']='submission_uncertain'
  image_transfer.write(receipt,record)
 if not record.get('task_id') and not record.get('result_url'):raise RuntimeError('上次请求未取得任务编号或结果，禁止重复提交')
 # Refresh a previously saved URL from the original task id (GET only), for expiring CDN links.
 if record.get('task_id') and record.get('result_url'):
  query=urllib.request.Request(base+'/v1/skills/task-status?task_id='+urllib.parse.quote(record['task_id'],safe=''),headers={'Authorization':'Bearer '+key})
  try:
   with opener.open(query,timeout=min(a.timeout,45)) as response:previous=unwrap(json.load(response))
   refreshed=result_url(previous)
   if refreshed:record['result_url']=refreshed;image_transfer.write(receipt,record)
  except (OSError,ValueError,TypeError):pass
 while not record.get('result_url') and clock()<deadline:
  req=urllib.request.Request(base+'/v1/skills/task-status?task_id='+urllib.parse.quote(record['task_id'],safe=''),headers={'Authorization':'Bearer '+key})
  try:
   with opener.open(req,timeout=min(a.timeout,45)) as response:x=unwrap(json.load(response))
  except (OSError,ValueError):sleep(3);continue
  final=x.get('is_final') is True or x.get('isFinal') is True;status=str(x.get('state','')).lower()
  if final:
   if status not in ('success','succeeded','completed'):
    record.update(phase='failed',error='远端任务失败或需审核，请核实费用');image_transfer.write(receipt,record);raise RuntimeError(record['error'])
   url=result_url(x)
   if not url:raise RuntimeError('任务已结束但未返回成图链接，已保留任务编号')
   record.update(phase='completed',result_url=url);image_transfer.write(receipt,record);break
  sleep(3)
 if not record.get('result_url'):raise RuntimeError('通道5等待超时，任务编号已保存，可继续查询，不重复生图')
 image_transfer.download(record['result_url'],out,state,getattr(a,'download_timeout',120),3)
 record['phase']='downloaded';image_transfer.write(receipt,record);return out

def main():
 p=argparse.ArgumentParser();p.add_argument('--prompt-file',required=True);p.add_argument('--out',required=True);p.add_argument('--size',default='1:1');p.add_argument('--model',required=True);p.add_argument('--timeout',type=int,default=600);p.add_argument('--resolution',default='4K');p.add_argument('--download-timeout',type=int,default=120);p.add_argument('--image',action='append',default=[]);a=p.parse_args()
 try:print(run(a))
 except Exception as e:print(str(e));raise SystemExit(1)
if __name__=='__main__':main()
