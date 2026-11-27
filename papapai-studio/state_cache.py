"""Non-blocking cache for slow filesystem-derived display information."""
import threading,time
class Cache:
 def __init__(self,ttl=10):
  self.ttl=ttl;self.lock=threading.Lock();self.value={};self.key=None;self.expires=0;self.busy=False
 def get(self,key,build):
  with self.lock:
   if not self.busy and (key!=self.key or time.monotonic()>=self.expires):
    self.busy=True
    threading.Thread(target=self.refresh,args=(key,build),daemon=True,name='scene-status-cache').start()
   return dict(self.value)
 def refresh(self,key,build):
  try:
   result=build()
   with self.lock:self.value=result;self.key=key
  except Exception:
   with self.lock:self.key=key # Back off even when optional filesystem checks fail.
  finally:
   with self.lock:self.expires=time.monotonic()+self.ttl;self.busy=False