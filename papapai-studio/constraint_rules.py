"""Mode-specific consistency wording. This is a prompt, not an output verifier."""
from pathlib import Path
RULES=(Path(__file__).parent/'prompts/lock-requirements.txt').read_text('utf-8').strip()
MODES={'rebuild','scenes','poses','correct_hands','correct_identity','correct_material','correct_layout'}
CONTEXTS={
 'rebuild':(
  '【参考分工】图1是人物身份、原始动作、可见手指、遮挡和光影的唯一依据。本任务只分离背景并高清重构，'
  '不得套用姿势库、改变站姿或趴姿、虚构屏幕和承托物。图1已经裁掉的身体保持不相补。'),
 'poses':(
  '【参考分工】图1只提供人物身份、面貌、服装、发型和真实摄影质感。最终姿势必须执行任务列明的目标趴趴动作，'
  '不能把图1原站姿或旧场景动作当作目标姿势。只生成任务人物，不画屏幕、桌子、旧立牌或承托边；'
  '手臂结构按目标动作重新构造，所有可见手指都必须符合目标动作的遮挡。'),
 'scenes':(
  '【参考分工】图1是场景、机位、真实屏幕上沿、环境光和旧立牌位置的依据；图2是唯一人物、动作、服装、手指数与遮挡依据。'
  '图1旧立牌中的脸、头发、衣服、手臂、垂手、手指、宠物爪子、透明切边和接触阴影全部属于待替换印刷，'
  '任何旧肢体都不能进入成品。完成条件始终是新立牌的全部可见肢体均来自图2，且双手数量与图2一致。'
  '人物印刷内部保持不透明白墨，亚克力透明与反光只在外轮廓切边。'),
 'correct':(
  '【参考分工】图1是当前场景成品，图2是人物动作母版，身份母版如有则只辅助面貌。只修正任务指定问题；'
  '人物双手和手指以图2为唯一结构依据，场景机位和显示器上沿以图1中正确的背景部分为依据。'
  '不要锁住图1当前错误，也不要改变其他正确特征。'),
}
def context(mode):
 if mode=='scenes':return CONTEXTS['scenes']
 if mode in CONTEXTS:return CONTEXTS[mode]
 return CONTEXTS['correct'] if mode.startswith('correct_') else ''
def apply(mode,prompt):
 if mode not in MODES:return prompt
 if '【人物锁定】' in prompt and '【检查要求】' in prompt:return prompt
 return prompt+'\n'+context(mode)+'\n'+RULES
