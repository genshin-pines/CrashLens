"use strict";
// Streamlit v1 zero-build bridge. Only the embedding window may change the UI.
const root = document.getElementById("root");
let model, playing = false, timer = 0, pending = false, queued = null, tab = "证据";
let expandedVehicle = "";
const send = (type, rest = {}) => parent.postMessage({isStreamlitMessage:true,type,...rest}, "*");
const safe = x => String(x ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const seconds = (n, digits=2) => Number.isFinite(n) ? n.toFixed(digits) : "—";
const tc = n => {
  if (!Number.isFinite(n)) return "—";
  const ms = Math.round(Math.abs(n)*1000);
  return (n < 0 ? "−":"") + [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(x=>String(x).padStart(2,"0")).join(":") + "." + String(ms%1000).padStart(3,"0");
};
const src = p => Number.isInteger(p) ? "F"+String(p).padStart(4,"0") : "—";
const name = c => model.names[c] || c || "—";
const cmd = (action, value={}, stop=true) => {
  if (stop) stopPlay();
  if (!model) return;
  if (pending) { if (stop) queued = [action,value,stop]; return; }
  pending = true;
  send("streamlit:setComponentValue",{dataType:"json",value:{action,...value,seq:model.seq+1}});
};
const progress = i => i / Math.max(1, model.frames-1) * 100;
const step = (n, stop=true) => {
  if (!model) return;
  if (!model.independent) cmd("seek",{index:Math.max(0,Math.min(model.frames-1,model.tick+n))},stop);
  else {
    const k = model.camera, p = model.panels[k];
    if (p) cmd("seek", {camera:k,index:Math.max(0,Math.min(p.count-1,p.index+n))},stop);
  }
};
function stopPlay() { playing=false; clearTimeout(timer); const b = root.querySelector("[data-play]"); if(b) { b.textContent="▶"; b.setAttribute("aria-label","播放"); } }
function schedule() {
  clearTimeout(timer);
  const hasNext = model.independent ? (model.panels[model.camera]?.index+1 < model.panels[model.camera]?.count) : model.tick+1 < model.frames;
  if (playing && hasNext) {
    const delay = model.independent ? 125 : Math.max(60, Math.min(1200, (model.times[model.tick+1]-model.time)*1000));
    timer = setTimeout(()=>step(1,false), delay);
  } else stopPlay();
}
function monitor(c,big) {
  const p=model.panels[c];
  if (!p) return "";
  const image = typeof p.image === "string" && /^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(p.image);
  return `<section data-dock-camera="${safe(c)}" class="monitor ${big?"big":""}" aria-label="${safe(name(c))}">
    <div class="head" data-drag-kind="camera" data-drag-id="${safe(c)}" title="拖动标题交换镜头位置"><button data-camera="${safe(c)}" class="monitor-name">${safe(name(c))}</button><small class="mono">${safe(c)}</small><span class="push"></span><time>${src(p.source)}</time></div>
    <div class="picture">${image ? `<img src="${p.image}" alt="${safe(name(c))} ${src(p.source)}">` : `<span>${p.sync==="unresolved" && !model.independent ? "未对齐" : p.missing ? "当前时刻无画面" : "素材未载入"}</span>`}</div>
    ${model.independent ? `<input class="independent" aria-label="${safe(name(c))} 独立定位" type="range" min="0" max="${Math.max(0,p.count-1)}" value="${Math.min(Math.max(0,p.count-1),p.index)}" data-local="${safe(c)}">` : ""}
    <div class="tail mono"><time>${tc(p.time)}</time><span class="push"></span>${p.annotated?"标注图":p.sync==="unresolved"?"未对齐":"Δ "+seconds(p.offset)+" s"}</div>
  </section>`;
}
const ref = id => `<button class="ref" data-eid="${safe(id)}">${safe(id)}</button>`;
const labels = {intersection_entry:"进入路口",signal_state_at_entry:"入路口信号",collision_contact:"碰撞接触",
  green:"绿灯",red:"红灯",entered:"进入",unknown:"未知",supported:"有证据支持",undetermined:"未定",
  primary_candidate:"主要责任候选",secondary_candidate:"次要责任候选",no_supported_contributing_fault:"未证实相关过错"};
const display = x => safe(labels[x] ?? (typeof x === "object" ? JSON.stringify(x) : x));
function details(){
  if (tab==="报告") {
    const r=model.report || {}, all = r.party_assessments || [];
    const refs = ids => model.reportRefs ? (ids || []).map(ref).join(" ") : "";
    if (!Object.keys(r).length) return '<p class="note">报告不可用</p>';
    return ["A","B"].map(p => {
      const a=all.find(x=>x.party===p);
      if(!a) return `<div class="textrow">${p} 方 <span class="dim">无分项数据</span></div>`;
      return `<div class="textrow">${p} 方 <span class="mono">${safe(a.vehicle_id || "—")}</span> · ${display(a.assessment)}
      <div class="dim">${display(a.observable_behavior)}<br>${display(a.causal_assessment)}</div>
      ${refs(a.evidence_ids)}${factsById(a.fact_ids)}${(a.missing_information || []).map(x=>`<div>${display(x)}</div>`).join("")}</div>`;
    }).join("") + (r.apparent_fault != null && !all.length ? `<p class="note">旧版责任倾向：${display(r.apparent_fault)}</p>`:"") +
    (r.timeline || []).map(e=>`<div class="textrow">${safe(e.text)} ${refs(e.evidence_ids)}${factsById(e.fact_ids)}</div>`).join("")+
    (r.missing_information || []).map(x=>`<div class="textrow dim">${display(x)}</div>`).join("")+
    '<p class="note">初步分析 · 待人工复核</p>';
  }
  if (tab==="车辆") {
    const known = Object.entries(model.matches || {});
    return (known.length ? known.map(([k, v])=>`<div class="textrow"><button class="ref" data-vehicle="${safe(k)}">${safe(k)}</button> <span class="dim">${v.map(safe).join(" · ")}</span></div>`).join("") : '<p class="note">统一车辆 ID 不可用</p>') +
      (expandedVehicle ? model.facts.filter(f=>f.vehicle_id===expandedVehicle).map(renderFact).join("") : "")+
      (model.unmatched||[]).map(x=>`<div class="textrow dim">${display(name(x.camera))}:L${safe(x.local_id)} · 未匹配</div>`).join("");
  }
  if (tab==="事实") return model.facts.map(renderFact).join("") || '<p class="note">事实不可用</p>';
  let rows=model.rows;
  return `<div class="summary">${["fixed","multi"].map(mode=>{
    const m=model.modes[mode], label=mode==="fixed"?"单视角":"多视角";
    if(!m || m.status!=="ok") return `<div><span>${label}</span><span class="push"></span><span class="muted" title="${safe(m?.reason)}">不可用</span></div>`;
    return `<div><span>${label}</span><span class="mono push">${seconds(m.score,3)} / ${seconds(m.threshold,3)}</span><span class="${m.detected?"alarm":"clue"}">${m.detected?"报警":"仅线索"}</span></div>`;
  }).join("")}</div>` + (rows.length ? `<table><colgroup><col style="width:46px"><col><col style="width:49px"><col style="width:48px"></colgroup>
    <thead><tr><th>ID</th><th>事件</th><th>镜头</th><th>源帧</th></tr></thead><tbody>${rows.map(e=>`
      <tr class="${e.id===model.active?"selected":""}">
        <td class="mono"><button data-eid="${safe(e.id)}" aria-label="定位 ${safe(e.id)}">${safe(e.id)}</button></td>
        <td><button data-eid="${safe(e.id)}" class="${e.kind}">${safe(e.vehicles?.join(" ") || "")} ${e.label.split(" / ").map(display).join(" / ")}</button></td>
        <td>${safe(name(e.camera))}</td><td class="mono">${src(e.source_id)}</td>
      </tr>`).join("")}</tbody></table>`:'<p class="note">无可定位证据</p>');
}
function renderFact(f){return `<div class="textrow"><span class="mono">${safe(f.fact_id)} ${safe(f.vehicle_id)}</span> ${display(f.predicate)} · ${display(f.value)} <span class="dim">${display(f.status)}</span><br>${(f.evidence || []).map(ref).join(" ")}</div>`;}
function factsById(ids){return model.reportRefs ? (ids || []).map(id=>model.facts.find(f=>f.fact_id===id)).filter(Boolean).map(renderFact).join(""):"";}
function ruler(){
  if (!model.frames) return "";
  const n = Math.min(8, model.frames);
  return Array.from({length:n},(_,j)=> {
    const i = Math.round(j*(model.frames-1)/Math.max(n,1));
    return `<div class="tick" style="left:${progress(i)}%">${seconds(model.times[i],1)}s</div>`;
  }).join("");
}
const findTime=t=>model.times.reduce((best,x,i)=>Math.abs(x-t)<Math.abs(model.times[best]-t)?i:best,0);
function render(){
  const old = root.querySelector(".inspect-scroll");
  const scroll = old?.scrollTop || 0;
  const active = document.activeElement;
  const focused = active?.dataset.eid || active?.dataset.camera || null;
  const cams=model.cameras;
  const big=model.camera;
  const small=ordered(layout.cameras,cams).filter(c=>c!==big);
  const selected=model.rows.find(e=>e.id===model.active);
  const files=cams.map((c,i)=>`<button type="button" class="${c===big?"on":""}" data-camera="${safe(c)}" title="${safe(model.panels[c]?.reason || c)}"><span class="mono">${String(i+1).padStart(2,"0")}</span> ${safe(name(c))}${model.panels[c].sync==="unresolved"?" *":""}</button>`).join("");
  root.innerHTML=`<div class="shell">
    <header class="header"><span class="logo">CrashLens</span><span class="sep"></span><span>事故复核台</span><span class="push"></span>
      <span class="mono">${safe(model.case)}</span><span class="tag">${safe(model.footage)}</span></header>
    <nav class="tools" data-drop-group="mode">
      ${ordered(layout.mode,Object.keys(MODE_NAMES)).map(t=>`<button class="${(t==="independent")===model.independent?"on":""}" data-mode="${t}" data-drag-kind="mode" data-drag-id="${t}" title="拖动调整顺序">${MODE_NAMES[t]}</button>`).join("")}
      <span class="push"></span><button class="reset-layout" data-reset-layout title="恢复默认窗口尺寸和标签顺序" aria-label="重置布局">↺</button>
    </nav>
    <div class="main">
      <aside class="sources"><div class="title">素材</div><div class="tree">${files || '<p class="note">未载入</p>'}</div>
      ${cams.length ? `<div class="source-meta mono">${cams.length} CH<br>${seconds(model.fps,1)} FPS</div>`:""}</aside>
      ${splitter("sources","调整素材栏宽度")}
      <main class="viewports ${small.length?"":"one"}">${big?monitor(big,true):'<div class="picture">选择案例或导入本地录像</div>'}
      ${small.length ? `${splitter("primary","调整主辅窗口宽度")}<div class="subgrid ${small.length>1?"stacked":""}">${monitor(small[0],false)}${small.length>1?splitter("top","调整两路辅画面的高度","horizontal")+monitor(small[1],false):""}</div>`:""}</main>
      ${splitter("inspector","调整证据栏宽度")}
      <aside class="inspector"><div class="tabs" data-drop-group="inspect">${ordered(layout.inspect,INSPECT_NAMES).map(t=>`<button data-tab="${t}" data-drag-kind="inspect" data-drag-id="${t}" class="${t===tab?"on":""}" title="拖动调整顺序">${t}</button>`).join("")}</div><div class="inspect-scroll">${details()}</div></aside>
    </div>
    ${cams.length?splitter("height","调整监看区高度","horizontal"):""}
    <div class="transport">
      <button data-step="-10" title="后退十帧" aria-label="后退十帧" ${model.frames?"":"disabled"}>≪</button>
      <button data-step="-1" title="上一帧 (←)" aria-label="上一帧" ${model.frames?"":"disabled"}>‹</button>
      <button data-play title="播放 / 暂停 (空格)" aria-label="${playing?"暂停":"播放"}" ${model.frames?"":"disabled"}>${playing?"Ⅱ":"▶"}</button>
      <button data-step="1" title="下一帧 (→)" aria-label="下一帧" ${model.frames?"":"disabled"}>›</button>
      <button data-step="10" title="前进十帧" aria-label="前进十帧" ${model.frames?"":"disabled"}>≫</button>
      <time>${tc(model.independent?model.panels[big]?.time:model.time)}</time><span class="mono dim">${model.independent?src(model.panels[big]?.source):model.frame==null?"":"#"+model.frame}</span>
      <span class="push"></span><span class="${selected?.kind==="alarm"?"alarm":"dim"}">${selected?safe(selected.id)+(model.unmapped?" · 无对应源帧":""):""}</span>
    </div>
    <div class="timeline">${model.independent?'<p class="note" style="grid-column:1/-1">使用各画面下方滑轨定位本地帧。</p>':`
      <div class="track-labels"><div>共同时间</div>${cams.map(c=>`<div>${safe(name(c))}</div>`).join("")}<div>候选窗口</div></div>
      <div class="tracks"><div class="ruler">${ruler()}</div>
        ${cams.map(c=>`<div>${model.coverage[c].map(([a,b])=>`<span class="segment" style="left:${progress(a)}%;width:max(2px,${progress(b)-progress(a)}%)"></span>`).join("")}</div>`).join("")}
        <div>${model.frames?model.rows.filter(e=>e.kind!=="evidence").map(e=>{
          const l=progress(findTime(e.start ?? e.time)),r=progress(findTime(e.time));
          return `<button class="cue ${e.kind}" style="left:${l}%;width:max(3px,${r-l}%)" data-eid="${safe(e.id)}" title="${safe(e.id)}"></button>`;
        }).join(""):""}</div>
        ${model.frames?`<span class="needle" style="left:${progress(model.tick)}%"></span>`:""}</div>
      <div></div><input type="range" class="seek" min="0" max="${Math.max(0,model.frames-1)}" value="${model.tick}" aria-label="共同帧定位" ${model.frames?"":"disabled"}>`}
    </div>
    <footer class="status"><span>${safe(model.note || model.provenance.detection || "未运行检测")}</span>
      <span>${model.frames} 帧 ${model.provenance.facts ? "· "+safe(model.provenance.facts):""}</span></footer>
    </div>`;
  applyLayout();
  root.querySelector(".inspect-scroll").scrollTop = scroll;
  if (focused) Array.from(root.querySelectorAll("button")).find(b=>b.dataset.eid===focused || b.dataset.camera===focused)?.focus({preventScroll:true});
  resize();
}
let lastHeight=0;
function resize(){
  const height=Math.ceil(root.getBoundingClientRect().height)+1;
  if(height!==lastHeight){lastHeight=height;send("streamlit:setFrameHeight",{height});}
}
document.addEventListener("click", e=>{
  const b=e.target.closest("button");
  if (b) {
    if ("resetLayout" in b.dataset) {resetLayout();return;}
    if (b.dataset.tab) {tab=b.dataset.tab;render();return;}
    if (b.dataset.vehicle) {expandedVehicle=b.dataset.vehicle;render();return;}
    if (b.dataset.camera) {cmd("camera",{camera:b.dataset.camera});return;}
    if (b.dataset.mode) {cmd("mode",{value:b.dataset.mode==="independent"});return;}
    if (b.dataset.eid) {cmd("evidence",{id:b.dataset.eid});return;}
    if (b.dataset.step) {step(Number(b.dataset.step));return;}
    if ("play" in b.dataset) {if(playing) stopPlay();else {playing=true;b.textContent="Ⅱ";schedule();}return;}
  }
  const track=e.target.closest(".tracks");
  if (track && model.frames) {const r=track.getBoundingClientRect();cmd("seek",{index:Math.round((e.clientX-r.left)/r.width*(model.frames-1))});}
});
document.addEventListener("change", e=>{
  if(e.target.matches(".seek")) cmd("seek",{index:Number(e.target.value)});
  if(e.target.dataset.local) cmd("seek",{camera:e.target.dataset.local,index:Number(e.target.value)});
});
document.addEventListener("keydown",e=>{
  if (!model?.frames || e.altKey || e.ctrlKey || e.metaKey || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
  if (e.key==="ArrowLeft" || e.key==="ArrowRight"){e.preventDefault();step((e.key==="ArrowLeft"?-1:1)*(e.shiftKey?10:1));}
  if(e.code==="Space" && e.target.tagName!=="BUTTON"){e.preventDefault();root.querySelector("[data-play]")?.click();}
});
window.addEventListener("message", e=>{
  if (e.source!==parent || e.data?.type!=="streamlit:render" || !e.data.args?.payload) return;
  const next=e.data.args.payload;
  if(pending && model && next.seq===model.seq) return;
  model=next;pending=false;
  if (gesture?.engaged) {deferred=true;return;}
  render();
  if(nextCameraFlip){flip(nextCameraFlip);nextCameraFlip=null;}
  if(queued) {const request=queued;queued=null;cmd(...request);} else schedule();
});


// Input and layout stay inside the component; only changing the main camera
// needs a Streamlit round-trip. A pointer drag never writes to storage per frame.
const LAYOUT_KEY="crashlens.docking.v1";
const MODE_NAMES={sync:"同步回放",independent:"逐路对齐"};
const INSPECT_NAMES=["证据","事实","车辆","报告"];
const defaults=()=>({sources:null,inspector:null,primary:.677,top:.5,height:null,cameras:[],mode:[],inspect:[]});
const limits={sources:[.07,.23],inspector:[.16,.36],primary:[.38,.79],top:[.29,.71],height:[232,840]};
const motion=matchMedia("(prefers-reduced-motion: reduce)");
let layout=defaults(), gesture=null, draw=0, deferred=false, skipClick=false, nextCameraFlip=null;
const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
try {
  const saved=JSON.parse(localStorage.getItem(LAYOUT_KEY));
  for(const k of Object.keys(limits)) if(Number.isFinite(saved?.[k])) layout[k]=clamp(saved[k],...limits[k]);
  for(const k of ["cameras","mode","inspect"]) if(Array.isArray(saved?.[k])) layout[k]=saved[k].filter(x=>typeof x==="string").slice(0,10);
} catch { /* Embedding policy may disable local storage. */ }
function storeLayout(){try{localStorage.setItem(LAYOUT_KEY,JSON.stringify(layout));}catch{}}
function ordered(overrides, base){return [...new Set([...overrides,...base])].filter(x=>base.includes(x));}
function applyLayout(){
  for(const k of ["sources","inspector","primary","top"]){
    const n=layout[k];
    if(n===null) root.style.removeProperty("--dock-"+k);
    else root.style.setProperty("--dock-"+k,(n*100).toFixed(4)+"%");
  }
  if(layout.height===null) root.style.removeProperty("--dock-height");
  else root.style.setProperty("--dock-height",layout.height+"px");
  root.classList.toggle("manual-height",layout.height!==null);
  for(const h of root.querySelectorAll("[data-split]")){
    const k=h.dataset.split;
    const range=limits[k];
    h.setAttribute("aria-valuemin",Math.round(k==="height"?range[0]:range[0]*100));
    h.setAttribute("aria-valuemax",Math.round(k==="height"?range[1]:range[1]*100));
    const value=layout[k];
    if(value===null) h.removeAttribute("aria-valuenow");
    else h.setAttribute("aria-valuenow",Math.round(k==="height"?value:value*100));
  }
}
function splitter(key,title,direction="vertical"){
  return `<div class="splitter split-${key} ${direction}" role="separator" tabindex="0" aria-label="${title}" aria-orientation="${direction}" data-split="${key}" title="${title} · 双击恢复"></div>`;
}
function resetLayout(){layout=defaults();storeLayout();render();}
function resizeMetric(h){
  const key=h.dataset.split, r=h.getBoundingClientRect();
  const pane=(key==="height"?root.querySelector(".main"):h.parentElement).getBoundingClientRect();
  if(key==="sources") return [(r.left-pane.left)/pane.width,pane.width,1];
  if(key==="inspector") return [(pane.right-r.right)/pane.width,pane.width,-1];
  if(key==="primary") return [(r.left-pane.left)/pane.width,pane.width,1];
  if(key==="top") return [(r.top-pane.top)/pane.height,pane.height,1];
  return [pane.height,1,1];
}
const keyed=()=>Array.from(root.querySelectorAll("[data-dock-camera], button[data-drag-kind]"));
const keyOf=e=>e.dataset.dockCamera?"camera:"+e.dataset.dockCamera:e.dataset.dragKind+":"+e.dataset.dragId;
function positions(){return new Map(keyed().map(e=>[keyOf(e),e.getBoundingClientRect()]));}
function flip(before){
  if(motion.matches) return;
  for(const e of keyed()){
    const a=before.get(keyOf(e)),b=e.getBoundingClientRect();
    if(!a || !b.width || !b.height) continue;
    const dx=a.left-b.left,dy=a.top-b.top;
    if(Math.abs(dx)+Math.abs(dy)<2) continue;
    const ratio=e.dataset.dockCamera ? ` scale(${a.width/b.width},${a.height/b.height})` : "";
    e.animate([{transformOrigin:"0 0",transform:`translate3d(${dx}px,${dy}px,0)`+ratio},
              {transformOrigin:"0 0",transform:"none"}],
              {duration:210,easing:"cubic-bezier(.2,.75,.25,1)"});
  }
}
function ghostFor(g){
  const r=g.anchor.getBoundingClientRect();
  const ghost=document.createElement("div");
  ghost.className="dock-ghost "+(g.kind==="camera"?"camera-ghost":"tab-ghost");
  ghost.setAttribute("aria-hidden","true");
  ghost.style.width=r.width+"px";ghost.style.height=r.height+"px";
  ghost.style.transform=`translate3d(${r.left}px,${r.top}px,0)`;
  const label=document.createElement("span");
  label.textContent=g.kind==="camera"?name(g.id):g.kind==="mode"?MODE_NAMES[g.id]:g.id;
  const glyph=document.createElement("b");
  glyph.textContent=g.kind==="mode"?(g.id==="sync"?"同":"齐"):g.id.charAt(0);
  ghost.append(label,glyph);
  document.body.append(ghost);
  ghost.getBoundingClientRect();
  return ghost;
}
function pointerDraw(){
  draw=0;
  const g=gesture;
  if(!g?.engaged) return;
  if(g.resize){
    const delta=(g.axis==="x"?g.x-g.startX:g.y-g.startY);
    layout[g.key]=clamp(g.initial+g.sign*delta/g.scale,...limits[g.key]);
    applyLayout();return;
  }
  const hit=document.elementFromPoint(g.x,g.y);
  let target=g.kind==="camera"?hit?.closest("[data-dock-camera]"):hit?.closest(`[data-drag-kind="${g.kind}"]`);
  const targetId=target?.dataset.dockCamera || target?.dataset.dragId;
  if(targetId===g.id || !root.contains(target)) target=null;
  if(g.target!==target){g.target?.classList.remove("drop-target");target?.classList.add("drop-target");g.target=target;}
  const x=g.x-(g.kind==="camera"?g.ghost.offsetWidth*.5:18);
  const y=g.y-(g.kind==="camera"?11:18);
  g.ghost.style.transform=`translate3d(${x}px,${y}px,0)`;
}
function targetFor(g,id){
  return keyed().find(e=>keyOf(e)===g.kind+":"+id);
}
function settle(g,destination){
  const el=g.ghost;
  if(!el) return;
  const r=(destination?.querySelector(".head")||destination)?.getBoundingClientRect();
  if(motion.matches || !r){el.remove();return;}
  el.classList.add("settling");el.classList.remove("lifted");
  el.style.width=r.width+"px";el.style.height=r.height+"px";
  el.style.transform=`translate3d(${r.left}px,${r.top}px,0)`;
  el.animate([{opacity:1},{opacity:0}],{duration:220,easing:"ease-in",fill:"forwards"}).onfinish=()=>el.remove();
  setTimeout(()=>el.remove(),280);
}
function place(g,targetId){
  const before=positions();
  if(g.kind==="camera"){
    const primary=model.camera;
    let order=[primary,...ordered(layout.cameras,model.cameras).filter(c=>c!==primary)];
    const i=order.indexOf(g.id),j=order.indexOf(targetId);
    if(i<0 || j<0) return;
    [order[i],order[j]]=[order[j],order[i]];
    layout.cameras=order;storeLayout();
    if(order[0]!==primary) {nextCameraFlip=before;cmd("camera",{camera:order[0]});}
    else {render();flip(before);}
  }else{
    const list=ordered(layout[g.kind],g.kind==="mode"?Object.keys(MODE_NAMES):INSPECT_NAMES);
    const i=list.indexOf(g.id),j=list.indexOf(targetId);
    if(i<0 || j<0 || i===j) return;
    list.splice(i,1);list.splice(j,0,g.id);
    layout[g.kind]=list;storeLayout();render();flip(before);
  }
}
root.addEventListener("pointerdown",e=>{
  if(!e.isPrimary || e.button!==0 || gesture) return;
  const h=e.target.closest("[data-split]"),a=e.target.closest("[data-drag-kind]");
  if(!h && !a) return;
  const start={pointer:e.pointerId,startX:e.clientX,startY:e.clientY,x:e.clientX,y:e.clientY,anchor:h||a};
  if(h){
    const [initial,scale,sign]=resizeMetric(h);
    gesture={...start,resize:true,engaged:true,key:h.dataset.split,initial,scale,sign,axis:h.classList.contains("vertical")?"x":"y",
             original:layout[h.dataset.split]};
    root.classList.add("resizing");
    h.focus({preventScroll:true});e.preventDefault();
    h.setPointerCapture(e.pointerId);
  }else{
    gesture={...start,kind:a.dataset.dragKind,id:a.dataset.dragId};
  }
  stopPlay();
});
document.addEventListener("pointermove",e=>{
  const g=gesture;if(!g || e.pointerId!==g.pointer) return;
  g.x=e.clientX;g.y=e.clientY;
  if(!g.engaged && Math.hypot(g.x-g.startX,g.y-g.startY)>6){
    g.engaged=true;g.ghost=ghostFor(g);g.ghost.classList.add("lifted");
    g.anchor.classList.add("lift-source");root.classList.add("dragging");
    g.anchor.setPointerCapture(e.pointerId);
  }
  if(g.engaged && !draw) draw=requestAnimationFrame(pointerDraw);
});
function endGesture(e,commit){
  const g=gesture;
  if(!g || (e.pointerId!==undefined && e.pointerId!==g.pointer)) return;
  if(draw) cancelAnimationFrame(draw);
  if(g.engaged && commit && Number.isFinite(e.clientX)){g.x=e.clientX;g.y=e.clientY;pointerDraw();}
  draw=0;gesture=null;
  if(!g.engaged) return;
  skipClick=true;setTimeout(()=>{skipClick=false;},0);
  root.classList.remove("dragging","resizing");
  g.anchor.classList.remove("lift-source");g.target?.classList.remove("drop-target");
  if(g.resize){if(commit)storeLayout();else{layout[g.key]=g.original;applyLayout();}}
  else {
    const target=commit && (g.target?.dataset.dragId || g.target?.dataset.dockCamera);
    if(target) place(g,target);
    settle(g,g.kind==="camera"&&target?targetFor(g,target):targetFor(g,g.id));
  }
  if(deferred){deferred=false;render();if(queued){const q=queued;queued=null;cmd(...q);}else schedule();}
}
document.addEventListener("pointerup",e=>endGesture(e,true));
document.addEventListener("pointercancel",e=>endGesture(e,false));
window.addEventListener("blur",()=>{if(gesture)endGesture({},false);});
document.addEventListener("click",e=>{if(e.detail && skipClick && root.contains(e.target)){e.preventDefault();e.stopImmediatePropagation();}},true);
root.addEventListener("dblclick",e=>{
  const k=e.target.closest("[data-split]")?.dataset.split;
  if(k){layout[k]=defaults()[k];applyLayout();storeLayout();}
});
root.addEventListener("keydown",e=>{
  if(e.key==="Escape" && gesture){e.preventDefault();endGesture({},false);return;}
  if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) return;
  const sign=["ArrowRight","ArrowDown"].includes(e.key)?1:-1;
  const h=e.target.closest("[data-split]");
  if(h){
    e.preventDefault();e.stopPropagation();
    const key=h.dataset.split,[v,,inverted]=resizeMetric(h);
    layout[key]=clamp(v+sign*inverted*(key==="height"?24:.022),...limits[key]);
    applyLayout();storeLayout();return;
  }
  const a=e.target.closest("[data-drag-kind]");
  if(!a || !e.altKey) return;
  e.preventDefault();e.stopPropagation();
  const {dragKind:kind,dragId:id}=a.dataset;
  const list=kind==="camera"?[model.camera,...ordered(layout.cameras,model.cameras).filter(c=>c!==model.camera)]:
             ordered(layout[kind],kind==="mode"?Object.keys(MODE_NAMES):INSPECT_NAMES);
  const next=list[list.indexOf(id)+sign];
  if(next) {
    place({kind,id},next);
    const target=targetFor({kind},id);
    (target?.querySelector("button") || target)?.focus({preventScroll:true});
  }
});
new ResizeObserver(resize).observe(root);
send("streamlit:componentReady",{apiVersion:1});
