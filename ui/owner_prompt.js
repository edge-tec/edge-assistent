// One local preview and one explicit approval per unverified utterance.
function askOwner(blob, signal, detail) {
  return new Promise(resolve => {
    if (signal.aborted || !window.isSecureContext) return resolve("");
    const dialog = document.createElement("dialog");
    dialog.style.cssText = "width:min(360px,86vw);border:1px solid #64748b66;border-radius:18px;background:#121a30;color:white;padding:22px";
    dialog.innerHTML = `<form method="dialog" style="display:grid;gap:14px" autocomplete="off">
      <strong>মালিকের অনুমতি প্রয়োজন</strong>
      <span>আগে রেকর্ডটি শুনুন। অনুমতি দিলে শুধু এই বক্তব্যটি সহকারীর কাছে যাবে।</span>
      <audio controls style="width:100%"></audio>
      <input aria-label="মালিকের PIN" type="password" inputmode="numeric" placeholder="মালিকের PIN" autocomplete="new-password" pattern="[0-9]{6,12}" required maxlength="12" style="padding:12px;border-radius:8px">
      <button type="submit" value="allow" style="padding:12px;background:#365cf5;color:white;border-radius:10px">একবার অনুমতি দিন</button>
      <button type="submit" value="cancel" formnovalidate style="padding:10px">বাতিল</button></form>`;
    const url = blob && URL.createObjectURL(blob);
    const preview = dialog.querySelector("audio"), hint = dialog.querySelector("span");
    let recorder, proofTimer, proof;
    if (url) {
      preview.src = url;
      const guest = document.createElement("button");
      guest.type = "button";
      guest.textContent = "অতিথি হিসেবে জিজ্ঞেস করুন · সময়, তারিখ বা সাহায্য";
      guest.onclick = () => dialog.close("guest");
      preview.after(guest);
    }
    else {
      preview.hidden = true;
      hint.textContent = "এই কাজ একবার অনুমোদন করতে মালিকের PIN দিন।";
    }
    if (typeof detail === "string") hint.textContent = detail + " আগে রেকর্ডটি শুনুন।";
    if (detail?.challenge && micStream) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "লাইভ যাচাই শুরু · ৬ সেকেন্ড";
      hint.textContent = "আগে রেকর্ডটি শুনুন। তারপর বোতাম চেপে বাংলায় অঙ্কগুলো আলাদা করে পড়ুন অথবা PIN দিন।";
      preview.after(button);
      button.onclick = () => {
        preview.pause();
        button.disabled = true;
        const chunks = [];
        try {
          recorder = new MediaRecorder(filteredMic || micStream);
          recorder.ondataavailable = e => chunks.push(e.data);
          recorder.onstop = () => {
            if (!dialog.open || !chunks.length) return;
            proof = new Blob(chunks,{type:recorder.mimeType});
            dialog.close("proof");
          };
          recorder.start();
          button.textContent = "এখন বলুন · "+detail.challenge.split("").join("   ");
          proofTimer = setTimeout(()=>{if(recorder.state==="recording")recorder.stop();},6000);
        } catch { button.textContent = "রেকর্ড হয়নি। PIN দিন।"; }
      };
    }
    const cancel = () => dialog.close("cancel");
    const timer = setTimeout(cancel,45000);
    signal.addEventListener("abort",cancel,{once:true});
    dialog.onclose = () => {
      clearTimeout(timer);
      clearTimeout(proofTimer);
      if(recorder?.state==="recording") recorder.stop();
      signal.removeEventListener("abort",cancel);
      const input = dialog.querySelector("input");
      const pin = dialog.returnValue === "allow" ? input.value : "";
      input.value = "";
      dialog.querySelector("audio").pause();
      if (url) URL.revokeObjectURL(url);
      dialog.remove();
      resolve(dialog.returnValue==="guest" ? "guest" : dialog.returnValue==="proof" ? proof : pin);
    };
    document.body.append(dialog);
    dialog.showModal();
  });
}
