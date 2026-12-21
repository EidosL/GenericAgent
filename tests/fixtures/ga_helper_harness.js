// Minimal mock DOM harness for simphtml._GA_HELPERS_JS (no jsdom).
const fs = require("fs");
const vm = require("vm");

function El(tag, attrs) {
  this.nodeType = 1;
  this.tagName = String(tag).toUpperCase();
  this._attrs = Object.assign({}, attrs || {});
  this.childNodes = [];
  this.parentNode = null;
  this.shadowRoot = null;
  this.assignedSlot = null;
  this._rects = [{ left: 10, top: 10, width: 100, height: 20 }];
  this._clicks = 0;
  this.hidden = false;
  this.isContentEditable = false;
  this._style = { display: "block", visibility: "visible" };
  this._text = null;
  this.value = "";
  this.checked = false;
  this.disabled = false;
  this.readOnly = false;
  this.required = false;
  this.multiple = false;
  this.size = 0;
  this.type = this._attrs.type || "";
  this._labels = null;
  this._shadowHit = null;
}
El.prototype.appendChild = function (n) {
  if (n.parentNode) n.parentNode.removeChild(n);
  n.parentNode = this;
  this.childNodes.push(n);
  return n;
};
El.prototype.removeChild = function (n) {
  const i = this.childNodes.indexOf(n);
  if (i >= 0) this.childNodes.splice(i, 1);
  n.parentNode = null;
};
El.prototype.getAttribute = function (k) {
  return Object.prototype.hasOwnProperty.call(this._attrs, k) ? String(this._attrs[k]) : null;
};
El.prototype.setAttribute = function (k, v) { this._attrs[k] = String(v); };
El.prototype.hasAttribute = function (k) { return Object.prototype.hasOwnProperty.call(this._attrs, k); };
El.prototype.removeAttribute = function (k) { delete this._attrs[k]; };
Object.defineProperty(El.prototype, "id", { get() { return this._attrs.id || ""; } });
Object.defineProperty(El.prototype, "className", { get() { return this._attrs.class || ""; } });
Object.defineProperty(El.prototype, "textContent", {
  get() {
    if (this._text != null) return this._text;
    return this.childNodes.map(c => (c.nodeType === 3 ? c.nodeValue : c.textContent)).join("");
  },
  set(v) { this._text = v; }
});
Object.defineProperty(El.prototype, "innerText", {
  get() { return this.textContent; }
});
Object.defineProperty(El.prototype, "labels", { get() { return this._labels; } });
Object.defineProperty(El.prototype, "children", { get() { return this.childNodes.filter(c => c.nodeType === 1); } });
Object.defineProperty(El.prototype, "isConnected", {
  get() {
    let n = this, g = 0;
    while (n && g++ < 500) {
      if (n === DOC) return true;
      if (n.assignedSlot) { n = n.assignedSlot; continue; }
      const p = n.parentNode;
      if (!p) return false;
      if (p.nodeType === 11) { n = p.host || null; continue; }
      n = p;
    }
    return false;
  }
});
El.prototype.getBoundingClientRect = function () {
  const r = this._rects[0];
  if (!r) return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
  return { left: r.left, top: r.top, width: r.width, height: r.height,
           right: r.left + r.width, bottom: r.top + r.height };
};
El.prototype.getClientRects = function () { return this._rects.map(r => Object.assign({ right: r.left + r.width, bottom: r.top + r.height }, r)); };
El.prototype.scrollIntoView = function () {};
El.prototype.focus = function () {};
El.prototype.click = function () { this._clicks += 1; };
El.prototype.addEventListener = function () {};
El.prototype.dispatchEvent = function () { return true; };
El.prototype.attachShadow = function () {
  const root = makeRoot(this);
  this.shadowRoot = root;
  return root;
};
El.prototype.matches = function (sel) { return matchSelector(this, sel); };
El.prototype.querySelectorAll = function (sel) { return qsa(this, sel); };
El.prototype.querySelector = function (sel) { return qsa(this, sel)[0] || null; };

function makeRoot(host) {
  return {
    nodeType: 11, host: host, childNodes: [],
    appendChild(n) { if (n.parentNode) n.parentNode.removeChild(n); n.parentNode = this; this.childNodes.push(n); return n; },
    querySelectorAll(sel) { return qsa(this, sel); },
    querySelector(sel) { return qsa(this, sel)[0] || null; },
    elementsFromPoint(x, y) { if (host._shadowHit) return host._shadowHit; const h = geoHit(this, x, y); return h ? [h] : []; }
  };
}
function mkText(s) { return { nodeType: 3, nodeValue: s, textContent: s, parentNode: null }; }

function matchCompound(el, part) {
  const re = /([#.]?[a-zA-Z0-9_-]+)|(\[[^\]]+\])/g;
  let m;
  while ((m = re.exec(part))) {
    if (m[2]) {
      const inner = m[2].slice(1, -1).trim();
      const eq = inner.indexOf("=");
      if (eq < 0) { if (!el.hasAttribute(inner)) return false; }
      else {
        const k = inner.slice(0, eq).trim();
        const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, "");
        if (el.getAttribute(k) !== v) return false;
      }
    } else {
      const t = m[1];
      if (t[0] === "#") { if (el.id !== t.slice(1)) return false; }
      else if (t[0] === ".") { if ((" " + el.className + " ").indexOf(" " + t.slice(1) + " ") < 0) return false; }
      else if (el.tagName !== t.toUpperCase()) return false;
    }
  }
  return true;
}
function matchSelector(el, sel) {
  const groups = sel.split(",");
  for (let g = 0; g < groups.length; g++) {
    const parts = groups[g].trim().split(/\s+/);
    if (!matchCompound(el, parts[parts.length - 1])) continue;
    let cur = el.parentNode, i = parts.length - 2;
    while (i >= 0 && cur && cur.nodeType === 1) {
      if (matchCompound(cur, parts[i])) i--;
      cur = cur.parentNode;
    }
    if (i < 0) return true;
  }
  return false;
}
function walkLight(root, out) {
  const kids = root.childNodes || [];
  for (const k of kids) {
    if (k.nodeType === 1) { out.push(k); walkLight(k, out); }
  }
  return out;
}

function geoHit(root, x, y) {
  const all = walkLight(root, []);
  for (let i = all.length - 1; i >= 0; i--) {
    const el = all[i];
    if (el._style && (el._style.display === "none" || el._style.visibility === "hidden")) continue;
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom)) continue;
    if (el.shadowRoot) {
      const sh = geoHit(el.shadowRoot, x, y);
      if (sh) return sh;
    }
    return el;
  }
  return null;
}
function qsa(root, sel) {
  if ((sel.match(/\[/g) || []).length !== (sel.match(/\]/g) || []).length) throw new Error("SyntaxError: invalid selector " + sel);
  const all = walkLight(root, []);
  return all.filter(el => matchSelector(el, sel));
}

const DOC = {
  nodeType: 9, childNodes: [], _hit: null, body: null, documentElement: null,
  appendChild(n) { if (n.parentNode) n.parentNode.removeChild(n); n.parentNode = this; this.childNodes.push(n); return n; },
  removeChild(n) { const i = this.childNodes.indexOf(n); if (i >= 0) this.childNodes.splice(i, 1); n.parentNode = null; },
  querySelectorAll(sel) { return qsa(this, sel); },
  querySelector(sel) { return qsa(this, sel)[0] || null; },
  getElementById(id) { return walkLight(this, []).find(e => e.id === id) || null; },
  elementsFromPoint(x, y) { if (DOC._hit) return DOC._hit; const h = geoHit(this, x, y); return h ? [h] : []; }
};

function makeSandbox() {
  const sandbox = {
    console, setTimeout, clearTimeout, Promise, Date, Math, JSON, Object, Array, String, Number, Error, isFinite, RegExp,
    Event: class Event { constructor(type, init) { this.type = type; this.bubbles = !!(init && init.bubbles); } },
    document: DOC, location: { href: "https://t.example/" }, innerWidth: 1024, innerHeight: 768,
    HTMLInputElement: { prototype: { value: "" } }, HTMLTextAreaElement: { prototype: { value: "" } },
    getComputedStyle(el) { return el && el._style ? el._style : { display: "block", visibility: "visible" }; },
    addEventListener() {}, removeEventListener() {}, postMessage() {}
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  return sandbox;
}
// Simulates a fresh execute_js_rich helper injection into an existing page window.
function inject(sandbox, helperPath) {
  const src = fs.readFileSync(helperPath, "utf8");
  vm.runInContext(src + "\n;this.__ga = __ga;", sandbox);
  return sandbox.__ga;
}
function load(helperPath, sandbox) {
  return inject(sandbox || makeSandbox(), helperPath);
}
function resetDoc() {
  DOC.childNodes = [];
  const html = new El("html");
  const body = new El("body");
  html.appendChild(body);
  DOC.appendChild(html);
  DOC.documentElement = html;
  DOC.body = body;
  DOC._hit = null;
  return body;
}

const results = [];
function rec(name, pass, detail) { results.push({ name, pass: !!pass, detail: String(detail || "").slice(0, 300) }); }
async function expectThrow(name, fn, re, kind, code) {
  try { await fn(); rec(name, false, "no throw"); }
  catch (e) {
    const ok = re.test(e.message) && (!kind || e.kind === kind) && (!code || e.code === code);
    rec(name, ok, (e.kind || "") + "/" + (e.code || "") + ": " + e.message);
  }
}
function mkBtn(text, attrs) { const b = new El("button", attrs); if (text != null) b.appendChild(mkText(text)); return b; }

(async function main() {
  const sandbox = makeSandbox();
  const ga = inject(sandbox, process.argv[2]);

  // 1. shadow DOM selector piercing + verify
  {
    const body = resetDoc();
    const host = new El("div", { id: "host" });
    body.appendChild(host);
    const sr = host.attachShadow();
    const sb = mkBtn("ShadowBtn", { id: "inShadow" });
    sr.appendChild(sb);
    rec("shadow_document_selector_cannot_see", DOC.querySelectorAll("#inShadow").length === 0, "light query only");
    rec("shadow_verify_element_exists", ga.verify({ type: "element_exists", value: "#inShadow" }) === true, "composed verify");
    const r = await ga.click("#inShadow", { trusted: false });
    rec("shadow_click_resolves_unique", r.ok === true && sb._clicks === 1, JSON.stringify(r));
  }

  // 2. duplicate across light + shadow -> permanent "matched 2"
  {
    const body = resetDoc();
    const b1 = mkBtn("Light");
    body.appendChild(b1);
    const host = new El("div");
    body.appendChild(host);
    host.attachShadow().appendChild(mkBtn("Dark"));
    await expectThrow("shadow_duplicate_matches_two", () => ga.click("button", { trusted: false }), /matched 2/, "permanent");
  }

  // 3. slot flattening in snapshot
  {
    const body = resetDoc();
    const host = new El("div");
    body.appendChild(host);
    const sr = host.attachShadow();
    const wrap = new El("div");
    sr.appendChild(wrap);
    const slot = new El("slot");
    wrap.appendChild(slot);
    const lightBtn = mkBtn("Slotted", { id: "sl" });
    body.appendChild(lightBtn); // light child of host (assigned in real DOM)
    host.appendChild(lightBtn);
    slot.assignedNodes = () => [lightBtn];
    const snap = ga.snapshot();
    const hits = snap.snapshot.split("\n").filter(l => l.indexOf('button "Slotted"') >= 0);
    rec("slot_snapshot_once", hits.length === 1 && snap.ok, snap.snapshot);
  }

  // 4. native disabled via fieldset + first legend exception
  {
    const body = resetDoc();
    const fs = new El("fieldset", { disabled: "" });
    body.appendChild(fs);
    const inp = new El("input", { id: "a", type: "text" });
    fs.appendChild(inp);
    await expectThrow("fieldset_disabled_inherits", () => ga.click("#a", { trusted: false }), /element is disabled: #a/, "transient");
    const fs2 = new El("fieldset", { disabled: "" });
    body.appendChild(fs2);
    const lg = new El("legend");
    fs2.appendChild(lg);
    const inp2 = new El("input", { id: "b", type: "text" });
    lg.appendChild(inp2);
    const r = await ga.click("#b", { trusted: false });
    rec("fieldset_first_legend_enabled", r.ok === true && inp2._clicks === 1, JSON.stringify(r));
    const fs3 = new El("fieldset", { disabled: "" });
    body.appendChild(fs3);
    fs3.appendChild(new El("legend"));
    const lg2 = new El("legend");
    fs3.appendChild(lg2);
    const inp3 = new El("input", { id: "c", type: "text" });
    lg2.appendChild(inp3);
    await expectThrow("fieldset_second_legend_disabled", () => ga.click("#c", { trusted: false }), /element is disabled/, "transient");
  }

  // 5. aria-disabled inheritance + explicit false truncation
  {
    const body = resetDoc();
    const g = new El("div", { "aria-disabled": "true" });
    body.appendChild(g);
    const b1 = mkBtn("D1", { id: "d1" });
    g.appendChild(b1);
    await expectThrow("aria_disabled_inherits", () => ga.click("#d1", { trusted: false }), /element is disabled/, "transient");
    const g2 = new El("div", { "aria-disabled": "false" });
    g.appendChild(g2);
    const b2 = mkBtn("D2", { id: "d2" });
    g2.appendChild(b2);
    const r = await ga.click("#d2", { trusted: false });
    rec("aria_disabled_false_truncates", r.ok === true && b2._clicks === 1, JSON.stringify(r));
    const b3 = mkBtn("D3", { id: "d3", "aria-disabled": "true" });
    body.appendChild(b3);
    await expectThrow("aria_disabled_self", () => ga.click("#d3", { trusted: false }), /element is disabled/, "transient");
  }

  // 6. overlay interception with description
  {
    const body = resetDoc();
    const b = mkBtn("Go", { id: "ov" });
    body.appendChild(b);
    const cover = new El("div", { id: "overlay" });
    cover.appendChild(mkText("Cover"));
    DOC._hit = [cover];
    await expectThrow("overlay_obscured_described", () => ga.click("#ov", { trusted: false }),
      /obscured at center \(60,20\) by div#overlay "Cover" intercepts pointer events/, "transient");
  }

  // 7. descendant hit allowed
  {
    const body = resetDoc();
    const b = mkBtn(null, { id: "ov2" });
    body.appendChild(b);
    const span = new El("span");
    b.appendChild(span);
    DOC._hit = [span, b];
    const r = await ga.click("#ov2", { trusted: false });
    rec("descendant_hit_allowed", r.ok === true && b._clicks === 1, JSON.stringify(r));
  }

  // 8. interactive ancestor hit allowed
  {
    const body = resetDoc();
    const anc = new El("div", { role: "button", id: "anc" });
    body.appendChild(anc);
    const inner = new El("span", { id: "tgt" });
    anc.appendChild(inner);
    DOC._hit = [anc];
    const r = await ga.click("#tgt", { trusted: false });
    rec("interactive_ancestor_hit_allowed", r.ok === true, JSON.stringify(r));
  }

  // 9. label hit allowed (wrapping + for=)
  {
    const body = resetDoc();
    const lb = new El("label", { id: "l1" });
    body.appendChild(lb);
    const inp = new El("input", { id: "i1", type: "text" });
    lb.appendChild(inp);
    DOC._hit = [lb];
    const r = await ga.click("#i1", { trusted: false });
    rec("label_wrapping_hit_allowed", r.ok === true && inp._clicks === 1, JSON.stringify(r));
    const lb2 = new El("label", { id: "l2", for: "ext" });
    body.appendChild(lb2);
    const ext = mkBtn("Ext", { id: "ext" });
    body.appendChild(ext);
    DOC._hit = [lb2];
    const r2 = await ga.click("#ext", { trusted: false });
    rec("label_for_hit_allowed", r2.ok === true && ext._clicks === 1, JSON.stringify(r2));
  }

  // 10. shadow-piercing hit test
  {
    const body = resetDoc();
    const host = new El("div", { id: "h" });
    body.appendChild(host);
    const sr = host.attachShadow();
    const sb = mkBtn("SB", { id: "sb" });
    sr.appendChild(sb);
    DOC._hit = [host];
    host._shadowHit = [sb];
    const r = await ga.click("#sb", { trusted: false });
    rec("shadow_hit_pierces", r.ok === true && sb._clicks === 1, JSON.stringify(r));
  }

  // 11. multi-rect: pick visible rect
  {
    const body = resetDoc();
    const b = mkBtn("M", { id: "m" });
    b._rects = [{ left: -200, top: 10, width: 100, height: 20 }, { left: 100, top: 100, width: 80, height: 20 }];
    body.appendChild(b);
    DOC._hit = [b];
    const r = await ga.click("#m", { trusted: false });
    rec("multi_rect_picks_visible", r.ok === true && r.x === 140 && r.y === 110, JSON.stringify(r));
  }

  // 12. fully offscreen / zero size
  {
    const body = resetDoc();
    const b = mkBtn("Off", { id: "off" });
    b._rects = [{ left: -300, top: 10, width: 100, height: 20 }];
    body.appendChild(b);
    await expectThrow("offscreen_center", () => ga.click("#off", { trusted: false }), /outside the viewport/, "transient");
    const z = mkBtn("Z", { id: "z" });
    z._rects = [];
    body.appendChild(z);
    await expectThrow("zero_size", () => ga.click("#z", { trusted: false }), /zero size or is not visible/, "transient");
  }

  // 13. type() editable checks + untrusted path
  {
    const body = resetDoc();
    const dis = new El("input", { id: "td", type: "text", disabled: "" });
    body.appendChild(dis);
    await expectThrow("type_disabled", () => ga.type("#td", "x", { trusted: false }), /not editable or is disabled\/readonly/, "transient");
    const ro = new El("input", { id: "tr", type: "text" });
    ro.readOnly = true;
    body.appendChild(ro);
    await expectThrow("type_readonly", () => ga.type("#tr", "x", { trusted: false }), /not editable or is disabled\/readonly/, "transient");
    const ok = new El("input", { id: "tok", type: "text" });
    body.appendChild(ok);
    const r = await ga.type("#tok", "hello", { trusted: false });
    rec("type_untrusted_sets_value", r.ok === true && ok.value === "hello", JSON.stringify(r));
    await expectThrow("type_non_string", () => ga.type("#tok", 5, { trusted: false }), /text must be a string/, "permanent");
  }

  // 14. error kinds: empty / invalid selector
  {
    await expectThrow("empty_selector_permanent", () => ga.click("  "), /selector must be a non-empty string/, "permanent");
    await expectThrow("invalid_selector_permanent", () => ga.click("a[[["), /invalid selector/, "permanent");
  }

  // 15. snapshot shape + compression
  let snapRes = null, snapBtn = null;
  {
    const body = resetDoc();
    const h1 = new El("h1"); h1.appendChild(mkText("Title")); body.appendChild(h1);
    const wrap = new El("div");
    const p = new El("p"); p.appendChild(mkText("Hello world")); wrap.appendChild(p);
    body.appendChild(wrap);
    snapBtn = mkBtn("Submit", { id: "sub" });
    body.appendChild(snapBtn);
    const inp = new El("input", { type: "text", "aria-label": "Email", id: "em" });
    inp.value = "a@b";
    body.appendChild(inp);
    const a = new El("a", { href: "/x" }); a.appendChild(mkText("More")); body.appendChild(a);
    body.appendChild(new El("div")); // empty container -> collapsed
    const d2 = new El("div"); const sp = new El("span"); sp.appendChild(mkText("Span")); d2.appendChild(sp); body.appendChild(d2);
    const hid = new El("div"); hid._style = { display: "none", visibility: "visible" }; hid.appendChild(mkText("Hidden")); body.appendChild(hid);
    body.appendChild(mkText("   \n "));
    h1._rects = [{ left: 10, top: 10, width: 80, height: 20 }];
    p._rects = [{ left: 10, top: 40, width: 80, height: 20 }];
    wrap._rects = [{ left: 10, top: 40, width: 80, height: 20 }];
    snapBtn._rects = [{ left: 10, top: 70, width: 80, height: 20 }];
    inp._rects = [{ left: 100, top: 70, width: 80, height: 20 }];
    a._rects = [{ left: 10, top: 100, width: 80, height: 20 }];
    sp._rects = [{ left: 10, top: 130, width: 80, height: 20 }];
    d2._rects = [{ left: 10, top: 130, width: 80, height: 20 }];
    hid._rects = [{ left: 10, top: 160, width: 80, height: 20 }];
    snapRes = ga.snapshot();
    const lines = snapRes.snapshot.split("\n");
    const want = [
      '- heading "Title" level=1',
      '- text "Hello world"',
      '- button "Submit" [ref=e1]',
      '- textbox "Email" [ref=e2] value="a@b"',
      '- link "More" [ref=e3] href="/x"',
      '- text "Span"'
    ];
    const exact = JSON.stringify(lines) === JSON.stringify(want);
    rec("snapshot_shape_exact", exact, JSON.stringify(lines));
    rec("snapshot_hidden_skipped", snapRes.snapshot.indexOf("Hidden") < 0, snapRes.snapshot);
    rec("snapshot_meta", snapRes.ok === true && snapRes.version === 2 && snapRes.refs === 3 && snapRes.truncated === false, JSON.stringify({ v: snapRes.version, refs: snapRes.refs, n: snapRes.nodes }));
  }

  // 16. ref forms + snapshot->click closed loop
  {
    const r1 = await ga.click("@e2", { trusted: false });
    const r2 = await ga.click("e2", { trusted: false });
    const r3 = await ga.click("[ref=e2]", { trusted: false });
    const r4 = await ga.click('[ref="e2"]', { trusted: false });
    rec("ref_forms_resolve", r1.ok && r2.ok && r3.ok && r4.ok && DOC.getElementById("em")._clicks === 4, JSON.stringify([r1.ok, r2.ok, r3.ok, r4.ok, DOC.getElementById("em")._clicks]));
    rec("verify_element_exists_ref", ga.verify({ type: "element_exists", value: "@e2" }) === true && ga.verify({ type: "element_exists", value: "@e999" }) === false, "ref verify");
    rec("verify_element_missing_ref", ga.verify({ type: "element_missing", value: "@e999" }) === true, "missing ref");
  }

  // 17. stale ref after DOM removal + version bump
  {
    const snap2 = ga.snapshot();
    rec("snapshot_version_bumps", snap2.version === 3 && snap2.refs >= 1, "v" + snap2.version);
    DOC.body.removeChild(snapBtn);
    await expectThrow("stale_ref_detached", () => ga.click("@e1", { trusted: false }), /stale ref: e1/, "transient", "ref_detached");
    await expectThrow("stale_ref_unknown", () => ga.click("@e99", { trusted: false }), /stale ref: e99/, "transient", "ref_unknown");
  }

  // 18. limits
  {
    const body = resetDoc();
    for (let i = 0; i < 30; i++) body.appendChild(mkBtn("B" + i));
    const s1 = ga.snapshot({ maxNodes: 5 });
    rec("limit_nodes", s1.truncated === true && s1.snapshot.split("\n").filter(l => l.startsWith("- ")).length <= 5 && /\[truncated\]$/.test(s1.snapshot), s1.snapshot.slice(-80));
    const s2 = ga.snapshot({ maxChars: 200 });
    rec("limit_chars", s2.truncated === true && s2.chars <= 220 && /\[truncated\]$/.test(s2.snapshot), "chars=" + s2.chars);
  }

  // 19. quoted accessible name keeps bracket text intact (rule 4 must not touch names)
  {
    const body = resetDoc();
    const b = mkBtn(null, { "aria-label": "Go [ref=12, loc=unstable]" });
    body.appendChild(b);
    const s = ga.snapshot();
    rec("quoted_name_untouched", s.snapshot.indexOf('button "Go [ref=12, loc=unstable]"') >= 0, s.snapshot);
  }

  // 20. wait() over composed tree
  {
    const body = resetDoc();
    const host = new El("div"); body.appendChild(host);
    const sr = host.attachShadow();
    const b = mkBtn("Late", { id: "late" });
    setTimeout(() => sr.appendChild(b), 60);
    const w = await ga.wait({ type: "element_exists", value: "#late" }, 2000, 20);
    rec("wait_composed_tree", w.ok === true && w.condition === "element_exists", JSON.stringify(w));
    await expectThrow("wait_timeout_transient", () => ga.wait({ type: "element_exists", value: "#never" }, 120, 20), /wait timeout after 120ms/, "transient");
  }

  // 21. P0-W1: __gaSession persists refs across script injections
  {
    const body = resetDoc();
    const b = mkBtn("Persist", { id: "p" });
    body.appendChild(b);
    const s1 = ga.snapshot();
    const sess = sandbox.__gaSession;
    rec("session_on_window", !!(sess && sess.schema === 1 && sess.version === s1.version && typeof sess.refs === "object" && sess.refs.e1 === b),
        JSON.stringify({ schema: sess && sess.schema, version: sess && sess.version }));
    const ga2 = inject(sandbox, process.argv[2]);
    const r = await ga2.click("@e1", { trusted: false });
    rec("session_ref_persists_across_injection", r.ok === true && b._clicks === 1, JSON.stringify(r));
    const s2 = ga2.snapshot();
    rec("session_version_continues", s2.version === s1.version + 1 && s2.refs >= 1, "v" + s2.version);
    // fresh document window: no snapshot yet -> ref_unknown code + v0 hint
    const body3 = resetDoc();
    body3.appendChild(mkBtn("Fresh", { id: "fr" }));
    const ga3 = load(process.argv[2]);
    await expectThrow("ref_unknown_fresh_session", () => ga3.click("@e1", { trusted: false }), /snapshot v0/, "transient", "ref_unknown");
  }

  // 22. P0-W1: snapshot scope / includeText / caps
  {
    const body = resetDoc();
    const box = new El("div", { id: "box" });
    const inside = mkBtn("Inside", { id: "in" });
    box.appendChild(inside);
    box.appendChild(mkText("InsideText"));
    body.appendChild(box);
    const outside = mkBtn("Outside", { id: "out" });
    outside._rects = [{ left: 10, top: 2000, width: 80, height: 20 }];
    body.appendChild(outside);
    const sPage = ga.snapshot();
    rec("snapshot_page_baseline", sPage.scope === "page" && sPage.snapshot.indexOf('button "Inside"') >= 0 && sPage.snapshot.indexOf('button "Outside"') >= 0,
        JSON.stringify({ scope: sPage.scope, snap: sPage.snapshot }));
    const sScope = ga.snapshot({ scope: "#box" });
    rec("snapshot_scope_selector", sScope.ok === true && sScope.scope === "#box" && sScope.snapshot.indexOf('button "Inside"') >= 0 &&
        sScope.snapshot.indexOf("Outside") < 0 && sScope.snapshot.indexOf('text "InsideText"') >= 0, sScope.snapshot);
    const sRefScope = ga.snapshot({ scope: "@e1" });
    rec("snapshot_scope_ref_previous_version", sRefScope.ok === true && sRefScope.scope === "@e1" && sRefScope.snapshot.indexOf('button "Inside"') >= 0 &&
        sRefScope.snapshot.indexOf("Outside") < 0, sRefScope.snapshot);
    const sNoText = ga.snapshot({ includeText: false });
    rec("snapshot_include_text_false", sNoText.includeText === false && sNoText.snapshot.indexOf('text "InsideText"') < 0 &&
        sNoText.snapshot.indexOf('button "Inside"') >= 0 && sPage.snapshot.indexOf('text "InsideText"') >= 0, sNoText.snapshot);
    const sVp = ga.snapshot({ scope: "viewport" });
    rec("snapshot_scope_viewport", sVp.scope === "viewport" && sVp.snapshot.indexOf('button "Inside"') >= 0 &&
        sVp.snapshot.indexOf("Outside") < 0, sVp.snapshot);
    await expectThrow("snapshot_scope_missing_permanent", () => ga.snapshot({ scope: "#nope" }), /scope selector not found/, "permanent");
    await expectThrow("snapshot_scope_ambiguous_permanent", () => ga.snapshot({ scope: "button" }), /matched 2 elements/, "permanent");
    // caps: maxChars < 200 clamps up to default 20000; maxNodes > 1000 clamps down to 1000
    const body2 = resetDoc();
    for (let i = 0; i < 30; i++) body2.appendChild(mkBtn("Button" + i));
    const sClampChars = ga.snapshot({ maxChars: 50 });
    rec("snapshot_maxchars_lower_clamp", sClampChars.truncated === false && sClampChars.chars > 200,
        "chars=" + sClampChars.chars + " truncated=" + sClampChars.truncated);
    const body3 = resetDoc();
    for (let i = 0; i < 1010; i++) body3.appendChild(mkBtn("B" + i));
    const sCapNodes = ga.snapshot({ maxNodes: 99999, maxChars: 50000 });
    rec("snapshot_maxnodes_upper_cap", sCapNodes.nodes === 1000 && sCapNodes.truncated === true && /maxNodes/.test(sCapNodes.hint || ""),
        JSON.stringify({ nodes: sCapNodes.nodes, truncated: sCapNodes.truncated, hint: sCapNodes.hint }));
  }

  // 23. P0-W1: _actionGate auto-wait (timeoutMs/intervalMs) + dispatch exactly once
  {
    const body = resetDoc();
    const b = mkBtn("Go", { id: "go" });
    b.disabled = true;
    body.appendChild(b);
    setTimeout(() => { b.disabled = false; }, 80);
    const r = await ga.click("#go", { trusted: false, timeoutMs: 1500, intervalMs: 20 });
    rec("actiongate_click_auto_wait", r.ok === true && r.attempts >= 2 && r.waitedMs >= 50 && b._clicks === 1,
        JSON.stringify(r));

    const inp = new El("input", { type: "text", id: "ti" });
    inp.readOnly = true;
    const ev = { input: 0, change: 0 };
    inp.dispatchEvent = function (e) { ev[e.type] = (ev[e.type] || 0) + 1; return true; };
    body.appendChild(inp);
    setTimeout(() => { inp.readOnly = false; }, 60);
    const rt = await ga.type("#ti", "hello", { trusted: false, timeoutMs: 1500, intervalMs: 20 });
    rec("actiongate_type_auto_wait", rt.ok === true && rt.attempts >= 2 && inp.value === "hello" && ev.input === 1 && ev.change === 1,
        JSON.stringify({ attempts: rt.attempts, waitedMs: rt.waitedMs, ev, value: inp.value }));

    const body2 = resetDoc();
    const b2 = mkBtn("Never", { id: "to" });
    b2.disabled = true;
    body2.appendChild(b2);
    let errMsg = "", errKind = "", errAttempts = 0;
    try { await ga.click("#to", { trusted: false, timeoutMs: 120, intervalMs: 20 }); }
    catch (e) {
      errMsg = e.message; errKind = e.kind;
      const m = /auto-wait: (\d+) attempt/.exec(errMsg);
      if (m) errAttempts = Number(m[1]);
    }
    rec("actiongate_timeout_reports_attempts", errKind === "transient" && /element is disabled/.test(errMsg) &&
        errAttempts >= 2 && b2._clicks === 0, errMsg);

    const body3 = resetDoc();
    const b3 = mkBtn("Zero", { id: "z" });
    b3.disabled = true;
    body3.appendChild(b3);
    const t0 = Date.now();
    let zMsg = "";
    try { await ga.click("#z", { trusted: false, timeoutMs: 0, intervalMs: 20 }); }
    catch (e) { zMsg = e.message; }
    rec("actiongate_timeout_zero_single_attempt", /auto-wait: 1 attempt/.test(zMsg) && Date.now() - t0 < 100 && b3._clicks === 0, zMsg);

    const body4 = resetDoc();
    body4.appendChild(mkBtn("Known", { id: "k" }));
    ga.snapshot();
    const t1 = Date.now();
    let uMsg = "", uCode = "";
    try { await ga.click("@e99", { trusted: false, timeoutMs: 1000, intervalMs: 20 }); }
    catch (e) { uMsg = e.message; uCode = e.code; }
    rec("actiongate_ref_unknown_not_retried", uCode === "ref_unknown" && /snapshot v\d+ no longer valid/.test(uMsg) &&
        uMsg.indexOf("auto-wait") < 0 && Date.now() - t1 < 300, uMsg);

    const body5 = resetDoc();
    const b5 = mkBtn("Clamp", { id: "c" });
    b5.disabled = true;
    body5.appendChild(b5);
    let cMsg = "";
    try { await ga.click("#c", { trusted: false, timeoutMs: 60, intervalMs: 1 }); }
    catch (e) { cMsg = e.message; }
    const cm = /auto-wait: (\d+) attempt/.exec(cMsg);
    const cAttempts = cm ? Number(cm[1]) : 0;
    rec("actiongate_interval_clamped_min20", cAttempts >= 2 && cAttempts <= 6, cMsg);
  }

  const failed = results.filter(r => !r.pass);
  console.log(JSON.stringify({ total: results.length, failed: failed.length, failed_items: failed, results }, null, 1));
  process.exit(failed.length ? 1 : 0);
})().catch(e => { console.log(JSON.stringify({ fatal: String(e && e.stack || e), results })); process.exit(2); });
