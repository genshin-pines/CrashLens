"use strict";
// Streamlit v1 zero-build bridge. Only the embedding window may change the UI.
const root = document.getElementById("root");
let model, playing = false, timer = 0, pending = false, queued = null;
let expandedVehicle = "", sentAction = null;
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
  if (stop) stopPlay(action!=="seek" && action!=="evidence");
  if (!model) return;
  if (pending) { if (stop) queued = [action,value,stop]; return; }
  pending = true;
  sentAction=action;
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
let rate = 1, run = null;
const playButton = () => root.querySelector("[data-play]");
function playLabel(text, label) {
  const b=playButton();
  if (b) { b.textContent=text; b.setAttribute("aria-label",label); }
}
function stopPlay(commit=true) {
  const old=run;
  playing=false; run=null;
  cancelAnimationFrame(timer);
  playLabel("▶","播放");
  if(!old) return;
  for(const {v} of old.players) v.pause();
  if(commit) cmd("seek",model.independent ? {camera:model.camera,index:model.panels[model.camera].index} : {index:model.tick},false);
}
function setRate(value) {
  if(run?.started) {
    const now=performance.now();
    run.base+=(now-run.started)*rate/1000;
    run.started=now;
    for(const {v} of run.players) v.playbackRate=value;
  }
  rate=value;
}
function schedule() {
  if(!playing || pending) return;
  if(!model.streams) {
    playLabel("…","正在准备视频");
    root.querySelector(".status span").textContent="正在准备同步回放…";
    cmd("prepare",{},false);
    return;
  }
  if(run) stopPlay(false);
  playing=true;
  const solo=model.independent, cam=model.camera;
  const streams=Object.entries(model.streams).filter(([c])=>!solo || c===cam);
  if(!streams.length) {
    stopPlay(false);
    root.querySelector(".status span").textContent="没有可播放的画面，请检查原始素材或对齐状态。";
    return;
  }
  const times=solo ? streams[0][1].mapping.map(row=>model.times[row[0]]) : model.times;
  let pos=solo ? model.panels[cam].index : model.tick;
  // An initial alert can be just a few frames from the end of the clip.
  if(pos>=times.length-1 || (!solo && model.initialAlert && times.at(-1)-times[pos]<1)) pos=0;
  const session=run={players:[],base:times[pos],started:0};
  playLabel("…","正在缓冲");
  const monitors=[...root.querySelectorAll("[data-dock-camera]")];
  for(const [c,s] of streams) {
    const box=monitors.find(el=>el.dataset.dockCamera===c);
    if(!box) continue;
    const v=document.createElement("video");
    v.muted=true; v.playsInline=true; v.preload="auto"; v.src=s.url;
    const rows=new Map(s.mapping.map(row=>[row[0],row]));
    session.players.push({v,box,rows,s,c});
  }
  const status=root.querySelector(".status span");
  const fail=()=>{
    if(run!==session) return;
    stopPlay(false);
    status.textContent="视频加载失败，请刷新后重试。";
  };
  if(!session.players.length) return fail();
  let lastPos=-1;
  function update(now) {
    if(run!==session) return;
    const t=session.base+(now-session.started)*rate/1000;
    while(pos+1<times.length && times[pos+1]<=t+1e-6) pos++;
    if(pos===lastPos){timer=requestAnimationFrame(update);return;}
    lastPos=pos;
    const tick=solo ? streams[0][1].mapping[pos][0] : pos;
    if(model.active) {
      model.active=null;
      const evidence=root.querySelector(".dock-info dd:nth-of-type(4)");
      if(evidence) evidence.textContent="—";
    }
    if(solo) model.panels[cam].index=pos;
    else model.tick=tick;
    for(const {v,box,rows,s,c} of session.players) {
      const row=rows.get(tick);
      const pic=box.querySelector(".picture");
      if(!row) {
        if(!v.paused) v.pause();
        if(pic.firstChild===v || pic.querySelector("img")) pic.textContent="当前时刻无画面";
      } else {
        if(pic.firstChild!==v) pic.replaceChildren(v);
        const target=row[1]/s.fps;
        if(!v.seeking && (v.paused || Math.abs(v.currentTime-target)>Math.max(.09,1.3/s.fps))) v.currentTime=target;
        if(v.paused && !v.ended) v.play().catch(err=>{if(err.name!=="AbortError") fail();});
      }
      if(pic.dataset.source !== String(row?.[2])) {
        pic.querySelector(".vehicle-overlay")?.remove();
        if(row) pic.insertAdjacentHTML("beforeend",vehicleBoxes(c,row[2]));
        pic.dataset.source=String(row?.[2]);
      }
      box.querySelector(".box-status").textContent=boxStatus(c,row?.[2]);
      box.querySelector(".head time").textContent=src(row?.[2]);
      box.querySelector(".tail time").textContent=tc(row?.[3]);
      if(solo) box.querySelector(".independent").value=pos;
      if(c===cam) {
        const info=root.querySelector(".dock-info .mono");
        if(info) info.textContent=src(row?.[2]);
      }
    }
    const time=root.querySelector(".transport time"), number=root.querySelector(".transport .mono");
    if(time) time.textContent=tc(times[pos]);
    if(number) number.textContent=solo?src(streams[0][1].mapping[pos][2]):"#"+(model.frameNumbers?.[tick]??tick+1);
    if(!solo) {
      const needle=root.querySelector(".needle"), slider=root.querySelector(".seek"), info=root.querySelector(".dock-info time");
      if(needle) needle.style.left=progress(tick)+"%";
      if(slider) slider.value=tick;
      if(info) info.textContent=tc(times[pos]);
    }
    if(pos===times.length-1) stopPlay();
    else timer=requestAnimationFrame(update);
  }
  Promise.all(session.players.map(({v,rows,s})=>new Promise((resolve,reject)=>{
    v.onerror=reject;
    v.onloadedmetadata=()=>{
      const row=rows.get(solo?s.mapping[pos][0]:pos);
      if(row?.[1]) { v.onseeked=resolve; v.currentTime=row[1]/s.fps; }
      else if(v.readyState>=2) resolve();
      else v.onloadeddata=resolve;
    };
  }))).then(()=>{
    if(run!==session) return;
    for(const {v} of session.players) v.playbackRate=rate;
    playLabel("Ⅱ","暂停");
    session.started=performance.now();
    update(session.started);
  }).catch(fail);
}
function vehicleBoxes(camera, source) {
  const overlay=model.overlays?.[camera], boxes=overlay?.frames[source];
  if(!boxes?.length) return "";
  return `<div class="vehicle-overlay" style="--aspect:${overlay.aspect}">${boxes.map(([id,x,y,w,h,matched])=>{
    const hue=([...id].reduce((value,char)=>value*31+char.charCodeAt(0),0)*137.508)%360;
    return `<div class="vehicle-box" style="left:${100*x}%;top:${100*y}%;width:${100*w}%;height:${100*h}%;--vehicle-color:${matched?`hsl(${hue} 91% 65%)`:"#d6dee6"}"><span>${safe(id)}</span></div>`;
  }).join("")}</div>`;
}
function boxStatus(camera, source) {
  const overlay=model.overlays?.[camera];
  if(!overlay) return "无车辆跟踪框";
  const boxes=overlay.frames[source] || [];
  const matched=boxes.filter(box=>box[5]).length;
  return boxes.length ? `同车 ${matched} · 本镜头 ${boxes.length-matched}` : "当前帧无框";
}
function monitor(c,big) {
  const p=model.panels[c];
  if (!p) return "";
  const image = typeof p.image === "string" && /^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(p.image);
  return `<section data-dock-camera="${safe(c)}" class="monitor ${big?"big":""}" aria-label="${safe(name(c))}">
    <div class="head"><small class="mono">${safe(c)}</small><span class="push"></span><small class="box-status">${boxStatus(c,p.source)}</small><time>${src(p.source)}</time></div>
    <div class="picture">${image ? `<img src="${p.image}" alt="${safe(name(c))} ${src(p.source)}">` : `<span>${p.sync==="unresolved" && !model.independent ? "未对齐" : p.missing ? "当前时刻无画面" : "素材未载入"}</span>`}${image && !p.annotated ? vehicleBoxes(c,p.source):""}</div>
    ${model.independent ? `<input class="independent" aria-label="${safe(name(c))} 独立定位" type="range" min="0" max="${Math.max(0,p.count-1)}" value="${Math.min(Math.max(0,p.count-1),p.index)}" data-local="${safe(c)}">` : ""}
    <div class="tail mono"><time>${tc(p.time)}</time><span class="push"></span>${p.annotated?"标注图":p.sync==="unresolved"?"未对齐":"Δ "+seconds(p.offset)+" s"}</div>
  </section>`;
}
const shortVehicle = id => String(id ?? "").replace(/^[^:]+:(L[0-9]+)$/, "$1");
function evidenceRange(ids, focus) {
  const rows=ids.map(id=>model.rows.find(row=>row.id===id)).filter(row=>Number.isFinite(row?.time));
  if(!rows.length) return "";
  const start=Math.min(...rows.map(row=>Number.isFinite(row.start)?row.start:row.time));
  const end=Math.max(...rows.map(row=>row.time));
  const target=Number.isFinite(focus)?focus:(start+end)/2;
  const anchor=rows.reduce((best,row)=>Math.abs(row.time-target)<Math.abs(best.time-target)?row:best);
  const digits=start!==end && seconds(start,1)===seconds(end,1)?2:1;
  const range=start===end?seconds(start,digits):`${seconds(start,digits)}–${seconds(end,digits)}`;
  return `<button class="ref" data-eid="${safe(anchor.id)}" title="跳到${safe(name(anchor.camera))} ${seconds(anchor.time,digits)} 秒">${range} 秒</button>`;
}
const labels = {intersection_entry:"进入路口",signal_state_at_entry:"入路口信号",collision_contact:"碰撞接触",
  green:"绿灯",red:"红灯",entered:"进入",unknown:"未知",supported:"有证据支持",undetermined:"未定",
  primary_candidate:"主要责任候选",secondary_candidate:"次要责任候选",no_supported_contributing_fault:"未证实相关过错"};
const display = x => safe(labels[x] ?? (typeof x === "object" ? JSON.stringify(x) : x));
function verdict() {
  const fixed=model.mode==="fixed" || (model.modes.multi?.status!=="ok" && model.modes.fixed?.status==="ok");
  const mode=fixed?"fixed":"multi", m=model.modes[mode], label=fixed?"单视角":"多视角";
  const hit=model.rows.find(e=>e.id==="HIT"), ref=model.reference||{};
  const jump=(id,text)=>`<button data-eid="${id}" title="点击查看对应画面">${text} ↗</button>`;
  let result=m?.status==="ok" ? (m.detected?"检测到疑似事故":"未检测到事故") :
    model.note?.includes("人工校正")?"校正预览，未重新检测":model.frames?"待计算":"请先载入录像";
  let out=`<strong class="${m?.detected?"alarm":""}">${label} · ${result}</strong>`;
  const c=m?.candidate;
  if(m?.detected && c) out+=jump(mode.toUpperCase(),`疑似时段 ${seconds(c.start_s,1)}–${seconds(c.end_s,1)} 秒 · 报警 ${seconds(c.end_s,1)} 秒`);
  if(typeof ref.collision==="boolean") out+=`<span>数据集标注 · ${ref.collision?"发生事故":"无事故"}</span>`;
  if(hit) out+=jump("HIT",`碰撞 ${seconds(hit.time,1)} 秒 · ${safe(name(hit.camera))} ${src(hit.source_id)}`);
  else if(ref.collision || (m?.detected && ref.collision!==false)) out+="<span>碰撞时刻待核实</span>";
  return `<div class="verdict">${out}</div>`;
}
function guidance(tab) {
  let text;
  if(!model.frames) text="请先选择案例或导入录像。";
  else if(model.case==="本地导入") text=tab==="车辆"?"展开「复核」并点击「对齐并匹配车辆」。":"本地导入支持事故检测和车辆匹配，尚未生成路口行为与责任分析。";
  else if(model.mode==="fixed") text="切换至多视角查看车辆匹配和分析报告。";
  else text=model.note || "此案例缺少可用的分析结果，请检查原始录像或顶部的跟踪状态。";
  return `<p class="note">${safe(text)}</p>`;
}

function details(tab){
  if (tab==="报告") {
    const report=model.report || {};
    const review=report.incident_review;
    const hit=model.rows.find(e=>e.id==="HIT");
    const reviewBlock=review?`<div class="textrow incident-review"><strong>事故研判</strong><br>
      ${safe(review.conclusion)} ${evidenceRange(review.evidence_ids,review.time_s)}
      ${review.alarm_basis?`<div class="dim">${safe(review.alarm_basis)} ${evidenceRange([review.mode.toUpperCase()])}</div>`:""}</div>`:
      hit?`<div class="textrow"><strong>事故研判</strong><br>
        ${safe(model.reference.localization.note)} ${evidenceRange(["HIT"])}</div>`:"";
    const participants=(report.participant_behaviors || []).map(actor=>
      `<div class="textrow"><strong class="mono">${safe(actor.name)}</strong> ${safe(actor.description)}
        <div>${evidenceRange(actor.evidence_ids,review?.time_s)}</div></div>`).join("");
    return verdict()+reviewBlock+participants+(reviewBlock || participants?"":guidance(tab));
  }
  if (tab==="车辆") {
    const known = Object.entries(model.matches || {});
    return (known.length ? '<p class="note">彩色 V 编号对应跨镜头同车。灰色 L 编号仅在本镜头跟踪。</p>'+known.map(([k, v])=>`<div class="textrow"><button class="ref" data-vehicle="${safe(k)}">${safe(k)}</button> <span class="dim">${v.map(safe).join(" · ")}</span></div>`).join("") : (model.unmatched?.length ? '<p class="note">已跟踪车辆，暂未确认跨镜头同车。灰色 L 编号仅在本镜头跟踪。</p>' : guidance(tab))) +
      (expandedVehicle ? model.facts.filter(f=>f.vehicle_id===expandedVehicle).map(renderFact).join("") : "")+
      (model.unmatched||[]).map(x=>`<div class="textrow dim">${display(name(x.camera??x[0]))}:L${safe(x.local_id??x[1])} · 未匹配</div>`).join("");
  }
  if (tab==="事实") {
    const hit=model.rows.find(e=>e.id==="HIT");
    const review=hit?`<div class="textrow">人工复核 · ${seconds(hit.time,1)} 秒 ${evidenceRange(["HIT"])}<br>${safe(model.reference.localization.note)}</div>`:"";
    return review+(model.facts.map(renderFact).join("") || guidance(tab));
  }
  let rows=model.rows;
  return `<div class="summary">${["fixed","multi"].map(mode=>{
    const m=model.modes[mode], label=mode==="fixed"?"单视角":"多视角";
    if(!m || m.status!=="ok") return `<div><span>${label}</span><span class="push"></span><span class="muted" title="${safe(m?.reason)}">${!model.frames?"未载入":mode==="multi" && model.modes.fixed?"缺少对齐视角":"待计算"}</span></div>`;
    return `<div><span>${label}</span><span class="mono push">${seconds(m.score,3)} / ${seconds(m.threshold,3)}</span><span class="${m.detected?"alarm":"clue"}">${m.detected?"疑似事故":"未检出事故"}</span></div>`;
  }).join("")}</div>` + (rows.length ? `<table><colgroup><col style="width:46px"><col><col style="width:49px"><col style="width:48px"></colgroup>
    <thead><tr><th>ID</th><th>事件</th><th>镜头</th><th>源帧</th></tr></thead><tbody>${rows.map(e=>`
      <tr class="${e.id===model.active?"selected":""}">
        <td class="mono"><button data-eid="${safe(e.id)}" aria-label="定位 ${safe(e.id)}">${safe(e.id)}</button></td>
        <td><button data-eid="${safe(e.id)}" class="${e.kind}">${safe((e.vehicles || []).map(shortVehicle).join(" "))} ${e.label==="collision_contact"?"接触复核帧":e.label.split(" / ").map(display).join(" / ")} · ${seconds(e.time,1)}s</button></td>
        <td>${safe(name(e.camera))}</td><td class="mono">${src(e.source_id)}</td>
      </tr>`).join("")}</tbody></table>`:'<p class="note">无可定位证据</p>');
}
function renderFact(f){
  const uncertain=f.predicate==="collision_contact" && f.value==="unknown";
  return `<div class="textrow"><span class="mono">${safe(f.fact_id)} ${safe(shortVehicle(f.vehicle_id))}</span> ${Number.isFinite(f.time_s)?seconds(f.time_s,1)+" 秒 · ":""}${uncertain?"疑似接触 · 待核实":display(f.predicate)+" · "+display(f.value)}${f.candidate_vehicle_ids?.length?"<br>"+f.candidate_vehicle_ids.map(id=>safe(shortVehicle(id))).join(" / "):""} <span class="dim">${uncertain?"":display(f.status)}</span><br>${evidenceRange(f.evidence || [],f.time_s)}</div>`;}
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
  const cams=model.cameras,big=model.camera;
  return `<div class="dock-playback" data-scroll="utility:时间轴">
    <div class="transport">
      <button data-step="-10" title="后退十帧" aria-label="后退十帧" ${model.frames?"":"disabled"}>≪</button>
      <button data-step="-1" title="上一帧 (←)" aria-label="上一帧" ${model.frames?"":"disabled"}>‹</button>
      <button data-play title="播放 / 暂停 (空格)" aria-label="${playing?"暂停":"播放"}" ${model.frames?"":"disabled"}>${playing?"Ⅱ":"▶"}</button>
      <button data-step="1" title="下一帧 (→)" aria-label="下一帧" ${model.frames?"":"disabled"}>›</button>
      <button data-step="10" title="前进十帧" aria-label="前进十帧" ${model.frames?"":"disabled"}>≫</button>
      <select class="speed" aria-label="播放倍速" title="播放倍速">${[.25,.5,.75,1,1.25,1.5,2,3,4].map(x=>`<option value="${x}" ${x===rate?"selected":""}>${x}×</option>`).join("")}</select>
      <time>${tc(model.independent?model.panels[big]?.time:model.time)}</time><span class="mono dim">${model.independent?src(model.panels[big]?.source):model.frame==null?"":"#"+model.frame}</span>
    </div>
    <div class="timeline">${model.independent?'<p class="note" style="grid-column:1/-1">使用各画面下方滑轨定位本地帧。</p>':`
      <div class="track-labels"><div>共同时间</div>${cams.map(c=>`<div>${safe(name(c))}</div>`).join("")}<div>候选窗口</div></div>
      <div class="tracks"><div class="ruler">${ruler()}</div>
        ${cams.map(c=>`<div>${model.coverage[c].map(([a,b])=>`<span class="segment" style="left:${progress(a)}%;width:max(2px,${progress(b)-progress(a)}%)"></span>`).join("")}</div>`).join("")}
        <div>${model.frames?model.rows.filter(e=>e.kind!=="evidence").map(e=>{
          const l=progress(findTime(e.start ?? e.time)),r=progress(findTime(e.time));
          return `<button class="cue ${e.kind}" style="left:${l}%;width:max(3px,${r-l}%)" data-eid="${safe(e.id)}" title="${safe(e.id)}"></button>`;
        }).join(""):""}</div>
        ${model.rows.filter(e=>e.kind==="impact" || (e.kind==="alarm" && e.id===model.mode.toUpperCase())).map(e=>`<button class="event-pin ${e.kind}" data-eid="${safe(e.id)}" style="left:${progress(findTime(e.time))}%" title="${e.kind==="impact"?"人工标注碰撞":"模型报警"} · ${seconds(e.time,1)} 秒"></button>`).join("")}
        ${model.frames?`<span class="needle" style="left:${progress(model.tick)}%"></span>`:""}</div>
      <div></div><input type="range" class="seek" min="0" max="${Math.max(0,model.frames-1)}" value="${model.tick}" aria-label="共同帧定位" ${model.frames?"":"disabled"}>`}
    </div>
  </div>`;
}
function infoPanel(){
  const selected=model.rows.find(e=>e.id===model.active);
  const perspective=model.panels[model.camera] || {};
  const row=(key,value)=>`<dt>${key}</dt><dd>${value}</dd>`;
  return `<dl class="dock-info" data-scroll="utility:定位信息">
    ${row("镜头",safe(name(model.camera)))}
    ${row("共同时间",`<time>${tc(model.time)}</time>`)}
    ${row("源帧",`<span class="mono">${src(perspective.source)}</span>`)}
    ${row("证据",selected?`<span class="${selected.kind==="alarm"?"alarm":"dim"}">${safe(selected.id)}${model.unmapped?" · 无对应源帧":""}</span>`:"—")}
    ${row("来源",safe(model.provenance.detection || model.footage || "—"))}</dl>`;
}
function pageBar(){
  return `<nav class="workspace-bar" aria-label="工作区页签"><div class="workspace-tabs" role="tablist" aria-label="工作区">
    ${pageSet().map(p=>`<button type="button" role="tab" class="workspace-tab ${p.id===pageID()?"on":""}" aria-selected="${p.id===pageID()}"
      data-page="${safe(p.id)}" data-drag-kind="board" data-drag-id="${safe(p.id)}" title="拖动换序 · 双击重命名">${safe(pageLabel(p))}</button>`).join("")}</div>
    <button class="workspace-add" type="button" data-new-page aria-label="新建工作区" title="点击新建；也可以把面板拖到这里">＋</button>
    <button class="workspace-spacer" type="button" data-new-page aria-label="把面板拖到这里创建工作区" tabindex="-1"><span>新建工作区</span></button>
    ${pageID()!=="review"?'<button type="button" class="workspace-close" data-close-page aria-label="关闭当前工作区并移回面板" title="关闭并把面板移回复核台">×</button>':""}</nav>`;
}
function render(){
  if(run) stopPlay();
  const scroll=new Map(Array.from(root.querySelectorAll("[data-scroll]")).map(e=>[e.dataset.scroll,e.scrollTop]));
  const active = document.activeElement;
  const focused = active?.dataset.eid || active?.dataset.panel || active?.dataset.camera || active?.dataset.page || null;
  const cams=model.cameras;
  root.innerHTML=`<div class="shell">
    <header class="header"><span class="logo">CrashLens</span><span class="sep"></span><span>事故复核台</span><span class="push"></span>
      <span class="mono">${safe(model.case)}</span><span class="tag">${safe(model.footage)}</span></header>
    ${verdict()}
    ${pageBar()}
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
  if (focused) Array.from(root.querySelectorAll("button")).find(b=>b.dataset.eid===focused || b.dataset.panel===focused || b.dataset.camera===focused || b.dataset.page===focused)?.focus({preventScroll:true});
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
    if(b.dataset.page){switchPage(b.dataset.page);return;}
    if("newPage" in b.dataset){newPage();return;}
    if("closePage" in b.dataset){closePage();return;}
    if ("resetLayout" in b.dataset) {resetLayout();return;}
    if (b.dataset.panel) {selectPanel(b.dataset.panel);return;}
    if (b.dataset.vehicle) {expandedVehicle=b.dataset.vehicle;render();return;}
    if (b.dataset.camera) {revealPanel(camID(b.dataset.camera));cmd("camera",{camera:b.dataset.camera});return;}
    if (b.dataset.mode) {cmd("mode",{value:b.dataset.mode==="independent"});return;}
    if (b.dataset.eid) {cmd("evidence",{id:b.dataset.eid});return;}
    if (b.dataset.step) {step(Number(b.dataset.step));return;}
    if ("play" in b.dataset) {if(playing) stopPlay();else {playing=true;b.textContent="Ⅱ";schedule();}return;}
  }
  const track=e.target.closest(".tracks");
  if (track && model.frames) {const r=track.getBoundingClientRect();cmd("seek",{index:Math.round((e.clientX-r.left)/r.width*(model.frames-1))});}
});
document.addEventListener("change", e=>{
  if(e.target.matches(".speed")) setRate(Number(e.target.value));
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
  const chosen=sentAction;
  const pick=next.camera && (!model || next.camera!==model.camera || chosen==="evidence");
  model=next;pending=false;sentAction=null;
  if(chosen==="prepare" && !next.streams) playing=false;
  if(pick && chosen==="evidence") revealPanel(camID(next.camera),false);
  else if(pick && chosen==="camera"){
    const panel=camID(next.camera);
    if(DockTree.group(currentTree(),panel)) updateTree(DockTree.activate(currentTree(),panel));
  }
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
const defaults=()=>({sources:null,inspector:null,primary:.677,top:.5,height:null,tree:null,pages:null,page:"review",cameras:[],mode:[],inspect:[]});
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
  if(Array.isArray(saved?.pages)) layout.pages=saved.pages.slice(0,24);
  if(typeof saved?.page==="string") layout.page=saved.page;
} catch { /* Embedding policy may disable local storage. */ }
function storeLayout(){try{localStorage.setItem(LAYOUT_KEY,JSON.stringify(layout));}catch{}}
function ordered(overrides, base){return [...new Set([...overrides,...base])].filter(x=>base.includes(x));}
const camID=c=>"camera:"+c;
const viewID=t=>"inspect:"+t;
const kindOf=id=>id.slice(0,id.indexOf(":"));
const valueOf=id=>id.slice(id.indexOf(":")+1);
const panelName=id=>kindOf(id)==="camera"?name(valueOf(id)):valueOf(id);
function presetTree(){
  const {leaf,split}=DockTree;
  const primary=model.camera;
  const cameras=ordered(layout.cameras,model.cameras);
  const small=cameras.filter(c=>c!==primary).map(c=>leaf([camID(c)]));
  const inspect=leaf(ordered(layout.inspect,INSPECT_NAMES).map(viewID),"inspect:证据");
  const others=small.length>1?split("y",layout.top,small[0],small[1]):small[0];
  const cameraGrid=split("x",layout.primary,primary?leaf([camID(primary)]):null,others);
  const source="utility:素材";
  const desktopTop=split("x",layout.sources||.092,leaf([source]),split("x",1-(layout.inspector||.18),cameraGrid,inspect));
  const mobileTop=split("y",.65,cameraGrid,leaf([source,...inspect.tabs],inspect.active));
  const timeline=leaf(["utility:时间轴"]);
  const info=leaf(["utility:定位信息"]);
  const bottom=narrow.matches?leaf([...timeline.tabs,...info.tabs]):split("x",.78,timeline,info);
  return split("y",.72,narrow.matches?mobileTop:desktopTop,bottom);
}
function pageSet(){
  const {leaf,sanitize,ids,deposit}=DockTree;
  const preset=presetTree(), available=ids(preset), seen=new Set();
  const stored=layout.pages || [{id:"review",name:"复核台",auto:false,tree:layout.tree||preset}];
  const unique=new Set();
  let pages=stored.filter(p=>{
    if(typeof p?.id!=="string" || !/^[a-z0-9-]+$/.test(p.id) || unique.has(p.id))return false;
    unique.add(p.id);return true;
  }).map(p=>({id:p.id,name:typeof p.name==="string"?p.name.trim().slice(0,40):"",
               auto:p.auto===true,tree:sanitize(p.tree,available,seen)}));
  if(!pages.some(p=>p.id==="review")) pages.unshift({id:"review",name:"复核台",tree:null,auto:false});
  let rootPage=pages.find(p=>p.id==="review");
  if(!seen.size && !rootPage.tree) rootPage.tree=preset;
  else{
    let missing=available.filter(id=>!seen.has(id));
    const info="utility:定位信息", timeline="utility:时间轴";
    if(missing.includes(info)){
      const owner=pages.find(p=>DockTree.group(p.tree,timeline));
      if(owner){owner.tree=deposit(owner.tree,leaf([info]),timeline,"right");missing=missing.filter(id=>id!==info);}
    }
    if(missing.length) rootPage.tree=deposit(rootPage.tree,leaf(missing),null,"right");
  }
  return pages;
}
function pageID(pages=pageSet()){return pages.some(p=>p.id===layout.page)?layout.page:"review";}
function currentTree(){const pages=pageSet();return pages.find(p=>p.id===pageID(pages)).tree;}
function updateTree(tree){const pages=pageSet();layout.pages=DockTree.boardTree(pages,pageID(pages),tree);}
function pageLabel(p){return p.auto && DockTree.ids(p.tree).length===1?panelName(DockTree.ids(p.tree)[0]):p.name || "工作区";}
function animatePage(){
  if(!motion.matches) root.querySelector(".dock-surface")?.animate([{opacity:.49,transform:"translateY(3px)"},{opacity:1,transform:"none"}],
    {duration:175,easing:"cubic-bezier(.23,.74,.2,1)"});
}
function switchPage(id,persist=true){
  if(id===pageID() || !pageSet().some(p=>p.id===id)) return;
  layout.page=id;
  if(persist) storeLayout();
  render();animatePage();
}
let nextPageId=0;
function addPage(pages,label="",auto=false){
  const id="page-"+Date.now().toString(36)+"-"+(++nextPageId).toString(36);
  return [...pages,{id,name:label||"工作区 "+(pages.length+1),auto,tree:null}];
}
function newPage(){
  const pages=pageSet();if(pages.length>=24)return;
  layout.pages=addPage(pages);
  switchPage(layout.pages.at(-1).id);
}
function closePage(){
  const id=pageID();if(id==="review")return;
  layout.pages=DockTree.mergePage(pageSet(),id,"review",null,"right");
  layout.page="review";storeLayout();render();animatePage();
}
function revealPanel(id,paint=true){
  const pages=pageSet();
  const owner=pages.find(p=>DockTree.group(p.tree,id));
  if(!owner) return;
  const moved=owner.id!==pageID(pages);
  layout.pages=DockTree.boardTree(pages,owner.id,DockTree.activate(owner.tree,id));
  layout.page=owner.id;storeLayout();
  if(paint){render();if(moved)animatePage();else animateView(id);}
}
function renderDock(node,path=""){
  if(!node)return '<div class="empty-board" data-empty-board>把面板标签拖到这里</div>';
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
    active==="utility:定位信息"?infoPanel():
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
    updateTree(DockTree.activate(tree,id));storeLayout();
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
  label.textContent=g.kind==="panel"?panelName(g.id):g.kind==="board"?pageLabel(pageSet().find(p=>p.id===g.id)):MODE_NAMES[g.id];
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
  let hover=null;
  const top=hit?.closest("[data-page]"),create=hit?.closest("[data-new-page]");
  if(g.kind==="panel" && (top || create)){
    const targetPage=top?.dataset.page;
    if(targetPage!==g.originPage){
      g.target=top||create;g.drop={action:top?"to-page":"new-page",page:targetPage};
      if(top && targetPage!==pageID()) hover=targetPage;
    }
  }else if(g.kind==="board" && top){
    if(top.dataset.page!==g.id){
      const r=top.getBoundingClientRect();
      g.target=top;g.drop={action:"reorder-page",page:top.dataset.page,before:g.x<r.left+r.width/2};
    }
  }else if((g.kind==="panel" || g.kind==="board") && (g.kind!=="board" || g.id!==pageID())){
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
      if(target && target!==g.id) g.drop={action:"dock",target,side,page:pageID()};
    }else{
      const blank=hit?.closest("[data-empty-board]");
      if(blank){g.target=blank;g.drop={action:"dock",target:null,side:"center",page:pageID()};}
    }
  }else if(g.kind==="mode"){
    const target=hit?.closest('[data-drag-kind="mode"]');
    if(target && target.dataset.dragId!==g.id){
      g.target=target;g.drop={target:target.dataset.dragId,side:"center"};
    }
  }
  if(g.hover!==hover){
    clearTimeout(g.hoverTimer);g.hover=hover;
    if(hover) g.hoverTimer=setTimeout(()=>{
      if(gesture!==g || g.hover!==hover) return;
      switchPage(hover,false);
      pointerDraw();
    },540);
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
function place(g,drop){
  const before=positions();
  if(g.kind==="panel"){
    let pages=pageSet();
    let destination=drop.page||pageID(pages);
    if(drop.action==="new-page"){
      if(pages.length>=24)return false;
      pages=addPage(pages,panelName(g.id),true);
      destination=pages.at(-1).id;
    }
    const origin=g.originPage||pageID(pages);
    const targetPage=pages.find(p=>p.id===destination);
    if(!targetPage || origin===destination && !drop.target)return false;
    // A quick drop over an existing workspace tab adds to its active tree;
    // hovering lets the operator choose an exact rectangle instead.
    const target=drop.target ?? DockTree.ids(targetPage.tree)[0];
    layout.pages=DockTree.transfer(pages,origin,destination,g.id,target,drop.side||"center");
    layout.page=destination;storeLayout();render();flip(before);animateView(g.id);
    if(kindOf(g.id)==="camera" && valueOf(g.id)!==model.camera){
      animationPanel=g.id;cmd("camera",{camera:valueOf(g.id)});
    }
    return true;
  }
  if(g.kind==="board"){
    const pages=pageSet(),source=pages.find(p=>p.id===g.id);
    if(!source)return false;
    if(drop.action==="reorder-page"){
      const next=pages.filter(p=>p.id!==g.id);
      const at=next.findIndex(p=>p.id===drop.page);
      if(at<0)return false;
      next.splice(at+(drop.before?0:1),0,source);layout.pages=next;
    }else{
      if(!source.tree || drop.page===g.id)return false;
      layout.pages=DockTree.mergePage(pages,g.id,drop.page,drop.target,drop.side);
      layout.page=drop.page;
    }
    storeLayout();render();flip(before);return true;
  }
  const list=ordered(layout.mode,Object.keys(MODE_NAMES));
  const i=list.indexOf(g.id),j=list.indexOf(drop.target);
  if(i<0 || j<0 || i===j) return false;
  list.splice(i,1);list.splice(j,0,g.id);
  layout.mode=list;storeLayout();render();flip(before);return true;
}
function tweakGrid(h,value,tree=currentTree()){
  const path=h.dataset.gridSplit;
  const ratio=clamp(value,.08,.92);
  updateTree(DockTree.ratioAt(tree,path,ratio));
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
             original:grid?layout.pages:layout[h.dataset.split]};
    root.classList.add("resizing");
    h.focus({preventScroll:true});e.preventDefault();
    h.setPointerCapture(e.pointerId);
  }else{
    const r=a.getBoundingClientRect();
    gesture={...start,kind:a.dataset.dragKind,id:a.dataset.dragId,originPage:pageID(),grabX:e.clientX-r.left,grabY:e.clientY-r.top};
  }
  stopPlay();
});
document.addEventListener("pointermove",e=>{
  const g=gesture;if(!g || e.pointerId!==g.pointer) return;
  g.x=e.clientX;g.y=e.clientY;
  if(!g.engaged && Math.hypot(g.x-g.startX,g.y-g.startY)>6){
    g.engaged=true;g.ghost=ghostFor(g);g.ghost.classList.add("lifted");
    g.anchor.classList.add("lift-source");root.classList.add("dragging");
    root.setPointerCapture(e.pointerId);
  }
  if(g.engaged && !draw) draw=requestAnimationFrame(pointerDraw);
});
function endGesture(e,commit){
  const g=gesture;
  if(!g || (e.pointerId!==undefined && e.pointerId!==g.pointer)) return;
  if(draw) cancelAnimationFrame(draw);
  if(g.engaged && commit && Number.isFinite(e.clientX)){g.x=e.clientX;g.y=e.clientY;pointerDraw();}
  draw=0;clearTimeout(g.hoverTimer);gesture=null;
  if(!g.engaged) return;
  skipClick=true;setTimeout(()=>{skipClick=false;},0);
  root.classList.remove("dragging","resizing");
  g.anchor.classList.remove("lift-source");g.target?.classList.remove("drop-target");
  if(g.target) delete g.target.dataset.dropSide;
  if(g.resize){
    if(commit) storeLayout();
    else if(g.grid){layout.pages=g.original;render();}
    else{layout[g.key]=g.original;applyLayout();}
  }else{
    const done=commit && g.drop && place(g,g.drop);
    if(!done && pageID()!==g.originPage) switchPage(g.originPage,false);
    const topTarget=done && g.drop?.action==="new-page"?targetFor({kind:"board"},pageID()):null;
    settle(g,topTarget || targetFor(g,g.id));
  }
  if(deferred){deferred=false;render();if(queued){const q=queued;queued=null;cmd(...q);}else schedule();}
}
document.addEventListener("pointerup",e=>endGesture(e,true));
document.addEventListener("pointercancel",e=>endGesture(e,false));
window.addEventListener("blur",()=>{if(gesture)endGesture({},false);});
document.addEventListener("click",e=>{if(e.detail && skipClick && root.contains(e.target)){e.preventDefault();e.stopImmediatePropagation();}},true);
root.addEventListener("dblclick",e=>{
  const board=e.target.closest("[data-page]");
  if(board){renamePage(board);return;}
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
  if(a?.dataset.dragKind==="board"){
    const {dragId:id}=a.dataset;
    const all=pageSet();
    const j=all.findIndex(p=>p.id===id);
    const next=all[j+sign];
    e.preventDefault();e.stopPropagation();
    if(next){
      if(e.altKey) place({kind:"board",id},{action:"reorder-page",page:next.id,before:sign<0});
      else switchPage(next.id);
      targetFor({kind:"board"},e.altKey?id:next.id)?.focus({preventScroll:true});
    }
    return;
  }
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
    place({kind,id},{target:next,side:sign<0?"before":"after"});
    const target=targetFor({kind},id);
    (target?.querySelector("button") || target)?.focus({preventScroll:true});
  }
});
function renamePage(button){
  const id=button.dataset.page,pages=pageSet(),current=pages.find(p=>p.id===id);
  if(!current)return;
  const input=document.createElement("input");
  input.className="workspace-name";input.maxLength=40;input.value=pageLabel(current);
  input.setAttribute("aria-label","工作区名称");button.replaceWith(input);input.focus();input.select();
  const done=save=>{
    const name=input.value.trim();
    if(save && name){layout.pages=pageSet().map(p=>p.id===id?{...p,name,auto:false}:p);storeLayout();}
    render();targetFor({kind:"board"},id)?.focus({preventScroll:true});
  };
  let cancelled=false;
  input.addEventListener("blur",()=>done(!cancelled),{once:true});
  input.addEventListener("keydown",e=>{
    if(e.key==="Enter"){e.preventDefault();input.blur();}
    if(e.key==="Escape"){e.preventDefault();cancelled=true;input.blur();}
  });
}
narrow.addEventListener("change",()=>{if(model && !gesture)render();});
new ResizeObserver(resize).observe(root);
send("streamlit:componentReady",{apiVersion:1});
