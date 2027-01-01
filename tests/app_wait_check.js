// How app.js follows an update, against stubs of the browser and a clock of its own:
// node app_wait_check.js <app.js>. One line per case, exit code 1 when one fails. Run by
// test_app_release.py.
const fs=require("fs"),vm=require("vm");const src=fs.readFileSync(process.argv[2],"utf8");
async function run(name, answers, want, {page=true, seconds=40}={}) {
  let now=0,q=[],loaded=0,asked=0;
  const parts=["running","updated","restored","aborted","failed interrupted"].map((on,i)=>({on,hidden:i>0,getAttribute:()=>on}));
  const el={getAttribute:()=>"/health",querySelectorAll:()=>parts};
  const document={addEventListener(){},querySelector:s=>s=="[data-update]"&&page?el:null,getElementById:()=>null};
  const window={addEventListener(){},setTimeout:(f,ms)=>q.push([now+ms,f]),location:{reload:()=>loaded++},
    fetch:async()=>{asked++;const a=answers(now/1000);if(a==="down")throw new TypeError("down");return {json:async()=>({app:"spine-app",update:a})}}};
  class Element{};class HTMLInputElement{};
  vm.runInNewContext(src,{document,window,navigator:{},Element,HTMLInputElement,AbortSignal:{timeout:()=>null},Date:{now:()=>now},Promise});
  const flush=()=>new Promise(r=>setImmediate(r));
  await flush();
  while(q.length&&now<seconds*1000){const [t,f]=q.shift();now=t;f();await flush()}
  const got=`${parts.filter(p=>!p.hidden).map(p=>p.on)} at ${now/1000}s${loaded?", loaded anew":""}${asked?"":", never asked"}`;
  console.log(got===want?"ok  ":"FAIL",name,"->",got);if(got!==want)process.exitCode=1}
(async()=>{
 const then=end=>t=>t<2?"running":t<20?"down":t<25?"running":end;
 await run("it worked",then("updated"),"updated at 25s");
 await run("the former version is back",then("restored"),"restored at 25s");
 await run("failed",then("failed"),"failed interrupted at 25s");
 await run("the helper died",then("interrupted"),"failed interrupted at 25s");
 await run("the helper gave up",then("aborted"),"aborted at 25s");
 await run("the preparation failed",t=>t<5?"running":"refused","running at 5s, loaded anew");
 await run("never back",()=>"down","failed interrupted at 700s",{seconds:700});
 await run("late",t=>t<650?"down":"updated","updated at 650s",{seconds:700});
 await run("no update",()=>"down","running at 0s, never asked",{page:false});
})();
