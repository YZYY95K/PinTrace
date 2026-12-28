// Optional jsdom test. No actual browser, network, EDA, or user files required.
const fs=require("node:fs");
const path=require("node:path");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {JSDOM,VirtualConsole}=require("jsdom");
const {spawnSync}=require("node:child_process");
const {pathToFileURL}=require("node:url");
const template=fs.readFileSync(path.join(__dirname,"showcase.html.in"),"utf8").replace(/\r\n/g,"\n");
const renderer=spawnSync(process.env.PYTHON||"python",
  ["-B","-S","-X","utf8","-c","import sys; from pintrace.report import _SCRIPT; sys.stdout.buffer.write(_SCRIPT.encode())"],
  {cwd:path.join(__dirname,".."),encoding:"utf8",windowsHide:true});
assert.equal(renderer.status,0,renderer.stderr);
const entry=path.resolve(process.argv[2]||"pintrace-out/demo/index.html");
const raw=fs.readFileSync(entry,"utf8");
const src=raw.split("<script>")[1].split("</script>")[0];
const hash=createHash("sha256").update(src).digest("base64");
assert.ok(raw.includes("script-src 'sha256-"+hash+"'"));
const errs=[];
const logs=new VirtualConsole().on("jsdomError",e=>errs.push(e.message));
assert.equal(src,template.split("<script>")[1].split("</script>")[0]);
const page=new JSDOM(raw,{runScripts:"outside-only",virtualConsole:logs,
  beforeParse(window){
    window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
    window.HTMLDialogElement.prototype.close=function(){this.open=false;};
  }
});
page.window.eval(src);
const doc=page.window.document;
const el=id=>doc.getElementById(id);
const click=id=>el(id).click();
const state=()=>el("proof").className;
const mode=k=>doc.querySelector('nav [data-mode="'+k+'"]').click();
assert.deepEqual(errs,[]);
const payload=JSON.parse(el("data").textContent);
const checked=new Map();
function links(group,row){
  const folder=group+(row.id==="B00_control"?"-control":"");
  const html=el("report").getAttribute("href"), record=el("record").getAttribute("href");
  assert.equal(html,folder+"/report.html#snapshot="+encodeURIComponent(row.id));
  assert.equal(record,folder+"/report.json");
  const file=path.resolve(path.dirname(entry),html.split("#")[0]);
  const report=JSON.parse(fs.readFileSync(path.resolve(path.dirname(entry),record),"utf8"));
  const exact=report.snapshots.find(s=>s.id===row.id);
  assert.ok(exact);
  const {drawing,...expected}=row;
  const {elapsed_ms,...observed}=exact;
  assert.deepEqual(observed,expected);
  assert.equal(state(),exact.state);
  checked.set(html,{file,id:row.id,report});
}
function display(html,{file,id,report}){
  const {tool,...fields}=report;
  assert.ok(tool);
  const exact=report.snapshots.find(s=>s.id===id);
  const url=pathToFileURL(file);
  url.hash=html.split("#")[1];
  const view=new JSDOM(fs.readFileSync(file,"utf8"),{url:url.href,runScripts:"outside-only"});
  try {
    const sub=view.window.document;
    assert.deepEqual(JSON.parse(sub.getElementById("data").textContent),fields);
    assert.equal(sub.querySelector("script:not([type])").textContent,renderer.stdout);
    view.window.eval(renderer.stdout);
    const buttons=[...sub.querySelectorAll("#timeline button")];
    assert.equal(buttons.indexOf(sub.querySelector("#timeline [aria-pressed=true]")),
                 report.snapshots.indexOf(exact));
    assert.ok(sub.getElementById("proofTitle").textContent.includes(exact.id));
  } finally {view.window.close();}
}
assert.equal(el("interactive").hidden,false);
assert.equal(state(),"fail");
assert.equal(el("r4").checked,true);
links("B",payload.lab.B.B00_control);
// Follow the README: only restore the lower JP2, then remove its permission.
click("jp2");
links("B",payload.lab.B.B01);
assert.equal(state(),"pass");
click("policy");
links("B-one",payload.lab["B-one"].B01);
assert.equal(state(),"fail");
click("reset");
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
assert.equal(el("report").getAttribute("href"),"B-one/report.html#snapshot=B01");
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
    links(key,payload.cases[key][i]);
  });
}
for(const b1 of [false,true]) for(const b2 of [false,true]) for(const rule of [false,true]){
  mode("B");
  if(b1)click("jp1"); if(b2)click("jp2"); if(!rule)click("policy");
  assert.equal(state(),b1||(b2&&rule)?"pass":"fail");
  const group=rule?"B":"B-one";
  const code="B"+Number(b1)+Number(b2);
  if(code==="B00"){
    links(group,payload.lab[group].B00_control);
    click("r4");
    assert.equal(state(),"fail");
  }
  links(group,payload.lab[group][code]);
}
assert.equal(checked.size,30);
assert.equal(el("times").children.length,2);
assert.match(el("times").textContent,/160\.976 s/);
assert.match(el("times").textContent,/3\.059 s/);
assert.deepEqual(errs,[]);
page.window.close();
async function verifyReports(){
  for(const [html,task] of checked){
    display(html,task);
    // Let jsdom finish document events and release this view before opening the next.
    await new Promise(resolve=>setImmediate(resolve));
  }
  console.log("OK  30 distinct views, selected HTML versions, matching JSON, JP2 walkthrough, zoom, CSP and cache results");
}
verifyReports().catch(error=>{console.error(error);process.exitCode=1;});
