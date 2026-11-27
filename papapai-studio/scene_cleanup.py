"""Server-owned channel-3 preparation with shared, receipt-preserving scene cache."""
import hashlib,json,math,os,queue,threading,time
from pathlib import Path
from PIL import Image
import task_recovery

VERSION='clean-scene-v1'
POLICY='scene-clean-channel3-v1'
MODEL='gpt-image-2.6'
META_LOCK=threading.RLock()
PROMPT=('图1是唯一的场景原照片。本次只制作干净背景，不添加任何人物或立牌。'
 '完整移除原有人像形亚克力立牌（可能挂在显示器/车内屏幕上或平放在桌垫），包括整个人像、头发、服饰、所有手臂、手掌、手指、'
 '悬垂在屏幕前方的手、透明亚克力切边、反光轮廓及其接触阴影。不能只删脸或躯干而留下手。'
 '自然补全被挡住的墙面、屏幕边框和屏幕画面，保持原机位、构图、显示器大小、上沿位置、透视、'
 '光照和原有环境物品。场景中与目标立牌无关的物品不删除。不要新人物、新手、皮肤色残片、'
 '人形轮廓、文字、水印、白色填块或涂抹痕迹。保持原照片比例，不裁切或缩放场景来回避清理。')
FUSION_RULE=('【已清理背景】图1是已去除旧立牌的干净场景，只放入图2这一个人物图稿。'
 '不再参考任何旧人物或旧手势。只保留图2原有的双臂、双手及其遮挡关系，不新增手、手腕或手臂；'
 '图2被遮挡的手指保持遮挡。沿图1显示器上沿匹配前臂承托线，垂手完整位于屏幕前方。'
 '增强薄片亚克力切边、反光和接触阴影，禁止为真实感另画一套肢体。')

def write(path,value):
    with META_LOCK:
        temp=path.with_suffix('.writing');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8')
        for attempt in range(3):
            try:os.replace(temp,path);return
            except PermissionError:
                if attempt==2:raise
                time.sleep(.02*(attempt+1))

class Lease:
    def __init__(self,path):self.path=path
    def __enter__(self):
        self.file=open(self.path,'a+b');self.file.seek(0,2)
        if not self.file.tell():self.file.write(b'0');self.file.flush()
        self.file.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_LOCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX)
        except BaseException:
            self.file.close();raise
        return self
    def __exit__(self,*args):
        self.file.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(self.file,fcntl.LOCK_UN)
        self.file.close()

class Service:
    def __init__(self,root,asset_path,generate,register,wanted=None,download=None):
        self.root=Path(root)/'data/scene-clean-cache';self.asset_path=asset_path
        self.generate=generate;self.register=register;self.download=download or generate
        self.wanted=wanted or (lambda key:True)
        self.lock=threading.RLock();self.queue=queue.Queue();self.queued=set();self.attempted=set()
        self.active=None;self.digests={};self.verified={};self.errors={}
        self.download_queue=queue.Queue(maxsize=3);self.downloading=set()
        self.download_threads=[threading.Thread(target=self.download_worker,daemon=True,name="scene-result-download-"+str(i)) for i in range(2)]
        for thread in self.download_threads:thread.start()
        self.thread=threading.Thread(target=self.worker,daemon=True,name='channel3-scene-preparation');self.thread.start()

    def descriptor(self,aid,mode='auto'):
        p=Path(self.asset_path(aid));stat=p.stat();memo=(str(p),stat.st_size,stat.st_mtime_ns)
        with self.lock:
            if memo not in self.digests:self.digests[memo]=hashlib.sha256(p.read_bytes()).hexdigest()
            digest=self.digests[memo]
        key=hashlib.sha256((VERSION+MODEL+mode+digest).encode()).hexdigest()
        return {'key':key,'source':aid,'mode':mode,'source_hash':digest}

    def folder(self,key):
        if len(key)!=64 or any(c not in '0123456789abcdef' for c in key):raise ValueError('场景清理缓存编号无效')
        return self.root/key

    def read(self,key):
        with self.lock:
            if key in self.errors:return dict(self.errors[key])
        p=self.folder(key)/'state.json'
        with META_LOCK:
            for attempt in range(3):
                try:return json.loads(p.read_text('utf-8')) if p.exists() else {'state':'new'}
                except PermissionError:
                    if attempt==2:return {'state':'failed','error':'场景缓存文件暂不可读，请核对权限或占用；未提交新的清理请求'}
                    time.sleep(.02*(attempt+1))

    def ready(self,record):
        if record.get('state')!='ready':return False
        try:
            p=Path(self.asset_path(record['asset']));stat=p.stat();memo=(str(p),stat.st_size,stat.st_mtime_ns,record.get('clean_hash'))
            if memo not in self.verified:self.verified[memo]=hashlib.sha256(p.read_bytes()).hexdigest()==record.get('clean_hash')
            return self.verified[memo]
        except (OSError,ValueError,KeyError):return False

    def attach(self,tasks):
        for t in tasks:
            if t.get('kind')!='scene':continue
            source=t['refs'][0];d=self.descriptor(source,t.get('scene_mode','auto'))
            t.update(cleanup_key=d['key'],cleanup_source=source,cleanup_mode=d['mode'],cleanup_version=VERSION)
        return tasks

    def summary(self,tasks):
        descriptors={t['cleanup_key']:t for t in tasks if t.get('cleanup_key')}
        result={'scenes':len(descriptors),'new_calls':0,'cached':0,'resume':0}
        for key in descriptors:
            record=self.read(key);folder=self.folder(key)/'generation'
            if self.ready(record):result['cached']+=1
            elif any(folder.glob('channel*')):result['resume']+=1
            else:result['new_calls']+=1
        return result

    def request(self,task):
        key=task['cleanup_key']
        with self.lock:
            record=self.read(key)
            if self.ready(record):return record
            if key in self.queued:return record if record.get('state')=='downloading' else {'state':'running' if self.active==key else 'queued'}
            if key in self.attempted:return record
            folder=self.folder(key);folder.mkdir(parents=True,exist_ok=True)
            self.queued.add(key);self.queue.put((key,task['cleanup_source'],task.get('cleanup_mode','auto')))
            return {'state':'queued'}

    def retry(self,task):
        key=task.get('cleanup_key')
        if not key:return False
        with self.lock:
            if key in self.queued:return False
            folder=self.folder(key)/'generation';record=self.read(key)
            if self.ready(record):return True
            if any(folder.glob('channel*')) and not task_recovery.receipt_ready(folder):return False
            self.attempted.discard(key)
            self.errors.pop(key,None)
            return True

    def authorized(self,task,folder):
        if task.get('generation_policy')!=POLICY or task.get('kind')!='scene_cleanup' or task.get('channel')!='3' or task.get('model')!=MODEL:return False
        key=task.get('cleanup_key','')
        try:
            expected=self.folder(key)
            if Path(folder).resolve()!=(expected/'generation').resolve():return False
            recorded=json.loads((expected/'request.json').read_text('utf-8'))
            fields=('refs','prompt','model','channel','kind','generation_policy','cleanup_key','size')
            return all(task.get(k)==recorded.get(k) for k in fields) and len(task['refs'])==1
        except (OSError,ValueError,KeyError):return False

    def worker(self):
        while True:
            item=self.queue.get()
            if item is None:self.queue.task_done();return
            key,source,mode=item;folder=self.folder(key);delegated=False
            with self.lock:self.active=key;self.attempted.add(key)
            try:
                folder.mkdir(parents=True,exist_ok=True)
                with Lease(folder/'cleanup.lease'):
                    if self.ready(self.read(key)):continue
                    descriptor=self.descriptor(source,mode)
                    if descriptor['key']!=key:raise ValueError('原场景文件已变化，未提交清理')
                    request=folder/'request.json'
                    if request.exists():task=json.loads(request.read_text('utf-8'))
                    else:
                        with Image.open(self.asset_path(source)) as im:
                            ratio=im.width/im.height;source_size=list(im.size)
                        sizes=('1:1','3:4','4:3','9:16','16:9','2:3','3:2','5:4','4:5','2:1','1:2','21:9','9:21')
                        size=min(sizes,key=lambda x:abs(math.log(ratio/eval_ratio(x))))
                        if abs(eval_ratio(size)/ratio-1)>.08:raise ValueError('场景比例过于特殊，请先提供接近标准画幅的场景；未提交清理')
                        task={'kind':'scene_cleanup','channel':'3','model':MODEL,'generation_policy':POLICY,
                              'cleanup_key':key,'refs':[source],'prompt':PROMPT,'size':size,'source_size':source_size}
                        write(request,task)
                    write(folder/'state.json',dict(descriptor,state='running'))
                    generation=folder/'generation';generation.mkdir(exist_ok=True)
                    if not self.wanted(key) and not any(generation.glob('channel*')):
                        write(folder/'state.json',dict(descriptor,state='cancelled'))
                        with self.lock:self.attempted.discard(key)
                        continue
                    if task_recovery.valid_raw(generation):raw=generation/'raw.png'
                    elif task_recovery.receipt_ready(generation):
                        self.handoff(key,task,descriptor);delegated=True;continue
                    else:
                        if (folder/'submitted.marker').exists():raise ValueError('已提交清理的原回执缺失，禁止重新生图')
                        try:raw=Path(self.generate(dict(task,receipt_only=True),generation))
                        except Exception:
                            if task_recovery.receipt_ready(generation):
                                self.handoff(key,task,descriptor);delegated=True;continue
                            raise
                        if not task_recovery.valid_raw(generation) and task_recovery.receipt_ready(generation):
                            self.handoff(key,task,descriptor);delegated=True;continue
                    self.finish(key,task,descriptor,raw)
            except Exception as exc:
                error={'state':'uncertain' if any((folder/'generation').glob('channel*')) else 'failed','error':str(exc)[:250],'key':key}
                with self.lock:self.errors[key]=error
                try:write(folder/'state.json',error)
                except OSError:pass
            finally:
                with self.lock:
                    self.active=None
                    if not delegated:self.queued.discard(key)
                self.queue.task_done()

    def finish(self,key,task,descriptor,raw):
        folder=self.folder(key)
        with Image.open(raw) as im:
            im.load()
            if im.width<64 or im.height<64:raise ValueError('清理结果尺寸过小')
            if 'A' in im.getbands() and im.getchannel('A').getextrema()[0]<255:raise ValueError('清理结果仍含透明区域')
            ratio=im.width/im.height;expected=task['source_size'][0]/task['source_size'][1]
            if abs(ratio/expected-1)>.08:raise ValueError('清理结果比例偏差过大，已暂停此场景')
        asset=self.register(raw,'干净场景-'+key[:10]+'.png')
        clean_hash=hashlib.sha256(Path(self.asset_path(asset['id'])).read_bytes()).hexdigest()
        write(folder/'state.json',dict(descriptor,state='ready',asset=asset['id'],clean_hash=clean_hash,validation='image_integrity_and_aspect',source_size=task['source_size']))

    def handoff(self,key,task,descriptor):
        folder=self.folder(key)
        write(folder/'submitted.marker',{'paid_request_saved':True})
        write(folder/'state.json',dict(descriptor,state='downloading'))
        with self.lock:self.active=None
        self.download_queue.put((key,task,descriptor))

    def download_worker(self):
        while True:
            item=self.download_queue.get()
            if item is None:self.download_queue.task_done();return
            key,task,descriptor=item;folder=self.folder(key)
            with self.lock:self.downloading.add(key)
            try:
                with Lease(folder/'cleanup.lease'):
                    if self.ready(self.read(key)):continue
                    generation=folder/'generation'
                    if not task_recovery.valid_raw(generation) and not task_recovery.receipt_ready(generation):raise ValueError('原回执不可用，下载阶段禁止提交生图')
                    raw=Path(self.download(task,generation))
                    self.finish(key,task,descriptor,raw)
            except Exception as exc:
                error={'state':'uncertain','error':'清理图已出图，下载待续取：'+str(exc)[:180],'key':key}
                with self.lock:self.errors[key]=error
                try:write(folder/'state.json',error)
                except OSError:pass
            finally:
                with self.lock:self.downloading.discard(key);self.queued.discard(key)
                self.download_queue.task_done()

    def snapshot(self):
        with self.lock:return {'channel':'3','model':MODEL,'active':int(self.active is not None),'waiting':self.queue.qsize(),'downloading':len(self.downloading),'download_waiting':self.download_queue.qsize(),'limit':1,'download_limit':2}

    def close(self):
        self.queue.put(None);self.thread.join(5)
        for thread in self.download_threads:self.download_queue.put(None)
        for thread in self.download_threads:thread.join(5)

def eval_ratio(value):
    a,b=value.split(':');return float(a)/float(b)

def identity_face(task,folder,asset_path):
    """Independent identity photos must not contribute a second set of arms."""
    identity=task.get('identity_asset');product=task.get('correction_product') or task['refs'][1]
    if not identity or identity==product or identity not in task['refs']:return None
    path=Path(folder)/'identity-face.png'
    if path.exists():return path
    if any(Path(folder).glob('channel*')):raise ValueError('原身份面部参考文件缺失，未修改原请求，请恢复后续取')
    import cv2,numpy as np
    with Image.open(asset_path(identity)) as image:
        im=image.convert('RGB');im.thumbnail((1200,1200))
    detector=cv2.CascadeClassifier(str(Path(cv2.data.haarcascades)/'haarcascade_frontalface_default.xml'))
    faces=sorted(detector.detectMultiScale(cv2.cvtColor(np.asarray(im),cv2.COLOR_RGB2GRAY),scaleFactor=1.1,minNeighbors=5,minSize=(48,48)),key=lambda r:int(r[2])*int(r[3]),reverse=True)
    if not faces or (len(faces)>1 and faces[1][2]*faces[1][3]>.5*faces[0][2]*faces[0][3]):
        raise ValueError('身份参考无法明确裁出单张正脸；请换清晰正脸参考，未提交融合，避免第二套手臂干扰')
    x,y,w,h=map(int,faces[0]);pad=round(min(w,h)*.04)
    im.crop((max(0,x-pad),max(0,y-pad),min(im.width,x+w+pad),min(im.height,y+h+pad))).save(path)
    return path
