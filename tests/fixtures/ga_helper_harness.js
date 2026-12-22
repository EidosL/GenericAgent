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

  // ===================== W4: P1 helper cases (W1 actions + dialogs + setFiles) =====================
  function installCdp(sb, handler) {
    vm.runInContext("this.__gaWinRef = window;", sb);
    const listeners = [];
    sb.addEventListener = function (t, fn) { if (t === "message") listeners.push(fn); };
    sb.removeEventListener = function (t, fn) { if (t === "message") { const i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); } };
    sb.__cdpLog = [];
    sb.postMessage = function (msg) {
      if (!msg || !msg.__gaCdpReq) return;
      const reqId = msg.__gaCdpReq;
      const calls = msg.calls || [];
      sb.__cdpLog.push(calls);
      let ok = true, results = [], error = "";
      try {
        results = calls.map(function (c, idx) {
          const m = c.method, p = c.params || {};
          if (handler) { const r = handler(m, p, c, idx, calls); if (r !== undefined) return r; }
          if (m === "DOM.getDocument") return { root: { nodeId: 7 } };
          if (m === "DOM.querySelector") return { nodeId: 42 };
          return {};
        });
      } catch (e) { ok = false; error = String((e && e.message) || e); }
      setTimeout(function () {
        const ev = { source: sb.__gaWinRef, data: { __gaCdpResp: reqId, ok: ok, results: results, error: error } };
        listeners.slice().forEach(function (fn) { try { fn(ev); } catch (_) {} });
      }, 0);
    };
    return sb;
  }
  function lastCdp(sb) { const l = sb.__cdpLog || []; return l[l.length - 1] || []; }
  function dkCalls(sb) { return lastCdp(sb).filter(function (c) { return c.method === "Input.dispatchKeyEvent"; }); }
  function makeDialogShim(sb) {
    const shim = {
      policy: { alert: "accept", confirm: "accept", prompt: { action: "accept", text: null } },
      entries: [], seq: 0, ops: [], rejectPolicy: false
    };
    shim.push = function (e) {
      shim.seq += 1;
      const o = Object.assign({ seq: shim.seq, ts: 1000 + shim.seq, url: "https://t.example/", title: "T" }, e);
      shim.entries.push(o);
      return o;
    };
    shim.report = function (o) {
      o = o || {};
      shim.ops.push(o);
      if (o.op === "poll") {
        const since = Number(o.since) || 0;
        return { ok: true, seq: shim.seq, policy: JSON.parse(JSON.stringify(shim.policy)),
          entries: shim.entries.filter(function (e) { return e.seq > since; }) };
      }
      if (o.op === "policy") {
        if (shim.rejectPolicy) return { ok: false, error: "shim rejected policy" };
        shim.policy = Object.assign({}, shim.policy, JSON.parse(JSON.stringify(o.policy || {})));
        return { ok: true, policy: JSON.parse(JSON.stringify(shim.policy)) };
      }
      if (o.op === "clear") { shim.entries = []; return { ok: true }; }
      return { ok: true };
    };
    sb.__gaDialogs = shim;
    return shim;
  }
  async function catchInfo(fn) {
    try { await fn(); return { thrown: false, message: "", kind: "", code: "" }; }
    catch (e) { return { thrown: true, message: String((e && e.message) || e), kind: (e && e.kind) || "", code: (e && e.code) || "" }; }
  }
  function isErr(r, re, kind, code) {
    return !!(r && r.thrown && re.test(r.message) && (!kind || r.kind === kind) && (!code || r.code === code));
  }
  function mkSelect(id, opts, multiple) {
    const sel = new El("select", { id: id });
    sel.multiple = multiple === true;
    sel.value = "";
    opts.forEach(function (o) {
      const op = new El("option", { value: o[0] });
      op.value = o[0];
      op.selected = o[2] === true;
      op.disabled = o[3] === true;
      op.appendChild(mkText(o[1]));
      sel.appendChild(op);
    });
    return sel;
  }
  function evCount(sel) {
    const ev = { input: 0, change: 0 };
    sel.dispatchEvent = function (e) { ev[e.type] = (ev[e.type] || 0) + 1; return true; };
    return ev;
  }

  // ---- selectOption ----
  {
    const body = resetDoc();
    const sel = mkSelect("sel", [["a", "A"], ["b", "香蕉"], ["c", "C"]]);
    body.appendChild(sel);
    const ev = evCount(sel);
    const r1 = await ga.selectOption("#sel", { label: "香蕉" });
    const r2 = await ga.selectOption("#sel", { index: 0 });
    const r3 = await ga.selectOption("#sel", { value: "c" });
    const ops = sel.childNodes.filter(function (n) { return n.tagName === "OPTION"; });
    rec("select_single_value_label_index",
      r1.ok === true && r1.changed === true && r1.multiple === false && r1.selected.length === 1 &&
      r1.selected[0].value === "b" && r1.selected[0].label === "香蕉" && r1.selected[0].index === 1 &&
      r2.ok === true && r2.changed === true && r2.selected.length === 1 && r2.selected[0].value === "a" &&
      r3.ok === true && r3.changed === true && r3.selected.length === 1 && r3.selected[0].value === "c" &&
      ops[2].selected === true && ops[1].selected === false && ops[0].selected === false &&
      ev.input === 3 && ev.change === 3,
      JSON.stringify({ r1: r1.selected, r2: r2.selected, r3: r3.selected, ev: ev }));
  }
  {
    const body = resetDoc();
    const sel = mkSelect("msel", [["a", "A"], ["b", "B"], ["c", "C"]], true);
    body.appendChild(sel);
    const ev = evCount(sel);
    const r = await ga.selectOption("#msel", { values: ["a", "c"] });
    rec("select_multi_values",
      r.ok === true && r.changed === true && r.multiple === true && r.selected.length === 2 &&
      r.selected[0].value === "a" && r.selected[1].value === "c" &&
      r.selected[0].selected === true && r.selected[1].selected === true &&
      ev.input === 1 && ev.change === 1,
      JSON.stringify({ selected: r.selected, ev: ev }));
  }
  {
    resetDoc();
    const d = new El("div", { id: "d" });
    DOC.body.appendChild(d);
    const cd = await catchInfo(function () { return ga.selectOption("#d", { value: "x" }); });
    rec("select_not_select", isErr(cd, /not a native <select>/, "permanent", "not_select"), cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    const sel = mkSelect("sel", [["a", "A"], ["b", "B"], ["c", "C"]]);
    body.appendChild(sel);
    const ev = evCount(sel);
    const cd = await catchInfo(function () { return ga.selectOption("#sel", { label: "不存在" }); });
    rec("select_option_not_found_lists_options",
      isErr(cd, /option not found/, "permanent", "option_not_found") &&
      /available options/.test(cd.message) && /"a"/.test(cd.message) && /"c"/.test(cd.message) &&
      ev.input === 0 && ev.change === 0,
      cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    const sel = mkSelect("sel", [["a", "A"], ["b", "B"]]);
    body.appendChild(sel);
    const ev = evCount(sel);
    const cd = await catchInfo(function () { return ga.selectOption("#sel", { values: ["a", "b"] }); });
    rec("select_not_multiple", isErr(cd, /not multiple/, "permanent", "not_multiple") && ev.input === 0 && ev.change === 0,
      cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    const sel = mkSelect("sel", [["a", "A"], ["b", "B", false, true]]);
    body.appendChild(sel);
    const ev = evCount(sel);
    const cd = await catchInfo(function () { return ga.selectOption("#sel", { value: "b" }); });
    rec("select_disabled_option", isErr(cd, /option is disabled/, "permanent", "option_disabled") && ev.input === 0 && ev.change === 0,
      cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    const sel = mkSelect("sel", [["a", "A", true], ["b", "B"]]);
    body.appendChild(sel);
    sel.value = "a";
    const ev = evCount(sel);
    const r = await ga.selectOption("#sel", { value: "a" });
    rec("select_no_change_no_events",
      r.ok === true && r.changed === false && r.selected.length === 1 && r.selected[0].value === "a" &&
      ev.input === 0 && ev.change === 0,
      JSON.stringify({ r: r, ev: ev }));
  }

  // ---- scrollIntoView ----
  {
    const body = resetDoc();
    const far = new El("div", { id: "far" });
    far._rects = [{ left: 10, top: 2000, width: 100, height: 20 }];
    let gotOpts = null;
    far.scrollIntoView = function (o) { gotOpts = o; this._rects = [{ left: 12, top: 300, width: 100, height: 20 }]; };
    body.appendChild(far);
    const r = await ga.scrollIntoView("#far", { block: "center" });
    rec("scroll_center_returns_rect",
      r.ok === true && r.scrolled === true && r.in_viewport === true &&
      r.rect.x === 12 && r.rect.y === 300 && r.rect.width === 100 && r.rect.height === 20 &&
      r.viewport.width === 1024 && r.viewport.height === 768 &&
      gotOpts && gotOpts.block === "center" && gotOpts.inline === "nearest" && gotOpts.behavior === "instant",
      JSON.stringify({ r: r, gotOpts: gotOpts }));
  }
  {
    const body = resetDoc();
    const late = new El("div", { id: "late" });
    late._rects = [{ left: 10, top: 100, width: 50, height: 20 }];
    setTimeout(function () { body.appendChild(late); }, 80);
    let ok = false, detail = "";
    try {
      const r = await ga.scrollIntoView("#late", { timeoutMs: 1500, intervalMs: 20 });
      const miss = await catchInfo(function () { return ga.scrollIntoView("#never", { timeoutMs: 120, intervalMs: 20 }); });
      ok = r.ok === true && r.in_viewport === true && isErr(miss, /auto-wait/, "transient");
      detail = JSON.stringify({ r: r, miss: miss.kind + "/" + miss.code + ": " + miss.message });
    } catch (e) {
      detail = "threw " + (e.kind || "") + "/" + (e.code || "") + ": " + e.message;
    }
    rec("scroll_gate_waits_for_element", ok, detail);
  }

  // ---- hover ----
  {
    const body = resetDoc();
    installCdp(sandbox);
    const hv = new El("button", { id: "hv" });
    body.appendChild(hv);
    const r = await ga.hover("#hv");
    const mouse = lastCdp(sandbox).filter(function (c) { return c.method === "Input.dispatchMouseEvent"; });
    rec("hover_moves_dispatches_mousemoved_only",
      r.ok === true && r.x === 60 && r.y === 20 && r.selector === "#hv" &&
      sandbox.__cdpLog.length === 1 && sandbox.__cdpLog[0].length === 2 &&
      mouse.length === 1 && mouse[0].params.type === "mouseMoved" &&
      mouse[0].params.button === "none" && mouse[0].params.buttons === 0 &&
      hv._clicks === 0 && !("dialogs" in r),
      JSON.stringify({ r: r, mouse: mouse }));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const ob = new El("button", { id: "ob" });
    const ov = new El("div", { id: "ov" });
    body.appendChild(ob);
    body.appendChild(ov);
    DOC._hit = [ov];
    const cd = await catchInfo(function () { return ga.hover("#ob", { timeoutMs: 120, intervalMs: 20 }); });
    DOC._hit = null;
    rec("hover_obscured_retries_then_times_out",
      isErr(cd, /obscured at center/, "transient") && /auto-wait: (\d+) attempt/.test(cd.message) &&
      Number(/auto-wait: (\d+) attempt/.exec(cd.message)[1]) >= 2 && sandbox.__cdpLog.length === 0,
      cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const ob = new El("button", { id: "ob" });
    const ov = new El("div", { id: "ov" });
    body.appendChild(ob);
    body.appendChild(ov);
    DOC._hit = [ov];
    const r = await ga.hover("#ob", { force: true });
    DOC._hit = null;
    const mouse = lastCdp(sandbox).filter(function (c) { return c.method === "Input.dispatchMouseEvent"; });
    rec("hover_force_skips_obscured",
      r.ok === true && r.x === 60 && r.y === 20 && sandbox.__cdpLog.length === 1 && mouse.length === 1 && mouse[0].params.type === "mouseMoved",
      JSON.stringify({ r: r, n: mouse.length }));
  }

  // ---- check / uncheck ----
  {
    const body = resetDoc();
    let flips = 0;
    const cb = new El("input", { type: "checkbox", id: "cb" });
    cb.checked = false;
    installCdp(sandbox, function (m, p) {
      if (m === "Input.dispatchMouseEvent" && p.type === "mouseReleased") { flips += 1; cb.checked = !cb.checked; }
    });
    body.appendChild(cb);
    const r = await ga.check("#cb");
    rec("check_toggles_and_dispatches_once",
      r.ok === true && r.checked === true && r.changed === true && r.state === "input" &&
      cb.checked === true && flips === 1 && sandbox.__cdpLog.length === 1 && sandbox.__cdpLog[0].length === 4 &&
      sandbox.__cdpLog[0][2].params.type === "mousePressed" && sandbox.__cdpLog[0][2].params.clickCount === 1,
      JSON.stringify({ r: r, flips: flips }));
  }
  {
    const body = resetDoc();
    let flips = 0;
    const cb = new El("input", { type: "checkbox", id: "cb" });
    cb.checked = true;
    installCdp(sandbox, function (m, p) {
      if (m === "Input.dispatchMouseEvent" && p.type === "mouseReleased") { flips += 1; cb.checked = !cb.checked; }
    });
    body.appendChild(cb);
    const r = await ga.check("#cb");
    rec("check_noop_already_checked",
      r.ok === true && r.checked === true && r.changed === false && r.state === "input" &&
      flips === 0 && sandbox.__cdpLog.length === 0 && cb.checked === true,
      JSON.stringify({ r: r, flips: flips }));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const rb = new El("input", { type: "radio", id: "rb" });
    rb.checked = true;
    body.appendChild(rb);
    const cd = await catchInfo(function () { return ga.uncheck("#rb"); });
    rec("check_radio_cannot_uncheck",
      isErr(cd, /cannot uncheck a radio/, "permanent", "cannot_uncheck_radio") && sandbox.__cdpLog.length === 0 && rb.checked === true,
      cd.kind + "/" + cd.code + ": " + cd.message);
  }
  {
    const body = resetDoc();
    let rel = 0;
    const ar = new El("div", { role: "checkbox", "aria-checked": "false", id: "aria" });
    installCdp(sandbox, function (m, p) {
      if (m === "Input.dispatchMouseEvent" && p.type === "mouseReleased") {
        rel += 1;
        if (ar.getAttribute("aria-checked") === "true") ar.setAttribute("aria-checked", "false");
        else ar.setAttribute("aria-checked", "true");
      }
    });
    body.appendChild(ar);
    const r = await ga.check("#aria");
    rec("check_aria_checkbox",
      r.ok === true && r.state === "aria" && r.checked === true && r.changed === true &&
      ar.getAttribute("aria-checked") === "true" && rel === 1,
      JSON.stringify({ r: r, rel: rel, aria: ar.getAttribute("aria-checked") }));
  }

  // ---- force / no_rect ----
  {
    const body = resetDoc();
    installCdp(sandbox);
    const fb = new El("button", { id: "fb" });
    fb.disabled = true;
    const ov = new El("div", { id: "ov" });
    body.appendChild(fb);
    body.appendChild(ov);
    DOC._hit = [ov];
    const r = await ga.click("#fb", { force: true, trusted: false });
    DOC._hit = null;
    rec("click_force_skips_disabled_and_obscured",
      r.ok === true && r.trusted === false && fb._clicks === 1 && sandbox.__cdpLog.length === 0,
      JSON.stringify({ r: r, clicks: fb._clicks }));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const nr = new El("button", { id: "nr" });
    nr._rects = [];
    body.appendChild(nr);
    const cf = await catchInfo(function () { return ga.click("#nr", { force: true, trusted: false }); });
    const cn = await catchInfo(function () { return ga.click("#nr", { trusted: false, timeoutMs: 60, intervalMs: 20 }); });
    rec("click_force_missing_rect_no_rect",
      isErr(cf, /no rect|zero size/, "permanent", "no_rect") &&
      isErr(cn, /zero size or is not visible/, "transient") && nr._clicks === 0,
      cf.kind + "/" + cf.code + ": " + cf.message + " || " + cn.kind + "/" + cn.code + ": " + cn.message);
  }

  // ---- press ----
  {
    resetDoc();
    installCdp(sandbox);
    const r = await ga.press("Control+a");
    const dk = dkCalls(sandbox);
    rec("press_ctrl_a_modifiers_mask_2_no_text",
      r.ok === true && r.key === "Control+a" && r.modifiers === 2 && r.steps === 3 &&
      lastCdp(sandbox)[0].method === "Emulation.setFocusEmulationEnabled" &&
      dk.length === 2 && dk[0].params.type === "rawKeyDown" && dk[0].params.key === "a" && dk[0].params.code === "KeyA" &&
      dk[0].params.windowsVirtualKeyCode === 65 && dk[0].params.modifiers === 2 && dk[0].params.text === undefined &&
      dk[1].params.type === "keyUp" && dk[1].params.modifiers === 2 && dk[1].params.text === undefined,
      JSON.stringify({ r: r, dk: dk.map(function (c) { return c.params; }) }));
  }
  {
    resetDoc();
    installCdp(sandbox);
    const r = await ga.press("Shift+Tab");
    const dk = dkCalls(sandbox);
    rec("press_shift_tab_mask_8",
      r.ok === true && r.key === "Shift+Tab" && r.modifiers === 8 && r.steps === 3 &&
      dk.length === 2 && dk[0].params.type === "rawKeyDown" && dk[0].params.key === "Tab" && dk[0].params.code === "Tab" &&
      dk[0].params.windowsVirtualKeyCode === 9 && dk[0].params.modifiers === 8 && dk[0].params.text === undefined &&
      dk[1].params.type === "keyUp" && dk[1].params.modifiers === 8,
      JSON.stringify({ r: r, dk: dk.map(function (c) { return c.params; }) }));
  }
  {
    resetDoc();
    installCdp(sandbox);
    const r = await ga.press("Enter");
    const dk = dkCalls(sandbox);
    rec("press_enter_matches_legacy_calls",
      r.ok === true && r.key === "Enter" && r.modifiers === 0 && r.steps === 4 &&
      dk.length === 3 && dk[0].params.type === "rawKeyDown" && dk[0].params.key === "Enter" &&
      dk[0].params.code === "Enter" && dk[0].params.windowsVirtualKeyCode === 13 && dk[0].params.text === undefined &&
      dk[1].params.type === "keyDown" && dk[1].params.text === "\r" && dk[1].params.unmodifiedText === "\r" &&
      dk[2].params.type === "keyUp" && dk[2].params.key === "Enter" &&
      dk.every(function (c) { return c.params.modifiers === undefined; }),
      JSON.stringify({ r: r, dk: dk.map(function (c) { return c.params; }) }));
  }
  {
    resetDoc();
    installCdp(sandbox);
    const r = await ga.press("ctrl+return");
    const dk = dkCalls(sandbox);
    rec("press_alias_ctrl_return",
      r.ok === true && r.key === "Control+Enter" && r.modifiers === 2 && r.steps === 3 &&
      dk.length === 2 && dk[0].params.type === "rawKeyDown" && dk[0].params.key === "Enter" &&
      dk[0].params.code === "Enter" && dk[0].params.windowsVirtualKeyCode === 13 && dk[0].params.modifiers === 2,
      JSON.stringify({ r: r, dk: dk.map(function (c) { return c.params; }) }));
  }
  {
    const c1 = await catchInfo(function () { return ga.press(""); });
    const c2 = await catchInfo(function () { return ga.press("Control+"); });
    const c3 = await catchInfo(function () { return ga.press("a+Control"); });
    const c4 = await catchInfo(function () { return ga.press("Control+Control+a"); });
    const c5 = await catchInfo(function () { return ga.press("Control+Shift"); });
    rec("press_bad_combo_errors",
      isErr(c1, /non-empty string/, "permanent", "bad_combo") &&
      isErr(c2, /bad key combo|empty/i, "permanent", "bad_combo") &&
      isErr(c3, /must be the last segment/, "permanent", "bad_combo") &&
      isErr(c4, /duplicate modifier/, "permanent", "bad_combo") &&
      isErr(c5, /modifier cannot be the final key/, "permanent", "bad_combo"),
      [c1, c2, c3, c4, c5].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }
  {
    const c1 = await catchInfo(function () { return ga.press("Control+NotAKey"); });
    const c2 = await catchInfo(function () { return ga.press("NotAKey"); });
    const c3 = await catchInfo(function () { return ga.press("Hyper+a"); });
    rec("press_unknown_key_errors",
      isErr(c1, /key not allowed: NotAKey/, "permanent", "key_not_allowed") &&
      isErr(c2, /key not allowed: NotAKey/, "permanent", "key_not_allowed") &&
      isErr(c3, /not allowed/i, "permanent"),
      [c1, c2, c3].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }
  {
    resetDoc();
    installCdp(sandbox);
    const r1 = await ga.press("plus");
    const d1 = dkCalls(sandbox);
    const r2 = await ga.press("Control+Plus");
    const d2 = dkCalls(sandbox);
    rec("press_plus_key",
      r1.ok === true && r1.key === "Plus" && r1.modifiers === 0 && r1.steps === 4 && d1.length === 3 &&
      d1[0].params.key === "+" && d1[0].params.code === "Equal" && d1[0].params.windowsVirtualKeyCode === 187 &&
      d1[1].params.type === "keyDown" && d1[1].params.text === "+" &&
      r2.ok === true && r2.key === "Control+Plus" && r2.modifiers === 2 && r2.steps === 3 && d2.length === 2 &&
      d2[0].params.key === "+" && d2[0].params.code === "Equal" && d2[0].params.modifiers === 2,
      JSON.stringify({ r1: r1, r2: r2, d1: d1.map(function (c) { return c.params; }) }));
  }

  // ---- dialogs ----
  {
    delete sandbox.__gaDialogs;
    const r = await ga.dialogs();
    rec("dialogs_missing_shim_installed_false",
      r.ok === true && r.installed === false && r.policy === null && r.seq === 0 &&
      Array.isArray(r.events) && r.events.length === 0 && typeof r.hint === "string" && /shim/i.test(r.hint),
      JSON.stringify(r));
  }
  {
    resetDoc();
    sandbox.__gaSession.dialogs = { seq: 0 };
    const shim = makeDialogShim(sandbox);
    shim.push({ type: "alert", message: "hello", action: "accepted", return_value: true });
    shim.push({ type: "confirm", message: "sure?", action: "accepted", return_value: true });
    const r1 = await ga.dialogs();
    const r2 = await ga.dialogs();
    const r3 = await ga.dialogs({ all: true });
    shim.push({ type: "prompt", message: "name?", action: "accepted", return_value: true, prompt_text: "bob" });
    const r4 = await ga.dialogs();
    const r5 = await ga.dialogs({ since: 1 });
    const seqs = function (r) { return r.events.map(function (e) { return e.seq; }).join(","); };
    rec("dialogs_default_cursor_no_duplicates",
      r1.ok === true && r1.installed === true && seqs(r1) === "1,2" && r1.seq === 2 && r1.policy.confirm === "accept" &&
      r2.ok === true && r2.events.length === 0 && r2.seq === 2 &&
      seqs(r3) === "1,2" && seqs(r4) === "3" && r4.seq === 3 &&
      seqs(r5) === "2,3" && sandbox.__gaSession.dialogs.seq === 3,
      JSON.stringify({ s1: seqs(r1), s2: seqs(r2), s3: seqs(r3), s4: seqs(r4), s5: seqs(r5), cur: sandbox.__gaSession.dialogs.seq }));
  }
  {
    resetDoc();
    sandbox.__gaSession.dialogs = { seq: 0 };
    const shim = makeDialogShim(sandbox);
    const r = await ga.dialogs({ policy: { confirm: "dismiss" } });
    const sent = shim.ops.filter(function (o) { return o.op === "policy"; })[0];
    rec("dialogs_policy_confirm_dismiss",
      r.ok === true && r.installed === true && r.policy.confirm === "dismiss" && r.policy.alert === "accept" &&
      r.seq === 0 && r.events.length === 0 && shim.policy.confirm === "dismiss" &&
      !!(sent && sent.policy && sent.policy.confirm === "dismiss"),
      JSON.stringify({ r: r, ops: shim.ops }));
  }
  {
    resetDoc();
    sandbox.__gaSession.dialogs = { seq: 0 };
    const shim = makeDialogShim(sandbox);
    installCdp(sandbox);
    const del = new El("button", { id: "del" });
    del.click = function () { this._clicks += 1; shim.push({ type: "confirm", message: "确定删除?", action: "accepted", return_value: true }); };
    DOC.body.appendChild(del);
    const r1 = await ga.click("#del", { trusted: false });
    const after1 = await ga.dialogs();
    resetDoc();
    const noop = new El("button", { id: "noop" });
    DOC.body.appendChild(noop);
    const r2 = await ga.click("#noop", { trusted: false });
    rec("action_result_includes_dialogs_once",
      r1.ok === true && Array.isArray(r1.dialogs) && r1.dialogs.length === 1 &&
      r1.dialogs[0].type === "confirm" && r1.dialogs[0].message === "确定删除?" &&
      r1.dialogs[0].action === "accepted" && r1.dialogs[0].return_value === true &&
      sandbox.__gaSession.dialogs.seq === 1 && after1.events.length === 0 &&
      r2.ok === true && !("dialogs" in r2),
      JSON.stringify({ r1d: r1.dialogs, seq: sandbox.__gaSession.dialogs.seq, r2: r2 }));
  }
  {
    resetDoc();
    // missing shim: helper validates policy itself -> permanent bad_policy
    delete sandbox.__gaDialogs;
    const c1 = await catchInfo(function () { return ga.dialogs({ policy: { confirm: "maybe" } }); });
    const c2 = await catchInfo(function () { return ga.dialogs({ policy: { prompt: "x" } }); });
    sandbox.__gaSession.dialogs = { seq: 0 };
    const shim = makeDialogShim(sandbox);
    shim.rejectPolicy = true;
    const c3 = await catchInfo(function () { return ga.dialogs({ policy: { confirm: "dismiss" } }); });
    rec("bad_policy_permanent",
      isErr(c1, /invalid dialog policy confirm/, "permanent", "bad_policy") &&
      isErr(c2, /invalid dialog policy prompt/, "permanent", "bad_policy") &&
      isErr(c3, /policy|reject/i, "permanent", "bad_policy"),
      [c1, c2, c3].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }

  // ---- setFiles ----
  {
    const body = resetDoc();
    installCdp(sandbox);
    const f = new El("input", { type: "file", id: "f" });
    body.appendChild(f);
    const many = []; for (let i = 0; i < 11; i++) many.push("C:\\data\\f" + i + ".txt");
    const c1 = await catchInfo(function () { return ga.setFiles("#f", []); });
    const c2 = await catchInfo(function () { return ga.setFiles("#f", "C:\\data\\a.txt"); });
    const c3 = await catchInfo(function () { return ga.setFiles("#f", many); });
    const c4 = await catchInfo(function () { return ga.setFiles("#f", ["relative.txt"]); });
    const c5 = await catchInfo(function () { return ga.setFiles("#f", ["C:\\data\\bad\nname.txt"]); });
    const c6 = await catchInfo(function () { return ga.setFiles("#f", [123]); });
    rec("setfiles_bad_args_and_not_absolute",
      isErr(c1, /paths must be an array/, "permanent", "bad_args") &&
      isErr(c2, /paths must be an array/, "permanent", "bad_args") &&
      isErr(c3, /paths must be an array/, "permanent", "bad_args") &&
      isErr(c4, /path must be absolute/, "permanent", "not_absolute") &&
      isErr(c5, /path must be absolute/, "permanent", "not_absolute") &&
      isErr(c6, /paths must be an array|must be a string/i, "permanent", "bad_args") &&
      sandbox.__cdpLog.length === 0,
      [c1, c2, c3, c4, c5, c6].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const f = new El("input", { type: "file", id: "f" });
    body.appendChild(f);
    const c1 = await catchInfo(function () { return ga.setFiles("@e1", ["C:\\data\\demo.txt"]); });
    const c2 = await catchInfo(function () { return ga.setFiles("e1", ["C:\\data\\demo.txt"]); });
    const c3 = await catchInfo(function () { return ga.setFiles("[ref=e1]", ["C:\\data\\demo.txt"]); });
    const c4 = await catchInfo(function () { return ga.setFiles('@e2', ["C:\\data\\demo.txt"]); });
    rec("setfiles_ref_rejected",
      isErr(c1, /does not support ref selectors/, "permanent", "ref_not_supported") &&
      isErr(c2, /does not support ref selectors/, "permanent", "ref_not_supported") &&
      isErr(c3, /does not support ref selectors/, "permanent", "ref_not_supported") &&
      isErr(c4, /does not support ref selectors/, "permanent", "ref_not_supported") &&
      sandbox.__cdpLog.length === 0,
      [c1, c2, c3, c4].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const tx = new El("div", { id: "txt" });
    const inp = new El("input", { id: "tx", type: "text" });
    const empty = new El("input", { id: "nt" });
    body.appendChild(tx);
    body.appendChild(inp);
    body.appendChild(empty);
    const c1 = await catchInfo(function () { return ga.setFiles("#txt", ["C:\\data\\demo.txt"]); });
    const c2 = await catchInfo(function () { return ga.setFiles("#tx", ["C:\\data\\demo.txt"]); });
    const c3 = await catchInfo(function () { return ga.setFiles("#nt", ["C:\\data\\demo.txt"]); });
    rec("setfiles_non_input_no_file_input",
      isErr(c1, /not a file input/, "permanent", "no_file_input") &&
      isErr(c2, /not a file input \(type=text\)/, "permanent", "no_file_input") &&
      isErr(c3, /not a file input/, "permanent", "no_file_input") &&
      sandbox.__cdpLog.length === 0,
      [c1, c2, c3].map(function (c) { return c.kind + "/" + c.code + ":" + c.message; }).join(" | "));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const f = new El("input", { type: "file", id: "f" });
    body.appendChild(f);
    const r = await ga.setFiles("#f", ["C:\\data\\demo.txt"]);
    const log = sandbox.__cdpLog;
    const calls = log[0] || [];
    rec("setfiles_batch_calls_exact_three_with_refs",
      r.ok === true && log.length === 1 && calls.length === 3 &&
      calls[0].method === "DOM.getDocument" &&
      calls[1].method === "DOM.querySelector" && calls[1].params.nodeId === "$0.root.nodeId" && calls[1].params.selector === "#f" &&
      calls[2].method === "DOM.setFileInputFiles" && calls[2].params.nodeId === "$1.nodeId" &&
      Array.isArray(calls[2].params.files) && calls[2].params.files.length === 1 && calls[2].params.files[0] === "C:\\data\\demo.txt",
      JSON.stringify({ r: r, calls: calls }));
  }
  {
    const body = resetDoc();
    const f = new El("input", { type: "file", id: "f" });
    f.hidden = true;
    body.appendChild(f);
    installCdp(sandbox, function (m, p) {
      if (m === "DOM.setFileInputFiles") {
        f.files = (p.files || []).map(function (x, i) {
          const nm = String(x).split(/[\\/]/).pop();
          return { name: nm, size: 11 + i, lastModified: 1700000000000 + i, type: "text/plain" };
        });
      }
    });
    const r = await ga.setFiles("#f", ["C:\\data\\demo.txt"]);
    const r2 = await ga.setFiles("#f", ["C:\\data\\a.txt", "C:\\data\\b.pdf"]);
    rec("setfiles_success_reads_files",
      r.ok === true && r.selector === "#f" && r.count === 1 && r.files.length === 1 &&
      r.files[0].name === "demo.txt" && r.files[0].size === 11 &&
      r.files[0].lastModified === 1700000000000 && r.files[0].type === "text/plain" &&
      r2.ok === true && r2.count === 2 && r2.files[0].name === "a.txt" && r2.files[1].name === "b.pdf",
      JSON.stringify({ r: r, r2: r2 }));
  }


function fEl(doc, tag, attrs) {
  const el = new El(tag, attrs);
  el.ownerDocument = doc;
  Object.defineProperty(el, "isConnected", { get() { return true; } });
  return el;
}
function makeFrameDoc(frameEl) {
  const doc = {
    nodeType: 9, childNodes: [], _hit: null, body: null, documentElement: null, defaultView: null,
    appendChild(n) { if (n.parentNode) n.parentNode.removeChild(n); n.parentNode = this; this.childNodes.push(n); return n; },
    removeChild(n) { const i = this.childNodes.indexOf(n); if (i >= 0) this.childNodes.splice(i, 1); n.parentNode = null; },
    querySelectorAll(sel) { return qsa(this, sel); },
    querySelector(sel) { return qsa(this, sel)[0] || null; },
    getElementById(id) { return walkLight(this, []).find(e => e.id === id) || null; },
    elementsFromPoint(x, y) { if (doc._hit) return doc._hit; const h = geoHit(this, x, y); return h ? [h] : []; }
  };
  const html = fEl(doc, "html");
  const body = fEl(doc, "body");
  html.appendChild(body); doc.appendChild(html); doc.documentElement = html; doc.body = body;
  const win = {
    document: doc, frameElement: frameEl, innerWidth: 300, innerHeight: 200,
    getComputedStyle(el) { return el && el._style ? el._style : { display: "block", visibility: "visible" }; },
    Event: function (type, init) { this.type = type; this.bubbles = !!(init && init.bubbles); },
    HTMLInputElement: { prototype: {} }, HTMLTextAreaElement: { prototype: {} }
  };
  doc.defaultView = win;
  frameEl.contentDocument = doc;
  frameEl.contentWindow = win;
  return { doc, body, win };
}

async function runFrameTests() {
  {
    const body = resetDoc();
    installCdp(sandbox);
    const head = new El("h1", { id: "h1" }); head.appendChild(mkText("Checkout"));
    const fr = new El("iframe", { id: "pay", title: "Pay", src: "/pay" });
    fr._rects = [{ left: 200, top: 100, width: 300, height: 200 }];
    const fd = makeFrameDoc(fr);
    const fbtn = fEl(fd.doc, "button", { id: "fbtn" });
    fbtn._rects = [{ left: 50, top: 40, width: 100, height: 20 }];
    fbtn.appendChild(mkText("Pay Now"));
    const femail = fEl(fd.doc, "input", { id: "femail", type: "email", placeholder: "you@x", "aria-labelledby": "flbl" });
    femail._rects = [{ left: 50, top: 80, width: 100, height: 20 }];
    const flbl = fEl(fd.doc, "span", { id: "flbl" }); flbl.appendChild(mkText("Email"));
    fd.body.appendChild(fbtn); fd.body.appendChild(femail); fd.body.appendChild(flbl);
    const dupTop = new El("input", { id: "dup", type: "text" });
    const dupFrm = fEl(fd.doc, "input", { id: "dup", type: "text" });
    fd.body.appendChild(dupFrm);
    body.appendChild(head); body.appendChild(fr); body.appendChild(dupTop);

    const snap = ga.snapshot();
    const lines = snap.snapshot.split("\n");
    const payLine = lines.find(l => l.indexOf('iframe "Pay"') >= 0) || "";
    const btnLine = lines.find(l => l.indexOf('button "Pay Now"') >= 0) || "";
    const emailLine = lines.find(l => l.indexOf('textbox "Email"') >= 0) || "";
    rec("frame01_snapshot_merges_same_origin_iframe",
      payLine.indexOf("same-origin") >= 0 && payLine.indexOf('src="/pay"') >= 0 &&
      btnLine.length > 0 && emailLine.length > 0 &&
      snap.frames && snap.frames.sameOrigin === 1 && snap.frames.crossOrigin === 0,
      JSON.stringify({ payLine, btnLine, emailLine, frames: snap.frames }));

    const m = /\[ref=(e\d+)\]/.exec(btnLine);
    const rClick = m ? await ga.click("@" + m[1], { trusted: true }) : null;
    const mouse = lastCdp(sandbox).filter(c => c.method === "Input.dispatchMouseEvent");
    rec("frame02_click_ref_in_frame_uses_top_coords",
      !!m && rClick && rClick.ok === true && mouse.length >= 1 &&
      mouse[0].params.x === 300 && mouse[0].params.y === 150,
      JSON.stringify({ ref: m && m[1], rClick, mouse: mouse[0] && mouse[0].params }));

    const rType = await ga.type("#femail", "a@b.c", { trusted: false });
    const rTypeT = await ga.type("#femail", "z@y.c", { trusted: true });
    const ins = lastCdp(sandbox).filter(c => c.method === "Input.insertText");
    rec("frame03_type_in_frame_both_modes",
      rType.ok === true && femail.value === "a@b.c" &&
      rTypeT.ok === true && ins.length === 1 && ins[0].params.text === "z@y.c",
      JSON.stringify({ rType, rTypeT, ins: ins[0] && ins[0].params }));

    const vt = ga.verify({ type: "text_contains", value: "Pay Now" });
    const sc = await ga.scrollIntoView("#fbtn");
    const cScoped = await catchInfo(function () { return ga.snapshot({ scope: "#far" }); });
    const scoped = ga.snapshot({ scope: "#pay" });
    rec("frame04_verify_text_scroll_and_scoped_snapshot",
      vt === true && sc.ok === true && sc.in_viewport === true &&
      sc.rect.x === 250 && sc.rect.y === 140 && sc.viewport.width === 1024 &&
      scoped.snapshot.indexOf('button "Pay Now"') >= 0 && scoped.scope === "#pay",
      JSON.stringify({ vt, sc, scopedFirst: scoped.snapshot.split("\n")[0] }));

    const cDup = await catchInfo(function () { return ga.click("#dup", { trusted: false }); });
    rec("frame05_selector_spanning_docs_hint",
      isErr(cDup, /matched 2/, "permanent") && /same-origin iframe/.test(cDup.message),
      cDup.kind + "/" + cDup.code + ":" + cDup.message);

    const ffile = fEl(fd.doc, "input", { id: "ffile", type: "file" });
    fd.body.appendChild(ffile);
    const cSf = await catchInfo(function () { return ga.setFiles("#ffile", ["C:\\data\\demo.txt"]); });
    rec("frame06_setfiles_in_iframe_rejected",
      isErr(cSf, /inside a same-origin iframe/, "permanent", "frame_not_supported"),
      cSf.kind + "/" + cSf.code + ":" + cSf.message);
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const fr = new El("iframe", { id: "pay2", title: "Pay" });
    fr._rects = [{ left: 200, top: 100, width: 300, height: 200 }];
    const fd = makeFrameDoc(fr);
    const fbtn = fEl(fd.doc, "button", { id: "fbtn2" });
    fbtn._rects = [{ left: 50, top: 40, width: 100, height: 20 }];
    fbtn.appendChild(mkText("Pay"));
    fd.body.appendChild(fbtn);
    body.appendChild(fr);
    const overlay = new El("div", { id: "ov-top" });
    overlay._rects = [{ left: 0, top: 0, width: 1024, height: 768 }];
    body.appendChild(overlay);
    const c1 = await catchInfo(function () { return ga.click("#fbtn2", { trusted: true, timeoutMs: 40, intervalMs: 10 }); });
    rec("frame07_top_overlay_obscures_frame_target",
      isErr(c1, /obscured at center \(300,150\) by div#ov-top/, "transient"),
      c1.kind + "/" + c1.code + ":" + c1.message);

    body.removeChild(overlay);
    const inOv = fEl(fd.doc, "div", { id: "ov-in" });
    inOv._rects = [{ left: 0, top: 0, width: 300, height: 200 }];
    fd.body.appendChild(inOv);
    const c2 = await catchInfo(function () { return ga.click("#fbtn2", { trusted: true, timeoutMs: 40, intervalMs: 10 }); });
    const rForce = await ga.click("#fbtn2", { trusted: true, force: true });
    const mouse = lastCdp(sandbox).filter(c => c.method === "Input.dispatchMouseEvent");
    rec("frame08_inner_overlay_obscures_and_force_bypasses",
      isErr(c2, /obscured at center \(300,150\) by div#ov-in/, "transient") &&
      rForce.ok === true && mouse.length >= 1 && mouse[0].params.x === 300 && mouse[0].params.y === 150,
      c2.message + " | force=" + JSON.stringify(rForce) + " mouse=" + JSON.stringify(mouse[0] && mouse[0].params));
  }
  {
    const body = resetDoc();
    installCdp(sandbox);
    const ad = new El("iframe", { id: "ad", title: "Ad", src: "https://ads.example/x" });
    ad._rects = [{ left: 600, top: 300, width: 300, height: 200 }];
    body.appendChild(ad);
    const snap = ga.snapshot();
    const adLine = snap.snapshot.split("\n").find(l => l.indexOf('iframe "Ad"') >= 0) || "";
    const am = /\[ref=(e\d+)\]/.exec(adLine);
    const cClick = am ? await catchInfo(function () { return ga.click("@" + am[1], { trusted: false }); })
                      : { thrown: false, message: "no ref", kind: "", code: "" };
    const cScope = await catchInfo(function () { return ga.snapshot({ scope: "#ad" }); });
    const cMiss = await catchInfo(function () { return ga.click("#nothing", { trusted: false, timeoutMs: 40, intervalMs: 10 }); });
    rec("frame09_cross_origin_marker_and_errors",
      adLine.indexOf("cross-origin") >= 0 && adLine.indexOf("https://ads.example/x") >= 0 &&
      snap.frames && snap.frames.crossOrigin === 1 && snap.frames.sameOrigin === 0 &&
      isErr(cClick, /cross-origin iframe/, "permanent", "cross_origin_iframe") &&
      isErr(cScope, /cross-origin iframe/, "permanent", "cross_origin_iframe") &&
      isErr(cMiss, /cross-origin iframe\(s\) are not searchable/, "transient"),
      JSON.stringify({ adLine, cClick: cClick.message, cScope: cScope.message, cMiss: cMiss.message }));
  }
}
  await (async function runNestedFrameTest() {
    const body = resetDoc();
    installCdp(sandbox);
    const outer = new El("iframe", { id: "outer", title: "Outer", src: "/outer" });
    outer._rects = [{ left: 100, top: 100, width: 400, height: 300 }];
    const od = makeFrameDoc(outer);
    const inner = fEl(od.doc, "iframe", { id: "inner", title: "Inner", src: "/inner" });
    inner._rects = [{ left: 50, top: 50, width: 200, height: 150 }];
    const idoc = makeFrameDoc(inner);
    const deep = fEl(idoc.doc, "button", { id: "deep" });
    deep._rects = [{ left: 10, top: 0, width: 80, height: 20 }];
    deep.appendChild(mkText("Deep Pay"));
    idoc.body.appendChild(deep);
    od.body.appendChild(inner);
    body.appendChild(outer);
    const snap = ga.snapshot();
    const lines = snap.snapshot.split("\n");
    const deepLine = lines.find(l => l.indexOf('button "Deep Pay"') >= 0) || "";
    const dm = /\[ref=(e\d+)\]/.exec(deepLine);
    const rClick = dm ? await ga.click("@" + dm[1], { trusted: true }) : null;
    const mouse = lastCdp(sandbox).filter(c => c.method === "Input.dispatchMouseEvent");
    const vt = ga.verify({ type: "text_contains", value: "Deep Pay" });
    rec("frame10_nested_same_origin_frames_offsets",
      snap.frames && snap.frames.sameOrigin === 2 && snap.frames.crossOrigin === 0 &&
      !!dm && rClick && rClick.ok === true && vt === true &&
      mouse.length >= 1 && mouse[0].params.x === 200 && mouse[0].params.y === 160,
      JSON.stringify({ frames: snap.frames, deepLine, rClick, mouse: mouse[0] && mouse[0].params, vt }));
  })();
  await runFrameTests();

  const failed = results.filter(r => !r.pass);
  console.log(JSON.stringify({ total: results.length, failed: failed.length, failed_items: failed, results }, null, 1));
  process.exit(failed.length ? 1 : 0);
})().catch(e => { console.log(JSON.stringify({ fatal: String(e && e.stack || e), results })); process.exit(2); });
