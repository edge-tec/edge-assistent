// Execute the rendered widget in Node with simulated browser permissions, audio and network.
const vm = require("node:vm");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const html = execFileSync(process.env.PYTHON || "python", ["-c",
  "from ui.voice_tab import LIVE_VOICE_WIDGET_HTML as page;print(page)"],{encoding:"utf8"});
const js = html.split("<script>")[1].split("</script>")[0];
const element = ()=>({style:{},classList:{contains(){return false},toggle(){}},addEventListener(){},getContext(){},setAttribute(){},prepend(){},replaceChildren(){},append(){}});
const nodes = {};
const handlers = {};
let recordingCount = 0, sends = 0, played = 0;
class Recorder {
  static isTypeSupported(){return true}
  start(){this.state='recording'; recordingCount++}
  stop(){this.state='inactive';if(this.onstop)this.onstop()}
}
class Context {
  createAnalyser(){return {connect(){}}}
  createMediaStreamSource(){return {connect(){}}}
  async decodeAudioData(){return {}}
  createBufferSource(){return {connect(){},start(){played++}}}
}
const browser = {
  localStorage:{getItem(){return "light"}},
  SpeechRecognition:class {start(){} abort(){}},
  AudioContext:Context,MediaRecorder:Recorder,
  navigator:{userAgent:"mock",mediaDevices:{getUserMedia:async()=>({getTracks:()=>[]})}},
  matchMedia:()=>({matches:false}),addEventListener:(key,fn)=>handlers[key]=fn,
  document:{getElementById:id=>nodes[id]??=element(),querySelector:element,
            createElement:element,addEventListener(){},body:element()},
  setInterval(){},clearInterval(){},setTimeout(){},clearTimeout(){},requestAnimationFrame(){},
  settle:()=>new Promise(resolve=>setImmediate(resolve)),confirm:()=>true,Headers,AbortController,TextDecoder,atob,assert,console,
  fetch:async(url,options)=>{
    if(options.method==="POST")sends++;
    return {status:200,ok:true,json:async()=>({items:[],reminders:[],remember:false})};
  }
};
browser.window = browser;
const run = vm.runInNewContext(js+'\n(async()=>{'+`
  await probe();
  await wakeBtn.onclick();
  assert.ok(wake);
  const result = [{transcript:"Hey Edge"}];
  result.isFinal = true;
  wake.onresult({resultIndex:0,results:[result]});
  await settle();
  assert.equal(wake,null);
  assert.ok(liveMode,statusEl.textContent);
  assert.equal(mediaRecorder.state,"recording");
  speechDetected = true;
  audioChunks = ["recorded"];
  loseConnection();
  assert.equal(mediaRecorder,null);
  await probe();
  assert.equal(mediaRecorder.state,"recording");
  discardRecorder();
  enqueueAudioBase64("QQ==");
  interruptAndListen();
  await Promise.resolve();await Promise.resolve();
  assert.equal(isPlayingQueue,false);
  assert.equal(mediaRecorder.state,"recording");
  stopLiveMode();
  assert.equal(liveMode,false);
  assert.equal(micStream,null);
})()`,browser);
run.then(()=>{
  assert.equal(sends,0);
  assert.equal(played,0);
  assert.equal(recordingCount,3);
  console.log("Wake, disconnect, resume, interrupt, stop and no replay passed.");
}).catch(err=>{console.error(err);process.exitCode=1});
