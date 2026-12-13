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
  return `<section class="monitor ${big?"big":""}" aria-label="${safe(name(c))}">
    <div class="head"><button data-camera="${safe(c)}" class="monitor-name">${safe(name(c))}</button><small class="mono">${safe(c)}</small><span class="push"></span><time>${src(p.source)}</time></div>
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
  const small=cams.filter(c=>c!==big);
  const selected=model.rows.find(e=>e.id===model.active);
  const files=cams.map((c,i)=>`<button type="button" class="${c===big?"on":""}" data-camera="${safe(c)}" title="${safe(model.panels[c]?.reason || c)}"><span class="mono">${String(i+1).padStart(2,"0")}</span> ${safe(name(c))}${model.panels[c].sync==="unresolved"?" *":""}</button>`).join("");
  root.innerHTML=`<div class="shell">
    <header class="header"><span class="logo">CrashLens</span><span class="sep"></span><span>事故复核台</span><span class="push"></span>
      <span class="mono">${safe(model.case)}</span><span class="tag">${safe(model.footage)}</span></header>
    <nav class="tools"><button class="${model.independent?"":"on"}" data-mode="sync">同步回放</button>
      <button class="${model.independent?"on":""}" data-mode="independent">逐路对齐</button></nav>
    <div class="main">
      <aside class="sources"><div class="title">素材</div><div class="tree">${files || '<p class="note">未载入</p>'}</div>
      ${cams.length ? `<div class="source-meta mono">${cams.length} CH<br>${seconds(model.fps,1)} FPS</div>`:""}</aside>
      <main class="viewports ${small.length?"":"one"}">${big?monitor(big,true):'<div class="picture">选择案例或导入本地录像</div>'}
      ${small.length ? `<div class="subgrid">${small.map(c=>monitor(c,false)).join("")}</div>`:""}</main>
      <aside class="inspector"><div class="tabs">${["证据","事实","车辆","报告"].map(t=>`<button data-tab="${t}" class="${t===tab?"on":""}">${t}</button>`).join("")}</div><div class="inspect-scroll">${details()}</div></aside>
    </div>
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
  root.querySelector(".inspect-scroll").scrollTop = scroll;
  if (focused) Array.from(root.querySelectorAll("button")).find(b=>b.dataset.eid===focused || b.dataset.camera===focused)?.focus({preventScroll:true});
  resize();
}
function resize(){send("streamlit:setFrameHeight",{height:Math.ceil(root.getBoundingClientRect().height)+1});}
document.addEventListener("click", e=>{
  const b=e.target.closest("button");
  if (b) {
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
  model=next;pending=false;render();
  if(queued) {const request=queued;queued=null;cmd(...request);} else schedule();
});
new ResizeObserver(resize).observe(root);
send("streamlit:componentReady",{apiVersion:1});
