export default function recorder({parentElement, data, setStateValue}) {
  const find = selector => parentElement.querySelector(selector);
  const button = find("button"), input = find("select"), meter = find("meter");
  const status = find("[role=status]"), time = find("time");
  const devices = navigator.mediaDevices;
  let current = null, disposed = false;
  const report = (text, error=false) => {
    status.textContent = text;
    status.dataset.error = String(error);
  };
  const errors = {
    NotAllowedError:"মাইক্রোফোনের অনুমতি নেই। ব্রাউজার ও সিস্টেমে Microphone Allow করে আবার চেষ্টা করুন।",
    SecurityError:"এই ব্রাউজারে মাইক্রোফোন বন্ধ। Chrome বা Safari ব্যবহার করুন।",
    NotFoundError:"মাইক্রোফোন পাওয়া যায়নি। ইনপুট ডিভাইস সংযুক্ত করুন।",
    NotReadableError:"মাইক চালু হয়নি। অন্য অ্যাপ মাইক ব্যবহার করলে সেটি বন্ধ করে আবার চেষ্টা করুন।",
    OverconstrainedError:"এই মাইকটি পাওয়া যাচ্ছে না। Default microphone নির্বাচন করুন।",
    AbortError:"মাইক সংযোগ বিচ্ছিন্ন হয়েছে। আবার চেষ্টা করুন।"
  };
  function failure(err) {
    report(errors[err.name] || "অডিও চালু হয়নি ("+err.name+")। অন্য মাইক বা ব্রাউজার ব্যবহার করুন।",true);
  }
  async function list() {
    if (!devices?.enumerateDevices) return;
    try {
      const all = await devices.enumerateDevices();
      if (disposed) return;
      const id = input.value;
      input.length = 1;
      for (const item of all) {
        if (item.kind==="audioinput" && item.deviceId && item.deviceId!=="default")
          input.add(new Option(item.label || "Microphone "+input.length,item.deviceId));
      }
      input.value = id;
      if (input.selectedIndex<0) input.selectedIndex=0;
    } catch { /* The default input is usable before device names are available. */ }
  }
  function release(take) {
    if (current!==take) return;
    current=null;
    clearTimeout(take.timeout);
    if (take.processor) {
      take.processor.onaudioprocess=null;
      take.processor.disconnect();
    }
    take.source?.disconnect();
    take.stream?.getTracks().forEach(track=>track.stop());
    take.ctx?.close().catch(()=>{});
    input.disabled=false;
    meter.value=0;
    button.textContent="● Record";
    button.dataset.active="false";
    button.setAttribute("aria-label","Record "+data.label);
  }
  function finish(take) {
    if (take!==current) return;
    release(take);
    const seconds=take.count/take.rate;
    if (!take.count || seconds<data.min) {
      report("কমপক্ষে "+data.min+" সেকেন্ড রেকর্ড করুন।",true);
      return;
    }
    if (take.peak<0.002) {
      report("শব্দ পাওয়া যায়নি। মিউট বন্ধ করে সঠিক মাইক বেছে নিন।",true);
      return;
    }
    const encoded=encodeWav(take.samples.subarray(0,take.count),take.rate);
    report("রেকর্ড সম্পন্ন। নিচে অডিও শুনে নিন।");
    setStateValue("wav",encoded);
  }
  async function start() {
    if (!window.isSecureContext) return report("মাইক চালু করতে HTTPS অথবা localhost ব্যবহার করুন।",true);
    if (!devices?.getUserMedia) return report("এখানে মাইক সাপোর্ট নেই। Chrome বা Safari-তে খুলুন।",true);
    const take=current={count:0,peak:0};
    input.disabled=true;
    time.textContent="00:00";
    button.textContent="Cancel";
    button.setAttribute("aria-label","Cancel "+data.label);
    report("মাইক্রোফোন ব্যবহারের অনুমতি দিন…");
    try {
      const Audio=window.AudioContext || window.webkitAudioContext;
      take.ctx=new Audio();
      const resumed=take.ctx.resume();
      resumed.catch(()=>{});
      const stream=await devices.getUserMedia({audio:input.value?{deviceId:{exact:input.value}}:true,video:false});
      if (current!==take) {stream.getTracks().forEach(track=>track.stop()); return;}
      take.stream=stream;
      list();
      take.timeout=setTimeout(()=>{
        if (current===take) {release(take);report("মাইক থেকে অডিও আসছে না। ইনপুট ডিভাইস বদলান।",true);}
      },(data.max+4)*1000);
      await resumed;
      if (current!==take) return;
      take.rate=take.ctx.sampleRate;
      take.samples=new Float32Array(take.rate*data.max);
      take.source=take.ctx.createMediaStreamSource(stream);
      // Capture raw PCM at the hardware rate, independent of MediaRecorder codecs.
      take.processor=take.ctx.createScriptProcessor(2048,1,1);
      take.processor.onaudioprocess=e=>{
        if (take!==current) return;
        const block=e.inputBuffer.getChannelData(0).subarray(0,take.samples.length-take.count);
        take.samples.set(block,take.count);
        take.count+=block.length;
        let peak=0;
        for (const value of block) peak=Math.max(peak,Math.abs(value));
        meter.value=Math.min(1,peak*4);
        take.peak=Math.max(take.peak,peak);
        const secs=Math.floor(take.count/take.rate);
        time.textContent="00:"+String(secs).padStart(2,"0");
        if (take.count===take.samples.length) finish(take);
      };
      stream.getAudioTracks()[0].onended=()=>{
        if (take!==current) return;
        if (take.count>=data.min*take.rate) finish(take);
        else {release(take);failure({name:"AbortError"});}
      };
      take.source.connect(take.processor);
      take.processor.connect(take.ctx.destination);
      button.textContent="■ Stop";
      button.dataset.active="true";
      button.setAttribute("aria-label","Stop "+data.label);
      report("রেকর্ড হচ্ছে · "+data.min+"–"+data.max+" সেকেন্ড। সর্বোচ্চ সময়ে নিজে থামবে।");
    } catch(err) {
      if (current===take) {release(take);failure(err);}
    }
  }
  button.setAttribute("aria-label","Record "+data.label);
  button.onclick=()=>{
    if (!current) start();
    else if (current.processor) finish(current);
    else {release(current);report("বাতিল হয়েছে।");}
  };
  list();
  devices?.addEventListener?.("devicechange",list);
  return ()=>{
    disposed=true;
    devices?.removeEventListener?.("devicechange",list);
    if (current) release(current);
    button.onclick=null;
  };
}

function encodeWav(samples,rate) {
  const count=Math.round(samples.length*24000/rate);
  const bytes=new Uint8Array(44+count*2), view=new DataView(bytes.buffer);
  const tag=(offset,s)=>[...s].forEach((c,i)=>bytes[offset+i]=c.charCodeAt(0));
  tag(0,"RIFF"); view.setUint32(4,bytes.length-8,true); tag(8,"WAVEfmt ");
  view.setUint32(16,16,true); view.setUint16(20,1,true); view.setUint16(22,1,true);
  view.setUint32(24,24000,true); view.setUint32(28,48000,true);
  view.setUint16(32,2,true); view.setUint16(34,16,true);
  tag(36,"data"); view.setUint32(40,count*2,true);
  for (let i=0;i<count;i++) {
    const from=Math.floor(i*rate/24000),to=Math.min(samples.length,Math.max(from+1,Math.floor((i+1)*rate/24000)));
    let sum=0;
    for (let j=from;j<to;j++) sum+=samples[j];
    view.setInt16(44+i*2,Math.round(32767*Math.max(-1,Math.min(1,sum/(to-from)))),true);
  }
  let binary="";
  for (let i=0;i<bytes.length;i+=8192) binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(binary);
}
