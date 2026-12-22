// Disable alert/confirm/prompt to prevent page JS from blocking extension.
// v2: document_start MAIN-world shim. Exposes non-enumerable window.__gaDialogs
// (schema 1: policy / log ring / seq / report) with per-document policy and
// a ring-buffer log of suppressed dialogs. Default behavior stays byte-compatible
// with v1: alert noop+toast, confirm -> true, prompt -> def||null, plus toast and
// console.log('[TMWD] ...'). Self-contained, no imports; must never throw.
try{delete Navigator.prototype.webdriver;delete navigator.webdriver}catch(e){}
(function() {
  'use strict';
  var _log = (typeof console !== 'undefined' && console.log) ? console.log.bind(console) : function() {};
  function safeStr(v) {
    try {
      if (typeof v === 'string') return v;
      if (v === null) return 'null';
      if (v === undefined) return 'undefined';
      return String(v);
    } catch (e) {
      try { return Object.prototype.toString.call(v); } catch (e2) { return '[unprintable]'; }
    }
  }
  function trunc(v, n) {
    var s = safeStr(v);
    return s.length > n ? s.slice(0, n) : s;
  }
  function toast(type, msg) {
    try {
      _log('[TMWD] ' + type + ' suppressed:', msg);
    } catch (e) {}
    try {
      const d = document.createElement('div');
      d.textContent = '[' + type + '] ' + safeStr(msg);
      Object.assign(d.style, {
        position:'fixed', top:'12px', right:'12px', zIndex:'2147483647',
        background:'#222', color:'#fff', padding:'10px 18px', borderRadius:'8px',
        fontSize:'14px', maxWidth:'420px', wordBreak:'break-all',
        boxShadow:'0 4px 16px rgba(0,0,0,.3)', opacity:'1',
        transition:'opacity .5s', pointerEvents:'none'
      });
      (document.body || document.documentElement).appendChild(d);
      setTimeout(() => { d.style.opacity = '0'; }, 3000);
      setTimeout(() => { d.remove(); }, 3600);
    } catch(e) {}
  }
  function installV1() {
    try {
      window.alert = function(msg) { toast('alert', msg); };
      window.confirm = function(msg) { toast('confirm', msg); return true; };
      window.prompt = function(msg, def) { toast('prompt', msg); return def || null; };
    } catch (e) {}
  }

  try {
    var existing = window.__gaDialogs;
    if (existing && existing.schema === 1 && typeof existing.report === 'function') return;

    var MAX_LOG = 50;
    function defaultPolicy() {
      return { alert: 'accept', confirm: 'accept', prompt: { action: 'accept', text: null } };
    }
    // Defensive snapshot: page scripts share MAIN world and may tamper with api.policy.
    function currentPolicy() {
      var out = defaultPolicy();
      try {
        var p = api.policy;
        if (p && typeof p === 'object') {
          if (p.alert === 'dismiss') out.alert = 'dismiss';
          if (p.confirm === 'dismiss') out.confirm = 'dismiss';
          var pr = p.prompt;
          if (pr && typeof pr === 'object') {
            if (pr.action === 'dismiss') out.prompt.action = 'dismiss';
            if (typeof pr.text === 'string') out.prompt.text = pr.text;
          }
        }
      } catch (e) {}
      return out;
    }
    function validatePolicyPatch(p) {
      if (!p || typeof p !== 'object' || Array.isArray(p)) return 'policy must be an object';
      if (p.alert !== undefined && p.alert !== 'accept' && p.alert !== 'dismiss') return "policy.alert must be 'accept' or 'dismiss'";
      if (p.confirm !== undefined && p.confirm !== 'accept' && p.confirm !== 'dismiss') return "policy.confirm must be 'accept' or 'dismiss'";
      if (p.prompt !== undefined) {
        var pr = p.prompt;
        if (!pr || typeof pr !== 'object' || Array.isArray(pr)) return 'policy.prompt must be an object';
        if (pr.action !== undefined && pr.action !== 'accept' && pr.action !== 'dismiss') return "policy.prompt.action must be 'accept' or 'dismiss'";
        if (pr.text !== undefined && pr.text !== null && typeof pr.text !== 'string') return 'policy.prompt.text must be a string or null';
      }
      return null;
    }
    function record(type, message, defVal, action, returnValue) {
      try {
        var seq = (typeof api.seq === 'number' && isFinite(api.seq)) ? Math.floor(api.seq) : 0;
        seq += 1;
        api.seq = seq;
        if (!Array.isArray(api.log)) api.log = [];
        var url = '';
        try { url = trunc(location.href, 500); } catch (e) {}
        var title = '';
        try { title = trunc(document.title || '', 200); } catch (e) {}
        var entry = {
          seq: seq,
          type: type,
          message: trunc(message, 500),
          default_value: (defVal === null || defVal === undefined) ? null : trunc(defVal, 200),
          action: action,
          return_value: (returnValue === null || returnValue === undefined) ? null
            : (typeof returnValue === 'string' ? trunc(returnValue, 500) : returnValue),
          ts: Date.now(),
          url: url,
          title: title
        };
        api.log.push(entry);
        while (api.log.length > MAX_LOG) api.log.shift();
      } catch (e) {}
    }
    function report(req) {
      try {
        if (!req || typeof req !== 'object') return { ok: false, error: 'bad request' };
        var op = req.op;
        if (op === 'poll') {
          var log = Array.isArray(api.log) ? api.log : [];
          var entries = [];
          var hasSince = (typeof req.since === 'number' && isFinite(req.since));
          for (var i = 0; i < log.length; i++) {
            var e = log[i];
            if (!e || typeof e !== 'object') continue;
            if (hasSince && !(typeof e.seq === 'number' && e.seq > req.since)) continue;
            var copy = {};
            for (var k in e) { if (Object.prototype.hasOwnProperty.call(e, k)) copy[k] = e[k]; }
            entries.push(copy);
          }
          var cur = (typeof api.seq === 'number' && isFinite(api.seq)) ? api.seq : 0;
          return { seq: cur, entries: entries, policy: currentPolicy() };
        }
        if (op === 'policy') {
          var err = validatePolicyPatch(req.policy);
          if (err) return { ok: false, error: err };
          if (!api.policy || typeof api.policy !== 'object') api.policy = defaultPolicy();
          var p = api.policy;
          if (req.policy.alert !== undefined) p.alert = req.policy.alert;
          if (req.policy.confirm !== undefined) p.confirm = req.policy.confirm;
          if (req.policy.prompt !== undefined) {
            if (!p.prompt || typeof p.prompt !== 'object') p.prompt = { action: 'accept', text: null };
            if (req.policy.prompt.action !== undefined) p.prompt.action = req.policy.prompt.action;
            if (req.policy.prompt.text !== undefined) p.prompt.text = req.policy.prompt.text;
          }
          return { ok: true, policy: currentPolicy() };
        }
        if (op === 'clear') {
          var cleared = 0;
          if (Array.isArray(api.log)) { cleared = api.log.length; api.log.length = 0; }
          return { ok: true, cleared: cleared };
        }
        return { ok: false, error: 'unknown op: ' + safeStr(op) };
      } catch (e) {
        return { ok: false, error: 'report failed: ' + safeStr(e && e.message ? e.message : e) };
      }
    }

    var api = {
      schema: 1,
      policy: defaultPolicy(),
      log: [],
      seq: 0,
      report: report
    };
    Object.defineProperty(window, '__gaDialogs', { value: api, configurable: true });

    window.alert = function(msg) {
      var pol;
      try { pol = currentPolicy(); } catch (e) { pol = defaultPolicy(); }
      record('alert', msg, null, pol.alert === 'dismiss' ? 'dismissed' : 'accepted', null);
      toast('alert', msg);
    };
    window.confirm = function(msg) {
      var pol;
      try { pol = currentPolicy(); } catch (e) { pol = defaultPolicy(); }
      var accepted = pol.confirm !== 'dismiss';
      record('confirm', msg, null, accepted ? 'accepted' : 'dismissed', accepted);
      toast('confirm', msg);
      return accepted;
    };
    window.prompt = function(msg, def) {
      var pol;
      try { pol = currentPolicy(); } catch (e) { pol = defaultPolicy(); }
      var pr = pol.prompt || { action: 'accept', text: null };
      var ret;
      if (pr.action === 'dismiss') {
        ret = null;
      } else if (typeof pr.text === 'string') {
        ret = pr.text;
      } else {
        ret = def || null; // v1 byte-compatible default
      }
      record('prompt', msg, def === undefined ? null : def, pr.action === 'dismiss' ? 'dismissed' : 'accepted', ret);
      toast('prompt', msg);
      return ret;
    };
  } catch (e) {
    installV1();
  }
})();