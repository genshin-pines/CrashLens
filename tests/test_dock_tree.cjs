"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const D=require("../dashboard_ui/dock-tree.js");

test("merge tabs, preserve active tab, and compact the vacated rectangle",()=>{
  const tree=D.split("x",.6,D.leaf(["source"]),D.leaf(["camera","report"],"report"));
  const after=D.insert(tree,"source","report","center");
  assert.deepEqual(after,{tabs:["camera","report","source"],active:"source"});
  assert.deepEqual(D.activate(after,"report"),{tabs:["camera","report","source"],active:"report"});
  assert.deepEqual(D.insert(after,"camera","source","after").tabs,["report","source","camera"]);
});

test("source and destination split in all four directions, with every panel kept once",()=>{
  const input=D.leaf(["timeline","source","camera"],"camera");
  for(const side of ["top","right","bottom","left"]){
    const result=D.insert(input,"timeline","source",side);
    assert.equal(result.axis,["left","right"].includes(side)?"x":"y");
    assert.equal((["left","top"].includes(side)?result.a:result.b).active,"timeline");
    assert.deepEqual(D.ids(result).sort(),["camera","source","timeline"]);
  }
});

test("stored layout drops duplicates and unavailable panels without leaving blank leaves",()=>{
  const input={axis:"x",ratio:5,a:{tabs:["invalid","camera","camera"],active:"invalid"},b:{tabs:["camera"]}};
  assert.deepEqual(D.sanitize(input,["camera"]),{tabs:["camera"],active:"camera"});
  const tree=D.split("y",.7,D.split("x",.5,D.leaf(["a"]),D.leaf(["b"])),D.leaf(["c"]));
  assert.equal(D.at(D.ratioAt(tree,"a",.63),"a").ratio,.63);
  assert.equal(tree.a.ratio,.5);
});
