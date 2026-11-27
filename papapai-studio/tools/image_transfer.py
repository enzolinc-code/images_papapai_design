"""Durable, bounded GET-only image transfer. No model requests in this module."""
import http.client
from pathlib import Path
import base64,hashlib,io,json,os,time,urllib.request,urllib.error
from PIL import Image
LIMIT=64*1024*1024

def write(path,obj):
 p=Path(path);t=p.with_suffix(p.suffix+'.writing');t.write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf-8');os.replace(t,p)

def valid(path):
 try:
  with Image.open(path) as im:im.verify()
  with Image.open(path) as im:im.load();return im.width*im.height<=40_000_000
 except (OSError,ValueError,SyntaxError):return False

def store(data,out):
 if len(data)>LIMIT:raise ValueError('成图超过64MB')
 with Image.open(io.BytesIO(data)) as im:
  if im.width*im.height>40_000_000:raise ValueError('成图超过4000万像素')
  im.load();tmp=Path(out).with_suffix('.transfer-writing.png');im.save(tmp,format='PNG')
 os.replace(tmp,out)

def download(url,out,state,timeout=120,attempts=3,opener=None,sleep=time.sleep):
 """Retry this URL only; verify complete pixels before atomic promotion."""
 if valid(out):return Path(out)
 if not isinstance(url,str) or not url.startswith(('https://','http://')):raise ValueError('成图地址无效')
 if opener is None:
  from trusted_tls import context
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=context()))
 last='';timeout=max(1,min(900,int(timeout)));attempts=max(1,min(3,int(attempts)))
 for attempt in range(1,attempts+1):
  write(state,{'phase':'downloading','attempt':attempt,'max_attempts':attempts,'model_post_repeated':False})
  try:
   begin=time.monotonic();req=urllib.request.Request(url,headers={'User-Agent':'Papapai-ImageTransfer/1.0'})
   with opener.open(req,timeout=min(timeout,30)) as response:
    chunks=[];length=0;last_report=begin
    while True:
     if time.monotonic()-begin>timeout:raise TimeoutError('成图下载超时')
     chunk=response.read(64*1024)
     if not chunk:break
     length+=len(chunk)
     if length>LIMIT:raise ValueError('成图超过64MB')
     chunks.append(chunk)
     if time.monotonic()-last_report>=3:
      write(state,{'phase':'downloading','attempt':attempt,'max_attempts':attempts,'bytes_received':length,'content_length':response.headers.get('Content-Length'),'model_post_repeated':False})
      last_report=time.monotonic()
    expected=response.headers.get('Content-Length')
    if expected and int(expected)!=length:raise ValueError('图片下载不完整')
   store(b''.join(chunks),out)
   write(state,{'phase':'downloaded','attempt':attempt,'model_post_repeated':False});return Path(out)
  except (OSError,ValueError,TimeoutError,SyntaxError,http.client.HTTPException) as exc:
   if isinstance(exc,OSError) and exc.errno==28:
    write(state,{'phase':'download_failed','error':'disk_full','attempts':attempt,'model_post_repeated':False})
    raise RuntimeError('成品盘空间不足，已生成结果保留；释放空间后只续下载，不重新生图') from None
   # Don't expose signed result URLs in the task summary.
   last='HTTP '+str(exc.code) if isinstance(exc,urllib.error.HTTPError) else type(exc).__name__
   if attempt<attempts:sleep(min(2**attempt,8))
 write(state,{'phase':'download_failed','error':last,'attempts':attempts,'model_post_repeated':False})
 raise RuntimeError('已取得成图回执，但下载未完成；已保存结果链接，可只继续下载，不再次生图。')

def response_image(receipt,out,state,timeout=120,attempts=3,opener=None):
 x=json.loads(Path(receipt).read_text('utf-8'));data=x.get('data')
 if not isinstance(data,list) or len(data)!=1 or not isinstance(data[0],dict):raise ValueError('接口未返回单张成图信息，保留回执待核实')
 item=data[0]
 if item.get('b64_json'):
  try:raw=base64.b64decode(item['b64_json'],validate=True)
  except Exception:raise ValueError('返回图片编码无效') from None
  store(raw,out);write(state,{'phase':'downloaded','source':'base64','model_post_repeated':False});return Path(out)
 return download(item.get('url'),out,state,timeout,attempts,opener)
