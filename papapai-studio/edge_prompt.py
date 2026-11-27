"""Shared prompt contracts for human expression, hair ends, and clean cutout edges."""

EXPRESSION_RULES = (
    "【人物表情硬约束】在保持原人物身份、脸型、五官、妆容和头部倾斜关系的前提下，脸部正面朝向镜头，双眼直视镜头。"
    "表情自然放松，眉毛舒展，嘴角轻微上扬，呈现温和、亲切、克制的浅微笑。"
    "不得面无表情、僵硬盯视、侧眼、闭眼、夸张大笑、嘟嘴、吐舌、眯眼卖萌或五官失真。"
)

HAIR_END_RULES = (
    "【发梢处理硬约束】头发保持自然成束和真实发丝质感，外轮廓整体整齐收拢，发束方向连续。"
    "发梢不得生成白边、灰白边、白色毛边、白雾、亮色轮廓或塑料硬边。"
    "不生成大量飞散、毛躁、分叉或孤立细碎发梢，也不生成悬浮断发；头发末端自然闭合，保留发束厚度，避免头盔状发块。"
)

PORTRAIT_QUALITY_RULES = EXPRESSION_RULES + HAIR_END_RULES

TRANSPARENT_EDGE_RULES = (
    "【透明边缘硬约束】生成背景使用均匀中性中灰，约RGB 150–175，明度约60%，禁止纯白、高亮浅灰或局部发光背景。"
    "发梢、鬓角、耳侧、下颌、脖颈、领口、手腕和手指外轮廓必须使用人物真实颜色自然收边，不得描白边、灰白边或亮色轮廓，不得使用白色抗锯齿、白色毛边、灰色雾边、光晕或颜料堆积。"
    "发丝只保留成束、清晰、有来源的真实发丝，确有镂空时才透出中性灰背景；不得为了表现发丝而制造细碎游离发梢。"
    "手脸相接处只保留真实遮挡，不生成白色分隔线或白色缝隙。"
    "手指之间必须结构清楚，指缝透出中性灰背景，不能出现白色填充块、灰白色粘连、蹼状连接或亮边。"
    "白色衣服、白色花瓣、浅色配饰和指甲属于人物本体，必须保留原有颜色和纹理，但不得向轮廓外延伸成白边。"
    "输出前放大检查发梢、鬓角、手脸遮挡和每个指缝；发现白边、灰边、白块、粘连或杂乱碎发时先修正再输出。"
)

STANDEE_QUALITY_RULES = PORTRAIT_QUALITY_RULES + TRANSPARENT_EDGE_RULES


def append_edge_rules(prompt: str) -> str:
    prompt = prompt.rstrip()
    return prompt + ("\n" if prompt else "") + TRANSPARENT_EDGE_RULES


def append_standee_rules(prompt: str) -> str:
    prompt = prompt.rstrip()
    return prompt + ("\n" if prompt else "") + STANDEE_QUALITY_RULES
