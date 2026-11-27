"""Bridge helper: one paid POST attempt, durable response, independent GET retries."""
from pathlib import Path
import hashlib,json,os,subprocess,time
import image_transfer

def fingerprint(prompt,refs,model,size,quality,endpoint):
 value={'prompt':prompt,'images':[hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in refs],'model':model,'size':size,'quality':quality,'endpoint':endpoint}
 return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def run(command,env,timeout,out,prompt,refs,model,size,quality,index=1,count=1):
 out=Path(out);prefix='channel'+env.get('CODEX_CHANNEL','3')+('' if count==1 else '-'+str(index))
 receipt=out.parent/(prefix+'-response.json');attempt=out.parent/(prefix+'-submit.json');state=out.parent/(prefix+'-transfer.json')
 if image_transfer.valid(out):return subprocess.CompletedProcess(command,0,'复用已下载图片','')
 digest=fingerprint(prompt,refs,model,size,quality,env.get('CODEX_API_URL',''))
 record=json.loads(attempt.read_text('utf-8')) if attempt.exists() else None
 if record and record.get('fingerprint')!=digest:return subprocess.CompletedProcess(command,1,'','目录已有其他请求，不重新提交')
 if receipt.exists() and not record:return subprocess.CompletedProcess(command,1,'','成图回执缺少对应请求证明，请核实')
 if not receipt.exists():
  if record:return subprocess.CompletedProcess(command,1,'','上次生图提交结果未确认，未重复请求；请核对任务与费用。')
  image_transfer.write(attempt,{'fingerprint':digest,'phase':'submitting','created':time.time()})
  child=dict(env,IMAGE2_DEFER_RESPONSE_PATH=str(receipt))
  try:result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace',env=child,timeout=timeout+45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
  except subprocess.TimeoutExpired:return subprocess.CompletedProcess(command,124,'','等待生成回执超时，未重复提交')
  if not receipt.exists():
   if result.returncode==0 and image_transfer.valid(out):return result
   return result
 try:
  image_transfer.write(attempt,{'fingerprint':digest,'phase':'response_saved'})
  if env.get('IMAGE2_RECEIPT_ONLY')=='1':return subprocess.CompletedProcess(command,0,'已保存原始成图回执，下载另行处理','')
  image_transfer.response_image(receipt,out,state,int(env.get('IMAGE2_DOWNLOAD_TIMEOUT','600' if env.get('CODEX_CHANNEL','3')=='3' else '120')),3)
  image_transfer.write(attempt,{'fingerprint':digest,'phase':'downloaded'})
  return subprocess.CompletedProcess(command,0,'已保存成图；生成请求未重复提交','')
 except Exception as exc:return subprocess.CompletedProcess(command,1,'',str(exc))
