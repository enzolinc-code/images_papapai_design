"""Versioned style packs; source supplies identity/pose, style supplies rendering only."""
from pathlib import Path
import json,re
import edge_prompt

def styles(root):
 out=[]
 for p in sorted((root/'styles').glob('*/style.json')):
  s=json.loads(p.read_text('utf-8'))
  if s.get('enabled') and (not s.get('requires_local_reference') or (p.parent/'reference.png').is_file()):out.append(s)
 return sorted(out,key=lambda s:(s.get("order",0),s["id"]))

def get(root,identity):
 if not isinstance(identity,str) or not re.fullmatch('[a-z0-9-]{1,60}',identity):raise ValueError('风格不存在')
 s=next((s for s in styles(root) if s['id']==identity),None)
 if not s:raise ValueError('风格不存在或已停用')
 return s

def public(root):
 return [{'id':s['id'],'name':s['name'],'version':s['version'],'description':s.get('description',''),'render_mode':s.get('render_mode',''),'model_family':s.get('model_family','image26'),'preview':'/style-art/'+s['id']+('.png' if (root/'styles'/s['id']/'reference.png').is_file() else '.jpg')} for s in styles(root)]

def reference(root,aid):
 if not isinstance(aid,str) or not aid.startswith('__style__:'):return None
 s=get(root,aid.split(':',1)[1]);p=root/'styles'/s['id']/'reference.png'
 if not p.is_file():raise ValueError('风格参考图不可用')
 return p

def task(root,source,style_id,path):
 s=get(root,style_id)
 from PIL import Image
 with Image.open(path) as im:r=im.width/im.height
 sizes={'1:1':1,'3:4':.75,'4:3':4/3,'2:3':2/3,'3:2':1.5,'9:16':9/16,'16:9':16/9}
 import math
 size=min(sizes,key=lambda k:abs(math.log(r/sizes[k])))
 if s.get('render_mode')=='big_head_photo':
  prompt=('图1是唯一的人物身份、动作和原场景依据。只编辑图1，生成'+s['name']+'，保留真实面容、原场景、主要物件、机位、透视与光线，不转成卡通或公仔。只处理原图实际可见身体范围，不补出框外肢体。'+s['rules']+' 不输出规则文字，不画文字水印或装饰。保留场景，禁止白底化、透明抠图或新增显示器。')
  return {'name':s['name']+' · 二次创新','kind':'scene','refs':[source],'prompt':prompt,'size':size,'style_id':style_id,'style_version':s['version'],'source_asset':source,'model_family':'image26','preserve_original_scene':True}
 if s.get('render_mode')=='big_head_standee':
  prompt=('图1是唯一人物身份、发型、服装与配饰依据。生成一张'+s['name']+'全身立牌风格图。'+s['rules']+
   ' 保持原人物数量与可辨识特征，尽量延续原动作和手势；允许为大头小身重设身体比例。半身来源需合理补全同类服装下摆、双腿和鞋；不把示例新娘造型套到其他人物。'
   '全部人物、头发、衣服、脚和配饰完整入镜，居中，四周留至少8%余量。中性中灰背景供后续本地抠图；不画透明棋盘格、投影、白描边、桌子、显示器、底座、文字或水印。避免：'+s['avoid']+'\n'+edge_prompt.STANDEE_QUALITY_RULES)
  return {'name':s['name']+' · 二次创新','kind':'cutout','refs':[source],'prompt':prompt,'size':'2:3','style_id':style_id,'style_version':s['version'],'source_asset':source,'model_family':'image26'}
 if s.get('render_mode')=='photographic_sticker':
  prompt=('图1是唯一的人物身份、服装、配饰、原动作与构图依据。制作真人摄影质感的萌趣表情贴纸，真实皮肤、头发与衣料细节；保持真人，不转成插画或3D玩偶。'
    +s['rules']+' 避免：'+s['avoid']+'。人物和全部小鱼装饰完整入镜，四周至少留10%余量；原图本已裁掉的身体不虚构补全。'
    '输出均匀中性中灰背景，供后续本地抠图；不画棋盘格、桌面、显示器、底座或白色轮廓边。保留服装本身浅色和手指甲。'+edge_prompt.STANDEE_QUALITY_RULES)
  return {'name':s['name']+' · 二次创新','kind':'cutout','refs':[source],'prompt':prompt,'size':size,'style_id':style_id,'style_version':s['version'],'source_asset':source,'model_family':'banana'}
 if s.get('render_mode')=='fashion_editorial_illustration':
  prompt=('图1是唯一的人物身份、服装、配饰、原姿势与构图依据；图2只提供绘制技法，不是人物、服装或场景素材。'
   '禁止把图2的脸、发型、红裙、珍珠项链、金属花朵、发髻、姿势、白底或构图带入图1。'
   '将图1人物转绘为高定时装社论人物插画，保留原人物可辨识五官、发色、服装类别与主色、肩肘腕位置、每根可见手指和全部遮挡，不换动作、不镜像、不增减肢体。'
   +s['rules']+' 避免：'+s['avoid']+'。'
   '人物和原图实际可见的身体范围完整入镜，居中，四周至少留8%余量；被原图裁掉的部位不凭空补全。'
   '中性中灰背景供后续本地抠图，不画棋盘格、白底、场景、桌子、显示器、底座、文字、Logo、水印或白色轮廓边。'
   +edge_prompt.STANDEE_QUALITY_RULES)
  return {'name':s['name']+' · 二次创新','kind':'cutout','refs':[source,'__style__:'+style_id],'prompt':prompt,'size':size,'style_id':style_id,'style_version':s['version'],'source_asset':source,'model_family':s.get('model_family','image26'),'reference_mode':'style_only','pose_policy':'preserve_source_pose'}
 prompt=('图1是唯一的人物身份、服装、配饰、原动作与构图参考；图2只提供绘制技法。禁止把图2的人物脸型、发型、服饰、配饰和姿势带入图1。'
 '将图1完整转绘为统一的半写实精绘数字插画，不是照片加滤镜。保持原人物辨识度、发型服装、身体比例、肩肘腕位置、左右手关系、每根可见手指和遮挡，禁止换动作、左右镜像、多指粘连或残肢。'
 +s['rules']+' 避免：'+s['avoid']+'。'
 '原人物完整入镜，四周至少留8%余量，不裁头发、发饰、衣袖、双肘与指尖；不补原图本来被裁掉的身体。'
 '输出均匀中性中灰背景，不画棋盘格、底座、桌子、显示器、阴影、文字、水印或白色轮廓边。薄纱保留轻薄叠层；背景供后续本地抠图，不声称原始生成图透明。'+edge_prompt.STANDEE_QUALITY_RULES)
 return {'name':s['name']+' · 二次创新','kind':'cutout','refs':[source,'__style__:'+style_id],'prompt':prompt,'size':size,'style_id':style_id,'style_version':s['version'],'source_asset':source}
