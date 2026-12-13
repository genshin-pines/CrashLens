"use strict";
// Streamlit v1 zero-build bridge. Only the embedding window may change the UI.
const root = document.getElementById("root");
let model, playing = false, timer = 0, pending = false, queued = null;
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
    <div class="head"><small class="mono">${safe(c)}</small><span class="push"></span><time>${src(p.source)}</time></div>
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
function details(tab){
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
function sourcesPanel(){
  const cams=model.cameras,big=model.camera;
  const files=cams.map((c,i)=>`<button type="button" class="${c===big?"on":""}" data-camera="${safe(c)}" title="${safe(model.panels[c]?.reason || c)}"><span class="mono">${String(i+1).padStart(2,"0")}</span> ${safe(name(c))}${model.panels[c].sync==="unresolved"?" *":""}</button>`).join("");
  return `<aside class="sources dock-sources" data-scroll="utility:素材"><div class="tree">${files || '<p class="note">未载入</p>'}</div>
    ${cams.length?`<div class="source-meta mono">${cams.length} CH<br>${seconds(model.fps,1)} FPS</div>`:""}</aside>`;
}
function playbackPanel(){
  const cams=model.cameras,big=model.camera,selected=model.rows.find(e=>e.id===model.active);
  return `<div class="dock-playback" data-scroll="utility:时间轴">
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
  </div>`;
}
function render(){
  const scroll=new Map(Array.from(root.querySelectorAll("[data-scroll]")).map(e=>[e.dataset.scroll,e.scrollTop]));
  const active = document.activeElement;
  const focused = active?.dataset.eid || active?.dataset.panel || active?.dataset.camera || null;
  const cams=model.cameras;
  const big=model.camera;

  root.innerHTML=`<div class="shell">
    <header class="header"><span class="logo">CrashLens</span><span class="sep"></span><span>事故复核台</span><span class="push"></span>
      <span class="mono">${safe(model.case)}</span><span class="tag">${safe(model.footage)}</span></header>
    <nav class="tools" data-drop-group="mode">
      ${ordered(layout.mode,Object.keys(MODE_NAMES)).map(t=>`<button class="${(t==="independent")===model.independent?"on":""}" data-mode="${t}" data-drag-kind="mode" data-drag-id="${t}" title="拖动调整顺序">${MODE_NAMES[t]}</button>`).join("")}
      <span class="push"></span><button class="reset-layout" data-reset-layout title="恢复默认窗口尺寸和标签顺序" aria-label="重置布局">↺</button>
    </nav>
    <div class="main">
      <main class="dock-surface" aria-label="可停靠的复核视图">${renderDock(currentTree())}</main>
    </div>
    ${cams.length?splitter("height","调整监看区高度","horizontal"):""}
    <footer class="status"><span>${safe(model.note || model.provenance.detection || "未运行检测")}</span>
      <span>${model.frames} 帧 ${model.provenance.facts ? "· "+safe(model.provenance.facts):""}</span></footer>
    </div>`;
  applyLayout();
  for(const e of root.querySelectorAll("[data-scroll]")) e.scrollTop=scroll.get(e.dataset.scroll)||0;
  if (focused) Array.from(root.querySelectorAll("button")).find(b=>b.dataset.eid===focused || b.dataset.panel===focused || b.dataset.camera===focused)?.focus({preventScroll:true});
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
    if (b.dataset.panel) {selectPanel(b.dataset.panel);return;}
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
  const pick=next.camera && (!model || next.camera!==model.camera || next.active && next.active!==model.active);
  model=next;pending=false;
  if(pick && layout.tree) layout.tree=DockTree.activate(currentTree(),"camera:"+next.camera);
  if (gesture?.engaged) {deferred=true;return;}
  render();
  if(animationPanel){animateView(animationPanel);animationPanel=null;}
  if(queued) {const request=queued;queued=null;cmd(...request);} else schedule();
});


// Input and layout stay inside the component; only changing the main camera
// needs a Streamlit round-trip. A pointer drag never writes to storage per frame.
const LAYOUT_KEY="crashlens.docking.v1";
const MODE_NAMES={sync:"同步回放",independent:"逐路对齐"};
const INSPECT_NAMES=["证据","事实","车辆","报告"];
const defaults=()=>({sources:null,inspector:null,primary:.677,top:.5,height:null,tree:null,cameras:[],mode:[],inspect:[]});
const limits={height:[320,900]};
const motion=matchMedia("(prefers-reduced-motion: reduce)");
const narrow=matchMedia("(max-width:620px)");
let layout=defaults(), gesture=null, draw=0, deferred=false, skipClick=false, animationPanel=null;
const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
try {
  const saved=JSON.parse(localStorage.getItem(LAYOUT_KEY));
  for(const k of Object.keys(limits)) if(Number.isFinite(saved?.[k])) layout[k]=clamp(saved[k],...limits[k]);
  for(const k of ["sources","inspector","primary","top"]) if(Number.isFinite(saved?.[k])) layout[k]=clamp(saved[k],.08,.85);
  for(const k of ["cameras","mode","inspect"]) if(Array.isArray(saved?.[k])) layout[k]=saved[k].filter(x=>typeof x==="string").slice(0,10);
  if(saved?.tree && typeof saved.tree==="object") layout.tree=saved.tree;
} catch { /* Embedding policy may disable local storage. */ }
function storeLayout(){try{localStorage.setItem(LAYOUT_KEY,JSON.stringify(layout));}catch{}}
function ordered(overrides, base){return [...new Set([...overrides,...base])].filter(x=>base.includes(x));}
const camID=c=>"camera:"+c;
const viewID=t=>"inspect:"+t;
const kindOf=id=>id.slice(0,id.indexOf(":"));
const valueOf=id=>id.slice(id.indexOf(":")+1);
const panelName=id=>kindOf(id)==="camera"?name(valueOf(id)):valueOf(id);
function currentTree(){
  const {leaf,split,sanitize,ids}=DockTree;
  const primary=model.camera;
  const cameras=ordered(layout.cameras,model.cameras);
  const small=cameras.filter(c=>c!==primary).map(c=>leaf([camID(c)]));
  const inspect=leaf(ordered(layout.inspect,INSPECT_NAMES).map(viewID),"inspect:证据");
  const others=small.length>1?split("y",layout.top,small[0],small[1]):small[0];
  const cameraGrid=split("x",layout.primary,primary?leaf([camID(primary)]):null,others);
  const source="utility:素材";
  const desktopTop=split("x",layout.sources||.092,leaf([source]),split("x",1-(layout.inspector||.18),cameraGrid,inspect));
  const mobileTop=split("y",.65,cameraGrid,leaf([source,...inspect.tabs],inspect.active));
  const preset=split("y",.74,narrow.matches?mobileTop:desktopTop,leaf(["utility:时间轴"]));
  if(!layout.tree) return preset;
  const available=ids(preset);
  let cleaned=sanitize(layout.tree,available);
  const missing=available.filter(id=>!ids(cleaned).includes(id));
  if(missing.length) cleaned=split("x",.65,cleaned,leaf(missing));
  return cleaned||preset;
}
function renderDock(node,path=""){
  if(node.axis){
    const hor=node.axis==="y";
    return `<div class="dock-split axis-${node.axis}" style="--dock-frac:${node.ratio*100}%" data-dock-branch="${path}">
      ${renderDock(node.a,path+"a")}
      <div class="splitter ${hor?"horizontal":"vertical"}" role="separator" tabindex="0" aria-label="调整分格尺寸" aria-orientation="${hor?"horizontal":"vertical"}" aria-valuemin="8" aria-valuemax="92" aria-valuenow="${Math.round(node.ratio*100)}" data-grid-split="${path}" title="调整分格尺寸 · 双击均分"></div>
      ${renderDock(node.b,path+"b")}</div>`;
  }
  const active=node.active;
  const cam=kindOf(active)==="camera";
  const body=cam?monitor(valueOf(active),valueOf(active)===model.camera):
    active==="utility:素材"?sourcesPanel():
    active==="utility:时间轴"?playbackPanel():
    `<div class="inspect-scroll dock-inspect" data-scroll="${safe(active)}">${details(valueOf(active))}</div>`;
  return `<section class="dock-cell" data-dock-cell="${path}" data-first="${safe(node.tabs[0])}">
    <div class="tabs dock-tabs" role="tablist" aria-label="视图标签">${node.tabs.map(id=>`<button role="tab" type="button" data-panel="${safe(id)}" data-drag-kind="panel" data-drag-id="${safe(id)}" aria-selected="${id===active}" class="${id===active?"on":""}" id="tab-${path}-${node.tabs.indexOf(id)}" aria-controls="pane-${path}" title="拖到中间合组，拖到边缘分格">${safe(panelName(id))}</button>`).join("")}</div>
    <div class="dock-content" role="tabpanel" id="pane-${path}" aria-labelledby="tab-${path}-${node.tabs.indexOf(active)}" data-panel-content="${safe(active)}">${body}</div>
    <div class="dock-preview" aria-hidden="true"></div></section>`;
}
function animateView(id){
  if(!id || motion.matches) return;
  const content=[...root.querySelectorAll("[data-panel-content]")].find(e=>e.dataset.panelContent===id);
  content?.animate([{opacity:.48,transform:"translate3d(0,3px,0)"},{opacity:1,transform:"none"}],
    {duration:180,easing:"cubic-bezier(.23,.74,.2,1)"});
}
function selectPanel(id){
  const tree=currentTree();
  const active=DockTree.group(tree,id)?.active;
  if(!active) return;
  if(id!==active) {
    layout.tree=DockTree.activate(tree,id);storeLayout();
    render();animateView(id);
    root.querySelectorAll("[data-panel]").forEach(e=>{if(e.dataset.panel===id)e.focus({preventScroll:true});});
  }
  if(kindOf(id)==="camera" && valueOf(id)!==model.camera){
    animationPanel=id;cmd("camera",{camera:valueOf(id)});
  }
}
function applyLayout(){
  if(layout.height===null) root.style.removeProperty("--dock-height");
  else root.style.setProperty("--dock-height",layout.height+"px");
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
function resizeMetric(){return [root.querySelector(".dock-surface").getBoundingClientRect().height,1,1];}
const keyed=()=>Array.from(root.querySelectorAll("[data-panel-content], button[data-drag-kind]"));
const keyOf=e=>e.dataset.panelContent?"content:"+e.dataset.panelContent:e.dataset.dragKind+":"+e.dataset.dragId;
function positions(){return new Map(keyed().map(e=>[keyOf(e),e.getBoundingClientRect()]));}
function flip(before){
  if(motion.matches) return;
  for(const e of keyed()){
    const a=before.get(keyOf(e)),b=e.getBoundingClientRect();
    if(!a || !b.width || !b.height) continue;
    const dx=a.left-b.left,dy=a.top-b.top;
    if(Math.abs(dx)+Math.abs(dy)<2) continue;
    const ratio=e.dataset.panelContent ? ` scale(${a.width/b.width},${a.height/b.height})` : "";
    e.animate([{transformOrigin:"0 0",transform:`translate3d(${dx}px,${dy}px,0)`+ratio},
              {transformOrigin:"0 0",transform:"none"}],
              {duration:210,easing:"cubic-bezier(.2,.75,.25,1)"});
  }
}
function ghostFor(g){
  const r=g.anchor.getBoundingClientRect();
  const ghost=document.createElement("div");
  ghost.className="dock-ghost tab-ghost";
  ghost.setAttribute("aria-hidden","true");
  ghost.style.width=r.width+"px";ghost.style.height=r.height+"px";
  ghost.style.transform=`translate3d(${r.left}px,${r.top}px,0)`;
  const label=document.createElement("span");
  label.textContent=g.kind==="panel"?panelName(g.id):MODE_NAMES[g.id];
  ghost.append(label);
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
    const value=g.initial+g.sign*delta/g.scale;
    if(g.grid) tweakGrid(g.anchor,value,g.tree);
    else {layout[g.key]=clamp(value,...limits[g.key]);applyLayout();}
    return;
  }
  const hit=document.elementFromPoint(g.x,g.y);
  g.target?.classList.remove("drop-target");
  if(g.target) delete g.target.dataset.dropSide;
  g.target=null;g.drop=null;
  if(g.kind==="panel"){
    const cell=hit?.closest("[data-dock-cell]");
    const tabButton=hit?.closest("[data-panel]");
    if(cell){
      const node=DockTree.at(currentTree(),cell.dataset.dockCell);
      const r=cell.getBoundingClientRect(),x=(g.x-r.left)/r.width,y=(g.y-r.top)/r.height;
      let target=tabButton?.dataset.panel;
      let side;
      if(target && target!==g.id){
        const t=tabButton.getBoundingClientRect();
        side=g.x<t.left+t.width/2?"before":"after";
        g.target=tabButton;
      }else{
        target=node?.tabs.find(id=>id!==g.id);
        const distances=[[x,"left"],[1-x,"right"],[y,"top"],[1-y,"bottom"]].sort((a,b)=>a[0]-b[0]);
        side=distances[0][0]<.265?distances[0][1]:"center";
        if(target) {g.target=cell;cell.dataset.dropSide=side;}
      }
      if(target && target!==g.id) g.drop={target,side};
    }
  }else{
    const target=hit?.closest('[data-drag-kind="mode"]');
    if(target && target.dataset.dragId!==g.id){
      g.target=target;g.drop={target:target.dataset.dragId,side:"center"};
    }
  }
  g.target?.classList.add("drop-target");
  g.ghost.style.transform=`translate3d(${g.x-g.grabX}px,${g.y-g.grabY}px,0)`;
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
function place(g,targetId,side="center"){
  const before=positions();
  if(g.kind==="panel"){
    layout.tree=DockTree.insert(currentTree(),g.id,targetId,side);
    storeLayout();render();flip(before);animateView(g.id);
    if(kindOf(g.id)==="camera" && valueOf(g.id)!==model.camera){
      animationPanel=g.id;cmd("camera",{camera:valueOf(g.id)});
    }
  }else{
    const list=ordered(layout.mode,Object.keys(MODE_NAMES));
    const i=list.indexOf(g.id),j=list.indexOf(targetId);
    if(i<0 || j<0 || i===j) return;
    list.splice(i,1);list.splice(j,0,g.id);
    layout.mode=list;storeLayout();render();flip(before);
  }
}
function tweakGrid(h,value,tree=currentTree()){
  const path=h.dataset.gridSplit;
  const ratio=clamp(value,.08,.92);
  layout.tree=DockTree.ratioAt(tree,path,ratio);
  h.parentElement.style.setProperty("--dock-frac",ratio*100+"%");
  h.setAttribute("aria-valuenow",Math.round(ratio*100));
}
root.addEventListener("pointerdown",e=>{
  if(!e.isPrimary || e.button!==0 || gesture) return;
  const h=e.target.closest("[data-split], [data-grid-split]"),a=e.target.closest("[data-drag-kind]");
  if(!h && !a) return;
  const start={pointer:e.pointerId,startX:e.clientX,startY:e.clientY,x:e.clientX,y:e.clientY,anchor:h||a};
  if(h){
    const grid="gridSplit" in h.dataset;
    const tree=grid?currentTree():null;
    const axis=h.classList.contains("vertical")?"x":"y";
    const r=h.parentElement.getBoundingClientRect();
    const [initial,scale,sign]=grid?[DockTree.at(tree,h.dataset.gridSplit).ratio,Math.max(1,(axis==="x"?r.width:r.height)-6),1]:resizeMetric(h);
    gesture={...start,resize:true,engaged:true,grid,tree,key:h.dataset.split,initial,scale,sign,axis,
             original:grid?layout.tree:layout[h.dataset.split]};
    root.classList.add("resizing");
    h.focus({preventScroll:true});e.preventDefault();
    h.setPointerCapture(e.pointerId);
  }else{
    const r=a.getBoundingClientRect();
    gesture={...start,kind:a.dataset.dragKind,id:a.dataset.dragId,grabX:e.clientX-r.left,grabY:e.clientY-r.top};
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
  if(g.target) delete g.target.dataset.dropSide;
  if(g.resize){
    if(commit) storeLayout();
    else if(g.grid){layout.tree=g.original;render();}
    else{layout[g.key]=g.original;applyLayout();}
  }else{
    if(commit && g.drop) place(g,g.drop.target,g.drop.side);
    settle(g,targetFor(g,g.id));
  }
  if(deferred){deferred=false;render();if(queued){const q=queued;queued=null;cmd(...q);}else schedule();}
}
document.addEventListener("pointerup",e=>endGesture(e,true));
document.addEventListener("pointercancel",e=>endGesture(e,false));
window.addEventListener("blur",()=>{if(gesture)endGesture({},false);});
document.addEventListener("click",e=>{if(e.detail && skipClick && root.contains(e.target)){e.preventDefault();e.stopImmediatePropagation();}},true);
root.addEventListener("dblclick",e=>{
  const h=e.target.closest("[data-split], [data-grid-split]");
  if(!h) return;
  if("gridSplit" in h.dataset) tweakGrid(h,.5);
  else{const k=h.dataset.split;layout[k]=defaults()[k];applyLayout();}
  storeLayout();
});
root.addEventListener("keydown",e=>{
  if(e.key==="Escape" && gesture){e.preventDefault();endGesture({},false);return;}
  if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) return;
  const sign=["ArrowRight","ArrowDown"].includes(e.key)?1:-1;
  const h=e.target.closest("[data-split], [data-grid-split]");
  if(h){
    e.preventDefault();e.stopPropagation();
    if("gridSplit" in h.dataset){tweakGrid(h,DockTree.at(currentTree(),h.dataset.gridSplit).ratio+sign*.025);storeLayout();return;}
    const key=h.dataset.split,[v,,inverted]=resizeMetric(h);
    layout[key]=clamp(v+sign*inverted*(key==="height"?24:.022),...limits[key]);
    applyLayout();storeLayout();return;
  }
  const a=e.target.closest("[data-drag-kind]");
  if(a?.dataset.dragKind==="panel" && !e.altKey){
    const {dragId:id}=a.dataset;
    const inGroup=DockTree.group(currentTree(),id)?.tabs||[];
    const next=inGroup[(inGroup.indexOf(id)+sign+inGroup.length)%inGroup.length];
    if(next && next!==id){e.preventDefault();e.stopPropagation();selectPanel(next);}
    else e.stopPropagation();
    return;
  }
  if(!a || !e.altKey) return;
  e.preventDefault();e.stopPropagation();
  const {dragKind:kind,dragId:id}=a.dataset;
  const list=kind==="panel"?(DockTree.group(currentTree(),id)?.tabs||[]):ordered(layout.mode,Object.keys(MODE_NAMES));
  const next=list[list.indexOf(id)+sign];
  if(next) {
    place({kind,id},next,sign<0?"before":"after");
    const target=targetFor({kind},id);
    (target?.querySelector("button") || target)?.focus({preventScroll:true});
  }
});
narrow.addEventListener("change",()=>{if(model && !gesture)render();});
new ResizeObserver(resize).observe(root);
send("streamlit:componentReady",{apiVersion:1});
