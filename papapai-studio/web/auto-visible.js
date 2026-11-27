(()=>{
const bar=document.createElement('section');bar.id='autoVisibleBar';bar.style.cssText='margin:4px 0 22px;padding:15px 19px;background:#fff6ee;border:1px solid #edc8b5;border-radius:11px;display:flex;align-items:center;justify-content:space-between;gap:16px';bar.innerHTML='<div><b>生成后自动清理可见AI标识</b><div class="muted" id="autoVisibleHint" style="font-size:12px;margin-top:5px"></div></div><label style="display:flex;align-items:center;gap:8px;white-space:nowrap"><input type="checkbox" id="autoVisibleToggle" style="accent-color:#e76d4d;width:18px;height:18px">自动处理</label>';document.querySelector('main>header').after(bar);
const toggle=$('autoVisibleToggle');toggle.checked=localStorage.getItem('papapai-auto-visible-clean')!=='off';
function sync(){bar.style.display=currentTab==='jobs'?'none':'flex';$('autoVisibleHint').textContent=toggle.checked?'已开启 · 新图生成后自动处理，原始生成图保留':'已关闭 · 新图保留生成结果，不自动清理';}
toggle.onchange=()=>{localStorage.setItem('papapai-auto-visible-clean',toggle.checked?'on':'off');sync();notice('仅影响接下来提交的新任务，已有任务保持原设置。')};
const previousApi=api;api=async function(path,body){if(body&&(path==='/api/plan'||path==='/api/jobs'))body={...body,auto_visible_clean:toggle.checked};return previousApi(path,body)};
const previousTab=tab;tab=function(...args){const r=previousTab.apply(this,args);sync();return r};sync();
})();