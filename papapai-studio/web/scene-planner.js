/* One count function for estimates and confirmation. Never submits generation. */
function scenePlanCount(products,scenes,strategy='all'){
 return products&&scenes?(strategy==='rotate'?scenes:products*scenes):0;
}
let cleanupEstimate={key:'',data:null,busy:false,error:'',at:0};
let sceneAnchorPlan={key:'',data:null,busy:false,error:'',at:0};
let sceneAnchorOpen=false;
let sceneAnchorOverrides={};
try{sceneAnchorOverrides=JSON.parse(localStorage.getItem('papapai-scene-anchors-v1')||'{}')||{}}catch{sceneAnchorOverrides={}}
function sceneAnchorPlanKey(){return JSON.stringify([$('sceneMode')?.value||'auto',[...sceneIds]])}
function sceneAnchorPayload(){const out={};for(const id of sceneIds){const item=sceneAnchorOverrides[id];if(item?.line?.length===2)out[id]={line:item.line}}return out}
function sceneAnchorBlocking(){
 if(!sceneIds.size||$('sceneMode')?.value==='flat')return false;
 if(!sceneAnchorPlan.data)return true;
 return [...sceneIds].some(id=>!['estimated','manual'].includes(sceneAnchorRecord(id).status));
}
function requestSceneAnchorPlan(){
 const mode=$('sceneMode')?.value||'auto';if(!sceneIds.size||mode==='flat')return;
 const key=sceneAnchorPlanKey();if(sceneAnchorPlan.key===key&&(sceneAnchorPlan.busy||Date.now()-sceneAnchorPlan.at<10000)){renderSceneAnchorRows();return}
 sceneAnchorPlan={key,data:null,busy:true,error:'',at:Date.now()};
 api('/api/scene-anchor-plan',{scenes:[...sceneIds],scene_mode:mode}).then(data=>{
  if(sceneAnchorPlan.key!==key)return;sceneAnchorPlan={key,data,busy:false,error:'',at:Date.now()};renderSceneAnchorRows();estimates();
 }).catch(error=>{
  if(sceneAnchorPlan.key!==key)return;sceneAnchorPlan={key,data:null,busy:false,error:error.message,at:Date.now()};renderSceneAnchorRows();estimates();
 });
}
function sceneAnchorRecord(id){
 const override=sceneAnchorOverrides[id];
 if(override?.line?.length===2)return {status:'manual',line:override.line};
 return sceneAnchorPlan.data?.scenes?.find(x=>x.scene===id)?.anchor||{status:sceneAnchorPlan.busy?'checking':'uncertain'};
}
function renderSceneAnchorRows(){
 const box=$('sceneAnchorRows'),summary=$('sceneAnchorSummary');if(!box)return;
 const ids=[...sceneIds].slice(0,8);
 if(!ids.length){box.innerHTML='<p class="muted">请先选择场景。</p>';if(summary)summary.textContent='';return}
 if($('sceneMode')?.value==='flat'){box.innerHTML='<p class="muted">平放场景不需要屏幕定位。</p>';if(summary)summary.textContent='平放模式';return}
 const records=ids.map(id=>({id,a:state.assets.find(x=>x.id===id),r:sceneAnchorRecord(id)})).filter(x=>x.a);
 const good=records.filter(x=>['estimated','manual'].includes(x.r.status)).length;
 if(summary)summary.textContent=sceneAnchorPlan.busy?'识别中…':sceneAnchorPlan.error?'检查失败':`${good} / ${records.length} 已定位`;
 box.innerHTML=records.map(x=>{
  const label=x.r.status==='manual'?'全局手动锚点':x.r.status==='estimated'?`${x.r.cached?'全局锚点':'自动识别'} ${Math.round((x.r.confidence||0)*100)}%`:x.r.status==='checking'?'识别中':'需手动定位';
  return `<div class="scp-anchor-row"><img src="${esc(x.a.url)}" alt=""><div><b>${esc(x.a.name)}</b><small class="${['estimated','manual'].includes(x.r.status)?'ok':'warn'}">${label}</small></div><button type="button" class="ghost" data-anchor-edit="${x.id}">调整屏幕线</button></div>`
 }).join('')+(sceneIds.size>8?'<p class="muted">仅展示前8个场景。</p>':'');
 box.querySelectorAll('[data-anchor-edit]').forEach(button=>button.onclick=()=>openAnchorEditor(button.dataset.anchorEdit));
}
let anchorEditor={scene:null,line:null,auto:null,drag:null};
const anchorDialog=document.createElement('dialog');
const anchorEl=id=>document.getElementById(id);
anchorDialog.id='sceneAnchorDialog';
anchorDialog.className='scp-anchor-dialog';
anchorDialog.innerHTML='<div class="modalbar"><b id="sceneAnchorTitle">校正屏幕定位</b><button type="button" class="ghost" data-anchor-close>关闭</button></div><div class="scp-anchor-dialog-body"><p class="muted">拖动粉色端点，让线贴住显示器外框真正的上沿。保存后本场景只用于辅助定位，不会画进成品。</p><div id="anchorFrame"><img id="anchorImage" alt="场景屏幕定位"><svg id="anchorSvg" aria-label="拖动屏幕定位线"><line></line><circle data-anchor-handle="0"></circle><circle data-anchor-handle="1"></circle></svg></div><div class="actions"><button type="button" class="ghost" id="anchorAuto">使用自动识别</button><button type="button" class="primary" id="anchorSave">保存屏幕线</button></div></div>';
document.body.append(anchorDialog);
function anchorSvgPoint(event){const svg=$('anchorSvg'),point=svg.createSVGPoint();point.x=event.clientX;point.y=event.clientY;return point.matrixTransform(svg.getScreenCTM().inverse())}
function drawAnchorEditor(){
 const line=anchorEditor.line;if(!line)return;
 const svg=$('anchorSvg');svg.setAttribute('viewBox',`0 0 ${$('anchorImage').naturalWidth} ${$('anchorImage').naturalHeight}`);
 const el=svg.querySelector('line');el.setAttribute('x1',line[0][0]);el.setAttribute('y1',line[0][1]);el.setAttribute('x2',line[1][0]);el.setAttribute('y2',line[1][1]);
 svg.querySelectorAll('circle').forEach((circle,index)=>{circle.setAttribute('cx',line[index][0]);circle.setAttribute('cy',line[index][1]);circle.setAttribute('r',Math.max(14,Math.min($('anchorImage').naturalWidth,$('anchorImage').naturalHeight)*.016))});
}
function openAnchorEditor(id){
 const asset=state.assets.find(x=>x.id===id),record=sceneAnchorRecord(id);if(!asset)return;
 anchorEditor={scene:id,line:null,auto:record.line?record.line.map(x=>[Number(x[0]),Number(x[1])]):null,drag:null};
 $('sceneAnchorTitle').textContent='屏幕定位 · '+asset.name;$('anchorImage').onload=()=>{
  const width=$('anchorImage').naturalWidth,height=$('anchorImage').naturalHeight;
  anchorEditor.line=(anchorEditor.auto||[[width*.22,height*.58],[width*.78,height*.58]]).map(x=>[Number(x[0]),Number(x[1])]);drawAnchorEditor()
 };$('anchorImage').src=asset.url;anchorDialog.showModal();
}
function saveAnchorOverrides(){try{localStorage.setItem('papapai-scene-anchors-v1',JSON.stringify(sceneAnchorOverrides))}catch{}}
anchorEl('anchorSvg').addEventListener('pointerdown',event=>{
 const point=anchorSvgPoint(event),width=anchorEl('anchorImage').naturalWidth,height=anchorEl('anchorImage').naturalHeight,radius=Math.max(45,Math.min(width,height)*.055);
 let best=null;anchorEditor.line.forEach((p,index)=>{const d=Math.hypot(point.x-p[0],point.y-p[1]);if(best===null||d<best.d)best={index,d}});
 if(best&&best.d<=radius){anchorEditor.drag=best.index;try{anchorEl('anchorSvg').setPointerCapture(event.pointerId)}catch{}event.preventDefault()}
});
anchorEl('anchorSvg').addEventListener('pointermove',event=>{
 if(anchorEditor.drag===null)return;const point=anchorSvgPoint(event),width=anchorEl('anchorImage').naturalWidth,height=anchorEl('anchorImage').naturalHeight;
 anchorEditor.line[anchorEditor.drag]=[Math.max(0,Math.min(width,point.x)),Math.max(0,Math.min(height,point.y))];drawAnchorEditor();
});
anchorEl('anchorSvg').addEventListener('pointerup',event=>{anchorEditor.drag=null;try{anchorEl('anchorSvg').releasePointerCapture(event.pointerId)}catch{}});
anchorEl('anchorAuto').onclick=()=>{if(anchorEditor.auto)anchorEditor.line=anchorEditor.auto.map(x=>[Number(x[0]),Number(x[1])]);drawAnchorEditor()};
anchorEl('anchorSave').onclick=()=>withButton(anchorEl('anchorSave'),async()=>{
 let line=anchorEditor.line.map(x=>[Number(x[0].toFixed(2)),Number(x[1].toFixed(2))]);if(line[0][0]>line[1][0])line.reverse();
 const saved=await api('/api/scene-anchor-save',{asset:anchorEditor.scene,line});
 sceneAnchorOverrides[anchorEditor.scene]={line};saveAnchorOverrides();
 const item=sceneAnchorPlan.data?.scenes?.find(x=>x.scene===anchorEditor.scene);if(item){item.anchor=saved;item.cached=true}
 anchorDialog.close();renderSceneAnchorRows();notice('已保存到全局场景锚点库。');
});
document.addEventListener('click',event=>{
 const close=event.target.closest('[data-anchor-close]');if(close)anchorDialog.close();
});
document.addEventListener('toggle',event=>{if(event.target.matches?.('.scp-anchor'))sceneAnchorOpen=event.target.open},true);
function cleanupEstimateKey(){return JSON.stringify([$('sceneMode')?.value||'auto',[...sceneIds]])}
function cleanupCost(fusion,sample=false){
 const enabled=!!state.health?.sceneCleanupEnabled,match=cleanupEstimate.key===cleanupEstimateKey(),data=match?cleanupEstimate.data:null;
 const clean=enabled?(data?(sample?data.first_new_calls:data.new_calls):Math.min(sceneIds.size,sample?1:sceneIds.size)):0;
 return {clean,total:fusion+clean,enabled,ready:!enabled||!!data,error:match?cleanupEstimate.error:'',data};
}
function requestCleanupEstimate(){
 if(!state.health?.sceneCleanupEnabled||!sceneIds.size)return;
 const key=cleanupEstimateKey();if(cleanupEstimate.key===key&&(cleanupEstimate.busy||Date.now()-cleanupEstimate.at<10000))return;
 cleanupEstimate={key,data:null,busy:true,error:'',at:Date.now()};
 api('/api/cleanup-plan',{scenes:[...sceneIds],scene_mode:$('sceneMode').value}).then(data=>{
  if(cleanupEstimate.key!==key)return;cleanupEstimate={key,data,busy:false,error:'',at:Date.now()};estimates();
 }).catch(error=>{if(cleanupEstimate.key!==key)return;cleanupEstimate={key,data:null,busy:false,error:error.message,at:Date.now()};estimates()});
}
function scenePlanConfirmation(){
 const products=[...productIds].map(id=>state.assets.find(a=>a.id===id)).filter(Boolean);
 const scenes=[...sceneIds].map(id=>state.assets.find(a=>a.id===id)).filter(Boolean);
 const all=$('strategy').value!=='rotate',n=scenePlanCount(products.length,scenes.length,all?'all':'rotate');
 const h=state.health||{},d=state.dispatch||{},local=state.postprocess||{},cost=cleanupCost(n);
 const channels=['4','5'].map(c=>{const cap=h.channelLimits?.[c]||1,active=d.channel_active?.[c]||0,cooling=d.channel_health?.[c]?.paused_seconds||0;return '<div class="scp-channel"><b>通道 '+c+'</b><small>banana-2.1</small><div>'+Array.from({length:cap},(_,i)=>'<span class="'+(i<active?'busy':'idle')+'">'+(i<active?'生成中':'空闲')+'</span>').join('')+'</div><small>'+(cooling?'冷却 '+cooling+' 秒':'已占用 '+active+' / '+cap+' 个生成位')+'</small></div>'}).join('');
 const visibleProducts=products.slice(0,6),visibleScenes=scenes.slice(0,8);
 const rows=visibleProducts.map((p,i)=>'<tr><th><img src="'+esc(p.url)+'" alt=""><span title="'+esc(p.name)+'">'+esc(p.name)+'</span></th>'+visibleScenes.map((s,k)=>{const selected=all||k%products.length===i;return '<td class="'+(selected?'included':'excluded')+'">'+(selected?'✓ 将生成':'—')+'</td>'}).join('')+'</tr>').join('');
 const matrix=products.length&&scenes.length?'<div class="scp-table"><table><thead><tr><th>立牌 / 场景</th>'+visibleScenes.map(s=>'<th title="'+esc(s.name)+'">'+esc(s.name)+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table></div>':'<p class="muted">请先选择立牌和场景。</p>';
 const detail=all?'每张立牌各生成 '+scenes.length+' 张，不遗漏任何组合。':'每个场景只生成一张，立牌轮流使用，共 '+n+' 张。';
 const cleanState=state.cleanup||{};
 const preparation=cost.enabled?'<section class="scp-cleanup"><h3>先准备干净场景 · 通道3</h3><div class="scp-clean-grid"><div><b>gpt-image-2.6 · 只清背景</b><p>去除旧人物、垂手、亚克力边缘和阴影，不传入新人物。</p><strong>'+(cost.error?esc(cost.error):!cost.ready?'正在检查清理缓存…':cost.clean+' 次首次清理 · '+(cost.data?.cached||0)+' 个场景缓存可复用')+'</strong></div><div><b>清好一个场景，即可融合</b><p>同一场景只清一次，所有立牌共同复用；融合只传干净背景。</p><small>清理中 '+(cleanState.active||0)+' 个 · 等待 '+(cleanState.waiting||0)+' 个'+(cost.data?.resume?' · '+cost.data.resume+' 个场景待续取（不重发）':'')+'</small></div></div></section>':'';
 const anchorSection=($('sceneMode').value!=='flat')?'<details class="scp-anchor" '+(sceneAnchorOpen?'open':'')+'><summary>高级：校正屏幕定位 <span id="sceneAnchorSummary">识别中…</span></summary><div id="sceneAnchorRows"><p class="muted">正在检查显示器上沿。</p></div></details>':'';
 const storage=h.storage;const required=storage?Math.max(storage.required_bytes,256*1024**2+n*64*1024**2):0;const storageText=storage&&storage.free_bytes<required?'<div class="scp-storage">存储空间不足：'+esc(storage.drive)+' 剩余 '+(storage.free_bytes/1024**3).toFixed(2)+'GB，至少需预留 '+(required/1024**3).toFixed(1)+'GB；整理后才能开始，已有回执保留。</div>':'';
 setTimeout(requestSceneAnchorPlan,0);
 return '<h2>准备制作场景图</h2><div class="scp-top"><section><h3>1. 确认生成范围</h3><div class="scp-switch"><button type="button" data-scene-strategy="all" class="'+(all?'active':'')+'">每张立牌套全部场景</button><button type="button" data-scene-strategy="rotate" class="'+(!all?'active':'')+'">每个场景只出一张</button></div><div class="scp-formula">'+products.length+' 张立牌 '+(all?'×':'·')+' '+scenes.length+' 个场景 <b>＝ '+n+' 张</b></div><p class="muted">'+detail+'</p></section><section><h3>人物融合 · 双通道自动分配</h3><div class="scp-channels">'+channels+'</div><p class="muted">谁先空闲，谁领取下一张；最多3张同时融合。</p><small>本地处理：'+(local.active||0)+' 张处理中 · '+(local.waiting||0)+' 张等待（最多3张等待）</small></section></div>'+preparation+anchorSection+'<h3 class="scp-list-title">本批生成清单 <small>'+n+' 个组合</small></h3>'+matrix+((products.length>6||scenes.length>8)?'<p class="muted">仅展示前6张立牌、前8个场景；上方数量包含全部选择。</p>':'')+'<div class="scp-total" id="scenePlanTotal">'+n+' 张成品 · 预计 '+cost.total+' 次生图</div><p class="muted" id="scenePlanBreakdown">'+(cost.enabled?'通道3清理 '+cost.clean+' 次 ＋ 通道4/5融合 '+n+' 次；清理背景可复用。':'通道4/5直接融合 '+n+' 次；不进行整图预清理。')+'</p>'+storageText+'<p class="muted">系统自动建立屏幕锚点；识别不准时可展开高级校正。保持原人物动作和手指结构，前臂承托线贴合屏幕上沿。结果仍需逐张验收。</p>';
}
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-scene-strategy]');if(!button)return;
 $('strategy').value=button.dataset.sceneStrategy;estimates();persistSoon();
});
