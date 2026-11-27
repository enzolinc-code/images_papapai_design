"""Conservative silhouette support-line guidance, never a final compositing engine.

This estimates the broad lower arm/sleeve band, not anatomical keypoints. Ambiguous
silhouettes retain text-only guidance. Source images and historic tasks are immutable.
"""
import json
import hashlib
from pathlib import Path
from PIL import Image, ImageDraw
import scene_anchor
import scene_anchor_store

VERSION = 'forearm-support-v3'
RULES = ('【承托定位】仅用于屏幕挂靠场景；原图若是桌垫平放则保留平放，不虚构屏幕。'
         '以图1左右可见的屏幕外框顶边延长出同一承托线，不把屏幕画面内边、下沿、桌面或键盘当成上沿，也不移动显示器。'
         '承托点取图2肘部和横放前臂/衣袖的最低接触带。将图2作为整片调整缩放与平移，使接触带随屏幕透视压在外框顶边，'
         '不得用最低指尖、垂手、人物包围框底边或画布底边对齐。前后顺序必须是立牌薄边贴在屏幕前方，接触处有轻微压影。'
         '图2没有横放前臂时，使用实际承重的肘部；不能把手指或指尖当支点。'
         '只有图2本身有垂手时才保留它越过屏幕前方，图2没有垂手时禁止新增。横向尽量沿用旧立牌位置。'
         '不得为了贴合改变头肩肘腕、手臂长度、手指或原动作。')

CONTACT_RULES=('【局部替换顺序】先把图1旧立牌的完整异形轮廓视为待删除区域，包括所有手臂、垂手、手掌、手指、宠物爪子和透明边缘；'
 '同一次编辑中清除全部旧印刷，并在该局部补回其后的屏幕和边框。不能只换脸或上半身、留下旧手，不能把旧手接到图2肩膀或袖子。'
 '最终可见手臂和手只来自图2，数量、位置和遮挡与图2完全一致。'
 '图2没有垂手时禁止为了模仿图1额外画垂手；若先前描述笼统要求垂手，以本条和图2实际动作为准。'
 '延长图1左右可见的屏幕上沿作为承托边，不移动显示器。图2肘部、横放前臂/衣袖下缘与该边紧贴；以整体缩放平移适配，绝不以指尖或画布底边定位。'
 '旧手覆盖的屏幕允许恢复，保持场景不变不表示保留旧手。辅助线不印入成品。')


def analyze(path):
    with Image.open(path) as source:
        if 'A' not in source.getbands():
            return {'status': 'uncertain', 'reason': 'no_alpha'}
        alpha = source.getchannel('A')
        box = alpha.point(lambda v: 255 if v > 80 else 0).getbbox()
        if not box or alpha.getextrema()[0] == 255:
            return {'status': 'uncertain', 'reason': 'no_transparent_subject'}
        a = alpha.crop(box)
        a.thumbnail((640, 640))
        w, h = a.size
        pixels = a.load()
        points = []
        for x in range(w):
            for y in range(h - 1, -1, -1):
                if pixels[x, y] > 80:
                    points.append((x, y))
                    break
        if w < 32 or h < 32:
            return {'status': 'uncertain', 'reason': 'small_subject'}
        tolerance = max(2, h * .022)
        best = None
        # Vote for a broad near-horizontal lower silhouette. A hanging hand is
        # narrow and therefore cannot win the required bilateral span/coverage.
        for k in range(-10, 11):
            slope = k * .02
            bins = {}
            for x, y in points:
                if y < h * .45:
                    continue
                bucket = round((y - slope * x) / tolerance)
                bins[bucket] = bins.get(bucket, 0) + 1
            for bucket in sorted(bins, key=bins.get, reverse=True)[:3]:
                intercept = bucket * tolerance
                inliers = [(x, y) for x, y in points if abs(y - slope * x - intercept) <= tolerance]
                if len(inliers) < w * .42:
                    continue
                xs = [x for x, y in inliers]
                if min(xs) > w * .2 or max(xs) < w * .8:
                    continue
                left = sum(x < w * .4 for x in xs)
                right = sum(x > w * .6 for x in xs)
                if min(left, right) < w * .12:
                    continue
                center = slope * w / 2 + intercept
                if not h * .48 < center < h * 1.02:
                    continue
                if center>=h*.94 and box[3]>=source.height-1:
                    continue
                score = len(inliers) - abs(slope) * w * .12
                if best is None or score > best[0]:
                    best = (score, slope, intercept, inliers)
        if best is None:
            return {'status': 'uncertain', 'reason': 'no_broad_support_band'}
        _, slope, intercept, points = best
        # A no-hanging-hand pose may end at the forearm. Exclude the low dress
        # silhouette at the side and fingertips when refining this boundary.
        if slope*w/2+intercept>h*.92:
            central=[(x,y) for x,y in points if w*.32<=x<=w*.76 and y>h*.90]
            if len(central)<w*.30 or max(y for x,y in central)-min(y for x,y in central)>h*.08:
                return {'status':'uncertain','reason':'ambiguous_bottom_support'}
            points=central
        # Fit the actual boundary samples, rather than quantized vote buckets.
        mx = sum(x for x, y in points) / len(points)
        my = sum(y for x, y in points) / len(points)
        denom = sum((x - mx) ** 2 for x, y in points)
        slope = sum((x - mx) * (y - my) for x, y in points) / max(1, denom)
        intercept = my - slope * mx
        bw, bh = box[2] - box[0], box[3] - box[1]
        line = [[box[0] + x * bw / w, box[1] + (slope * x + intercept) * bh / h] for x in (min(x for x,y in points),max(x for x,y in points))]
        return {'status': 'estimated', 'version': VERSION, 'bbox': list(box),
                'line': line, 'coverage': round(len(points) / w, 3),
                'method': 'broad_lower_silhouette', 'anatomy_verified': False}


def prepare(task, folder, asset_path):
    """Only explicitly opted-in new plans; frozen requests retain identical inputs."""
    if task.get('placement_policy') != VERSION:
        return task['prompt'], []
    folder = Path(folder)
    manifest = folder / 'support-guide.json'
    if manifest.exists():
        record = json.loads(manifest.read_text('utf-8'))
        paths = [folder / p for p in record['files']]
        if any(not p.is_file() for p in paths):
            raise ValueError('承托线引导文件缺失，已保留原请求；请恢复文件后续取，未重新提交生图')
        if any(hashlib.sha256(p.read_bytes()).hexdigest()!=record['hashes'][p.name] for p in paths):
            raise ValueError('承托线引导文件已变化，不能修改已有请求，请恢复原文件')
        return record['prompt'], paths
    # Do not invent/modify references once ANY request fingerprint was saved.
    if any(folder.glob('channel*-submit.json')) or any(folder.glob('channel*-task.json')) or any(folder.glob('channel*-response.json')):
        raise ValueError('已有生成回执但缺少原定位引导，请核对原请求，不自动修改或重发')
    product = task.get('correction_product') or task['refs'][1]
    result = analyze(asset_path(product))
    scene = task.get('cleanup_source') or task.get('original_scene') or task['refs'][0]
    screen = task.get('scene_anchor_override')
    if screen:
        with Image.open(asset_path(scene)) as source:
            screen = scene_anchor.manual_record(screen.get('line'), source.size)
    else:
        scene_path = asset_path(scene)
        screen = scene_anchor_store.DEFAULT_STORE.lookup(scene_path)
        if not screen:
            screen = scene_anchor.analyze(scene_path, task.get('scene_mode', 'auto'))
            scene_anchor_store.DEFAULT_STORE.save(scene_path, screen, source=scene)
    files = []
    prompt = task['prompt']+'\n'+CONTACT_RULES
    base_number = len(task['refs']) + 1
    if result['status'] == 'estimated':
        with Image.open(asset_path(product)) as original:
            im = original.convert('RGBA')
            scale = min(1., 1100 / max(im.size))
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS)
        bg = Image.new('RGBA', im.size, '#34404c')
        bg.alpha_composite(im)
        draw = ImageDraw.Draw(bg)
        coords = [(round(x * scale), round(y * scale)) for x, y in result['line']]
        draw.line(coords, fill='#00e5e5', width=3)
        for x, y in coords:
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill='#00e5e5')
        filename = 'support-guide.png'
        bg.convert('RGB').save(folder / filename)
        files = [filename]
        number = base_number + len(files) - 1
        prompt += ('\n【定位辅助图】图' + str(number) + '仅为图2的承托线估计示意：青色区间标出横放前臂/衣袖下缘的接触带，'
                   '不是裁切线，也不是要印到立牌上的装饰。仅挂靠屏幕时，核对实际手臂下缘后贴合显示器上沿；原场景平放则忽略此线。'
                   '仅当图2原本在线下存在垂手时完整保留并落在屏幕前方；没有则不得新增，不能抬高手指来凑线。'
                   '此图不提供身份、背景、颜色或画风；最终仍以图2原始透明图稿为准。输出禁止青色线、圆点和辅助底色。')
    if screen['status'] in ('estimated', 'manual'):
        scene_file = 'scene-anchor-guide.jpg'
        scene_anchor.render_guide(asset_path(scene), screen, folder / scene_file)
        files.append(scene_file)
        number = base_number + len(files) - 1
        prompt += ('\n【场景上沿辅助图】图' + str(number) + '是图1场景定位示意。青色/粉色标记只标出原照片显示器外框真正的可见上沿，'
                   '不是要绘制的装饰、裁切线或发光边。保持显示器位置和透视不变，将该上沿延长到人物承托区域，'
                   '让图2肘部及横放前臂/衣袖下缘整片平行贴合这条边。辅助线不得出现在最终成品。')
    record = dict(result, prompt=prompt, files=files, scene_anchor=screen,
                  scene_asset=scene,
                  hashes={name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in files})
    temp = manifest.with_suffix('.writing')
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
    temp.replace(manifest)
    return prompt, [folder / name for name in files]
