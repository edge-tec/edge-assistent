// Simulate browser microphone input without recording personal audio.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const {execFileSync}=require("node:child_process");
const source=fs.readFileSync("ui/clone_recorder.js","utf8");
const recorder=new Function(source.replace("export default ","")+";return recorder;")();
let deny=false, closed=0, proc;
const track={stop(){closed++}};
global.window={isSecureContext:true,AudioContext:class {
  sampleRate=48000;
  async resume(){}
  async close(){}
  createMediaStreamSource(){return {connect(){},disconnect(){}}}
  createScriptProcessor(){return proc={connect(){},disconnect(){}}}
}};
Object.defineProperty(global,"navigator",{value:{mediaDevices:{
 async getUserMedia(){if(deny)throw {name:"NotAllowedError"};return {getTracks:()=>[track],getAudioTracks:()=>[track]}}
}}});
const settle=()=>new Promise(resolve=>setImmediate(resolve));
async function run(min,max,seconds,volume,expected) {
 const elements={},values=[];
 const parentElement={querySelector:key=>elements[key]??={dataset:{},setAttribute(){}}};
 const cleanup=recorder({parentElement,data:{min,max,label:"test"},setStateValue:(k,v)=>values.push(v)});
 elements.button.onclick();
 await settle();
 if(deny)assert.ok(elements["[role=status]"].textContent.includes("অনুমতি"));
 else {
   const block=new Float32Array(4800).fill(volume);
   for(let i=0;i<seconds*10;i++)proc.onaudioprocess?.({inputBuffer:{getChannelData:()=>block}});
   if(proc.onaudioprocess)elements.button.onclick();
 }
 assert.equal(values.length,expected?1:0);
 if(expected) {
   const check="import sys;from ui.clone_recorder import decode_recording;print(decode_recording(sys.stdin.read(),"+min+","+max+")[1])";
   const duration=execFileSync(process.env.PYTHON||"python",["-c",check],{input:values[0],encoding:"utf8"});
   assert.equal(Number(duration),Math.min(max,seconds));
 }
 cleanup();
}
(async()=>{
 await run(10,30,12,.3,true);
 await run(5,20,21,.3,true);
 await run(10,30,31,.3,true);
 await run(10,30,2,.3,false);
 await run(5,20,6,0,false);
 deny=true;
 await run(5,20,0,0,false);
 assert.equal(closed,5);
 console.log("WAV roundtrip, sample and consent limits, silence, permission denial and cleanup passed.");
})().catch(err=>{console.error(err);process.exitCode=1});
