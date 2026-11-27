from __future__ import annotations
import base64,io,json,mimetypes,os,queue,re,secrets,subprocess,sys,threading,time,zipfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse,unquote
from uuid import uuid4
from PIL import Image,ImageOps
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import fidelity
import scene_outputs
import material_marks
import constraint_rules
import material_trash
import image_trash
import quality_gate
import auto_scene
import image_channels
import innovation
import style_preview
import task_scheduler
import smart_dispatch
import visible_marks
import auto_visible
import state_cache
import task_recovery
import support_anchor
import layout_size
import scene_anchor
import scene_anchor_store
import scene_quality
import texture_lock
import product_cleaner
import edge_prompt
import banana_only
import disk_guard
import postprocess_queue
import scene_cleanup
DATA=ROOT/"data"; DATA.mkdir(exist_ok=True)
CFG=json.loads((ROOT/"config.json").read_text(encoding="utf-8"))
LOCK=threading.RLock(); Q=queue.Queue()
MATTING_LOCK=threading.RLock()
LEGACY_LOCK=threading.RLock()
SCHEDULER=None
POSTPROCESS=postprocess_queue.Processor(backlog=3)
POSES=[
{"id":"chin","name":"托腮垂手","hint":"单手轻托脸颊，另一前臂搭边，手腕与五指自然垂落。"},
{"id":"both","name":"双手托腮","hint":"双肘放同一水平承托处，左右手分别轻托脸颊，头微歪，前臂呈自然V形。"},
{"id":"edge","name":"双手搭边","hint":"双肘向两侧展开，前臂横搭同一水平边沿，双手腕朝前弯曲，十指自然垂落，头抬起，不托腮。"},
{"id":"heart","name":"单手比心","hint":"一前臂横搭、手自然垂落；另一手抬至脸旁，用拇指与食指交叉比小指心，其余三指收拢。"},
{"id":"wave","name":"搭边挥手","hint":"一前臂横搭边沿，手自然垂落；另一肘部有承托，手举至脸旁轻挥，五指自然分开。"},
{"id":"cross","name":"交叠搭臂","hint":"两条前臂放低、松弛交叠横搭在同一水平边沿，双手均在低处，不靠近脸部。上身前倾。"},
{"id":"lean","name":"侧倾伏靠","hint":"上身轻前倾，头向一侧低倾，一手支撑太阳穴下方；另一前臂低位横放，手放松。"},
{"id":"pillow","name":"侧枕手臂","hint":"两条前臂并排横放在同一水平位置；头低下侧倾，脸颊真实枕在前臂上。两手均保持低位，绝不抬手托腮。"}]
PAPATIE_POSES=json.loads((ROOT/"prompts/papatie20.json").read_text("utf-8"))
POSE_LIBRARY=PAPATIE_POSES+[dict(p,tier="原有",image_kind="ai") for p in POSES]
POSE_MAP={p["id"]:p for p in POSE_LIBRARY}
def atomic(path,obj):
    tmp=path.with_suffix(".writing");tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8");tmp.replace(path)
def load(path,default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
ASSETS=load(DATA/"assets.json",{})
JOBS={}
for folder in (DATA/"jobs").glob("*") if (DATA/"jobs").exists() else []:
    try:
        j=load(folder/"job.json",{})
        if j.get("status") in ("queued","running"):
            j["status"]="paused"
            for t in j["tasks"]:
                if t["status"]=="running":t["status"]="uncertain";t["message"]="服务中断；请核对远端任务与费用，不自动重复提交。"
            atomic(folder/"job.json",j)
        JOBS[j["id"]]=j
    except (OSError,ValueError,KeyError):pass
def save(j):
    try:scene_outputs.sync_job(ROOT,j,asset_path,DATA)
    except (OSError,ValueError) as exc:j['output_error']='成品目录保存失败：'+str(exc)
    atomic(DATA/"jobs"/j["id"]/"job.json",j)
def asset_path(aid):
    style_path=innovation.reference(ROOT,aid)
    if style_path:return style_path
    if aid not in ASSETS:raise ValueError("图片不存在，请重新选择")
    p=(DATA/ASSETS[aid]["file"]).resolve()
    if not p.is_relative_to(DATA.resolve()) or not p.is_file():raise ValueError("图片文件不可用")
    return p
def register(raw,name,kind="reference"):
    with Image.open(io.BytesIO(raw)) as src:
        if src.width*src.height>20_000_000:raise ValueError("图片超过2000万像素，请先缩小")
        im=ImageOps.exif_transpose(src).convert("RGBA");im.load()
    aid=uuid4().hex
    folder=DATA/"assets";folder.mkdir(exist_ok=True)
    im.save(folder/(aid+".png"))
    alpha=im.getchannel("A")
    obj={"id":aid,"name":str(name)[:120],"kind":kind,"width":im.width,"height":im.height,
         "transparent":alpha.getextrema()[0]<255,"file":"assets/"+aid+".png","url":"/media/"+aid,"created":time.time()}
    with LOCK:
        ASSETS[aid]=obj;atomic(DATA/"assets.json",ASSETS)
    return obj
SCENE_STATUS=state_cache.Cache(ttl=10)

def fidelity_status(scenes=None):
    store=fidelity.Store(DATA,asset_path);result={}
    for aid,a in (scenes if scenes is not None else list(ASSETS.items())):
        if a.get("kind")!="scene":continue
        try:result[aid]={"ready":store.ready(aid),"calibrated":bool(store.get(aid)),"automatic_ready":(auto_cache(aid)/"clean-background.png").is_file()}
        except (OSError,ValueError):result[aid]={"ready":False,"calibrated":False}
    return result

def snapshot():
    with LOCK:
        marks=material_marks.read(DATA);trash=material_trash.read(DATA)
        return {"assets":[dict(a,**marks.get(a["id"],{}),trashed=a["id"] in trash,deleted_at=trash.get(a["id"],{}).get("deleted_at"),purged=bool(trash.get(a["id"],{}).get("purged"))) for a in ASSETS.values()],"jobs":[dict(j,queue_turn=SCHEDULER.turn.get(j["id"],0) if SCHEDULER else 0) for j in reversed(list(JOBS.values()))],"poses":POSE_LIBRARY,"styles":innovation.public(ROOT),
                "health":health(),"dispatch":SCHEDULER.snapshot() if SCHEDULER else {},"cleanup":CLEANUP.snapshot(),"postprocess":POSTPROCESS.snapshot(),"master_profiles":load(DATA/"master-profiles.json",{}),"scene_templates":SCENE_STATUS.get(len(ASSETS),lambda scenes=list(ASSETS.items()):fidelity_status(scenes))}
def channel_key(channel):return image_channels.key(channel,CFG)

def channel_model(channel):return image_channels.model(channel,CFG)

def health():
    return {"version":"gallery-20261126-navigation","taskConcurrency":3 if CFG.get("smart_dispatch_trial") else 2,"perChannelConcurrency":1,"smartDispatchTrial":bool(CFG.get("smart_dispatch_trial")),"channelLimits":task_scheduler.read_limits(ROOT/"config.json") if CFG.get("smart_dispatch_trial") else {"3":1,"4":1,"5":1},"queuePolicy":"smart-trial-v1" if CFG.get("smart_dispatch_trial") else "fair-images-v1","channel4_provider":"xingqi","channel4_model":channel_model("4"),"channel5_model":channel_model("5"),"channel5":bool(channel_key("5")),"channel5_provider":CFG.get("channel5_provider","apimart"),"channel5_auto_enabled":CFG.get("channel5_auto_enabled",True),"channel4":bool(channel_key("4")),"key":bool(channel_key("3")) and not banana_only.enabled(CFG),"innovationChannel3":bool(channel_key("3")),"innovationChannel3Model":channel_model("3"),"endpoint":CFG["endpoint"],"model":banana_only.MODEL if banana_only.enabled(CFG) else CFG["model"],
            "matting":(Path(CFG["matting_runtime"])/"BiRefNet_HR-matting.onnx").is_file(),
            "imageTool":(ROOT/"tools/codex-image2-windows-amd64.exe").is_file(),"root":str(ROOT),"unifiedTrash":True,"materialTrash":True,"materialMarks":True,"automaticScenes":True,"originalPoseRebuild":True,"innovation":True,"innovationChannel":"4" if banana_only.enabled(CFG) else "3","innovationModel":banana_only.MODEL if banana_only.enabled(CFG) else "gpt-image-2.6","bananaOnly":banana_only.enabled(CFG),"enabledGenerationChannels":["4","5"] if banana_only.enabled(CFG) else ["3","4","5"],"image26Channels":smart_dispatch.image26_channels(CFG,channel_model,channel_key),"bananaChannels":[c for c in ("4","5") if channel_key(c) and "banana" in channel_model(c).lower()],"consistencyRules":True,"handsCorrection":True,"identityLock":True,"simpleSample":True,"maskedEditing":"unverified","autoVisibleClean":True,"generationTransferV1":True,"supportAnchorV3":True,"layoutSizeCheck":True,"layoutSizeVersion":layout_size.VERSION,"sceneAnchorVersion":scene_anchor.VERSION,"sceneAnchorStoreVersion":scene_anchor_store.STORE_VERSION,"sceneAnchorStore":scene_anchor_store.DEFAULT_STORE.summary(),"sceneQualityVersion":scene_quality.VERSION,"productPrecleanEnabled":bool(CFG.get("product_preclean_enabled",True)),"productPrecleanVersion":product_cleaner.VERSION,"opaqueTextureLock":bool(CFG.get("opaque_texture_lock",True)),"textureLockVersion":texture_lock.VERSION,"scenePlanV2":True,"sceneCleanupEnabled":bool(CFG.get("scene_cleanup_enabled")),"sceneCleanupChannel":"3","sceneCleanupModel":scene_cleanup.MODEL,"sceneCleanupAvailable":bool(channel_key("3")),"postprocessQueueV1":True,"storage":disk_guard.status(DATA),"channel5_protocol":"media/generate" if CFG.get("channel5_provider")=="xingqi" else "apimart"}
def pose_prompt(p,extra):
    return ("图1只提供人物身份、面貌、发型、服装、配饰和真实摄影质感；不是目标姿势参考。"
            "制作写实真人上半身趴趴立牌，只生成任务中的一个人物。按下列目标动作重构头肩肘腕和身体重心，"
            "不得照搬图1原站姿或场景动作。所有手臂必须属于这个人物，完整且自然，只有两条手臂、两只手；"
            "每根可见手指的弯曲、间距与遮挡符合目标动作，不补出被遮挡的结构，不出现第三只手、断肢、多指或粘连。"
            "人物完整、居中、缩小，宽高均不超过画布70%，四周至少保留15%余量；头发、发饰、肘部、衣袖和全部指尖不得裁断。"
            "输出均匀中性中灰背景供本机精细抠图，禁止纯白或高亮浅灰背景，不画棋盘格、白色场景、桌子、屏幕、承托线、底座、文字或投影。"
            "人脸和皮肤保持真人实拍质感，不转成卡通、Q版、插画、3D玩偶，不额外油亮或过度磨皮。"
            +edge_prompt.STANDEE_QUALITY_RULES+"\n目标动作："+p["hint"]+"\n补充："+extra)
def scene_prompt(mode,extra):
    base=("执行一次完整的场景替换，不拆成先清背景再融合两个阶段。"
          "【参考图分工】图1提供场景、机位、显示器真实外框上沿、环境光和旧立牌位置；图2提供唯一人物的面貌、服装、姿势、双臂、双手、手指数量及遮挡。"
          "图2是已经完成的二维印刷立牌，只允许整体等比例缩放、整体平移和必要的轻微整片透视，禁止重新绘制动作、局部拉伸、左右镜像或换手。"
          "【旧立牌替换】把图1旧立牌从头顶到最低指尖、从一侧透明外轮廓到另一侧全部删除，包括旧头发、衣服、双臂、垂手、手掌、手指、宠物爪子和透明切边。"
          "在本次编辑中只补回这片区域后面的屏幕、外框和背景。旧手不是可保留道具；最终所有可见手臂和手只来自图2，数量必须与图2一致。"
          "图2没有垂手时禁止新增垂手，也不要把图1旧垂手接到图2身上。"
          "【承托关系】以图1左右可见屏幕外框顶边的延长线为准，不移动或重画显示器。将图2的肘部与横放前臂/衣袖最低接触带压在同一条上沿；"
          "不能以最低指尖、人物包围框底边、屏幕画面内边、下沿或桌面定位。人物只能作为整片立牌调整，不能局部旋转头部或肢体来迎合场景。"
          "【实物质感】成品是薄片异形透明亚克力立牌，但人物印刷区域内部必须100%不透明，完整保留皮肤、衣服和发色纹理。"
          "透明只存在于人物最外侧轮廓的窄切边；轻微厚度反光只允许出现在透明切边、侧面和外框接触压影，"
          "禁止把脸、头发、胸口、衣服或手臂做成半透明，禁止白色雾层、磨砂玻璃、双层重影、大面积高光和人物内部泛白。"
          "匹配图1的机位、透视、光源方向、色温、景深、颗粒和阴影，像手机实拍的实物照片；不能变成真人、厚玻璃、立体雕像或白底贴纸。"
          "【保持项】显示器外框位置、桌面物品和旧立牌之外的背景布局保持原样。允许在旧立牌局部恢复被遮挡屏幕，这不属于改动场景。"
          "【输出前检查】逐一确认只有图2的一个人物、两条手臂、两只手，旧手和第三只手为零；确认手肘接触带贴住屏幕外框顶边、"
          "有垂手时它从接触带向下遮挡屏幕，无垂手时其数量为零。发现错误时重做当前合成，不得用裁切、遮挡或隐藏手来规避。"
          "不要旧立牌残影、重叠人物、多余肢体、异形手指、发丝白边、指缝白块、新文字或水印。")
    modes={"auto":"遵循图1原有摆放方式，按原图判断监视器挂靠、车内屏幕或桌垫平放，不擅自换场景。",
           "monitor":"图2肘部与横前臂下缘贴显示器外框上沿；仅母版有的垂手位于屏幕前方，接触处有自然遮挡和压影。",
           "car":"保留车内屏幕外框、挡风玻璃及车外环境，按车内自然光匹配，不添加办公桌。",
           "flat":"保留俯拍桌垫场景，立牌作为薄片平放，有贴地阴影和局部反光，不添加显示器或虚构承托边。"}
    return base+modes[mode]+"\n【用户补充】"+extra
def make_plan(body):
    if body.get('mode') == 'innovate' and body.get('channel') in (None, ''):
        body = dict(body, channel='3')
    innovation_channel_three = body.get('mode') == 'innovate' and str(body.get('channel')) == '3'
    if banana_only.enabled(CFG) and not innovation_channel_three:
        body = dict(body, channel=banana_only.preferred(body.get('channel')))
    mode=body.get("mode");extra=str(body.get("extra","")).strip()
    scene_anchors=body.get("scene_anchors",{})
    if not isinstance(scene_anchors,dict) or len(scene_anchors)>60:raise ValueError("场景屏幕定位参数无效")
    if len(extra)>6000:raise ValueError("补充描述最多6000字（含默认锁定要求）")
    tasks=[]
    if mode=='continue_sample':
        sample=JOBS.get(str(body.get('sample','')),{});approved=JOBS.get(str(body.get('approved_job',body.get('sample',''))),{})
        if approved.get('id')!=sample.get('id') and approved.get('sample_root')!=sample.get('id'):raise ValueError('校正图不属于此样图')
        first=approved.get('tasks',[{}])[0]
        if first.get('status')!='done' or first.get('review')!='accepted':raise ValueError('请先检查并通过样图')
        if not sample.get('sample_remaining'):raise ValueError('样图没有待继续的场景')
        if not banana_only.enabled(CFG) and str(body.get('channel','3'))!=first.get('channel'):raise ValueError('继续批次请沿用样图通道')
        tasks=json.loads(json.dumps(sample['sample_remaining']))
        for t in tasks:
            for aid in t['refs']:asset_path(aid)
    elif mode=="poses":
        source=body.get("source");asset_path(source)
        ids=body.get("poses",[])
        if not isinstance(ids,list) or not 1<=len(ids)<=min(60,len(POSE_MAP)) or len(set(ids))!=len(ids):raise ValueError("请选择1至"+str(min(60,len(POSE_MAP)))+"种有效姿势")
        for pid in ids:
            if pid not in POSE_MAP:raise ValueError("姿势无效")
            p=POSE_MAP[pid];tasks.append({"name":p["name"],"refs":[source],"prompt":pose_prompt(p,extra),"size":"1:1","kind":"cutout"})
    elif mode=="innovate":
        source=body.get("source");path=asset_path(source)
        if isinstance(source,str) and source.startswith("__style__:"):raise ValueError("请选择人物原图")
        task=innovation.task(ROOT,source,body.get("style","semi-realistic-refined"),path)
        tasks=[task]
    elif mode=="rebuild":
        source=body.get("source");path=asset_path(source)
        with Image.open(path) as im:ratio=im.width/im.height
        size="4:3"  # Wide canvas fits both elbows; source may be a portrait scene, not a portrait subject.
        prompt=("图1是唯一的人物与原动作参考。抠图并高清重构为独立人物透明PNG图稿。原动作复刻优先于任何美化，"
                "保留原图取景范围、脸型五官、表情、发型发际线、服装配饰及纹理。精准保留头部倾斜、肩肘腕位置、"
                "左右手朝向、每根可见手指数量和弯曲、指尖方向及全部遮挡关系；被遮挡处保持遮挡。"
                "禁止更换动作、左右镜像、增减手指、补出原图没有的肢体或改变身体比例；原本不是趴姿也不得擅自改成趴姿。"
                "移除原背景和承托物，不改变人物动作；保留服装本身白色、花瓣、饰品、指甲和绒毛，不误当背景删除。"
                "保留原有光源与材质，提升清晰度但不过度磨皮。以原参考图人物的完整外轮廓为准，不沿原场景照片边界截衣袖。人物完整缩入横向画布，主体宽高均不超过画布60%，四周至少留20%透明余量，"
                "优先缩小人物，禁止放大填满画布；左右衣袖、双肘必须完整，边缘自然闭合，禁止两侧竖直切口。已有发梢、衣袖、肘部和每个指尖不可裁断，不补全原图已裁掉的身体。"
                "输出真正带alpha的透明PNG，不画白底、棋盘格、亚克力白边、底座、桌子或屏幕。"
                +edge_prompt.STANDEE_QUALITY_RULES+"\n补充："+extra)
        tasks=[{"name":"原动作高清重构","refs":[source],"prompt":prompt,"size":size,"kind":"cutout"}]
    elif mode=="cutout":
        source=body.get("source");asset_path(source)
        tasks=[{"name":"透明抠图","refs":[source],"prompt":"","size":"1:1","kind":"local"}]
    elif mode=="background":
        scene=body.get("scene");asset_path(scene)
        store=fidelity.Store(DATA,asset_path);template=store.get(scene)
        if not template or not template.get("mask_hash"):raise ValueError("请先涂抹原立牌区域并保存")
        if store.ready(scene):raise ValueError("此背景已确认，可直接复用，无需重复清理")
        mask=store.folder/(template["id"]+"-mask.png")
        base=Image.open(asset_path(scene)).convert("RGB");m=Image.open(mask).convert("L")
        guide=Image.composite(Image.blend(base,Image.new("RGB",base.size,"red"),.5),base,m)
        buf=io.BytesIO();guide.save(buf,format="PNG");a=register(buf.getvalue(),"清理区域参考.png","mask_guide")
        prompt="图1是场景原图，图2红色覆盖区域为需要清理的旧立牌。移除该区域内原人物亚克力立牌及其配套印刷图案、接触阴影，合理补全被遮挡的显示器、墙面或桌垫背景。不要新人物、不要新立牌、不要文字，不改变红色范围之外的场景。只恢复干净背景。"
        ratio=base.width/base.height
        tasks=[{"name":"清理旧立牌背景","refs":[scene,a["id"]],"prompt":prompt,"size":"1:1" if .88<ratio<1.14 else ("3:4" if ratio<1 else "4:3"),"kind":"background","scene":scene,"template_id":template["id"],"mask_hash":template["mask_hash"]}]
    elif mode in ("correct_hands","correct_identity","correct_material","correct_layout"):
        job=JOBS.get(str(body.get("job","")),{});index=body.get("index")
        if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<len(job.get("tasks",[])):raise ValueError("原成品不存在")
        prior=job["tasks"][index]
        if prior.get("status")!="done" or prior.get("kind") not in ("scene","fidelity") or not prior.get("asset"):raise ValueError("仅可校正已完成的场景成品")
        refs=prior.get("refs",[]);product=prior.get("correction_product") or (refs[1] if len(refs)>1 else None)
        scene=(prior.get("cleanup_source") if not CFG.get("scene_cleanup_enabled") else None) or prior.get("original_scene") or prior.get("scene") or (refs[0] if refs else None)
        for aid in (prior["asset"],product,scene):asset_path(aid)
        if not ASSETS[product].get("transparent"):raise ValueError("原人物透明参考图不可用")
        channel=str(body.get("channel","3"))
        if not banana_only.enabled(CFG) and prior.get("channel") in ("3","4","5") and channel!=prior["channel"]:raise ValueError("修复请沿用原任务通道")
        prompt=("图1是需要二次校正的已生成亚克力立牌实拍场景；图2是人物动作、双手和手指结构的唯一标准透明图稿；图3是原始场景，仅供环境参考，不得恢复图3的旧人物。"
          "以图1为编辑底图，优先只修正立牌印刷人物中与图2不一致的双臂、手掌、手腕、手指和指缝。保持图2原始趴趴姿势、交叠顺序、左右手关系、每根手指的数量、关节弯曲和间距。不要新增手、融合手指、镜像或改变动作。"
          "保留图1的脸、发型、服饰、立牌位置大小角度、亚克力透明切边、侧面厚度、反光、接触阴影及实物摄影质感；保持显示器、屏幕内容、背景、桌面物品、机位与光照。不要把立牌变成真人或去掉亚克力材质。"
          "修复后指缝自然显示环境，不出现白块、残肢或裁断。除必要的手臂和手部衔接外，尽量不改图1其他区域。\n具体校正要求："+extra)
        identity=prior.get('identity_asset');person=prior.get('person_name','')
        if mode=='correct_identity' and not identity:identity=product
        if mode=='correct_identity':
            if not identity:raise ValueError('原任务未绑定身份母版，不能推测明星身份；请先用身份参考图重新制作')
            asset_path(identity)
            prompt='图1为当前亚克力立牌实拍成品；图2为原动作母版；图3为原场景；图4为身份母版。仅对照图4校正立牌印刷人物的身份相似度（'+person+'），保留图2手部动作、手指、衣服和图1场景、亚克力质感，不恢复旧人物。不要改手势。\n具体要求：'+extra
        if mode=='correct_material':prompt='图1为当前成品，图2为唯一人物动作母版，图3仅为原场景参考。只增强图1立牌的真实透明亚克力切边、侧面薄厚、反光、接触阴影和实物拍摄质感；保留人物面貌、原手部姿势与每根手指，不改变机位和背景，不恢复旧人物。具体要求：'+extra
        if mode=='correct_layout':prompt='【本次贴合修正最高优先级】图1是待修复的实拍成品，图2是唯一人物动作母版，图3只提供原始显示器与环境参考，不恢复旧人物。识别图1显示器外框顶边的位置、可见宽度及透视，根据承托边可用范围和原场景合理实物比例，自适应调整整片亚克力立牌的整体等比大小、位置和必要透视。允许改正图1错误的立牌大小与摆放，不锁住这些错误；禁止通过缩放整张图、改变显示器尺寸或移动显示器来假装修正。让图2肘部与横放前臂/衣袖最低接触带准确贴合显示器外框顶边，肘部自然有支撑；仅图2原本有垂手时才让该手位于屏幕前方，原本没有垂手就不得新增。前后遮挡合理，不悬浮、不穿入屏幕，不以指尖、胸口、头部或旧手代替前臂承托。图1旧立牌遗留的任何手、手臂和透明切边都要替换，最终手部结构只来自图2。只允许立牌作为整体合理适配，不单独拉长或缩短身体、手臂或手指，不镜像，不改变图2姿势和每根可见手指结构、人物面貌、服装及配饰。保留图1背景、显示器、屏幕内容、桌面、机位和环境光，重建正确接触阴影、透明亚克力薄边、厚度与反射，使之像真实摆放拍摄。若其他锁定要求与本次立牌大小/位置修正冲突，以本次整体贴合修正为准，原始母版内部动作仍需保持。具体补充要求：'+extra
        layout_check_record=None
        layout_check_id=None
        if mode=='correct_layout':
            layout_check_id=str(body.get('layout_check_id','')).strip()
            if not layout_check_id:raise ValueError('请先完成原立牌尺寸检查')
            layout_check_record=layout_size.load(DATA/'layout-size-cache',layout_check_id)
            layout_size.validate_record(layout_check_record,asset_path(scene),asset_path(product),asset_path(prior['asset']))
            prompt+='\n'+layout_size.prompt_fragment(layout_check_record)
        tasks=[{"name":prior["name"]+(' · 自动贴合' if mode=='correct_layout' else ' · 人物校正' if mode=='correct_identity' else ' · 材质修复' if mode=='correct_material' else ' · 手部校正'),"refs":[prior["asset"],product,scene],"prompt":prompt,"size":prior.get("size","1:1"),"kind":"scene","correction_product":product,"original_scene":scene,"identity_asset":identity,"person_name":person,"parent_job":str(body["job"]),"parent_index":index,"correction_pass":int(prior.get("correction_pass",0))+1}]
        if mode=='correct_layout':
            tasks[0].update(layout_check_id=layout_check_id,layout_check={
                'check_id':layout_check_id,
                'old':layout_check_record['old'],
                'current':layout_check_record.get('current',{}),
                'target_width_pct':layout_check_record['target_width_pct'],
                'target_height_pct':layout_check_record['target_height_pct'],
                'recommended_relative_scale':layout_check_record.get('recommended_relative_scale'),
                'confidence':layout_check_record.get('confidence'),
                'mask_source':layout_check_record.get('mask_source'),
            })
        if CFG.get('scene_cleanup_enabled') and prior.get('clean_scene'):
            for field in ('clean_scene','cleanup_key','cleanup_source','cleanup_mode','cleanup_version'):
                if field in prior:tasks[0][field]=prior[field]
        if identity:
            tasks[0]["refs"].append(identity)
            tasks[0]["prompt"]+="\n图4是始终固定的身份母版，人物身份为"+person+"；只参考其面貌，不改变图2动作。"
    elif mode=="redo_scene":
        original=JOBS.get(str(body.get("job","")),{})
        index=body.get("index")
        if not isinstance(index,int) or not 0<=index<len(original.get("tasks",[])):raise ValueError("原图片不存在")
        prior=original["tasks"][index]
        if prior.get("kind")!="scene" or prior.get("status")!="done":raise ValueError("只可重做已完成的场景图；状态未明的任务请先核实")
        if not banana_only.enabled(CFG) and str(body.get("channel"))!=prior.get("channel"):raise ValueError("重做请使用原任务通道")
        for aid in prior["refs"]:asset_path(aid)
        tasks=[json.loads(json.dumps({k:prior[k] for k in ("name","refs","prompt","size","kind")}))]
        if not CFG.get("scene_cleanup_enabled") and prior.get("cleanup_source"):
            tasks[0].update(cleanup_source=prior["cleanup_source"],clean_scene=prior.get("clean_scene",prior["refs"][0]))
    elif mode=="scenes":
        products=body.get("products",[]);scenes=body.get("scenes",[])
        if body.get('screening'):products,scenes=quality_gate.select(body,asset_path)
        if body.get('quick_screen'):
            valid={row['asset'] for row in quality_gate.report(products,scenes,asset_path) if row['status']!='excluded'}
            products=[x for x in products if x in valid];scenes=[x for x in scenes if x in valid]
        if not products or not scenes:raise ValueError("筛选后没有可生成的透明素材或场景，请检查排除项")
        if len(set(products))!=len(products) or len(set(scenes))!=len(scenes):raise ValueError("不能重复选择图片")
        for aid in products:
            if aid in material_trash.read(DATA):raise ValueError("该素材已移到回收站，请先恢复")
            asset_path(aid)
            if not ASSETS[aid]["transparent"]:raise ValueError("场景替换请先选择有透明通道的PNG立牌")
        for aid in scenes:asset_path(aid)
        sm=body.get("scene_mode","auto")
        if sm not in ("auto","monitor","car","flat"):raise ValueError("场景模式无效")
        strategy=body.get("strategy","all")
        if strategy not in ("rotate","all"):raise ValueError("批量方式无效")
        pairs=[(p,s) for p in products for s in scenes] if strategy=="all" else [(products[i%len(products)],s) for i,s in enumerate(scenes)]
        for prod,scene in pairs:
            item=ASSETS[scene];ratio=item["width"]/item["height"]
            size="1:1" if .88<ratio<1.14 else ("3:4" if ratio<1 else "4:3")
            engine=body.get("scene_engine","ai")
            if engine not in ("auto_fidelity","fidelity","ai"):raise ValueError("场景生成方式无效")
            if engine=="auto_fidelity":
                tasks.append({"name":item["name"],"refs":[scene,prod],"kind":"fidelity","automatic":True,"scene":scene,"scene_mode":sm,"prompt":"","size":size})
            elif engine=="fidelity":
                store=fidelity.Store(DATA,asset_path);template=store.get(scene)
                if not store.ready(scene):raise ValueError("请先标定并确认干净背景："+item["name"])
                tasks.append({"name":item["name"],"refs":[template["clean_asset"],prod],"kind":"fidelity","template":json.loads(json.dumps(template)),"scene":scene,"prompt":"","size":size})
            else:
                tasks.append({"name":item["name"],"refs":[scene,prod],"prompt":scene_prompt(sm,extra),"size":size,"kind":"scene","scene_mode":sm})
    else:raise ValueError("任务类型无效")
    if mode=='scenes':
        person=str(body.get('person_name','')).strip();identity=body.get('identity_asset')
        if len(person)>40:raise ValueError('人物名称最多40字')
        if person and not identity:raise ValueError('填写明星名称后请绑定清晰身份参考图')
        if identity:
            asset_path(identity)
            if min(ASSETS[identity]['width'],ASSETS[identity]['height'])<256:raise ValueError('身份参考图分辨率过低')
        for task in tasks:
            profile=load(DATA/'master-profiles.json',{}).get(task['refs'][1],{})
            person=str(body.get('person_name',profile.get('name',''))).strip();identity=body.get('identity_asset') or (task['refs'][1] if person else None)
            if profile.get('hint'):task['prompt']+='\n母版常用要求：'+profile['hint']
            task.update(person_name=person,identity_asset=identity,correction_product=task['refs'][1],original_scene=task.get('scene',task['refs'][0]))
            if task['kind']=='scene':
                task['prompt']+='\n动作母版为图2。场景中的旧人物只提供立牌位置，禁止参考其身份、手势或肢体。严格保持图2左右手、手掌朝向、交叠顺序、手指数量、弯曲和间距。'
                if identity:
                    task['refs'].append(identity);task['prompt']+='\n图3为固定身份母版，人物为'+person+'。面貌以图3为准，衣服与动作以图2为准，身份母版的姿势不可覆盖动作母版。'
    for task in tasks:
        if task.get('prompt'):task['prompt']=constraint_rules.apply(mode,task['prompt'])
        if (mode=='scenes' and task.get('kind')=='scene' and body.get('scene_mode','auto')!='flat') or mode=='correct_layout':
            task['placement_policy']=support_anchor.VERSION
            task['prompt']+='\n'+support_anchor.RULES
    if mode=="scenes" and scene_anchors:
        for task in tasks:
            if task.get('kind')!='scene':continue
            scene_id=task.get('scene') or task['refs'][0]
            override=scene_anchors.get(scene_id)
            if not override:continue
            if not isinstance(override,dict):raise ValueError("场景屏幕定位参数无效")
            item=ASSETS[scene_id]
            record=scene_anchor.manual_record(override.get('line',[]),[item['width'],item['height']])
            scene_anchor_store.DEFAULT_STORE.save(asset_path(scene_id),record,source=scene_id,manual=True)
            task['scene_anchor_override']={'line':record['line'],'status':'manual'}
    if mode=="scenes" and body.get('scene_mode','auto')!='flat':
        for task in tasks:
            if task.get('kind')!='scene':continue
            scene_id=task.get('scene') or task['refs'][0]
            anchor=task.get('scene_anchor_override')
            if not anchor:
                scene_path=asset_path(scene_id)
                anchor=scene_anchor_store.DEFAULT_STORE.lookup(scene_path)
                if not anchor:
                    anchor=scene_anchor_store.DEFAULT_STORE.save(
                        scene_path,
                        scene_anchor.analyze(scene_path,body.get('scene_mode','auto')),
                        source=scene_id,
                    )
            if anchor.get('status') not in ('estimated','manual'):
                raise ValueError('场景“'+ASSETS[scene_id]['name']+'”未识别出可靠显示器上沿，请先在高级定位中手动校正')
    if not 1<=len(tasks)<=60:raise ValueError("每批最多60张，请减少选择")
    channel=("3" if mode=="innovate" and str(body.get('channel','3'))=="3" else (str(body.get('channel','4')) if banana_only.enabled(CFG) else ("3" if mode=="innovate" else str(body.get("channel","3")))))
    if channel not in ("3","4","5"):raise ValueError("请选择通道3、4或5")
    for task in tasks:
        task["channel"]="local" if task["kind"]=="fidelity" and not task.get("automatic") else channel
        frozen=task.get("model") if mode=="continue_sample" else (prior.get("model") if mode in ("correct_hands","correct_identity","correct_material","correct_layout","redo_scene") else None)
        task["model"]="gpt-image-2.6" if mode=="innovate" else (None if task["kind"]=="fidelity" else (frozen or channel_model(channel)))
        if mode=="innovate":task["generation_policy"]="innovation-banana-v1" if task.get("model_family")=="banana" else "innovation-image26-v1"
    tasks=auto_visible.plan(tasks,body)
    tasks=smart_dispatch.apply(tasks,mode,CFG,channel_model,channel_key)
    if mode=='scenes' and CFG.get('scene_cleanup_enabled'):
        for t in tasks:
            if t.get('kind')=='scene':
                t['prompt']=t['prompt'].replace('图1是需要保留的场景原照片','图1是已经移除旧立牌的干净场景照片').replace('只替换图1显示器上原有亚克力立牌及其印刷图案，完整移除旧人像和旧边缘。','仅将图2的唯一人物立牌融入图1，不存在需要保留或恢复的旧人像。')
                t['prompt']=t['prompt'].replace('场景中的旧人物只提供立牌位置，禁止参考其身份、手势或肢体。','旧人物已清理，仅以图2为人物与动作依据。')
                t['prompt']+='\n'+scene_cleanup.FUSION_RULE
        CLEANUP.attach(tasks)
    if not CFG.get('scene_cleanup_enabled'):
        for t in tasks:
            source=t.get('cleanup_source')
            if t.get('kind')!='scene' or not source:continue
            clean=t.get('clean_scene') or t['refs'][0]
            t['refs']=[source if aid==clean else aid for aid in t['refs']]
            t['original_scene']=source
            t['prompt']=t['prompt'].split('\n【已清理背景】')[0].replace('图1是已经移除旧立牌的干净场景照片','图1是需要保留的场景原照片').replace('仅将图2的唯一人物立牌融入图1，不存在需要保留或恢复的旧人像。','只替换图1显示器上原有亚克力立牌及其印刷图案，完整移除旧人像和旧边缘。').replace('旧人物已清理，仅以图2为人物与动作依据。','场景中的旧人物只提供立牌位置，禁止参考其身份、手势或肢体。')
            for field in ('clean_scene','cleanup_key','cleanup_source','cleanup_mode','cleanup_version'):t.pop(field,None)
    return tasks[:1] if mode=="scenes" and body.get("sample_first") else tasks
def environment(channel="3"):
    env=dict(os.environ)
    env["CODEX_CHANNEL"]=str(channel)
    env["CODEX_API_URL"]=image_channels.endpoint(channel if channel in image_channels.SUPPORTED else "3",CFG)
    if channel in ("3","4") or (channel=="5" and CFG.get("channel5_provider")=="xingqi"):env["CODEX_API_KEY"]=channel_key(channel)
    if channel=="4":
        env["CHANNEL4_API_KEY"]=channel_key(channel);env["CHANNEL4_API_URL"]=image_channels.endpoint(channel,CFG)
        for name in ("CHANNEL4_PROXY","CHANNEL4_RESOLUTION"):
            value=image_channels.user_env(name)
            if value:env[name]=value
    if channel=="5":
        env["IMG4_API_KEY"]=channel_key(channel);env["IMG4_API_URL"]=image_channels.endpoint(channel,CFG)
        for name in ("IMG4_PROXY","IMG4_RESOLUTION","IMG4_VERSION"):
            value=image_channels.user_env(name)
            if value:env[name]=value
    env["IMAGE2_BIN"]=str(ROOT/"tools/codex-image2-windows-amd64.exe")
    env["PYTHONDONTWRITEBYTECODE"]="1";env["PYTHONIOENCODING"]="utf-8"
    return env

def run_command(cmd,folder,timeout,channel="3"):
    try:
        r=subprocess.run(cmd,capture_output=True,encoding="utf-8",errors="replace",env=environment(channel),timeout=timeout,
                         creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        log=r.stdout+"\n"+r.stderr
        key=channel_key(channel)
        if key:log=log.replace(key,"[redacted]")
        (folder/"process.log").write_text(log,encoding="utf-8")
        return r.returncode
    except subprocess.TimeoutExpired:
        return None
def generate(t,folder):
    raw=folder/"raw.png"
    if raw.exists():return raw
    preclean=None
    if t.get('kind')=='scene':
        preclean,preclean_report=product_cleaner.prepare(t,folder,asset_path)
        if preclean:
            t['preclean_product']=str(preclean)
            t['preclean_report']=preclean_report
    cleanup_authorized=bool(CFG.get('scene_cleanup_enabled') and CLEANUP.authorized(t,folder))
    if banana_only.enabled(CFG) and not cleanup_authorized:
        innovation_channel_three=(t.get('generation_policy') in ('innovation-image26-v1','innovation-image26-v2') and str(t.get('channel'))=='3' and t.get('model')=='gpt-image-2.6')
        if not innovation_channel_three:banana_only.require(t)
    if t.get('cleanup_key') and t.get('kind')!='scene_cleanup' and not t.get('clean_scene'):
        raise ValueError('场景背景尚未清理完成，未提交人物融合')
    effective_prompt,guide_refs=support_anchor.prepare(t,folder,asset_path)
    if t.get('layout_check_id'):
        effective_prompt,layout_guide=layout_size.prepare_guide(t,effective_prompt,len(t["refs"])+len(guide_refs),DATA/"layout-size-cache")
        if layout_guide:guide_refs.append(layout_guide)
    prompt=folder/"prompt.txt";prompt.write_text(effective_prompt,encoding="utf-8")
    channel=t.get("channel","3");model=t.get("model") or channel_model(channel)
    if t.get("generation_policy")=="innovation-image26-v1":channel,model="3","gpt-image-2.6"
    if t.get("generation_policy")=="innovation-image26-v2" and not smart_dispatch.image26_route(channel,model,CFG):raise ValueError("二次创新仅支持已配置的Image2.6兼容通道3/5")
    if t.get('generation_policy')=='innovation-banana-v1' and (channel not in ('4','5') or 'banana' not in model.lower()):raise ValueError('真人萌趣贴纸必须使用Banana兼容通道')
    if channel=="4" and model.startswith("banana"):
        cmd=[CFG["python"],"-X","utf8",str(ROOT/"tools/xingqi_bridge.py"),"--prompt-file",str(prompt),"--out",str(raw),"--size",t["size"],"--model",model,"--timeout",str(CFG["timeout"])]
    elif channel=="5" and CFG.get("channel5_provider")=="xingqi":
        cmd=[CFG["python"],"-X","utf8",str(ROOT/"tools/media5_bridge.py"),"--prompt-file",str(prompt),"--out",str(raw),"--size",t["size"],"--model",model,"--timeout",str(CFG["timeout"])]
    elif channel=="5" and CFG.get("channel5_provider")!="xingqi":
        cmd=[CFG["python"],"-X","utf8",str(ROOT/"tools/apimart_bridge.py"),"--prompt-file",str(prompt),"--out",str(raw),"--size",t["size"],"--model",model,"--timeout",str(CFG["timeout"])]
    else:
        cmd=[CFG["python"],"-X","utf8",str(ROOT/"tools/codex3_bridge.py"),"--prompt-file",str(prompt),"--out",str(raw),"--tmp-dir",str(folder),"--output-dir",str(folder),"--size",t["size"],"--n","1","--format","png","--model",model,"--timeout",str(CFG["timeout"])]
    if any(str(x).endswith("codex3_bridge.py") for x in cmd):cmd+=["--max-attempts","1"]
    if cleanup_authorized and t.get('receipt_only'):cmd+=['--receipt-only']
    face=None
    if t.get('cleanup_key') and t.get('kind')!='scene_cleanup':
        try:face=scene_cleanup.identity_face(t,folder,asset_path)
        except Exception:
            t['failure_class']='local_processing'
            raise
    product=t.get('correction_product') or (t['refs'][1] if len(t['refs'])>1 else None)
    for ref in t["refs"]:
        reference=preclean if preclean and ref==product else asset_path(ref)
        cmd+=["--image",str(face if face and ref==t.get('identity_asset') else reference)]
    for ref in guide_refs:cmd+=["--image",str(ref)]
    code=run_command(cmd,folder,int(CFG["timeout"])+480,channel)
    if cleanup_authorized and t.get('receipt_only') and code==0 and task_recovery.receipt_ready(folder):
        return folder/'channel3-response.json'
    if code!=0 or not raw.exists():
        receipt=folder/("channel"+channel+"-task.json")
        if channel in ("4","5") and receipt.exists():
            try:diagnostic=load(receipt,{})
            except (OSError,ValueError):diagnostic={}
            if diagnostic.get("phase")=="rejected":raise image_channels.ChannelUnavailable(diagnostic.get("error") or "通道5请求被拒绝，请检查账号配置")
        if task_recovery.receipt_ready(folder):
            t['resume_safe']=True;t['failure_class']='download_or_poll'
            raise RuntimeError("已保存生成回执，可继续查询或下载；不会再次提交生图。")
        raise RuntimeError("所选通道未取得成图，状态需核实；请先核对远端任务与费用，不自动重试。")
    return raw

def transparent(raw,folder):
    with Image.open(raw) as src:
        im=src.convert("RGBA");im.load()
    if im.getchannel("A").getextrema()[0]==255:
        target=folder/"matting.png"
        if not target.exists():
            cmd=[CFG["python"],"-X","utf8",str(ROOT/"tools/cutout.py"),str(raw),str(target),"--runtime",CFG["matting_runtime"]]
            code=run_command(cmd,folder,1200)
            if code!=0 or not target.exists():raise ValueError("本地抠图失败；原始生图已保留，可单独续做抠图。")
        im=Image.open(target).convert("RGBA")
    alpha=im.getchannel("A").point(lambda x:0 if x<4 else x)
    im.putalpha(alpha)
    if alpha.getbbox() is None:raise ValueError("透明结果为空，需人工检查")
    bbox=alpha.getbbox()
    # Native canvas may put the subject at an edge: disclose; padding never restores missing pixels.
    edge=bbox[0]<=1 or bbox[1]<=1 or bbox[2]>=im.width-1 or bbox[3]>=im.height-1
    result=Image.new("RGBA",(im.width+128,im.height+128));result.alpha_composite(im,(64,64))
    p=folder/"result.png";result.save(p)
    with Image.open(p) as checked:
        checked.load()
        if checked.mode!="RGBA" or checked.getchannel("A").getextrema()[0]!=0:raise ValueError("透明PNG校验失败")
    return p,edge
def validate_rebuild_frame(result):
    # transparent() adds 64px padding; inspect the original generated canvas instead.
    with Image.open(result) as im:
        alpha=im.convert("RGBA").getchannel("A").point(lambda a:255 if a>=24 else 0)
        box=alpha.getbbox();w,h=im.width-128,im.height-128
    if not box or w<=0 or h<=0:raise ValueError("重构画布无效，原始图已保留")
    mx,my=2,2  # Reject actual canvas contact, not intact nearby fingertips.
    if box[0]<64+mx or box[1]<64+my or box[2]>64+w-mx or box[3]>64+h-my:
        raise ValueError("人物触及生图画布边缘，疑似衣袖/发梢/指尖被裁切，未作为成品入库。原始图已保留；请缩小人物后重新重构，补透明留白不能恢复缺失部分。")

def auto_cache(scene):
    return DATA/'auto-scenes'/fidelity.digest(str(asset_path(scene)))

def planned_calls(tasks):
    calls=0;seen=set()
    for task in tasks:
        if task.get('automatic'):
            scene=task['scene'];key=auto_cache(scene).name
            if key not in seen and not (auto_cache(scene)/'clean-background.png').is_file():calls+=1
            seen.add(key)
        elif task['kind'] not in ('local','fidelity'):calls+=1
    if any(t.get('cleanup_key') for t in tasks):calls+=CLEANUP.summary(tasks)['new_calls']
    return calls

def automatic_scene(task,folder,phase):
    cache=auto_cache(task['scene']);cache.mkdir(parents=True,exist_ok=True)
    scene=asset_path(task['scene']);product=asset_path(task['refs'][1]);recognized=cache/'recognition.json'
    if not recognized.is_file():
        if (cache/'recognition-error.json').is_file():raise ValueError(json.loads((cache/'recognition-error.json').read_text('utf-8'))['error'])
        phase('自动识别旧立牌与承托边')
        detect_folder=cache/'detection';detect_folder.mkdir(exist_ok=True)
        cmd=[CFG['python'],'-X','utf8',str(ROOT/'auto_scene.py'),'--scene',str(scene),'--folder',str(cache),'--runtime',CFG['matting_runtime'],'--mode',task.get('scene_mode','auto')]
        code=run_command(cmd,detect_folder,1200,task.get('channel','3'))
        if code!=0 or not recognized.is_file():
            log=detect_folder/'process.log';detail=log.read_text('utf-8').strip().splitlines()[-1] if log.exists() and log.stat().st_size else '本地识别未取得结果'
            message='自动识别未通过，未调用背景生图：'+detail[:160]
            atomic(cache/'recognition-error.json',{'error':message})
            raise ValueError(message)
    recognition=json.loads(recognized.read_text('utf-8'))
    if recognition.get('version')!=auto_scene.VERSION:raise ValueError('识别缓存版本不兼容，请重新识别场景')
    if recognition.get('mask_version',1)<2 and (cache/'detected-alpha.png').is_file():
        recognition=auto_scene.analyze(scene,cache/'detected-alpha.png',task.get('scene_mode','auto'));auto_scene.write(recognized,recognition)
        if (cache/'cleanup/raw.png').is_file():auto_scene.merge_background(scene,cache/'cleanup/raw.png',cache/'cleanup-mask.png',cache/'clean-background.png')
    mask=cache/'cleanup-mask.png'
    if not mask.is_file():raise ValueError('自动清理蒙版缺失，已停止此场景')
    clean=cache/'clean-background.png'
    if not clean.is_file():
        phase('自动清理旧立牌背景 · 仅处理背景')
        cleanup=cache/'cleanup';cleanup.mkdir(exist_ok=True)
        meta=cleanup/'task.json'
        if meta.is_file():background=json.loads(meta.read_text('utf-8'))
        else:
            guide=cache/'cleanup-guide.png';auto_scene.guide(scene,mask,guide)
            with LOCK:a=register(guide.read_bytes(),'自动清理区域参考.png','mask_guide')
            channel=task.get('channel','3')
            background={'refs':[task['scene'],a['id']],'channel':channel,'model':task.get('model') or channel_model(channel),'size':task['size'],
              'prompt':'图1是实物拍摄场景原图，图2红色区域是系统识别出的旧亚克力立牌。完整移除红色范围内旧人物、旧立牌透明白边和旧接触阴影，补全后面的显示器、墙面、桌面。只恢复干净背景，不添加任何新人物或新立牌，不改变机位、屏幕边框、屏幕内容和红色范围之外的物品。保持原始光照、照片颗粒和透视。不要红色蒙版残留。'}
            atomic(meta,background)
        if background.get('channel')!=task.get('channel','3'):raise ValueError('此场景已有其他通道清理记录，请先核实该次结果，不自动换通道重试')
        # generate() reuses raw.png. An uncertain remote request is never retried by the worker.
        attempt=cleanup/'attempt.json'
        if attempt.is_file() and not (cleanup/'raw.png').is_file():raise RuntimeError('该场景背景已提交且结果待核实，后续人物不会再次扣费提交')
        atomic(attempt,{'submitted':True,'channel':background['channel']})
        raw=generate(background,cleanup)
        temp=cache/'clean-background.writing.png';auto_scene.merge_background(scene,raw,mask,temp);temp.replace(clean)
        auto_scene.write(cache/'background-proof.json',{'scene_hash':fidelity.digest(str(scene)),'channel':background['channel'],'product_sent_to_model':False,'outside_mask_preserved':True,'blending':'poisson'})
    proof_path=cache/'background-proof.json'
    if (cache/'cleanup/raw.png').is_file() and (not proof_path.is_file() or json.loads(proof_path.read_text('utf-8')).get('blending')!='poisson'):
        auto_scene.merge_background(scene,cache/'cleanup/raw.png',mask,clean)
        auto_scene.write(proof_path,{'blending':'poisson','product_sent_to_model':False,'outside_mask_preserved':True})
    phase('自动摆放与实物光影合成 · 保留人物手指')
    with Image.open(scene) as im:size=im.size
    template=auto_scene.layout(recognition,product,size)
    result=folder/'result.png';proof=fidelity.render(clean,product,template,result,folder/'layers')
    proof.update(automatic=True,recognition=recognition,background_cache=str(clean),product_sent_to_model=False)
    atomic(folder/'fidelity-proof.json',proof)
    return result
def _postprocess_task(j,idx,t,folder,raw):
    quality=None
    with LOCK:t["phase"]="本地处理";save(j)
    if t.get('auto_visible_clean'):
        with LOCK:t['phase']='自动清理可见AI标识';save(j)
        with VISIBLE.work_lock:raw,report=auto_visible.apply(raw,folder,VISIBLE.process)
        with LOCK:t['auto_visible_result']=report;save(j)
    if t["kind"]=="background":
        result=folder/"clean-background.png"
        store=fidelity.Store(DATA,asset_path)
        mask=store.folder/(t["template_id"]+"-mask.png")
        current=store.get(t["scene"])
        if not current or current.get("mask_hash")!=t["mask_hash"]:raise ValueError("清理期间蒙版已修改，原生成保留，请重新核对")
        fidelity.merge_cleanup(asset_path(t["scene"]),raw,mask,result)
        edge=False
    elif t["kind"]=="fidelity":
        result=raw;edge=False
    elif t["kind"]=="scene":
        result=folder/"result.jpg"
        with Image.open(raw) as im:im.convert("RGB").save(result,quality=96,subsampling=0)
        edge=False
        if CFG.get('opaque_texture_lock',True):
            product=t.get('correction_product') or t['refs'][1]
            lock_product=Path(t['preclean_product']) if t.get('preclean_product') else asset_path(product)
            locked=folder/'result-texture-locked.jpg'
            lock_report=texture_lock.apply(
                lock_product,
                result,
                locked,
                folder/'texture-lock.json',
            )
            t['texture_lock']=lock_report
            if lock_report.get('status')=='applied':
                result=locked
                t['phase']='原人物纹理回贴'
                save(j)
        guide=folder/'support-guide.json'
        if guide.is_file():
            try:
                record=json.loads(guide.read_text('utf-8'))
                if record.get('scene_anchor',{}).get('status')=='estimated':
                    scene=t.get('cleanup_source') or t.get('original_scene') or t['refs'][0]
                    product=t.get('correction_product') or t['refs'][1]
                    quality=scene_quality.review(asset_path(scene),result,asset_path(product),record['scene_anchor'])
            except (OSError,ValueError,KeyError,TypeError):
                quality={'version':scene_quality.VERSION,'status':'review','warnings':['本地场景质检未完成，请目视检查'],'manual_review_required':True}
    else:
        with LOCK:t["phase"]="等待本地抠图";save(j)
        with MATTING_LOCK:
            with LOCK:t["phase"]="透明边缘处理";save(j)
            result,edge=transparent(raw,folder)
        if j.get("mode")=="rebuild":validate_rebuild_frame(result)
    a=register(result.read_bytes(),t["name"]+result.suffix,"result_scene" if t["kind"] in ("scene","fidelity","background") else "result_cutout")
    with LOCK:
        if t["kind"]=="background":
            store=fidelity.Store(DATA,asset_path);current=store.get(t["scene"])
            if current and current.get("mask_hash")==t["mask_hash"]:
                current.update(clean_asset=a["id"],approved=False);store.write()
        message="已生成，待目视验收"+("；原始人物接近画布边缘，请特别检查裁切" if edge else "")+("；"+auto_visible.message(t["auto_visible_result"]) if t.get("auto_visible_result") else "")
        texture_failed=t.get('texture_lock',{}).get('status')=='uncertain'
        if texture_failed:message+='；原人物纹理自动回贴未完成，请重点检查身上亮光和细节'
        if quality:
            t['scene_quality']=quality
            if quality.get('manual_review_required'):
                message+='；自动质检提示：'+'；'.join(quality.get('warnings') or ['请检查'])
        t.update(status="done",asset=a["id"],review="rejected" if texture_failed or (quality and quality.get('manual_review_required')) else "pending",message=message)
        save(j)

def repair_texture_job(source_job,indices=None):
    with LOCK:
        source=JOBS.get(str(source_job))
        if not source:raise ValueError('原任务不存在')
        existing=next((j for j in JOBS.values() if j.get('texture_repair_source')==source['id']),None)
        if existing:return existing
        selected=set(indices) if isinstance(indices,list) and indices else set(range(len(source['tasks'])))
        if any(isinstance(index,bool) or not isinstance(index,int) for index in selected):raise ValueError('修复图片序号无效')
    repair_id=uuid4().hex;tasks=[]
    for index in sorted(selected):
        if not 0<=index<len(source['tasks']):raise ValueError('修复图片序号越界')
        prior=source['tasks'][index]
        if prior.get('status')!='done' or not prior.get('asset') or prior.get('kind')!='scene':continue
        product=prior.get('correction_product') or prior['refs'][1]
        folder=DATA/'jobs'/repair_id/str(index+1);folder.mkdir(parents=True,exist_ok=True)
        output=folder/'result-texture-locked.jpg';report_path=folder/'texture-lock.json'
        report=texture_lock.apply(asset_path(product),asset_path(prior['asset']),output,report_path)
        if report.get('status')!='applied':
            tasks.append({'name':prior['name']+' · 纹理修复','refs':prior.get('refs',[]),'kind':'scene','channel':'local','model':None,'status':'failed','review':'rejected','texture_lock':report,'source_asset':prior['asset'],'message':'原人物纹理未取得可靠对齐，未覆盖原图；请手动检查或校正'})
            continue
        asset=register(output.read_bytes(),prior['name']+'-纹理修复.jpg','result_scene')
        tasks.append({'name':prior['name']+' · 纹理修复','refs':prior.get('refs',[]),'kind':'scene','channel':'local','model':None,'status':'done','asset':asset['id'],'review':'pending','texture_lock':report,'source_asset':prior['asset'],'message':'已回贴原人物不透明纹理；请检查亮光、手部和边缘'})
    if not tasks:raise ValueError('没有可本地修复的场景成品')
    status='done' if all(task.get('status')=='done' for task in tasks) else 'partial'
    job={'id':repair_id,'mode':'texture_repair','title':'原人物纹理本地修复','created':time.time(),'status':status,'stop':False,'tasks':tasks,'texture_repair_source':source['id']}
    with LOCK:
        JOBS[repair_id]=job;save(job)
    return job

def _execute_task(j,idx,t):
    jid=j["id"]
    folder=DATA/"jobs"/jid/str(idx+1);folder.mkdir(exist_ok=True)
    try:
        try:disk_guard.ensure(DATA)
        except disk_guard.StorageError:
            t['failure_class']='local_processing'
            raise
        if t.get("automatic"):
            def phase(message):
                with LOCK:
                    if j["stop"]:raise ValueError("已停止后续自动处理；已提交的背景结果保留")
                    t["phase"]=message;save(j)
            raw=automatic_scene(t,folder,phase)
        elif t["kind"]=="fidelity":
            raw=folder/"result.png"
            proof=fidelity.render(asset_path(t["refs"][0]),asset_path(t["refs"][1]),t["template"],raw,folder/"layers")
            atomic(folder/"fidelity-proof.json",proof)
        elif t["kind"]=="local":
            raw=asset_path(t["refs"][0])
        else:
            if not (folder/"raw.png").exists() and not channel_key(t.get("channel","3")):raise ValueError("所选通道未配置密钥")
            raw=generate(t,folder)
        def ready():
            if SCHEDULER is not None and hasattr(SCHEDULER,'release_generation') and task_recovery.valid_raw(folder):
                SCHEDULER.release_generation(j,idx)
        POSTPROCESS.process(lambda:_postprocess_task(j,idx,t,folder,raw),ready)
    except Exception as exc:
        with LOCK:
            if t.get('phase') not in ('生成',None) and not t.get('failure_class'):t['failure_class']='local_processing'
            uncertain=isinstance(exc,RuntimeError)
            t.update(status="uncertain" if uncertain else "failed",message=str(exc)[:250])
            if getattr(exc,"stop_batch",False) and not smart_dispatch.quarantine_pending(j,t.get('channel','3')):
                for remaining in j["tasks"][idx+1:]:
                    if remaining["status"]=="pending":remaining.update(status="cancelled",message="同批通道请求被拒绝，未继续提交")
            save(j)

def execute_task(j,idx,t):
    if t.get("automatic") or t["kind"] in ("fidelity","background"):
        with LEGACY_LOCK:_execute_task(j,idx,t)
    else:_execute_task(j,idx,t)

def worker():
    """Serial compatibility worker retained for legacy callers and regression checks."""
    while True:
        jid=Q.get()
        try:
            j=JOBS[jid]
            with LOCK:
                if j['status']!='queued':continue
                j['status']='running';save(j)
            for idx,t in enumerate(j['tasks']):
                with LOCK:
                    if j.get('stop'):
                        for remaining in j['tasks']:
                            if remaining['status']=='pending':remaining['status']='cancelled'
                        break
                    if t['status']!='pending':continue
                    t['status']='running';t['phase']='生成';save(j)
                execute_task(j,idx,t)
            with LOCK:
                j['status']='done' if all(t['status']=='done' for t in j['tasks']) else 'partial';save(j)
        finally:Q.task_done()

def concurrent_worker():
    global SCHEDULER
    SCHEDULER=(task_scheduler.TrialScheduler(JOBS,LOCK,save,execute_task,limit=3,channel_limits=lambda:task_scheduler.read_limits(ROOT/"config.json"),ready=cleanup_ready) if CFG.get('smart_dispatch_trial') else task_scheduler.Scheduler(JOBS,LOCK,save,execute_task,limit=2))
    while True:
        # Queue entries are wake-up notifications, not ownership of a complete batch.
        try:Q.get(timeout=.2);Q.task_done()
        except queue.Empty:pass
        try:SCHEDULER.tick()
        except Exception:time.sleep(.5)

def create_job(body):
    body=dict(body)
    if body.get("mode")=="innovate" and not banana_only.enabled(CFG):body["channel"]="3"
    nonce=body.get("nonce")
    if not isinstance(nonce,str) or not re.fullmatch(r"[a-zA-Z0-9-]{12,100}",nonce):raise ValueError("提交标识无效，请刷新")
    with LOCK:
        for j in JOBS.values():
            if j.get("nonce")==nonce:return j
        if body.get('mode')=='continue_sample':
            for existing in JOBS.values():
                if existing.get('sample_parent')==body.get('sample'):return existing
        tasks=make_plan(body)
        remaining=make_plan(dict(body,sample_first=False))[1:] if body.get('mode')=='scenes' and body.get('sample_first') else []
        if planned_calls(tasks)>0:
            disk_guard.ensure(DATA,len(tasks)+len(remaining)+(CLEANUP.summary(tasks+remaining)["new_calls"] if any(t.get("cleanup_key") for t in tasks+remaining) else 0))
            preparation=CLEANUP.summary(tasks) if any(t.get('cleanup_key') for t in tasks) else {}
            if (preparation.get('new_calls') or preparation.get('resume')) and not channel_key('3'):raise ValueError('场景清理通道3未配置，尚未提交任何请求')
            checked={}
            for task in tasks+remaining:
                if task.get('dispatch_routes'):
                    viable=[]
                    for route in task['dispatch_routes']:
                        c=route['channel']
                        if c not in checked:
                            try:image_channels.preflight(c,CFG);checked[c]=True
                            except image_channels.ChannelUnavailable:checked[c]=False
                        if checked[c]:viable.append(route)
                    if not viable:raise ValueError('符合模型要求的通道暂不可用，请检查余额或连接；尚未提交生图')
                    task.update(dispatch_routes=viable,channel=viable[0]['channel'],model=viable[0]['model'])
                elif task['kind'] not in ('local','fidelity'):
                    c=task.get('channel','3')
                    if not channel_key(c):raise ValueError('所选通道未配置密钥')
                    image_channels.preflight(c,CFG)
        jid=uuid4().hex
        folder=DATA/"jobs"/jid;folder.mkdir(parents=True)
        j={"id":jid,"nonce":nonce,"mode":body["mode"],"created":time.time(),"status":"queued","stop":False,
           "tasks":[dict(t,status="pending") for t in tasks]}
        if body.get('mode') in ('correct_hands','correct_identity','correct_material','correct_layout'):
            source_job=JOBS.get(str(body.get('job','')),{})
            root=source_job.get('id') if source_job.get('sample_remaining') else source_job.get('sample_root')
            if root:j['sample_root']=root
        if remaining:j.update(sample_remaining=remaining,sample_total=len(remaining)+1)
        if body.get('mode')=='continue_sample':j['sample_parent']=body['sample']
        JOBS[jid]=j;save(j);Q.put(jid);return j
import live_service
LIVE=live_service.Service(ROOT,asset_path,ASSETS)

def cleanup_generate(task,folder):
    disk_guard.ensure(DATA)
    return generate(task,folder)

def cleanup_register(path,name):
    with LOCK:return register(path.read_bytes(),name,'scene_clean')

def cleanup_download(task,folder):
    cmd=[CFG['python'],'-X','utf8',str(ROOT/'tools/fetch_saved_response.py'),str(folder),'--timeout','900']
    code=run_command(cmd,folder,1900,'3')
    if code or not task_recovery.valid_raw(folder):raise RuntimeError('清理图已生成，下载未完成；原回执保留，可只续取，不重新生图')
    return folder/'raw.png'

def cleanup_wanted(key):
    with LOCK:return any(not j.get('stop') and j.get('status') in ('queued','running') and any(t.get('cleanup_key')==key and t.get('status') in ('pending','running') and not t.get('clean_scene') for t in j['tasks']) for j in JOBS.values())

CLEANUP=scene_cleanup.Service(ROOT,asset_path,cleanup_generate,cleanup_register,cleanup_wanted,cleanup_download)

def cleanup_ready(j,i,t):
    if not t.get('cleanup_key') or t.get('kind')=='scene_cleanup':return True
    if t.get('clean_scene'):return True
    state=CLEANUP.request(t)
    if state['state']=='ready':
        t['refs'][0]=state['asset'];t['clean_scene']=state['asset'];t['original_scene']=state['asset']
        t['phase']='等待融合';t.pop('failure_class',None);t.pop('message',None);save(j);return True
    if state['state'] in ('failed','uncertain'):
        t.update(status='failed',failure_class='scene_cleanup_dependency',phase='场景清理待续取',message='此场景清理未完成，未提交人物融合：'+state.get('error','请核对清理回执'))
        save(j);return False
    phase='下载清理图（不重复生图）' if state['state']=='downloading' else '等待通道3清理场景'
    if t.get('phase')!=phase:
        t['phase']=phase;j['status']='running';save(j)
    return False

def resume_task(t,folder):
    if not CFG.get('scene_cleanup_enabled') and t.get('cleanup_key') and not any(folder.glob('channel*')) and not (folder/'raw.png').exists():
        source=t.get('cleanup_source')
        if source:
            clean=t.get('clean_scene') or t['refs'][0]
            t['refs']=[source if aid==clean else aid for aid in t['refs']];t['original_scene']=source
            t['prompt']=t['prompt'].split('\n【已清理背景】')[0].replace('图1是已经移除旧立牌的干净场景照片','图1是需要保留的场景原照片').replace('仅将图2的唯一人物立牌融入图1，不存在需要保留或恢复的旧人像。','只替换图1显示器上原有亚克力立牌及其印刷图案，完整移除旧人像和旧边缘。').replace('旧人物已清理，仅以图2为人物与动作依据。','场景中的旧人物只提供立牌位置，禁止参考其身份、手势或肢体。')
            for field in ('clean_scene','cleanup_key','cleanup_source','cleanup_mode','cleanup_version'):t.pop(field,None)
            if t.get('status') in ('failed','uncertain'):t['status']='cancelled'
            t['dispatch_assigned']=False
    if CFG.get('scene_cleanup_enabled') and t.get('cleanup_key') and not t.get('clean_scene'):
        return CLEANUP.retry(t)
    return banana_only.resume_prepare(t,folder,CFG,channel_model,channel_key) if banana_only.enabled(CFG) else task_recovery.resumable(t,folder)

def visible_commit(items):
    with LOCK:
        jid=Path(items[0]['output']).parent.name
        if jid in JOBS:return jid
        tasks=[]
        for x in items:
            a=register(Path(x['output']).read_bytes(),Path(x['name']).stem+'-标识清理.png','result_cutout' if ASSETS[x['asset']].get('transparent') else 'result_scene')
            original=next((t for j in JOBS.values() for t in j['tasks'] if t.get('asset')==x['asset']),{})
            t=json.loads(json.dumps(original));t.update(name=Path(x['name']).stem+' · 标识清理',asset=a['id'],status='done',review='pending',kind='cutout' if a['transparent'] else 'scene',source_asset=x['asset'],processed_by='visible-ai-marks',message='已另存副本，请检查标识残留与背景；'+x['status'])
            tasks.append(t)
        j={'id':jid,'mode':'visible_marks','title':'可见AI标识清理','created':time.time(),'status':'done','stop':False,'tasks':tasks}
        JOBS[jid]=j;save(j);return jid
VISIBLE=visible_marks.Service(ROOT,asset_path,ASSETS,lambda:set(image_trash.read(DATA))|set(material_trash.read(DATA)),visible_commit)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,data,mime="application/json; charset=utf-8",code=200):
        if isinstance(data,(dict,list)):data=json.dumps(data,ensure_ascii=False).encode()
        try:
            self.send_response(code);self.send_header("Content-Type",mime)
            self.send_header("X-Content-Type-Options","nosniff");self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        except (ConnectionError,BrokenPipeError):return
    def do_GET(self):
        try:
            path=unquote(urlparse(self.path).path)
            if path=="/api/live/assets":
                hidden=image_trash.read(DATA)
                return self.send({"assets":[{k:a.get(k) for k in ("id","name","url","transparent","kind")} for a in list(ASSETS.values()) if a.get("kind")=="result_scene" and not a.get("transparent") and a["id"] not in hidden]})
            if path.startswith("/live-thumb/"):
                with Image.open(asset_path(path.split("/")[-1])) as im:
                    im=ImageOps.exif_transpose(im).convert("RGB");im.thumbnail((480,480));buf=io.BytesIO();im.save(buf,format="JPEG",quality=80)
                return self.send(buf.getvalue(),"image/jpeg")
            if path=="/api/live/state":return self.send(LIVE.state())
            if path.startswith("/live-file/"):
                p=LIVE.file(path);return self.send(p.read_bytes(),mimetypes.guess_type(p.name)[0] or "application/octet-stream")
            if path in ("/live","/live/app.js"):
                p=ROOT/"web/live"/("index.html" if path=="/live" else "app.js");return self.send(p.read_bytes(),"text/html; charset=utf-8" if path=="/live" else "text/javascript; charset=utf-8")
            if path.startswith('/api/visible-status/'):return self.send(VISIBLE.public(path.rsplit('/',1)[-1]))
            if path.startswith('/visible-result/'):
                parts=path.split('/');return self.send(VISIBLE.output(parts[2],int(parts[3])).read_bytes(),'image/png')
            if path=="/api/health":return self.send({"ok":True,"health":{"root":str(ROOT)}})
            if path=="/api/state":return self.send(snapshot())
            if path.startswith("/media/"):
                aid=path.split("/")[-1];p=asset_path(aid)
                return self.send(p.read_bytes(),mimetypes.guess_type(p.name)[0] or "application/octet-stream")
            if path.startswith("/download/"):
                jid=path.split("/")[-1]
                if jid not in JOBS:raise ValueError("任务不存在")
                dest=DATA/"jobs"/jid/"results.zip"
                with LOCK:
                    items=[t for t in JOBS[jid]["tasks"] if t["status"]=="done" and t.get("asset") not in image_trash.read(DATA)]
                    if not items:raise ValueError("没有已完成的图片")
                    with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as z:
                        for n,t in enumerate(items,1):
                            p=asset_path(t["asset"]);name=re.sub(r'[<>:"/\\|?*]',"_",t["name"])[:60]
                            z.write(p,f"{n:02d}-{name}.png" if t["kind"]!="scene" else f"{n:02d}-{name}.png")
                return self.send(dest.read_bytes(),"application/zip")
            if path.startswith("/pose-art/"):
                name=path.rsplit("/",1)[-1]
                if name not in {key+".png" for key in POSE_MAP}:return self.send({"error":"不存在"},code=404)
                file=ROOT/"web/pose-art"/name
                if not file.exists():return self.send({"error":"图例待补"},code=404)
                return self.send(file.read_bytes(),"image/png")
            if path.startswith('/style-art/'):
                name=path.rsplit('/',1)[-1]
                if name not in {s['id']+('.png' if s.get('preview_format')=='png' else '.jpg') for s in innovation.styles(ROOT)}:return self.send({'error':'不存在'},code=404)
                return self.send(style_preview.preview(ROOT/'styles'/name[:-4]/'reference.png'),'image/png') if name.endswith('.png') else self.send((ROOT/'web/style-art'/name).read_bytes(),'image/jpeg')
            if path not in ("/","/app.js","/poses.js","/fidelity.js","/gallery.js","/studio.js","/innovation.js","/visible-marks.js","/auto-visible.js","/library.js","/scene-planner.js","/scene-planner.css","/layout-size.css","/layout-size.js","/style.css"):return self.send({"error":"不存在"},code=404)
            p=ROOT/"web"/("index.html" if path=="/" else path[1:])
            return self.send(p.read_bytes(),{".html":"text/html; charset=utf-8",".js":"text/javascript; charset=utf-8",".css":"text/css; charset=utf-8"}[p.suffix])
        except (ValueError,OSError) as exc:self.send({"error":str(exc)},code=400)
    def do_POST(self):
        try:
            expected=f"http://{self.headers.get('Host','')}"
            if self.headers.get("Origin") not in (None,expected):raise ValueError("拒绝外部页面请求")
            if self.headers.get("Content-Type","").split(";")[0]!="application/json":raise ValueError("请求格式无效")
            length=int(self.headers.get("Content-Length",0))
            if not 0<length<=30_000_000:raise ValueError("请求过大或为空")
            b=json.loads(self.rfile.read(length))
            path=urlparse(self.path).path
            if path=="/api/live/jobs":return self.send(LIVE.create(b))
            if path=="/api/live/resume":return self.send(LIVE.resume(b))
            if path=="/api/master-profile":
                with LOCK:
                    aid=b.get('asset');asset_path(aid);name=str(b.get('name','')).strip();hint=str(b.get('hint','')).strip()
                    if len(name)>40 or len(hint)>1000:raise ValueError('母版常用要求过长')
                    profiles=load(DATA/'master-profiles.json',{});profiles[aid]={'name':name,'hint':hint};atomic(DATA/'master-profiles.json',profiles);return self.send(profiles[aid])
            if path=="/api/preflight":
                return self.send({"items":quality_gate.report(b.get("products",[]),b.get("scenes",[]),asset_path)})
            if path=="/api/image-trash":
                with LOCK:return self.send(image_trash.change(ROOT,DATA,ASSETS,JOBS,b.get("assets"),b.get("action")))
            if path=="/api/material-trash":
                with LOCK:return self.send(image_trash.change(ROOT,DATA,ASSETS,JOBS,b.get("assets"),b.get("action")))
            if path=="/api/material-marks":
                with LOCK:
                    aid=b.get("asset");asset_path(aid)
                    value=material_marks.update(DATA,aid,b.get("favorite"),b.get("tags",[]))
                    return self.send(value)
            if path=="/api/gallery":
                with LOCK:
                    action=b.get("action")
                    if action=="rename":
                        j=JOBS.get(b.get("job"));title=str(b.get("title","")).strip()
                        if not j:raise ValueError("任务不存在")
                        if not 1<=len(title)<=60:raise ValueError("作品名称需为1至60字")
                        j["title"]=title;save(j);return self.send({"ok":True,"title":title})
                    if action=="archive":
                        j=JOBS.get(b.get("job"))
                        if not j:raise ValueError("任务不存在")
                        if j["status"] in ("running","queued"):raise ValueError("进行中的批次不能归档")
                        if not isinstance(b.get("archived"),bool):raise ValueError("归档参数无效")
                        j["archived"]=b["archived"];save(j);return self.send({"ok":True})
                    rows=b.get("selection",[])
                    if not isinstance(rows,list) or not 1<=len(rows)<=200:raise ValueError("请选择1至200张成品")
                    selected=[];seen=set()
                    for row in rows:
                        j=JOBS.get(row.get("job"));i=row.get("index")
                        if not j or not isinstance(i,int) or not 0<=i<len(j["tasks"]):raise ValueError("图片记录不存在")
                        t=j["tasks"][i]
                        if t["status"]!="done" or not t.get("asset"):raise ValueError("只能选择已完成成品")
                        if (j["id"],i) in seen:raise ValueError("不能重复选择图片")
                        asset_path(t["asset"]);seen.add((j["id"],i));selected.append((j,t))
                    if action=="review":
                        if b.get("review") not in ("pending","accepted","rejected"):raise ValueError("验收值无效")
                        for j,t in selected:t["review"]=b["review"]
                        for jid in {j["id"] for j,t in selected}:save(JOBS[jid])
                        return self.send({"count":len(selected)})
                    if action=="handoff":
                        from urllib.parse import urlencode
                        from datetime import datetime
                        selected=[(j,t) for j,t in selected if t.get("review")!="rejected" and t.get("asset") not in image_trash.read(DATA)]
                        if not selected:raise ValueError("选中图片均为需要修正，未发送")
                        folder=ROOT/"成品"/"分发批次"/("选图-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid4().hex[:8]);folder.mkdir(parents=True)
                        manifest=[]
                        for i,(j,t) in enumerate(selected,1):
                            with Image.open(asset_path(t["asset"])) as im:
                                transparent=im.mode=="RGBA" and im.getchannel("A").getextrema()[0]<255
                                im=im.convert("RGBA" if transparent else "RGB")
                                im.save(folder/(f"{i:03d}.png" if transparent else f"{i:03d}.jpg"),format="PNG" if transparent else "JPEG",**({} if transparent else {"quality":95,"subsampling":0}))
                            manifest.append({"asset":t["asset"],"file":f"{i:03d}.png" if transparent else f"{i:03d}.jpg"})
                        image_trash.write(folder/"image-manifest.json",{"images":manifest})
                        return self.send({"count":len(selected),"folder":str(folder),"url":"http://127.0.0.1:8766/?"+urlencode({"from":"papapai","folder":str(folder)})+"#batch"})
                    raise ValueError("成品操作无效")
            if path=="/api/output":
                from urllib.parse import urlencode
                with LOCK:
                    j=JOBS.get(str(b.get("job","")))
                    if not j:raise ValueError("任务不存在")
                    folder=scene_outputs.sync_job(ROOT,j,asset_path,DATA)
                    if not folder:raise ValueError("这批尚无已完成的场景图")
                    action=b.get("action","prepare")
                    if action=="handoff":
                        result=scene_outputs.handoff(ROOT,j,asset_path,DATA);save(j)
                        result["url"]="http://127.0.0.1:8766/?"+urlencode({"from":"papapai","folder":result["folder"]})+"#batch"
                        return self.send(result)
                    if action not in ("prepare","open"):raise ValueError("目录操作无效")
                    save(j)
                    if action=="open":
                        if os.name!="nt":raise ValueError("请复制目录路径，在文件管理器打开")
                        os.startfile(str(folder))
                    return self.send({"folder":str(folder),"count":sum(t.get("status")=="done" and t.get("kind") in ("scene","fidelity") and t.get("asset") not in image_trash.read(DATA) for t in j["tasks"])})
            if path.startswith("/api/fidelity/"):
                with LOCK:
                    store=fidelity.Store(DATA,asset_path)
                    if path=="/api/fidelity/get":
                        t=store.get(b["scene"])
                        mask_data=None
                        if t and t.get("mask_hash"):
                            mp=store.folder/(t["id"]+"-mask.png")
                            if mp.exists():
                                m=Image.open(mp).convert("L");rgba=Image.new("RGBA",m.size,"white");rgba.putalpha(m)
                                buf=io.BytesIO();rgba.save(buf,format="PNG");mask_data=base64.b64encode(buf.getvalue()).decode()
                        return self.send({"template":t,"ready":store.ready(b["scene"]),"mask":mask_data,"source_anchor":store.anchors.get(fidelity.digest(str(asset_path(b["product"])))) if b.get("product") else None})
                    if path=="/api/fidelity/save":return self.send(store.save(b))
                    if path=="/api/fidelity/approve":return self.send(store.approve(b["scene"]))
                    if path=="/api/fidelity/preview":
                        t=store.get(b["scene"])
                        if not t:raise ValueError("请先保存场景标定")
                        product=b["product"];asset_path(product)
                        temp=store.folder/(uuid4().hex+".png")
                        fidelity.render(asset_path(t.get("clean_asset",b["scene"])),asset_path(product),t,temp)
                        a=register(temp.read_bytes(),"保真合成预览.png","fidelity_preview")
                        return self.send(a)
                raise ValueError("保真接口不存在")
            if path=="/api/upload":
                raw=base64.b64decode(b["data"],validate=True)
                return self.send(register(raw,b.get("name","上传图片"),b.get("kind","reference")))
            if path=="/api/import":
                p=Path(str(b.get("path","")).strip().strip('"')).expanduser()
                if not p.is_file() or p.suffix.lower() not in (".png",".jpg",".jpeg",".webp"):raise ValueError("请选择有效图片路径")
                return self.send(register(p.read_bytes(),p.name,b.get("kind","reference")))
            if path=="/api/scan":
                p=Path(str(b.get("path","")).strip().strip('"'))
                if not p.is_dir():raise ValueError("场景目录不存在")
                files=sorted(p.rglob("*") if b.get("recursive") else p.iterdir(), key=lambda x:[(0,int(v)) if v.isdigit() else (1,v.lower()) for v in re.split(r"(\d+)",str(x))])
                images=[x for x in files if x.is_file() and x.suffix.lower() in (".png",".jpg",".jpeg",".webp")]
                if len(images)>200:raise ValueError("目录超过200张图片，请选择更小的目录")
                items=[];errors=[]
                for x in images:
                    try:items.append(register(x.read_bytes(),str(x.relative_to(p)),"scene"))
                    except (ValueError,OSError):errors.append(x.name)
                return self.send({"assets":items,"skipped":errors})
            if path=="/api/cleanup-plan":
                ids=b.get('scenes',[]);mode=b.get('scene_mode','auto')
                if not isinstance(ids,list) or len(ids)>60 or any(not isinstance(aid,str) for aid in ids) or mode not in ('auto','monitor','car','flat'):raise ValueError('清理场景参数无效')
                tasks=[{'kind':'scene','refs':[aid]} for aid in dict.fromkeys(ids)]
                if CFG.get('scene_cleanup_enabled'):CLEANUP.attach(tasks)
                return self.send(dict(CLEANUP.summary(tasks),first_new_calls=CLEANUP.summary(tasks[:1])['new_calls'],enabled=bool(CFG.get('scene_cleanup_enabled'))))
            if path=="/api/scene-anchor-plan":
                ids=b.get('scenes',[]);mode=b.get('scene_mode','auto')
                if not isinstance(ids,list) or len(ids)>60 or any(not isinstance(aid,str) for aid in ids) or mode not in ('auto','monitor','car','flat'):raise ValueError('场景屏幕定位参数无效')
                rows=[]
                for aid in dict.fromkeys(ids):
                    item=ASSETS.get(aid)
                    if not item:raise ValueError('场景不存在')
                    scene_path=asset_path(aid)
                    anchor=None if mode=='flat' else scene_anchor_store.DEFAULT_STORE.lookup(scene_path)
                    cached=bool(anchor)
                    if not anchor and mode!='flat':
                        anchor=scene_anchor.analyze(scene_path,mode)
                        anchor=scene_anchor_store.DEFAULT_STORE.save(scene_path,anchor,source=aid)
                    if not anchor:anchor={'status':'not_applicable','version':scene_anchor.VERSION,'reason':'flat_scene'}
                    rows.append({'scene':aid,'size':[item['width'],item['height']],'anchor':anchor,'cached':cached})
                return self.send({'scenes':rows,'version':scene_anchor.VERSION})
            if path=="/api/scene-anchor-save":
                aid=b.get('asset');item=ASSETS.get(aid)
                if not item or item.get('transparent'):raise ValueError('请选择不透明场景图片')
                record=scene_anchor.manual_record(b.get('line'),[item['width'],item['height']])
                record=scene_anchor_store.DEFAULT_STORE.save(asset_path(aid),record,source=aid,manual=True)
                return self.send(record)
            if path=="/api/layout-check":
                job=JOBS.get(str(b.get('job','')),{})
                index=b.get('index')
                if not job or isinstance(index,bool) or not isinstance(index,int) or not 0<=index<len(job.get('tasks',[])):
                    raise ValueError('原成品不存在')
                prior=job['tasks'][index]
                if prior.get('status')!='done' or prior.get('kind') not in ('scene','fidelity') or not prior.get('asset'):
                    raise ValueError('仅可检查已完成的场景成品')
                refs=prior.get('refs',[])
                product=prior.get('correction_product') or (refs[1] if len(refs)>1 else None)
                scene=(prior.get('cleanup_source') if not CFG.get('scene_cleanup_enabled') else None) or prior.get('original_scene') or prior.get('scene') or (refs[0] if refs else None)
                if not product or not scene:
                    raise ValueError('原成品缺少透明母版或原场景')
                if not ASSETS.get(product,{}).get('transparent'):
                    raise ValueError('原人物透明参考图不可用')
                manual=b.get('manual_bbox')
                try:
                    record=layout_size.measure(
                        asset_path(scene),asset_path(product),asset_path(prior['asset']),
                        DATA/'layout-size-cache',CFG['matting_runtime'],CFG['python'],
                        manual_bbox=manual,force=bool(b.get('force')),
                    )
                except Exception as exc:
                    return self.send({'status':'needs_manual','error':str(exc)[:240],'job':job['id'],'index':index,'scene_asset':scene,'scene_url':ASSETS[scene]['url'],'manual_allowed':True})
                guide_path=Path(record['guide_path'])
                guide_asset=record.get('guide_asset')
                if not guide_asset or guide_asset not in ASSETS:
                    asset=register(guide_path.read_bytes(),'尺寸与轮廓引导-'+record['check_id'][:8]+'.jpg','layout_size_guide')
                    guide_asset=asset['id']
                record.update(
                    job=job['id'],index=index,scene_asset=scene,product_asset=product,current_asset=prior['asset'],
                    scene_url=ASSETS[scene]['url'],product_url=ASSETS[product]['url'],current_url=ASSETS[prior['asset']]['url'],
                    guide_asset=guide_asset,guide_url=ASSETS[guide_asset]['url'],
                )
                atomic(DATA/'layout-size-cache'/record['check_id']/'measurement.json',record)
                return self.send(record)
            if path=="/api/plan":
                tasks=make_plan(b)
                rows=quality_gate.report(b.get('products',[]),b.get('scenes',[]),asset_path) if b.get('quick_screen') else []
                return self.send({"count":len(tasks),"calls":planned_calls(tasks),"cleanup":CLEANUP.summary(tasks),"fusion_calls":sum(t.get("kind") not in ("local","fidelity") for t in tasks),"auto_visible_clean_count":sum(bool(t.get("auto_visible_clean")) for t in tasks),"names":[t["name"] for t in tasks],"skipped":[ASSETS[x['asset']]['name'] for x in rows if x['status']=='excluded'],"warnings":[ASSETS[x['asset']]['name'] for x in rows if x['status']=='review']})
            if path=='/api/visible-start':return self.send(VISIBLE.start(b))
            if path=='/api/visible-commit':return self.send(VISIBLE.commit(b))
            if path=="/api/jobs":return self.send(create_job(b))
            if path=="/api/texture-repair":return self.send(repair_texture_job(b.get('job'),b.get('indices')))
            if path in ("/api/cancel","/api/resume","/api/review"):
                with LOCK:
                    j=JOBS.get(b.get("job"))
                    if not j:raise ValueError("任务不存在")
                    if path=="/api/cancel":
                        j["stop"]=True
                        if j["status"]!="running":
                            for t in j["tasks"]:
                                if t["status"]=="pending":t["status"]="cancelled"
                            j["status"]="partial"
                    elif path=="/api/resume":
                        if j["status"] in ("running","queued"):raise ValueError("任务仍在运行")
                        resumed=0
                        for i,t in enumerate(j["tasks"],1):
                            # Only unsubmitted tasks or local postprocessing with an existing raw.
                            if resume_task(t,DATA/"jobs"/j["id"]/str(i)):
                                t["status"]="pending";resumed+=1
                        if not resumed:raise ValueError("没有可安全续做的任务；状态未明的生图需要先核对远端")
                        j["stop"]=False;j["status"]="queued";Q.put(j["id"])
                    else:
                        idx=int(b["index"])
                        if not 0<=idx<len(j["tasks"]):raise ValueError("图片序号无效")
                        t=j["tasks"][idx]
                        if t["status"]!="done":raise ValueError("尚无图片可验收")
                        if b["review"] not in ("accepted","rejected","pending"):raise ValueError("验收值无效")
                        t["review"]=b["review"]
                    save(j)
                    return self.send(j)
            raise ValueError("接口不存在")
        except (ValueError,OSError,KeyError,IndexError,TypeError) as exc:
            self.send({"error":str(exc)[:250]},code=400)
        except Exception:
            self.send({"error":"本地处理异常，请检查图片和工作台日志"},code=500)
def main():
    threading.Thread(target=concurrent_worker,daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1",int(CFG["port"])),Handler).serve_forever()
if __name__=="__main__":main()
