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
  assert.equal(wake.lang,"bn-BD");
  const unrelated = [{transcript:"আকাশের দিকে তাকাও"}];
  unrelated.isFinal = true;
  wake.onresult({resultIndex:0,results:[unrelated]});
  assert.ok(wake);
  const result = [{transcript:"এই এজ"}];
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
  const decoded=[], started=[];
  let release;
  audioCtx.decodeAudioData=async bytes=>{
    const id=new Uint8Array(bytes)[0];
    decoded.push(id);
    return id;
  };
  audioCtx.createBufferSource=()=>({
    connect(){},stop(){},
    start(){started.push(this.buffer);release=this.onended;}
  });
  enqueueAudioBase64("QQ==");
  enqueueAudioBase64("Qg==");
  enqueueAudioBase64("Qw==");
  await settle();
  assert.equal(decoded.join(","),"65,66");
  assert.equal(started.join(","),"65");
  release();
  await settle();
  assert.equal(decoded.join(","),"65,66,67");
  assert.equal(started.join(","),"65,66");
  stopPlayback();
  release();
  await settle();
  assert.equal(started.join(","),"65,66");
})()`,browser);
run.then(()=>{
  assert.equal(sends,0);
  assert.equal(played,0);
  assert.equal(recordingCount,3);
  console.log("Wake, disconnect, resume, interrupt, stop, ordered predecode and no replay passed.");
}).catch(err=>{console.error(err);process.exitCode=1});
