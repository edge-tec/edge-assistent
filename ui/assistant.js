// The standalone voice page opens a dashboard URL. Embedded actions use the
// existing Streamlit session so navigation retains authentication and drafts.
function wireWorkspace() {
  const embedded = document.body.classList.contains("embedded");
  const shell = embedded ? window.parent.document : null;
  const dashboard = new URL(document.body.dataset.dashboard || "/", embedded ? shell.location.href : window.location.href);
  if (!document.body.dataset.dashboard && window.location.port === "8008") dashboard.port = "8501";
  const routes = new Map();
  function route(link, key) {
    const url = new URL(dashboard);
    url.searchParams.set("page", key);
    link.href = url.href;
    if (!shell) return;
    link.target = "_top";
    link.onclick = event => {
      const button = shell.querySelector(".st-key-dock_"+key+" button, .st-key-nav_btn_"+key+" button");
      if (button) {
        event.preventDefault();
        button.click();
        shell.querySelector('[data-testid="stMain"]')?.scrollTo(0,0);
      }
    };
  }
  document.querySelectorAll("[data-page]").forEach(link => {
    const key = link.dataset.page;
    route(link,key);
    if (link.classList.contains("sb-item")) routes.set(key, link.textContent.trim());
  });
  if (shell) {
    shell.querySelectorAll('[class*="st-key-nav_btn_"]').forEach(el => {
      const key = el.className.match(/st-key-nav_btn_([a-z_]+)/)?.[1];
      if (key) routes.set(key,el.querySelector("p")?.textContent || key);
    });
  }
  const search = document.getElementById("topSearchInput");
  const results = document.getElementById("menuResults");
  search.oninput = () => {
    results.replaceChildren();
    const term = search.value.trim().toLowerCase();
    if (!term) return;
    for (const [key,title] of routes) {
      if (!title.toLowerCase().includes(term)) continue;
      const a = document.createElement("a");
      a.textContent = title;
      route(a,key);
      results.append(a);
    }
    if (!results.childElementCount) results.textContent = "No matching pages";
  };
  search.onkeydown = e => {
    if (e.key === "Enter") results.querySelector("a")?.click();
    if (e.key === "Escape") results.replaceChildren();
  };
  document.addEventListener("keydown",e=>{
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==="k") {
      e.preventDefault();
      search.focus();
    }
    if (e.key==="Escape") document.body.classList.remove("menu-open");
  });
  document.addEventListener("click",e=>{
    if (!e.target.closest(".ref-search")) results.replaceChildren();
    if (!e.target.closest("#moreMenu, #mobileMenu")) document.body.classList.remove("menu-open");
  });
  document.getElementById("moreMenu").onclick = () => document.body.classList.toggle("menu-open");
  document.getElementById("mobileMenu").onclick = () => {
    if (shell) shell.querySelector('button[aria-label="Expand sidebar"], .st-key-mobile_dock [data-testid="stPopover"] button')?.click();
    else document.body.classList.toggle("menu-open");
  };
  const settings = document.getElementById("voiceSettings");
  const extra = document.getElementById("voiceExtra");
  settings.onclick = () => {
    extra.hidden = !extra.hidden;
    settings.setAttribute("aria-expanded",String(!extra.hidden));
  };
  document.querySelectorAll(".memory-panel").forEach(panel=>{
    new MutationObserver(()=>{
      if (panel.style.display==="block") panel.scrollIntoView({block:"nearest"});
    }).observe(panel,{attributes:true,attributeFilter:["style"]});
  });
  new MutationObserver(()=>feedEl.scrollIntoView({block:"nearest"})).observe(feedEl,{childList:true});
  if (embedded) {
    applyEdgeTheme(document.body.classList.contains("theme-light") ? "light" : "dark");
    themeToggleBtn.onclick = () => shell.querySelector(".st-key-theme_switch button")?.click();
  }
}
wireWorkspace();
