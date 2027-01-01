// How app.js waits for Spine during an update, against stubs of the browser and a clock of its own:
// node app_wait_check.js <app.js>. One line per case, exit code 1 when one fails. Run by
// test_app_release.py.
const fs=require("fs"),vm=require("vm");const src=fs.readFileSync(process.argv[2],"utf8");
async function run(name, answers, {wait=true, sendError=false, seconds=40, want}={}) {
  let now=0,q=[],gone=null,i=0;const stuck={hidden:true},ls={};
  const attrs={"data-update-health":"/health","data-update-step":"/release/step","data-update-home":"/#release"};
  const el={getAttribute:k=>attrs[k],hasAttribute:k=>k in attrs};
  const document={addEventListener:(n,f)=>(ls[n]=ls[n]||[]).push(f),querySelector:s=>s=="[data-update-wait]"?(wait?el:null):s=="[data-update-stuck]"?stuck:null,getElementById:()=>null};
  const window={addEventListener(){},setTimeout:(f,ms)=>q.push([now+ms,f]),location:{replace:u=>gone=u},
    fetch:async u=>{const a=answers(now/1000,u);if(a==="down")throw new TypeError("down");return {status:a.status||200,headers:{get:()=>a.redirect||null}}}};
  class Element{};class HTMLInputElement{};
  vm.runInNewContext(src,{document,window,navigator:{},Element,HTMLInputElement,AbortSignal:{timeout:()=>null},Date:{now:()=>now},Promise});
  const flush=()=>new Promise(r=>setImmediate(r));
  await flush();
  let prevented=null;
  if(sendError){ls["htmx:sendError"].forEach(f=>f({detail:{elt:el}}));prevented=false;
    ls["htmx:beforeRequest"].forEach(f=>f({detail:{elt:el},preventDefault(){prevented=true}}));await flush()}
  while(q.length&&gone===null&&now<seconds*1000){q.sort((a,b)=>a[0]-b[0]);const [t,f]=q.shift();now=t;f();await flush();await flush()}
  const got=`${gone} at ${now/1000}s, stuck ${stuck.hidden?"hidden":"shown"}${prevented===null?"":", htmx held "+prevented}`;
  console.log(got===want?"ok  ":"FAIL",name,"->",got);if(got!==want)process.exitCode=1}
(async()=>{
 const same={},over={redirect:"/#release"};
 await run("back, cookie there",(t)=>t<2?same:t<20?"down":over,{want:"/#release at 20s, stuck hidden"});
 await run("back, cookie after 3 s",(t,u)=>t<2?same:t<20?"down":u=="/health"?{}:t<23?{status:401}:over,{want:"/#release at 23s, stuck hidden"});
 await run("back in another browser",(t,u)=>t<2?same:t<20?"down":u=="/health"?{}:{status:401},{want:"/#release at 34s, stuck hidden"});
 // Spine comes, goes again (the way back) and comes once more: each time the cookie gets its time.
 await run("gone twice",(t,u)=>t<2?same:t<20?"down":t>=30&&t<40?"down":u=="/health"?{}:t<50?{status:401}:over,{seconds:80,want:"/#release at 50s, stuck hidden"});
 await run("helper gave up",(t,u)=>u=="/health"?{}:t<5?same:over,{want:"/#release at 5s, stuck hidden"});
 await run("same Spine answers on",()=>same,{want:"null at 40s, stuck hidden"});
 await run("never back",()=>"down",{seconds:700,want:"null at 700s, stuck shown"});
 await run("late, after stuck",(t)=>t<650?"down":over,{seconds:700,want:"/#release at 650s, stuck shown"});
 await run("gone before the step said so",(t)=>t<9?"down":over,{wait:false,sendError:true,want:"/#release at 9s, stuck hidden, htmx held true"});
 await run("no update",()=>"down",{wait:false,want:"null at 0s, stuck hidden"});
})();
