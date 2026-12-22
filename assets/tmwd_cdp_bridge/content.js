;(function(){ // Trusted CDP relay for __ga helper: page window -> extension service worker.
  if (window.__gaCdpRelayInstalled) return;
  window.__gaCdpRelayInstalled = true;
  const ALLOWED = {
    'Emulation.setFocusEmulationEnabled': 1,
    'Input.dispatchMouseEvent': 1,
    'Input.insertText': 1,
    'Input.dispatchKeyEvent': 1,
    'Page.captureScreenshot': 1,
    'DOM.getDocument': 1,
    'DOM.querySelector': 1,
    'DOM.setFileInputFiles': 1
  };
  window.addEventListener('message', function(ev){
    if (ev.source !== window) return;
    const d = ev.data;
    if (!d || typeof d !== 'object' || typeof d.__gaCdpReq !== 'string') return;
    const id = d.__gaCdpReq;
    if (!/^ga_[A-Za-z0-9_]{1,64}$/.test(id)) return;
    const fail = (msg) => window.postMessage({__gaCdpResp:id, ok:false, error:msg}, '*');
    const calls = d.calls;
    if (!Array.isArray(calls) || calls.length < 1 || calls.length > 16) return fail('calls must be 1..16');
    if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.sendMessage) return fail('extension runtime unavailable (reload extension)');
    const commands = [];
    for (const c of calls) {
      if (!c || typeof c.method !== 'string' || !ALLOWED[c.method]) return fail('method not allowed');
      commands.push({cmd:'cdp', method:c.method, params:(c.params && typeof c.params === 'object') ? c.params : {}});
    }
    try {
      chrome.runtime.sendMessage({cmd:'batch', commands}, function(res){
        if (chrome.runtime.lastError) return fail(chrome.runtime.lastError.message || 'runtime error');
        if (!res || res.ok === false) return fail((res && res.error) || 'batch failed');
        window.postMessage({__gaCdpResp:id, ok:true, results: Array.isArray(res.results) ? res.results : []}, '*');
      });
    } catch (e) { fail(e && e.message ? e.message : 'sendMessage failed'); }
  });
})();

;(function(){ if (/streamlit/i.test(document.title)) return;

// Remove meta CSP tags
document.querySelectorAll('meta[http-equiv="Content-Security-Policy"]').forEach(e => e.remove());

// Indicator badge at bottom-right (userscript style)
(function(){
  if(window.self!==window.top)return;
  const d=document.createElement('div');
  d.textContent='ljq_driver: 已连接';
  d.style.cssText='position:fixed;bottom:8px;right:8px;background:#4CAF50;color:white;padding:4px 7px;border-radius:4px;font-size:11px;font-weight:bold;z-index:99999;box-shadow:0 2px 4px rgba(0,0,0,0.2);opacity:0.2;pointer-events:none;';
  const S={connected:['已连接','#4CAF50'],connecting:['重连中','#FF9800'],disconnected:['断开','#F44336']};
  const R=s=>{const[t,c]=S[s]||S.disconnected;d.textContent='ljq_driver: '+t;d.style.background=c};
  chrome.runtime.onMessage.addListener(m=>{if(m?.type==='tmwd_status')R(m.data)});
  chrome.runtime.sendMessage({cmd:'status'},r=>R(r?.ok?r.data:'connected'));
  (document.body||document.documentElement).appendChild(d);
})();

})();