"use strict";

// A leaf is a tab stack; a split consumes the entire parent rectangle.
const DockTree=(()=>{
  const leaf=(tabs,active=tabs[0])=>({tabs,active:tabs.includes(active)?active:tabs[0]});
  const split=(axis,ratio,a,b)=>a && b ? {axis,ratio,a,b} : a || b || null;
  const ids=n=>!n?[]:n.tabs?n.tabs:[...ids(n.a),...ids(n.b)];
  const group=(node,id)=>!node?null:node.tabs?node.tabs.includes(id)?node:null:group(node.a,id)||group(node.b,id);
  const mapGroup=(node,id,fn)=>!node?null:node.tabs?node.tabs.includes(id)?fn(node):node:
    split(node.axis,node.ratio,mapGroup(node.a,id,fn),mapGroup(node.b,id,fn));
  const activate=(tree,id)=>mapGroup(tree,id,n=>n.active===id?n:leaf(n.tabs,id));
  const without=(node,id)=>mapGroup(node,id,n=>{
    const tabs=n.tabs.filter(t=>t!==id);
    return tabs.length?leaf(tabs,n.active):null;
  });
  function sanitize(node,allowed,seen=new Set(),depth=0){
    if(!node || depth>15) return null;
    if(Array.isArray(node.tabs)){
      const tabs=node.tabs.filter(t=>{
        if(!allowed.includes(t) || seen.has(t)) return false;
        seen.add(t);return true;
      });
      return tabs.length?leaf(tabs,node.active):null;
    }
    if(node.axis!=="x" && node.axis!=="y") return null;
    const ratio=typeof node.ratio==="number" && Number.isFinite(node.ratio)?Math.max(.08,Math.min(.92,node.ratio)):.5;
    return split(node.axis,ratio,sanitize(node.a,allowed,seen,depth+1),sanitize(node.b,allowed,seen,depth+1));
  }
  function insert(tree,source,target,side){
    const was=group(tree,source);
    const to=group(tree,target);
    if(!was || !to || source===target) return tree;
    const cleaned=without(tree,source);
    return deposit(cleaned,leaf([source]),target,side);
  }
  function deposit(tree,incoming,target,side){
    if(!incoming) return tree;
    if(!tree) return incoming;
    if(!group(tree,target)) target=ids(tree)[0];
    return mapGroup(tree,target,n=>{
      if(side==="center" || side==="before" || side==="after"){
        const tabs=n.tabs.slice();
        const idx=side==="center"?tabs.length:tabs.indexOf(target)+(side==="after"?1:0);
        const added=ids(incoming);
        tabs.splice(idx,0,...added);
        return leaf(tabs,incoming.active || added[0]);
      }
      const axis=side==="left" || side==="right"?"x":"y";
      const first=side==="left" || side==="top";
      return split(axis,first?.42:.58,first?incoming:n,first?n:incoming);
    });
  }
  const boardTree=(pages,id,tree)=>pages.map(p=>p.id===id?{...p,tree}:p);
  function transfer(pages,origin,destination,source,target,side="center"){
    const from=pages.find(p=>p.id===origin),to=pages.find(p=>p.id===destination);
    if(!from || !to || !group(from.tree,source)) return pages;
    if(origin===destination) return boardTree(pages,origin,insert(from.tree,source,target,side));
    const shortened=without(from.tree,source);
    return boardTree(boardTree(pages,origin,shortened),destination,deposit(to.tree,leaf([source]),target,side))
      .filter(p=>p.id!==origin || shortened || p.id==="review");
  }
  function mergePage(pages,origin,destination,target,side){
    const from=pages.find(p=>p.id===origin),to=pages.find(p=>p.id===destination);
    if(!from || !to || origin===destination) return pages;
    return boardTree(boardTree(pages,origin,null),destination,deposit(to.tree,from.tree,target,side))
      .filter(p=>p.id!==origin || p.id==="review");
  }
  const at=(tree,path)=>[...path].reduce((n,key)=>n?.[key],tree);
  const ratioAt=(tree,path,ratio)=>!path?{...tree,ratio}:
    {...tree,[path[0]]:ratioAt(tree[path[0]],path.slice(1),ratio)};
  return {leaf,split,ids,group,activate,sanitize,insert,at,ratioAt,without,deposit,boardTree,transfer,mergePage};
})();
if(typeof module!=="undefined") module.exports=DockTree;
