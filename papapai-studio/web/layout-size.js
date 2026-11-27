/* Free original-standee size check for the correct_layout repair flow. */
(()=>{
const problem=$('smProblem'),button=$('smFix'),extra=$('smExtra'),hint=$('smLayoutHint');
if(!problem||!button||!hint||!problem.closest('dialog'))return;
const dialog=problem.closest('dialog');
const originalClick=button.onclick;
hint.textContent='先检查原场景旧立牌大小，再计算新立牌应缩放到多大。检测免费且会缓存；尺寸确定后才提交1次生图。';
let checked=null,checking=false,manualBox=null,manualItem=null,sceneUrl='';

const card=document.createElement('section');card.id='smLayoutSizeCard';card.hidden=true;
card.innerHTML='<div class="sm-size-head"><b>已检查原立牌尺寸</b><span class="sm-size-state" id="smSizeState">检查完成</span></div><div class="sm-size-metrics"><div class="sm-size-metric"><small>原图立牌宽</small><strong id="smOldWidth">—</strong></div><div class="sm-size-metric"><small>原图立牌高</small><strong id="smOldHeight">—</strong></div><div class="sm-size-metric large"><small>当前成品宽</small><strong id="smCurrentWidth">—</strong></div></div><div class="sm-size-recommend"><span id="smScaleRecommend">等待尺寸检测</span><button type="button" class="sm-size-view" id="smViewGuide">查看轮廓</button></div><figure class="sm-size-guide" id="smSizeGuide"><img id="smSizeGuideImage" alt="原立牌尺寸与新立牌轮廓"><figcaption>红色为原立牌范围，青色为新立牌适配轮廓，粉色为屏幕承托线。</figcaption></figure><p class="sm-size-actions" id="smSizeMeta"><span id="smSizeConfidence"></span><span><button type="button" id="smRecheck">重新检测</button><button type="button" id="smManualBox">手动框选</button></span></p>';
hint.after(card);
const busy=document.createElement('p');busy.id='smLayoutBusy';busy.hidden=true;card.before(busy);

function item(){const x=gv.viewer[gv.at];if(!x)throw Error('当前成品已关闭，请重新打开');return x}
function resetCheck(){checked=null;manualBox=null;manualItem=null;sceneUrl='';card.hidden=true;busy.hidden=true;button.textContent=problem.value==='correct_layout'?'检查原立牌尺寸 · 免费':'开始修复 · 1次生图'}
function renderCheck(r){
 checked=r;sceneUrl=r.scene_url||sceneUrl||'';
 $('smOldWidth').textContent=r.old?r.old.width_pct.toFixed(1)+'%':'—';
 $('smOldHeight').textContent=r.old?r.old.height_pct.toFixed(1)+'%':'—';
 $('smCurrentWidth').textContent=r.current?.status==='estimated'?r.current.width_pct.toFixed(1)+'%':'未测出';
 const confidence=Number.isFinite(Number(r.confidence))?Number(r.confidence).toFixed(2):'—';$('smSizeConfidence').textContent='检测置信度 '+confidence;
 const scale=r.recommended_relative_scale?Math.round(r.recommended_relative_scale*1000)/10:null;
 $('smScaleRecommend').innerHTML=scale?`建议整体缩放到当前成品的 <strong>${scale}%</strong>`:`新立牌目标宽约 <strong>${(r.target_width_pct||0).toFixed(1)}%</strong>`;
 $('smSizeState').textContent=r.status==='manual'?'手动尺寸':'检查完成';$('smSizeState').classList.toggle('manual',r.status==='manual');
 if(r.guide_url){$('smSizeGuideImage').src=r.guide_url;$('smSizeGuide').style.display='block'}else{$('smSizeGuide').style.display='none'}
 card.hidden=false;button.textContent='按原尺寸校正 · 1次生图';
}
function showNeedsManual(r){
 checked=null;sceneUrl=r.scene_url||'';card.hidden=false;$('smSizeState').textContent='需要手动框选';$('smSizeState').classList.add('manual');$('smOldWidth').textContent='—';$('smOldHeight').textContent='—';$('smCurrentWidth').textContent='—';$('smScaleRecommend').textContent='自动检测未通过，请手动框选原立牌范围';$('smSizeConfidence').textContent=r.error||'检测失败';$('smSizeGuide').style.display='none';button.textContent='请先手动框选尺寸';
}
async function runCheck(manual_bbox=null){
 const x=item();const before=button.textContent;checking=true;button.disabled=true;button.textContent=manual_bbox?'正在使用手动尺寸…':'正在检查原立牌尺寸…';busy.hidden=false;busy.textContent=manual_bbox?'正在生成尺寸记录和轮廓引导图…':'首次检测可能需要数分钟；同一场景后续直接复用缓存。';
 try{
  const r=await api('/api/layout-check',{job:x.j.id,index:x.i,manual_bbox});
  if(r.status==='needs_manual'){showNeedsManual(r);notice('原立牌自动检测未通过，请手动框选尺寸。',true);return false}
  renderCheck(r);notice('尺寸检查完成：原立牌宽 '+r.old.width_pct.toFixed(1)+'%，高 '+r.old.height_pct.toFixed(1)+'%。');return true;
 }catch(e){button.textContent=before;throw Error(e.message||'尺寸检查失败')}
 finally{checking=false;button.disabled=false;busy.hidden=true;if(!checked&&!sceneUrl)button.textContent='检查原立牌尺寸 · 免费'}
}
async function submitRepair(){
 const x=item();const body={mode:'correct_layout',job:x.j.id,index:x.i,channel:['4','5'].includes(x.t.channel)?x.t.channel:$('imageChannel').value,extra:extra.value,layout_check_id:checked.check_id};
 const p=await api('/api/plan',body);await api('/api/jobs',{...body,nonce:crypto.randomUUID()});dialog.close();$('gLight').close();await refresh();tab('jobs');notice('已按原立牌尺寸提交校正：'+p.count+' 张、'+p.calls+' 次生图。');
}
button.onclick=event=>{
 if(problem.value!=='correct_layout'){return originalClick?.call(button,event)}
 if(!state.health?.layoutSizeCheck){notice('尺寸检查服务尚未加载，请刷新工作台。',true);return}
 withButton(button,async()=>{if(checked){await submitRepair();return}const ok=await runCheck();if(!ok)notice('请点击“手动框选”，框出原场景中的旧立牌。',true)});
};
problem.addEventListener('change',()=>{resetCheck();hint.hidden=problem.value!=='correct_layout';button.textContent=problem.value==='correct_layout'?'检查原立牌尺寸 · 免费':'开始修复 · 1次生图'});
$('smRepair')?.addEventListener('click',()=>setTimeout(resetCheck,0));
$('smCancel')?.addEventListener('click',resetCheck);
$('smViewGuide').onclick=()=>{const fig=$('smSizeGuide');fig.style.display=fig.style.display==='block'?'none':'block'};
$('smRecheck').onclick=()=>withButton(button,async()=>{resetCheck();hint.hidden=false;await runCheck();});

const manual=document.createElement('dialog');manual.id='smLayoutManual';manual.innerHTML='<div class="sm-manual-head"><b>手动框选原立牌</b><button class="ghost" id="smManualCancel">关闭</button></div><div class="sm-manual-body"><p>拖出一个矩形，完整包住原场景中的旧趴趴立牌，包括透明外轮廓。尺寸检查免费，不会触发生图。</p><div class="sm-crop"><img id="smManualImage" alt="原场景"><canvas id="smManualCanvas"></canvas></div><p class="sm-manual-status" id="smManualStatus">请拖动框选</p><div class="sm-manual-actions"><button class="ghost" id="smManualReset">重新框选</button><button class="primary" id="smManualSave">使用这个范围</button></div></div>';document.body.append(manual);
const image=$('smManualImage'),canvas=$('smManualCanvas'),ctx=canvas.getContext('2d');let dragStart=null;
function drawManual(){
 if(!image.naturalWidth||!image.naturalHeight)return;canvas.width=image.naturalWidth;canvas.height=image.naturalHeight;canvas.style.width=image.clientWidth+'px';canvas.style.height=image.clientHeight+'px';canvas.style.top=(image.offsetTop||0)+'px';ctx.clearRect(0,0,canvas.width,canvas.height);if(!manualBox)return;const x=manualBox[0]*canvas.width,y=manualBox[1]*canvas.height,w=manualBox[2]*canvas.width,h=manualBox[3]*canvas.height;ctx.fillStyle='rgba(231,109,77,.18)';ctx.fillRect(x,y,w,h);ctx.strokeStyle='#d55f3f';ctx.lineWidth=Math.max(3,canvas.width/320);ctx.strokeRect(x,y,w,h)}
function point(e){const r=canvas.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))]}
canvas.addEventListener('pointerdown',e=>{canvas.setPointerCapture(e.pointerId);dragStart=point(e);manualBox=null;drawManual()});
canvas.addEventListener('pointermove',e=>{if(!dragStart)return;const p=point(e);manualBox=[Math.min(dragStart[0],p[0]),Math.min(dragStart[1],p[1]),Math.abs(p[0]-dragStart[0]),Math.abs(p[1]-dragStart[1])];drawManual()});
canvas.addEventListener('pointerup',()=>{dragStart=null;if(manualBox&&manualBox[2]>.03&&manualBox[3]>.03)$('smManualStatus').textContent='已框选，确认后会重新生成尺寸记录';else{manualBox=null;$('smManualStatus').textContent='框选范围太小，请重新拖动';drawManual()}});
image.onload=()=>{manualBox=manualItem?.manual_bbox||null;drawManual()};window.addEventListener('resize',()=>{if(manual.open)drawManual()});
function openManual(){const x=item();manualItem={job:x.j.id,index:x.i};manualBox=null;sceneUrl=sceneUrl||x.t.original_scene&&state.assets.find(a=>a.id===x.t.original_scene)?.url||'';if(!sceneUrl){notice('原场景地址不可用，请先重新检测尺寸。',true);return}$('smManualStatus').textContent='请拖动框选';image.src=sceneUrl;manual.showModal();setTimeout(drawManual,50)}
$('smManualBox').onclick=openManual;$('smManualCancel').onclick=()=>manual.close();$('smManualReset').onclick=()=>{manualBox=null;$('smManualStatus').textContent='请拖动框选';drawManual()};
$('smManualSave').onclick=()=>withButton($('smManualSave'),async()=>{if(!manualBox||manualBox[2]<.03||manualBox[3]<.03)throw Error('请先框选完整立牌范围');const x=manualItem;const ok=await runCheck(manualBox);if(ok){manual.close();notice('已使用手动范围完成尺寸检查。')}});
})();