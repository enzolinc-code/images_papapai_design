"""Photo-only guard for standard standees; preserve paid request fingerprints."""
from pathlib import Path
import hashlib,json,os,sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
import edge_prompt

POLICY="photo-standee-v4"
RULE=("【真人摄影渲染，最高优先级】这是原真人照片的摄影级姿势编辑。脸部保持真实人像、正常五官比例与皮肤纹理，头发保留真实发丝，服装保留摄影布料质感。"
      "仅改变指定姿势与移除背景，保持真人实拍观感；不得转成卡通、动漫、漫画线稿、Q版、大头小身、数字插画、3D公仔或塑料玩偶。禁止夸大眼睛、勾线平涂与卡通阴影。"
      +edge_prompt.PORTRAIT_QUALITY_RULES+edge_prompt.TRANSPARENT_EDGE_RULES)
def render_prompt(args):
    original=Path(args.prompt_file).read_text('utf-8')
    standard=(original.startswith('图1只提供人物身份、面貌、发型、服装、配饰和真实摄影质感')
              or original.startswith('参考图是人物造型的唯一依据。制作写实上半身趴趴立牌')
              or original.startswith('图1是唯一的人物与原动作参考。抠图并高清重构'))
    if not standard:return original
    out=getattr(args,'out',None);folder=Path(out).parent if out else None
    memo=folder/(Path(out).stem+'-photo-render.json') if folder else None
    digest=hashlib.sha256(original.encode()).hexdigest()
    if memo and memo.exists():
        saved=json.loads(memo.read_text('utf-8'))
        if saved['source_hash']!=digest:raise ValueError('原请求提示词已改变，请勿覆盖旧任务')
        if saved.get('policy')==POLICY:return saved['prompt']
    # Already billed/uncertain legacy requests must keep their exact old payload.
    if folder and (any(folder.glob('channel*-task.json')) or any(folder.glob('*-channel*-task.json')) or any(folder.glob('channel*-submit.json'))):return original
    effective=(original
        .replace('输出真正透明背景PNG及alpha','生成均匀中性中灰背景，后续本机抠图输出透明PNG')
        .replace('输出真正带alpha的透明PNG','生成均匀中性中灰背景供本机抠图输出带alpha的透明PNG')
        .replace('不画棋盘格、白底、灰底','不画棋盘格、纯白底或场景背景')
        .replace('纯浅灰背景','中性中灰背景'))
    effective=RULE+'\n'+effective+'\n'+RULE
    if memo:
        tmp=memo.with_suffix('.writing');tmp.write_text(json.dumps({'policy':POLICY,'source_hash':digest,'prompt':effective},ensure_ascii=False), 'utf-8');os.replace(tmp,memo)
    return effective
