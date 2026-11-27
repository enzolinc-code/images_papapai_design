"""Workspace-wide model policy. Historical receipts are never moved to a new route."""
MODEL='banana-2.1'
CHANNELS=('4','5')
POLICY='all-banana-2.1-v1'

def enabled(cfg):return bool(cfg.get('banana_only'))

def preferred(value):return str(value) if str(value) in CHANNELS else '4'

def compatible(task):
    return task.get('channel') in CHANNELS and task.get('model')==MODEL and task.get('generation_policy') not in ('innovation-image26-v1','innovation-image26-v2')

def apply(tasks,cfg,model,key):
    routes=[{'channel':c,'model':MODEL} for c in CHANNELS if model(c)==MODEL and key(c) and (c!='5' or cfg.get('channel5_auto_enabled',True))]
    for task in tasks:
        if task.get('kind')=='local' or (task.get('kind')=='fidelity' and not task.get('automatic')):continue
        if not routes:raise ValueError('没有可用的banana-2.1通道，请检查通道4/5配置')
        ordered=sorted(routes,key=lambda r:r['channel']!=preferred(task.get('channel')))
        task.update(channel=ordered[0]['channel'],model=MODEL,generation_policy=POLICY,
                    dispatch_routes=[dict(r) for r in ordered],dispatch_policy='smart-trial-v1',dispatch_assigned=False)
    return tasks

def require(task):
    if not compatible(task):raise ValueError('通道3及其他旧模型已停用；原记录和回执保留，请新建通道4/5的banana-2.1任务')

def resume_prepare(task,folder,cfg,model,key):
    """Only re-route proven unsubmitted tasks; never re-generate an uncertain bill."""
    import task_recovery
    if not task_recovery.resumable(task,folder):return False
    if task.get('kind')=='local':return True
    if task_recovery.valid_raw(folder):
        task['resume_local_only']=True
        return True
    if compatible(task):return True
    if any(folder.glob('channel*')) or task.get('status') not in ('pending','cancelled'):return False
    if task.get('generation_policy') in ('innovation-image26-v1','innovation-image26-v2') and str(task.get('channel'))=='3' and task.get('model')=='gpt-image-2.6':
        task.update(dispatch_routes=[{'channel':'3','model':'gpt-image-2.6'}],dispatch_policy='innovation-channel3-fixed',dispatch_assigned=False)
        return True
    task['previous_route']={k:task.get(k) for k in ('channel','model','generation_policy')}
    apply([task],cfg,model,key)
    return True
