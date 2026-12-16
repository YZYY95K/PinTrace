// Optional jsdom test. No actual browser, network, EDA, or user files required.
const fs=require("node:fs");
const path=require("node:path");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {JSDOM,VirtualConsole}=require("jsdom");
const entry=path.resolve(process.argv[2]||"pintrace-out/demo/index.html");
const raw=fs.readFileSync(entry,"utf8");
const src=raw.split("<script>")[1].split("</script>")[0];
const hash=createHash("sha256").update(src).digest("base64");
assert.ok(raw.includes("script-src 'sha256-"+hash+"'"));
const errs=[];
const logs=new VirtualConsole().on("jsdomError",e=>errs.push(e.message));
const page=new JSDOM(raw,{runScripts:"dangerously",virtualConsole:logs,
  beforeParse(window){
    window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
    window.HTMLDialogElement.prototype.close=function(){this.open=false;};
  }
});
const doc=page.window.document;
const el=id=>doc.getElementById(id);
const click=id=>el(id).click();
const state=()=>el("proof").className;
const mode=k=>doc.querySelector('nav [data-mode="'+k+'"]').click();
assert.deepEqual(errs,[]);
assert.equal(el("interactive").hidden,false);
assert.equal(state(),"fail");
assert.equal(el("r4").checked,true);
click("r4");
assert.match(el("caption").textContent,/B00\b/);
assert.equal(state(),"fail");
click("jp1");
assert.equal(state(),"pass");
assert.ok(el("r4").disabled && el("r4").checked);
click("jp2");
assert.equal(state(),"pass");
click("jp1");
assert.match(el("path").textContent,/JP2.1 → JP2.2/);
click("policy");
assert.equal(state(),"fail");
assert.equal(el("report").getAttribute("href"),"B-one/report.html");
click("reset");
for(const [key,values] of Object.entries({A:"PPPPPFFF",C:"PFFPUFP",D:"PUFPF"})){
  mode(key);
  const steps=el("steps").children;
  assert.equal(steps.length,values.length);
  [...steps].forEach((b,i)=>{
    b.click();
    assert.equal(state(),{P:"pass",F:"fail",U:"unknown"}[values[i]]);
    assert.equal(b.getAttribute("aria-pressed"),"true");
    if(values[i]!=="U"){
      click("big");assert.ok(el("zoom").open);
      assert.ok(el("large").getAttribute("src").startsWith("data:image/png;base64,"));
      click("close");assert.equal(el("zoom").open,false);
    }else{
      assert.equal(el("scheme").hasAttribute("src"),false);
      assert.equal(el("photo").disabled,true);
    }
    for(const id of ["report","record"]){
      assert.ok(fs.statSync(path.resolve(path.dirname(entry),el(id).getAttribute("href"))).size>0);
    }
  });
}
for(const b1 of [false,true]) for(const b2 of [false,true]) for(const rule of [false,true]){
  mode("B");
  if(b1)click("jp1"); if(b2)click("jp2"); if(!rule)click("policy");
  assert.equal(state(),b1||(b2&&rule)?"pass":"fail");
}
assert.equal(el("times").children.length,2);
assert.match(el("times").textContent,/160\.976 s/);
assert.match(el("times").textContent,/3\.059 s/);
assert.deepEqual(errs,[]);
page.window.close();
console.log("OK  20 revision selections, 8 switch combinations, R4 control, zoom, links, CSP and cache results");
