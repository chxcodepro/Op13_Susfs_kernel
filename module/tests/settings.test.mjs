import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { execFileSync } from "node:child_process";

const source = fs.readFileSync(new URL("../webroot/index.html",import.meta.url),"utf8").split("<script>").pop().split("</script>")[0];
function harness(exec){
  const context = vm.createContext({KSU:{exec,toast(){}},document:{getElementById(){return {};}}});
  vm.runInContext(source.slice(0,source.indexOf("(async()=>{\n  try{if(KSU.fullScreen)")),context);
  return context;
}
test("a rejected write never updates the cache",async()=>{
  const ctx=harness(async()=>({errno:1,stderr:"refused"}));
  await assert.rejects(ctx.persistSettings([["charge_mode","pause"]]),/verified/);
  assert.equal(ctx.cfg("charge_mode","normal"),"normal");
});
test("a missing bridge result is not success",async()=>{
  const ctx=harness(async()=>({}));
  await assert.rejects(ctx.setCfg("profile","battery"));
  assert.equal(ctx.cfg("profile","balanced"),"balanced");
});
test("successful readback updates cache",async()=>{
  const ctx=harness(async command=>{
    assert.match(command,/config set 'profile' 'battery' && actual=\$\(ksud module config get 'profile'\)/);
    return {errno:0};
  });
  await ctx.setCfg("profile","battery");
  assert.equal(ctx.cfg("profile","balanced"),"battery");
});
test("shell stops before the next key when readback disagrees",{skip:process.platform==="win32"},async()=>{
  const ctx=harness(async command=>{
    const stub = 'ksud(){ if [ "$3" = get ]; then echo wrong; elif [ "$4" = theme ]; then echo unexpected; fi; }\n';
    const out=execFileSync("sh",["-c",stub+command+'\necho "$?"'],{encoding:"utf8"});
    assert.equal(out.trim(),"1");
    return {errno:1};
  });
  await assert.rejects(ctx.persistSettings([["profile","battery"],["theme","dark"]]),/verified/);
  assert.equal(ctx.cfg("theme","auto"),"auto");
});

test("a system reset after a successful command is reported",async()=>{
  const ctx=harness(async cmd=>({errno:0,stdout:cmd.endsWith(" zram-apply")?"17179869184\tActive: zstd · 16GB":"17179865088\tActive: zstd · 16GB"}));
  await assert.rejects(ctx.verifyZram(),/ZRAM changed/);
});
test("a stale success is cleared when swap changes later",async()=>{
  let live="17179869184\tActive: zstd · 16GB";
  const ctx=harness(async()=>({errno:0,stdout:live}));
  const box={dataset:{},classList:{add(){}}};
  ctx.document.getElementById=id=>id==="zramResult"?box:{};
  await ctx.verifyZram();
  assert.equal(box.dataset.verified,live);
  live="Swap inactive";
  await ctx.refreshZram();
  assert.equal(box.dataset.verified,undefined);
  assert.match(box.textContent,/changed/);
});
