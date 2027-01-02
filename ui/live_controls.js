// This script is embedded in the standalone page and the authenticated dashboard.
const wakeBtn = document.getElementById("wakeBtn");
const contextToggle = document.getElementById("contextToggle");
const connection = document.getElementById("connection");
const approvals = document.getElementById("approvals");
const SpeechEngine = window.SpeechRecognition || window.webkitSpeechRecognition;
let wake = null, probeTimer, reconnectDelay = 1000, disconnected = false;
let openingMic = false, micEpoch = 0, playbackEpoch = 0, probeEpoch = 0;

function disableWake() {
  const previous = wake;
  wake = null;
  if (previous) {
    previous.onend = null;
    previous.abort();
  }
  wakeBtn.textContent = SpeechEngine ? "এই এজ · চালু করুন" : "এই ব্রাউজারে Wake Word নেই";
  wakeBtn.setAttribute("aria-pressed","false");
}
if (!SpeechEngine) {
  disableWake();
  wakeBtn.disabled = true;
}
wakeBtn.onclick = async () => {
  if (wake) return disableWake();
  if (disconnected) return;
  if (liveMode || openingMic || isBusy) return setState("", "আগে লাইভ কথোপকথন বন্ধ করুন।");
  if (!confirm("ট্যাব খোলা থাকলে ব্রাউজার ‘এই এজ’, ‘শোনো’, ‘এজ অ্যাসিস্ট্যান্ট’ বা ‘Hey Edge’ শুনবে। ব্রাউজারের ভয়েস সেবা অডিও অনলাইনে প্রক্রিয়া করতে পারে। চালু করবেন?")) return;
  await ensureAudioContextUnlocked();
  const listener = new SpeechEngine();
  wake = listener;
  listener.lang = "bn-BD";
  listener.continuous = true;
  listener.interimResults = false;
  listener.onresult = e => {
    if (listener !== wake) return;
    for (let i=e.resultIndex;i<e.results.length;i++) {
      if (e.results[i].isFinal && /(?:^|[\s,])(?:hey[\s,]+edge|(?:এই|হে)\s*এজ|শোনো|শুনো|এজ\s*অ্যাসিস্ট্যান্ট)(?=$|[\s,.!?।])/i.test(e.results[i][0].transcript)) {
        disableWake();
        startLiveMode();
        break;
      }
    }
  };
  listener.onerror = e => {
    if (listener !== wake || e.error === "no-speech") return;
    disableWake();
    setState("", "Wake Word বন্ধ হয়েছে। মাইক্রোফোনের অনুমতি ও নেটওয়ার্ক পরীক্ষা করুন।");
  };
  const arm = () => {
    if (listener !== wake) return;
    try {
      listener.start();
      wakeBtn.textContent = "শুনছি · Hey Edge বন্ধ করুন";
      wakeBtn.setAttribute("aria-pressed","true");
    } catch { disableWake(); }
  };
  listener.onend = () => setTimeout(arm,800);
  arm();
};

function loseConnection() {
  if (!disconnected) {
    disableWake();
    disconnected = true;
    stopPlayback();
    discardRecorder();
    isBusy = false;
    setState("", "সংযোগ বিচ্ছিন্ন। শেষ নির্দেশ আবার পাঠানো হবে না।");
  }
  connection.setAttribute("data-state","offline");
  connection.textContent = "অফলাইন · আবার চেষ্টা চলছে";
  clearTimeout(probeTimer);
  probeTimer = setTimeout(probe,reconnectDelay);
  reconnectDelay = Math.min(30000,reconnectDelay*2);
}

async function probe() {
  const seq = ++probeEpoch;
  clearTimeout(probeTimer);
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(),5000);
  try {
    const r = await edgeFetch(API_BASE+"/voice/context",{cache:"no-store",signal:controller.signal});
    if (seq !== probeEpoch) return;
    if (r.status===401) {
      stopLiveMode();
      disableWake();
      connection.setAttribute("data-state","offline");
      connection.textContent = "আবার লগইন করুন";
      return;
    }
    if (!r.ok) throw Error();
    const data = await r.json();
    if (seq !== probeEpoch) return;
    contextToggle.checked = data.remember;
    contextToggle.disabled = false;
    connection.setAttribute("data-state","online");
    connection.textContent = "● Online";
    if (disconnected) {
      disconnected = false;
      reconnectDelay = 1000;
      setState("", "সংযোগ ফিরেছে। নতুন নির্দেশ দিন।");
      if (liveMode) beginListeningTurn();
    }
    refreshApprovals();
    refreshProactiveAlerts();
    probeTimer = setTimeout(probe,20000);
  } catch { if (seq===probeEpoch) loseConnection(); }
  finally { clearTimeout(timer); }
}
window.addEventListener("offline",()=>{probeEpoch++;loseConnection();});
window.addEventListener("online",probe);
window.addEventListener("pagehide",()=>{disableWake();stopLiveMode();stopGeminiLiveCall();clearTimeout(probeTimer);});
window.addEventListener("pageshow",probe);

async function changeContext(clear) {
  contextToggle.disabled = true;
  try {
    const r = await edgeFetch(API_BASE+"/voice/context",{
      method:"POST",needsPin:clear,headers:{"Content-Type":"application/json"},
      body:JSON.stringify({remember:contextToggle.checked,clear})
    });
    if (!r.ok) throw Error();
    if (clear) {
      feedEl.replaceChildren();
      sessionId = "edge_" + crypto.randomUUID();
      setState("", "কথার ইতিহাস মুছে ফেলা হয়েছে। সেভ করা ব্যবসার তথ্য আলাদা থাকবে।");
    }
  } catch { setState("", "সেটিংস সেভ হয়নি।"); }
  finally { probe(); }
}
contextToggle.onchange = ()=>changeContext(false);
document.getElementById("clearContext").onclick = ()=>{
  if (confirm("সাম্প্রতিক কথোপকথনের ইতিহাস মুছবেন?")) {
    stopLiveMode();
    changeContext(true);
  }
};

const labels = {memory:"স্থায়ী মেমরিতে রাখুন",research_render:"রিসার্চ থেকে ভিডিও তৈরি",facebook:"Facebook পোস্ট প্রকাশ",telegram:"Telegram বার্তা পাঠানো",
                whatsapp:"WhatsApp মেসেজ পাঠানো",email:"ইমেইল পাঠানো",
                video:"ভিডিও তৈরি ও প্রকাশ",ledger:"আয়–ব্যয় নথিভুক্ত করা"};
let pendingView = "";
async function refreshApprovals() {
  try {
    const r = await edgeFetch(API_BASE+"/voice/approvals",{cache:"no-store"});
    if (!r.ok) return;
    const items = (await r.json()).items;
    const view = JSON.stringify(items);
    if (view === pendingView) return;
    pendingView = view;
    approvals.replaceChildren();
    for (const item of items) {
      const card = document.createElement("div");
      card.className = "msg-b";
      const title = document.createElement("strong");
      title.textContent = (labels[item.kind] || item.kind) + " · " + new Date(item.expires*1000).toLocaleTimeString()+" পর্যন্ত";
      const details = document.createElement("div");
      details.style.cssText="white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0";
      const p = item.payload;
      if (item.kind==="memory") details.textContent = [p.category,p.fact_key,p.fact_value].join(" · ");
      else if (item.kind==="ledger") details.textContent = [p.entry_type, "৳"+p.amount, p.category, p.note].join(" · ");
      else if (item.kind==="research_render") details.textContent = [p.topic,p.profile,p.region,p.language,"শুধু লোকাল রেন্ডার"].join(" · ");
      else if (item.kind==="video") details.textContent = p.topic+" · "+p.format+" · "+
        (p.dry_run ? "শুধু লোকাল রেন্ডার" : "লাইভ · সংযুক্ত YouTube, Facebook ও Telegram অ্যাকাউন্টে যাবে");
      else details.textContent = (p.dry_run ? "Dry run" : p.destination || "গন্তব্য সেট হয়নি")+" · "+p.title+"\n"+p.content;
      card.append(title,details);
      for (const approve of [true,false]) {
        const btn = document.createElement("button");
        btn.className = "chip";
        btn.textContent = approve ? "অনুমোদন দিন" : "বাতিল";
        btn.onclick = async () => {
          card.querySelectorAll("button").forEach(b=>b.disabled=true);
          try {
            const response = await edgeFetch(API_BASE+"/voice/approvals/"+item.id,{
              method:"POST",needsPin:approve && item.pin_required,headers:{"Content-Type":"application/json"},body:JSON.stringify({approve})
            });
            const result = await response.json();
            appendBubble("bot", title.textContent+" · "+(result.status || result.detail || "যাচাই করুন"));
            if (item.kind==="memory" && result.status==="saved") refreshMemoryList();
            refreshExecList();
          } catch { appendBubble("bot","ফলাফল জানা যায়নি। আবার পাঠানোর আগে যাচাই করুন।"); }
          finally { pendingView="";refreshApprovals(); }
        };
        card.append(btn);
      }
      approvals.append(card);
    }
  } catch { /* Reconnect probes refresh pending cards. */ }
}

let alertsView = "";
async function refreshProactiveAlerts() {
  const box = document.getElementById("proactiveAlerts");
  if (!box) return;
  try {
    const r = await edgeFetch(API_BASE+"/voice/alerts",{cache:"no-store"});
    if (!r.ok) return;
    const data = await r.json();
    const items = data.alerts || [];
    const view = JSON.stringify(items);
    if (view === alertsView) return;
    alertsView = view;
    box.replaceChildren();
    for (const a of items.slice(0, 4)) {
      const card = document.createElement("div");
      card.className = "msg-b";
      card.style.borderColor = a.severity === "high" ? "rgba(234,67,53,0.55)" : "rgba(250,187,5,0.45)";
      const title = document.createElement("strong");
      title.textContent = a.title;
      const body = document.createElement("div");
      body.style.cssText = "margin:6px 0;font-size:0.9rem;color:var(--text-soft)";
      body.textContent = a.message;
      const dismiss = document.createElement("button");
      dismiss.className = "chip";
      dismiss.textContent = "দেখেছি";
      dismiss.onclick = async () => {
        dismiss.disabled = true;
        try {
          const result = await edgeFetch(API_BASE+"/voice/alerts/"+a.id+"/ack",{method:"POST"});
          if (!result.ok) throw Error();
          alertsView = "";
          await refreshProactiveAlerts();
        } catch { dismiss.textContent="আবার চেষ্টা করুন"; }
        finally { dismiss.disabled=false; }
      };
      card.append(title, body, dismiss);
      box.append(card);
    }
  } catch { /* Reconnect probes refresh alerts. */ }
}
probe();
