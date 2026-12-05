/* Principle viewer — three tabs over the deterministic graph.
 * Data: served page fetches /api/*; exported page reads window.__PRINCIPLE_DATA__.
 */
"use strict";
(function () {
  var EMBEDDED = window.__PRINCIPLE_DATA__ || null;

  var KIND_COLORS = {
    symbol: "#34d3a6", file: "#8b98a5", repo: "#6fbfe0",
    package: "#7bd88f", target: "#f87171", external: "#5d6b79"
  };
  // Semantic colour per symbol_kind: mint = functions/methods, cyan = data
  // (variables/fields/enum members), amber = records/classes, violet = type/
  // namespace aliases. Structural kinds (file/repo/package/target/external)
  // keep their OWN KIND_COLORS so they never collide with a symbol colour.
  var TYPE_COLORS = {
    function: "#34d3a6", method: "#34d3a6", constructor: "#34d3a6",
    destructor: "#34d3a6", template_function: "#34d3a6",
    variable: "#56c7d8", field: "#56c7d8", enum_member: "#56c7d8",
    struct: "#e0b15a", class: "#e0b15a", union: "#e0b15a", template_class: "#e0b15a",
    enum: "#8f9bf0", typedef: "#8f9bf0", namespace: "#8f9bf0"
  };
  var TYPE_LABEL = {
    function: "function", method: "method", constructor: "constructor",
    destructor: "destructor", template_function: "function",
    variable: "variable", field: "field", enum_member: "enum member",
    struct: "struct", class: "class", union: "union", template_class: "class",
    enum: "enum", typedef: "typedef", namespace: "namespace"
  };
  var KIND_LABEL = {
    symbol: "symbols", file: "files", repo: "repositories",
    package: "packages", target: "build targets", external: "external"
  };
  // Graph legend buckets: many symbol kinds collapse into a few readable groups.
  var LEGEND_GROUPS = [
    { key: "functions", label: "functions", color: "#34d3a6",
      test: function (k) { return k === "function" || k === "method" || k === "constructor" || k === "destructor" || k === "template_function"; } },
    { key: "variables", label: "variables & fields", color: "#56c7d8",
      test: function (k) { return k === "variable" || k === "field" || k === "enum_member"; } },
    { key: "structs", label: "structs & classes", color: "#e0b15a",
      test: function (k) { return k === "struct" || k === "class" || k === "union" || k === "template_class"; } },
    { key: "types", label: "types & namespaces", color: "#8f9bf0",
      test: function (k) { return k === "enum" || k === "typedef" || k === "namespace"; } }
  ];
  var PALETTE = [
    "#34d3a6", "#e0b15a", "#8f9bf0", "#56c7d8", "#e8749c",
    "#7bd88f", "#d9a6ff", "#f0a070", "#6fbfe0", "#c9b38a"
  ];
  // Edge relation kinds -> colour: mint=calls, violet=uses, amber=includes,
  // cyan=defines. Grey fallback for neutral/unknown edges.
  var EDGE_COLORS = { call: "#34d3a6", use: "#8f9bf0", include: "#e0b15a", define: "#56c7d8" };
  function edgeKindColor(kind) {
    var k = String(kind || "").toLowerCase();
    if (k === "call" || k === "calls") return EDGE_COLORS.call;
    if (k === "use" || k === "references" || k === "ref") return EDGE_COLORS.use;
    if (k === "include" || k === "includes") return EDGE_COLORS.include;
    if (k === "define" || k === "defines") return EDGE_COLORS.define;
    return "#3f4c5c";
  }
  function edgeKindLabel(kind) {
    var k = String(kind || "").toLowerCase();
    if (k === "call" || k === "calls") return "call";
    if (k === "use" || k === "references" || k === "ref") return "use";
    if (k === "include" || k === "includes") return "include";
    if (k === "define" || k === "defines") return "define";
    return kind || "edge";
  }
  function basename(p) {
    var s = String(p || "");
    var i = s.lastIndexOf("/");
    return i >= 0 ? s.slice(i + 1) : s;
  }

  var state = {
    nodes: [], edges: [], degree: new Map(), adjacency: new Map(),
    multiRepo: false,
    colorBy: "type",
    selected: null, tab: "overview", hiddenGroups: new Set(),
    groups: [], groupIdx: new Map(),
    network: null, treeRoot: null, loadLimit: 600, treeFocus: "all",
    clusterPath: "", clusterLeaf: false, clusterLevel: null, clusterDrawn: false,
    repoColors: {},
    graphMode: "repos", showAllSymbols: false, relations: {}, clusterIds: new Set(),
    graphDrawn: false,
  };
  var exploreRoots = [];
  var exploreItems = new Map();
  var exploreSearchTimer = null;
  var exploreSearchVersion = 0;
  var exploreSelectionVersion = 0;
  var exploreSelectedItem = null;
  var exploreCurrentDetail = null;
  var exploreMapNetwork = null;

  // symbol id -> "repo/dir/file" scope (embedded only, built from the tree).
  var nodePath = new Map();
  function buildNodePathMap() {
    if (!EMBEDDED) return;
    var roots = (EMBEDDED.tree && EMBEDDED.tree.roots) || [];
    roots.forEach(function (root) {
      (function walk(n, parts) {
        var p = parts.concat([n.name]);
        (n.children || []).forEach(function (c) {
          if (c.leaf && c.id) nodePath.set(c.id, p.join("/"));
          else walk(c, p);
        });
      })(root, []);
    });
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function typeOf(n) { return n.symbol_kind || n.kind || "node"; }
  function api(path) {
    return fetch(path, { headers: { Accept: "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
  }
  function nodeById(id) {
    for (var i = 0; i < state.nodes.length; i++) if (state.nodes[i].id === id) return state.nodes[i];
    return null;
  }

  function reportGraphError(msg) {
    var el = document.getElementById("gstatus");
    if (el) { el.textContent = msg; el.hidden = false; }
    else if (window.console) console.error(msg);
  }

  function buildIndex() {
    state.degree = new Map();
    state.adjacency = new Map();
    state.nodes.forEach(function (n) { state.degree.set(n.id, 0); state.adjacency.set(n.id, []); });
    state.edges.forEach(function (e) {
      if (!state.degree.has(e.src) || !state.degree.has(e.dst)) return;
      state.degree.set(e.src, state.degree.get(e.src) + 1);
      state.degree.set(e.dst, state.degree.get(e.dst) + 1);
      state.adjacency.get(e.src).push(e.dst);
      state.adjacency.get(e.dst).push(e.src);
    });
    var repos = new Set();
    state.nodes.forEach(function (n) {
      if (n.kind !== "external" && n.repo && n.repo !== "external") repos.add(n.repo);
    });
    state.multiRepo = repos.size > 1;
    rebuildGroups();
  }

  // Stable grouping key for a node under the current colorBy.
  function groupKey(n) {
    if (state.colorBy === "repo" && state.multiRepo) return "repo:" + (n.repo || "workspace");
    if (n.kind === "symbol") {
      var sk = n.symbol_kind || "function";
      for (var i = 0; i < LEGEND_GROUPS.length; i++) if (LEGEND_GROUPS[i].test(sk)) return LEGEND_GROUPS[i].key;
      return "other";
    }
    return "kind:" + (n.kind || "node");
  }
  function groupLabel(key) {
    if (key.indexOf("repo:") === 0) return key.slice(5);
    if (key.indexOf("kind:") === 0) return KIND_LABEL[key.slice(5)] || key.slice(5);
    if (key === "other") return "other symbols";
    for (var i = 0; i < LEGEND_GROUPS.length; i++) if (LEGEND_GROUPS[i].key === key) return LEGEND_GROUPS[i].label;
    return key;
  }
  function groupColorFor(key) {
    if (key.indexOf("kind:") === 0) return KIND_COLORS[key.slice(5)] || "#8b98a5";
    if (key === "other") return "#c9b38a";
    for (var i = 0; i < LEGEND_GROUPS.length; i++) if (LEGEND_GROUPS[i].key === key) return LEGEND_GROUPS[i].color;
    return "#8b98a5";
  }

  function rebuildGroups() {
    var order = [], byKey = new Map();
    state.nodes.forEach(function (n) {
      var key = groupKey(n);
      if (!byKey.has(key)) { byKey.set(key, { key: key, label: groupLabel(key), count: 0 }); order.push(key); }
      byKey.get(key).count++;
    });
    order.sort(function (a, b) {
      return byKey.get(a).label < byKey.get(b).label ? -1 : byKey.get(b).label > byKey.get(a).label ? 1 : 0;
    });
    state.groups = order.map(function (key, i) {
      var g = byKey.get(key);
      g.color = (state.colorBy === "repo" && state.multiRepo)
        ? PALETTE[i % PALETTE.length]
        : groupColorFor(key);
      return g;
    });
    state.groupIdx = new Map();
    order.forEach(function (key, i) { state.groupIdx.set(key, i); });
  }

  function groupIndex(n) {
    var i = state.groupIdx.get(groupKey(n));
    return i == null ? 0 : i;
  }
  function colorFor(n) {
    var g = state.groups[groupIndex(n)];
    var c = g ? g.color : "#8b98a5";
    return { background: c, border: c, highlight: { background: "#ffffff", border: c } };
  }

  // ---- detail (served: /api/node/<id>; embedded: computed from graph) ----
  function computeDetail(id) {
    var node = nodeById(id);
    if (!node) return null;
    var callers = [], callees = [];
    state.edges.forEach(function (e) {
      if (e.dst === id && (e.kind === "CALLS" || e.kind === "REFERENCES")) {
        var n = nodeById(e.src); if (n) callers.push({ node: n, edge: e });
      } else if (e.src === id && e.kind === "CALLS") {
        var m = nodeById(e.dst); if (m) callees.push({ node: m, edge: e });
      }
    });
    return { node: node, callers: callers, callees: callees, definition: null, abi: node.abi || null };
  }
  function getDetail(id, cb) {
    if (EMBEDDED) { cb(computeDetail(id)); return; }
    api("/api/node/" + encodeURIComponent(id)).then(cb).catch(function (err) {
      var d = computeDetail(id);
      if (d) cb(d);
      else cb({ node: nodeById(id) || { id: id, name: id, kind: "?", repo: "-" }, callers: [], callees: [], definition: null, abi: null });
    });
  }

  // ---- detail panel ----
  function showDetail(id) {
    state.selected = id;
    getDetail(id, function (d) {
      var box = document.getElementById("detail");
      var title = document.getElementById("detail-title");
      var node = d.node;
      title.textContent = "details";
      if (!node) { box.innerHTML = '<div class="empty">not found</div>'; return; }
      var type = typeOf(node);
      var tcol = TYPE_COLORS[type] || KIND_COLORS[type] || "#93a0b4";
      var tlabel = TYPE_LABEL[type] || KIND_LABEL[type] || type;
      var hd = '<div class="hd">' + esc(node.name) +
        '<span class="badge" style="background:' + tcol + '22;color:' + tcol + ';border:1px solid ' + tcol + '">' + esc(tlabel) + '</span></div>';
      var sub = esc((node.repo ? node.repo + " · " : "") + (node.kind === "symbol" ? tlabel : KIND_LABEL[node.kind] || node.kind || ""));
      if (node.file) sub += " · " + esc(node.file + (node.line ? ":" + node.line : ""));
      if (node.qname && node.qname !== node.name) sub += '<br>' + esc(node.qname);
      var html = hd + '<div class="sub">' + sub + "</div>";

      var callerItems = (d.callers || []).map(function (c) {
        return '<span class="link" data-id="' + esc(c.node.id) + '"><span class="k">caller</span>' + esc(c.node.name) +
          '<span class="k" style="margin-left:8px">' + esc(typeOf(c.node)) + "</span></span>";
      }).join("");
      var calleeItems = (d.callees || []).map(function (c) {
        return '<span class="link" data-id="' + esc(c.node.id) + '"><span class="k">callee</span>' + esc(c.node.name) +
          '<span class="k" style="margin-left:8px">' + esc(typeOf(c.node)) + "</span></span>";
      }).join("");

      html += '<div class="grp"><div class="t">callers (' + (d.callers || []).length + ")</div>" +
        (callerItems || '<span class="empty">none</span>') + "</div>";
      html += '<div class="grp"><div class="t">callees (' + (d.callees || []).length + ")</div>" +
        (calleeItems || '<span class="empty">none</span>') + "</div>";

      if (node.signature) html += '<div class="grp"><div class="t">signature</div><pre class="code">' + esc(node.signature) + "</pre></div>";
      var defn = d.definition;
      if (defn && (defn.definition_file || defn.file)) {
        html += '<div class="grp"><div class="t">definition</div><div class="kv"><span class="k">location</span><span class="v">' +
          esc((defn.definition_file || defn.file) + ":" + (defn.definition_line || defn.line || "")) + "</span></div></div>";
      }
      if (node.abi) {
        var a = node.abi;
        html += '<div class="grp"><div class="t">ABI layout</div><div class="kv"><span class="k">size</span><span class="v">' +
          esc(a.sizeof) + " bytes</span></div><div class='kv'><span class='k'>align</span><span class='v'>" + esc(a.align) +
          "</span></div><div class='kv'><span class='k'>fields</span><span class='v'>" + esc((a.fields || []).length) + "</span></div></div>";
      }
      html += '<div class="grp"><div class="t">graph</div><div class="kv"><span class="k">degree</span><span class="v">' +
        (state.degree.get(node.id) || 0) + "</span></div></div>";
      html += '<div class="grp"><button id="impact-btn" class="link" style="border-left-color:' + KIND_COLORS.symbol +
        '">show dependents</button><span id="impact-note" class="k" style="margin-left:8px"></span></div>';

      box.innerHTML = html;
      box.querySelectorAll(".link[data-id]").forEach(function (el) {
        el.addEventListener("click", function () { focusNode(el.getAttribute("data-id")); });
      });
      var ib = box.querySelector("#impact-btn");
      if (ib) ib.addEventListener("click", function () { showImpact(id); });
    });
  }

  function focusNode(id) {
    switchTab("graph");
    state.selected = id;
    function selectAndFocus() {
      if (state.network) {
        state.network.selectNodes([id]);
        state.network.focus(id, { scale: 1.4, animation: true });
      }
      showDetail(id);
    }
    if (state.clusterLeaf && state._nodesDS && state._nodesDS.get(id)) { selectAndFocus(); return; }
    var scope = nodePath.size ? (nodePath.get(id) || null) : null;
    function go(s) {
      if (s) drillCluster(s, selectAndFocus);
      else loadFullGraph(function () { state.clusterLeaf = true; selectAndFocus(); });
    }
    if (scope) { go(scope); return; }
    getDetail(id, function (d) {
      var nd = d && d.node;
      go(nd && nd.file ? ((nd.repo || "workspace") + "/" + nd.file) : null);
    });
  }

  function setTreeFocus(focus) {
    state.treeFocus = focus || "all";
    state._treeDrawn = false;
    switchTab("tree");
  }

  // ---- overview (what is this codebase) ----
  function renderOverview() {
    var box = document.getElementById("overview");
    box.innerHTML = '<div class="empty">loading…</div>';
    function draw(ov) {
      var s = ov.stats || {};
      var k = s.kinds || {};
      var ek = s.edge_kinds || {};
      var cards =
        '<div class="ov-cards">' +
        '<div class="ov-card"><b>' + (ov.repos ? ov.repos.length : 0) + '</b><span>repositories</span></div>' +
        '<div class="ov-card"><b>' + (k.file || 0) + '</b><span>files</span></div>' +
        '<div class="ov-card"><b>' + (k.symbol || 0) + '</b><span>symbols</span></div>' +
        (k.package ? '<div class="ov-card"><b>' + k.package + '</b><span>packages</span></div>' : '') +
        '<div class="ov-card"><b>' + (s.edges || 0) + '</b><span>connections</span></div>' +
        '</div>';
      var connParts = [];
      if (ek.CALLS) connParts.push(ek.CALLS + ' calls');
      if (ek.REFERENCES) connParts.push(ek.REFERENCES + ' references');
      if (ek.DEFINES) connParts.push(ek.DEFINES + ' definitions');
      if (ek.INCLUDES) connParts.push(ek.INCLUDES + ' includes');
      if (ek.DEPENDS_ON) connParts.push(ek.DEPENDS_ON + ' package dependencies');
      var connLine = connParts.length
        ? '<p class="ov-conn">connections = ' + connParts.join(' · ') + '</p>'
        : '';

      var repos = '<h2>Repositories</h2><div class="ov-repos">';
      (ov.repos || []).forEach(function (r) {
        var chips = (r.depends_on || []).map(function (d) {
          return '<span class="ov-chip">' + esc(d) + '</span>';
        }).join(" ");
        repos += '<div class="ov-repo">' +
          '<div class="ov-repo-name">' + esc(r.name) + '</div>' +
          '<div class="ov-repo-meta">' + r.files + ' files · ' + r.symbols + ' symbols' +
            (r.packages ? ' · ' + r.packages + ' packages' : '') + '</div>' +
          (chips ? '<div class="ov-repo-deps">depends on → ' + chips + '</div>' : '') +
          '</div>';
      });
      repos += '</div>';

      var top = '<h2>Most connected symbols</h2><ul class="ov-top">';
      (ov.top_symbols || []).forEach(function (t) {
        top += '<li><button class="ov-symbol-link" type="button" data-nid="' + esc(t.id) + '">' + esc(t.name) + "</button>" +
          ' <span class="ov-dim">' + esc(TYPE_LABEL[t.symbol_kind] || t.symbol_kind || "symbol") + ' · ' + t.degree + ' links</span></li>';
      });
      top += '</ul>';

      var pkgs = '';
      if (ov.top_packages && ov.top_packages.length) {
        pkgs = '<h2>Most depended-on packages</h2><ul class="ov-top">';
        ov.top_packages.forEach(function (p) {
          pkgs += '<li><span class="ov-name">' + esc(p.name) + "</span>" +
            ' <span class="ov-dim">' + p.dependents + ' dependents</span></li>';
        });
        pkgs += '</ul>';
      }

      box.innerHTML = '<div class="ov-wrap">' +
        '<h2 class="ov-title">Principle — map of this codebase</h2>' +
        '<p class="ov-sub">What lives where, what calls what, and what breaks if you change it.</p>' +
        cards + connLine + repos + top + pkgs +
        '</div>';

      box.querySelectorAll("[data-nid]").forEach(function (el) {
        el.addEventListener("click", function () {
          state.pendingExploreId = el.getAttribute("data-nid");
          switchTab("explore");
        });
      });
    }
    if (EMBEDDED && EMBEDDED.overview) { draw(EMBEDDED.overview); return; }
    api("/api/overview").then(draw).catch(function (err) {
      box.innerHTML = '<div class="empty">overview error: ' + esc(err.message) + '</div>';
    });
  }

  // ---- graph (vis-network) ----
  function renderGraph() {
    var container = document.getElementById("graph");
    if (state.network) { state.network.destroy(); state.network = null; }
    var maxDeg = 1;
    state.degree.forEach(function (d) { if (d > maxDeg) maxDeg = d; });
    var labelColor = "#ffffff";
    try {
      var cs = getComputedStyle(document.documentElement).getPropertyValue("--text");
      if (cs && cs.trim()) labelColor = cs.trim();
    } catch (e) {}

    var nodes = state.nodes.map(function (n, i) {
      var deg = state.degree.get(n.id) || 0;
      var label = deg >= maxDeg * 0.15 ? n.name : "";
      var type = typeOf(n);
      return {
        id: n.id, label: label,
        title: (TYPE_LABEL[type] || KIND_LABEL[type] || type) + " · " + n.name + "\n" + (n.qname || "") + (n.file ? "\n" + n.file + (n.line ? ":" + n.line : "") : ""),
        color: colorFor(n),
        size: 10 + 30 * (deg / maxDeg),
        font: { size: 14, color: labelColor },
        shape: "dot",
        x: 30 * Math.sqrt(i) * Math.cos(i * 2.4),
        y: 30 * Math.sqrt(i) * Math.sin(i * 2.4)
      };
    });
    var edges = state.edges.map(function (e) {
      var col = edgeKindColor(e.kind);
      return {
        from: e.src, to: e.dst, arrows: { to: { enabled: true, scaleFactor: 0.5 } },
        color: { color: col, opacity: 0.75 }, width: 1,
        title: edgeKindLabel(e.kind) + (e.count > 1 ? " × " + e.count : "")
      };
    });
    var nodesDS = new vis.DataSet(nodes);
    var edgesDS = new vis.DataSet(edges);
    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var options = {
      physics: reduceMotion ? { enabled: false } : {
        solver: "forceAtlas2Based",
        forceAtlas2Based: {
          gravitationalConstant: -60, centralGravity: 0.005,
          springLength: 120, springConstant: 0.08, damping: 0.4, avoidOverlap: 0.8
        },
        stabilization: { iterations: 200, fit: true }
      },
      interaction: { hover: true, tooltipDelay: 100, hideEdgesOnDrag: true, navigationButtons: false, keyboard: false },
      nodes: { shape: "dot", borderWidth: 1.5 },
      edges: { smooth: { type: "continuous", roundness: 0.2 }, selectionWidth: 3 }
    };
    state.network = new vis.Network(container, { nodes: nodesDS, edges: edgesDS }, options);
    state._nodesDS = nodesDS;
    // Freeze the layout once it settles — nodes must not keep drifting/rotating.
    if (!reduceMotion) {
      state.network.once("stabilizationIterationsDone", function () {
        state.network.setOptions({ physics: { enabled: false } });
      });
    }
    state.network.on("click", function (params) {
      if (params.nodes.length) openInExplore(params.nodes[0]);
    });
    state.network.on("hoverNode", function () { container.style.cursor = "pointer"; });
    state.network.on("blurNode", function () { container.style.cursor = "default"; });
    renderLegend();
    applyVisibility();
  }

  function matchesSearch(n) {
    var q = state.search || "";
    if (!q) return true;
    var hay = (n.name + " " + (n.qname || "")).toLowerCase();
    return hay.indexOf(q) !== -1;
  }
  function visible(n) {
    return !state.hiddenGroups.has(groupIndex(n)) && matchesSearch(n);
  }
  function applyVisibility() {
    if (!state._nodesDS) return;
    var updates = state.nodes.map(function (n) { return { id: n.id, hidden: !visible(n) }; });
    state._nodesDS.update(updates);
    updateStatus();
  }
  function updateStatus() {
    var el = document.getElementById("gstatus");
    if (!el) return;
    if (state.search) {
      var shown = 0;
      state.nodes.forEach(function (n) { if (visible(n)) shown++; });
      el.textContent = shown === 0 ? "no matches" : "showing " + shown + " of " + state.nodes.length;
      return;
    }
    el.textContent = state.nodes.length + " of " + (state.total || state.nodes.length) + " nodes";
  }

  function renderLegend() {
    var box = document.getElementById("legend");
    if (!box) return;
    box.innerHTML = "";
    state.groups.forEach(function (g, i) {
      var item = document.createElement("button");
      item.type = "button";
      item.className = "li";
      item.innerHTML = '<span class="dot" style="background:' + g.color + '"></span>' +
        '<span class="lbl">' + esc(g.label) + '</span><span class="cnt">' + g.count + "</span>";
      item.addEventListener("click", function () {
        if (state.hiddenGroups.has(i)) state.hiddenGroups.delete(i); else state.hiddenGroups.add(i);
        item.classList.toggle("dimmed", state.hiddenGroups.has(i));
        applyVisibility();
      });
      box.appendChild(item);
    });
  }

  // ---- hierarchical clusters (repo -> dir -> file -> symbol) ----
  function textColor() {
    try {
      var cs = getComputedStyle(document.documentElement).getPropertyValue("--text");
      if (cs && cs.trim()) return cs.trim();
    } catch (e) {}
    return "#ffffff";
  }
  function clusterColor(c) {
    if (c.type === "repo") return state.repoColors[c.name] || "#34d3a6";
    if (c.type === "dir") return "#8f9bf0";
    return "#56c7d8"; // file
  }
  function getClusters(path, cb) {
    var key = path || "";
    if (EMBEDDED && EMBEDDED.clusters) {
      cb(EMBEDDED.clusters[key] || { path: key, parent: null, label: "workspace", leaf: false, clusters: [], edges: [] });
      return;
    }
    api("/api/clusters?path=" + encodeURIComponent(key)).then(cb).catch(function (err) {
      reportGraphError("cluster error: " + err.message);
    });
  }
  function renderBreadcrumb() {
    var crumbs = document.getElementById("cluster-crumbs");
    if (!crumbs) return;
    var parts = state.clusterPath ? state.clusterPath.split("/") : [];
    var html = '<span class="crumb" data-path="">workspace</span>';
    var acc = [];
    parts.forEach(function (p) {
      acc.push(p);
      html += '<span class="sep">/</span><span class="crumb" data-path="' + esc(acc.join("/")) + '">' + esc(p) + "</span>";
    });
    crumbs.innerHTML = html;
    crumbs.querySelectorAll(".crumb").forEach(function (el) {
      el.addEventListener("click", function () { drillCluster(el.getAttribute("data-path")); });
    });
  }
  function updateGraphChrome() {
    var mode = state.graphMode || "repos";
    var gbar = document.getElementById("gbar");
    var cbar = document.getElementById("cluster-bar");
    var showAll = document.getElementById("show-all");
    var gstatus = document.getElementById("gstatus");
    var back = document.getElementById("cluster-back");
    var crumbs = document.getElementById("cluster-crumbs");
    var search = document.getElementById("search");
    var colorBy = document.getElementById("color-by");
    if (gbar) gbar.hidden = false;
    if (cbar) cbar.hidden = mode !== "repos";
    if (back) back.disabled = state.clusterPath === "";
    var leaf = mode === "repos" && state.clusterLeaf;
    if (search) search.hidden = !(leaf || mode === "symbols");
    if (colorBy) colorBy.hidden = !(leaf || mode === "symbols");
    if (mode === "symbols") {
      if (showAll) { showAll.hidden = false; showAll.textContent = state.showAllSymbols ? "show connectors" : "show all symbols"; }
    } else {
      if (showAll) showAll.hidden = true;
    }
    if (gstatus) gstatus.hidden = (mode === "repos" && !state.clusterLeaf) || mode === "all";
  }
  function renderClusterLegend(level) {
    var box = document.getElementById("legend");
    if (!box) return;
    box.innerHTML = "";
    var kinds = [];
    if (level.clusters.some(function (c) { return c.type === "repo"; })) kinds.push({ label: "repository", color: "#34d3a6" });
    if (level.clusters.some(function (c) { return c.type === "dir"; })) kinds.push({ label: "directory", color: "#8f9bf0" });
    if (level.clusters.some(function (c) { return c.type === "file"; })) kinds.push({ label: "file", color: "#56c7d8" });
    kinds.forEach(function (k) {
      var item = document.createElement("span");
      item.className = "li";
      item.innerHTML = '<span class="dot" style="background:' + k.color + '"></span><span class="lbl">' + k.label + "</span>";
      box.appendChild(item);
    });
    var hint = document.createElement("span");
    hint.className = "li";
    hint.innerHTML = '<span class="lbl" style="color:var(--text-3)">click a bubble to drill in &#183; &#8592; back to go up</span>';
    box.appendChild(hint);
  }
  function renderClusterLevel(level) {
    var container = document.getElementById("graph");
    if (state.network) { state.network.destroy(); state.network = null; state._nodesDS = null; }
    state.clusterLeaf = false;
    state.clusterLevel = level;
    updateGraphChrome();
    renderBreadcrumb();

    var maxCount = 1;
    level.clusters.forEach(function (c) { if (c.count > maxCount) maxCount = c.count; });
    var n = level.clusters.length || 1;
    var nodes = level.clusters.map(function (c, i) {
      return {
        id: c.id, label: c.name + " (" + c.count + ")",
        title: (c.type === "repo" ? "repository" : c.type === "dir" ? "directory" : "file") +
          " · " + c.name + " · " + c.count + " symbols\nclick to drill in",
        size: 30 + 50 * Math.sqrt(c.count / maxCount),
        color: clusterColor(c),
        font: { size: 15, color: textColor(), face: "monospace" },
        shape: "dot",
        x: 160 * Math.cos(i * 2 * Math.PI / n),
        y: 160 * Math.sin(i * 2 * Math.PI / n)
      };
    });
    var edges = (level.edges || []).map(function (e) {
      var col = e.external ? "#e0b15a" : "#6ee7c7";
      return {
        from: e.src, to: e.dst, label: String(e.count),
        width: 1 + Math.min(6, 2 * Math.log2(e.count + 1)),
        color: { color: col, opacity: 0.9 },
        arrows: { to: { enabled: true, scaleFactor: 0.6 } },
        font: { size: 12, color: col, strokeWidth: 0 },
        smooth: { type: "continuous", roundness: 0.2 }
      };
    });
    var nodesDS = new vis.DataSet(nodes);
    var edgesDS = new vis.DataSet(edges);
    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var options = {
      physics: reduceMotion ? { enabled: false } : {
        solver: "forceAtlas2Based",
        forceAtlas2Based: { gravitationalConstant: -60, centralGravity: 0.01, springLength: 220, springConstant: 0.06, damping: 0.4, avoidOverlap: 0.9 },
        stabilization: { iterations: 200, fit: true }
      },
      interaction: { hover: true, tooltipDelay: 100, navigationButtons: false, keyboard: false },
      nodes: { shape: "dot", borderWidth: 2 },
      edges: { selectionWidth: 3 }
    };
    state.network = new vis.Network(container, { nodes: nodesDS, edges: edgesDS }, options);
    state._nodesDS = nodesDS;
    if (!reduceMotion) {
      state.network.once("stabilizationIterationsDone", function () { state.network.setOptions({ physics: { enabled: false } }); });
    }
    var byId = {};
    level.clusters.forEach(function (c) { byId[c.id] = c; });
    state.network.on("click", function (params) {
      if (params.nodes.length) {
        var c = byId[params.nodes[0]];
        if (c) drillCluster(c.path);
      }
    });
    state.network.on("hoverNode", function () { container.style.cursor = "pointer"; });
    state.network.on("blurNode", function () { container.style.cursor = "default"; });
    renderClusterLegend(level);
  }
  function renderSymbolLeaf(level) {
    state.clusterLeaf = true;
    state.clusterLevel = level;
    state.nodes = level.clusters || [];
    state.edges = level.edges || [];
    state.total = state.nodes.length;
    buildIndex();
    renderGraph();
    updateGraphChrome();
    renderBreadcrumb();
  }
  function drillCluster(path, cb) {
    state.clusterPath = path || "";
    getClusters(state.clusterPath, function (level) {
      if (!path) {
        var names = (level.clusters || []).filter(function (c) { return c.type === "repo"; }).map(function (c) { return c.name; }).sort();
        var map = {};
        names.forEach(function (name, i) { map[name] = PALETTE[i % PALETTE.length]; });
        state.repoColors = map;
      }
      if (level.leaf) renderSymbolLeaf(level);
      else renderClusterLevel(level);
      if (cb) cb();
    });
  }
  function backCluster() {
    var parent = state.clusterLevel && state.clusterLevel.parent;
    drillCluster(parent == null ? "" : parent);
  }

  // ---- graph levels (repos / files / symbols / all) ----
  function assignRepoColors(nodes) {
    var repos = [];
    var seen = {};
    nodes.forEach(function (n) { var r = n.repo || "workspace"; if (!seen[r]) { seen[r] = 1; repos.push(r); } });
    repos.sort();
    var map = {};
    repos.forEach(function (r, i) { map[r] = PALETTE[i % PALETTE.length]; });
    state.repoColors = map;
  }
  function setGraphMode(mode) {
    state.graphMode = mode;
    state.showAllSymbols = false;
    updateLevelSwitchUI();
    if (mode === "repos") drillCluster(state.clusterPath || "");
    else if (mode === "files") renderFilesLevel();
    else if (mode === "symbols") renderSymbolsLevel();
    else renderAllLevel();
  }
  function updateLevelSwitchUI() {
    document.querySelectorAll("#level-switch button").forEach(function (b) {
      var on = b.getAttribute("data-level") === state.graphMode;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    var back = document.getElementById("cluster-back");
    var crumbs = document.getElementById("cluster-crumbs");
    if (back) back.style.display = state.graphMode === "repos" ? "" : "none";
    if (crumbs) crumbs.style.display = state.graphMode === "repos" ? "" : "none";
  }
  function getRelations(mode, cb) {
    if (EMBEDDED && EMBEDDED.relations && EMBEDDED.relations[mode]) { cb(EMBEDDED.relations[mode]); return; }
    if (state.relations[mode]) { cb(state.relations[mode]); return; }
    api("/api/relations?mode=" + encodeURIComponent(mode)).then(function (r) {
      state.relations[mode] = r; cb(r);
    }).catch(function (err) {
      reportGraphError("relations error: " + err.message);
    });
  }
  function filterConnectors(nodes, edges) {
    var fileOf = {};
    nodes.forEach(function (n) { fileOf[n.id] = n.file || ""; });
    var isConn = {};
    edges.forEach(function (e) {
      if (fileOf[e.src] && fileOf[e.dst] && fileOf[e.src] !== fileOf[e.dst]) { isConn[e.src] = 1; isConn[e.dst] = 1; }
    });
    return {
      nodes: nodes.filter(function (n) { return isConn[n.id]; }),
      edges: edges.filter(function (e) { return isConn[e.src] && isConn[e.dst]; })
    };
  }
  function renderRelationLegend(kinds) {
    var box = document.getElementById("legend");
    if (!box) return;
    box.innerHTML = "";
    var items = [
      { label: "call", color: EDGE_COLORS.call },
      { label: "use", color: EDGE_COLORS.use },
      { label: "include", color: EDGE_COLORS.include },
      { label: "define", color: EDGE_COLORS.define }
    ];
    items.forEach(function (k) {
      if (kinds.indexOf(k.label) < 0) return;
      var item = document.createElement("span");
      item.className = "li";
      item.innerHTML = '<span class="dot" style="background:' + k.color + '"></span><span class="lbl">' + k.label + "</span>";
      box.appendChild(item);
    });
  }
  function relationNetwork(container, nodes, edges, opts) {
    if (state.network) { state.network.destroy(); state.network = null; state._nodesDS = null; }
    var nodesDS = new vis.DataSet(nodes);
    var edgesDS = new vis.DataSet(edges);
    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var options = {
      physics: reduceMotion ? { enabled: false } : {
        solver: "forceAtlas2Based",
        forceAtlas2Based: { gravitationalConstant: -60, centralGravity: opts.centralGravity || 0.01, springLength: opts.springLength || 160, springConstant: 0.05, damping: 0.4, avoidOverlap: 0.9 },
        stabilization: { iterations: 200, fit: true }
      },
      interaction: { hover: true, tooltipDelay: 100, navigationButtons: false, keyboard: false },
      nodes: { shape: "dot", borderWidth: 1.5 },
      edges: { selectionWidth: 3 }
    };
    state.network = new vis.Network(container, { nodes: nodesDS, edges: edgesDS }, options);
    state._nodesDS = nodesDS;
    state.network.on("hoverNode", function () { container.style.cursor = "pointer"; });
    state.network.on("blurNode", function () { container.style.cursor = "default"; });
    return state.network;
  }
  function renderFilesLevel() {
    getRelations("files", function (rel) {
      var container = document.getElementById("graph");
      state.clusterLeaf = false;
      state.clusterLevel = null;
      state.nodes = rel.nodes || [];
      state.edges = rel.edges || [];
      state.total = state.nodes.length;
      buildIndex();
      assignRepoColors(state.nodes);
      updateGraphChrome();
      var maxCount = 1;
      state.nodes.forEach(function (n) { if (n.count > maxCount) maxCount = n.count; });
      var nodes = state.nodes.map(function (n) {
        var c = state.repoColors[n.repo] || "#8b98a5";
        return {
          id: n.id, label: basename(n.name),
          title: n.name + " · " + n.repo + " · " + n.count + " symbols\nclick to open its symbols",
          size: 10 + 30 * Math.sqrt((n.count || 1) / maxCount),
          color: { background: c, border: c, highlight: { background: "#ffffff", border: c } },
          font: { size: 13, color: textColor() },
          shape: "dot"
        };
      });
      var edges = state.edges.map(function (e) {
        var col = edgeKindColor(e.kind);
        return {
          from: e.src, to: e.dst,
          color: { color: col, opacity: 0.85 },
          width: 1 + Math.min(5, 1.5 * Math.log2((e.count || 1) + 1)),
          arrows: { to: { enabled: true, scaleFactor: 0.5 } },
          title: (e.count || 1) + " × " + edgeKindLabel(e.kind),
          smooth: { type: "continuous", roundness: 0.2 }
        };
      });
      var byId = {};
      state.nodes.forEach(function (n) { byId[n.id] = n; });
      var network = relationNetwork(container, nodes, edges, { centralGravity: 0.01, springLength: 160 });
      if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        network.once("stabilizationIterationsDone", function () { network.setOptions({ physics: { enabled: false } }); });
      }
      network.on("click", function (params) {
        if (params.nodes.length) {
          var n = byId[params.nodes[0]];
          if (n) { state.graphMode = "repos"; updateLevelSwitchUI(); drillCluster(n.repo + "/" + n.name); }
        }
      });
      renderRelationLegend(["include", "call", "use"]);
      updateStatus();
    });
  }
  function renderSymbolsLevel() {
    getRelations("symbols", function (rel) {
      state.clusterLeaf = false;
      state.clusterLevel = null;
      state.nodes = rel.nodes || [];
      state.edges = rel.edges || [];
      if (!state.showAllSymbols) {
        var c = filterConnectors(state.nodes, state.edges);
        state.nodes = c.nodes; state.edges = c.edges;
      }
      state.total = rel.total || state.nodes.length;
      buildIndex();
      renderGraph();
      updateGraphChrome();
      updateStatus();
    });
  }
  function renderAllLevel() {
    getRelations("symbols", function (rel) {
      var container = document.getElementById("graph");
      state.clusterLeaf = false;
      state.clusterLevel = null;
      state.nodes = rel.nodes || [];
      state.edges = rel.edges || [];
      state.total = state.nodes.length;
      buildIndex();
      assignRepoColors(state.nodes);
      updateGraphChrome();
      var deg = state.degree;
      var maxDeg = 1;
      deg.forEach(function (d) { if (d > maxDeg) maxDeg = d; });
      var nodes = state.nodes.map(function (n) {
        var type = typeOf(n);
        var c = TYPE_COLORS[type] || KIND_COLORS[n.kind] || "#8b98a5";
        return {
          id: n.id, label: n.name,
          title: (TYPE_LABEL[type] || KIND_LABEL[type] || type) + " · " + n.name + "\n" + (n.file || n.repo || ""),
          color: { background: c, border: c, highlight: { background: "#ffffff", border: c } },
          size: 8 + 20 * ((deg.get(n.id) || 0) / maxDeg),
          font: { size: 12, color: textColor() },
          shape: "dot",
          file: n.file || "", repo: n.repo || "workspace"
        };
      });
      var edges = state.edges.map(function (e) {
        var col = edgeKindColor(e.kind);
        return {
          from: e.src, to: e.dst,
          color: { color: col, opacity: 0.6 },
          arrows: { to: { enabled: true, scaleFactor: 0.5 } },
          title: edgeKindLabel(e.kind),
          smooth: { type: "continuous", roundness: 0.2 }
        };
      });
      var network = relationNetwork(container, nodes, edges, { centralGravity: 0.01, springLength: 200 });
      network.once("stabilizationIterationsDone", function () {
        try {
          var repoIds = clusterAll(network, nodes);
          network.setOptions({ physics: { enabled: false } });
          // Lay the repo clusters out in a row (size-descending) so the
          // combined view is legible, then fit the camera to them.
          repoIds.sort(function (a, b) {
            var sa = network.body.nodes[a] && network.body.nodes[a].options.size || 0;
            var sb = network.body.nodes[b] && network.body.nodes[b].options.size || 0;
            return sb - sa;
          });
          var gap = 60;
          var x = 0;
          repoIds.forEach(function (rid) {
            var nd = network.body.nodes[rid];
            if (!nd) return;
            var r = nd.options.size || 20;
            x += r + gap;
            nd.x = x;
            nd.y = 0;
            x += r + gap;
          });
          network.fit({ nodes: repoIds, animation: false });
          renderAllLegend();
        } catch (err) {
          renderAllLegend("clustering error: " + err.message);
        }
      });
      network.on("click", function (params) {
        if (!params.nodes.length) return;
        var id = params.nodes[0];
        if (state.clusterIds.has(id)) {
          network.setOptions({ physics: { enabled: true } });
          network.openCluster(id);
          network.once("stabilizationIterationsDone", function () {
            network.setOptions({ physics: { enabled: false } });
            network.fit({ animation: false });
          });
        } else openInExplore(id);
      });
    });
  }
  function clusterAll(network, nodes) {
    state.clusterIds = new Set();
    var fileRepo = {};
    var byFile = {};
    nodes.forEach(function (n) {
      var f = n.file || "(no file)";
      fileRepo[f] = n.repo || "workspace";
      (byFile[f] = byFile[f] || []).push(n.id);
    });
    Object.keys(byFile).forEach(function (f) {
      var ids = byFile[f];
      var cid = "fc:" + f;
      state.clusterIds.add(cid);
      network.cluster({
        joinCondition: function (opts) { return opts && opts.file === f; },
        clusterNodeProperties: {
          id: cid, label: basename(f), shape: "dot",
          size: 14 + 4 * Math.sqrt(ids.length),
          file: f, repo: fileRepo[f],
          font: { size: 12, color: textColor() },
          color: { background: "#56c7d8", border: "#3aa0b0", highlight: { background: "#56c7d8", border: "#3aa0b0" } },
          title: f + " · " + ids.length + " symbols · click to expand"
        }
      });
    });
    var byRepo = {};
    nodes.forEach(function (n) {
      var r = n.repo || "workspace";
      (byRepo[r] = byRepo[r] || []).push(n.id);
    });
    var repoIds = [];
    Object.keys(byRepo).forEach(function (r) {
      var c = state.repoColors[r] || "#34d3a6";
      var rcid = "rc:" + r;
      state.clusterIds.add(rcid);
      repoIds.push(rcid);
      network.cluster({
        joinCondition: function (opts) { return opts && opts.repo === r; },
        clusterNodeProperties: {
          id: rcid, label: r, shape: "dot",
          size: 24 + 6 * Math.sqrt(byRepo[r].length),
          repo: r,
          font: { size: 18, color: textColor() },
          color: { background: c, border: c, highlight: { background: "#ffffff", border: c } },
          title: r + " · " + byRepo[r].length + " symbols · click to expand"
        }
      });
    });
    return repoIds;
  }
  function renderAllLegend(msg) {
    var box = document.getElementById("legend");
    if (!box) return;
    box.innerHTML = "";
    var item = document.createElement("span");
    item.className = "li";
    var text = typeof msg === "number"
      ? "clustered into " + msg + " groups · click to expand"
      : (msg || "click a repository to expand its files · click a file to expand its symbols");
    item.innerHTML = '<span class="lbl" style="color:var(--text-3)">' + esc(text) + "</span>";
    box.appendChild(item);
  }

  // ---- tree (d3) ----
  function buildTreeData(cb) {
    if (EMBEDDED && EMBEDDED.tree) { cb(EMBEDDED.tree); return; }
    api("/api/tree").then(cb).catch(function () { cb(buildTreeClient()); });
  }
  function buildTreeClient() {
    var roots = [];
    var repos = new Map();
    state.nodes.forEach(function (n) {
      var r = n.repo || "workspace";
      if (!repos.has(r)) repos.set(r, []);
      repos.get(r).push(n);
    });
    repos.forEach(function (nodes, repo) {
      var root = { name: repo, children: [] };
      var dirs = new Map();
      nodes.forEach(function (n) {
        if (n.kind === "symbol" || n.kind === "file") {
          var path = (n.file || "").split("/");
          var cur = root;
          for (var i = 0; i < path.length; i++) {
            var seg = path[i];
            var children = cur.children;
            var next = null;
            for (var j = 0; j < children.length; j++) if (children[j].name === seg) { next = children[j]; break; }
            if (!next) { next = { name: seg, children: [] }; children.push(next); }
            cur = next;
          }
          if (n.kind === "symbol") cur.children.push({ name: n.name, id: n.id, leaf: true, type: typeOf(n) });
        }
      });
      roots.push(root);
    });
    return { roots: roots };
  }

  var TREE_FOCUS_LABELS = {
    all: "workspace &rarr; repo &rarr; directory &rarr; file &rarr; symbol",
    repos: "repositories + one directory level",
    files: "repositories &rarr; directories &rarr; files",
    symbols: "repositories &rarr; directories &rarr; symbols (files hidden)",
    packages: "repositories &rarr; packages &rarr; targets"
  };

  function stripFiles(n) {
    var kids = n.children || [];
    var out = [];
    kids.forEach(function (c) {
      if (c.leaf) { out.push(c); return; }
      var isFile = (c.children || []).every(function (x) { return x.leaf; });
      if (isFile) { (c.children || []).forEach(function (x) { out.push(x); }); }
      else { out.push(stripFiles(c)); }
    });
    out = out.filter(function (c) { return c.leaf || (c.children && c.children.length); });
    return { name: n.name, id: n.id, type: n.type, children: out };
  }

  function treeHasPackages(roots) {
    var found = false;
    (function walk(n) {
      if (found) return;
      if (n.type === "package" || n.type === "target") { found = true; return; }
      (n.children || []).forEach(walk);
    })({ children: roots });
    return found;
  }

  function collapseForFocus(d) {
    if (!d.children || !d.children.length) return false;
    var allLeaves = d.children.every(function (c) { return c.data && c.data.leaf; });
    var focus = state.treeFocus || "all";
    if (focus === "repos") return d.depth >= 2 || allLeaves || d.children.length > 300;
    if (focus === "files") return allLeaves || d.children.length > 300;
    if (focus === "symbols" || focus === "packages") return d.children.length > 2000;
    return d.depth >= 2 || allLeaves || d.children.length > 120;
  }

  function renderTree() {
    var container = document.getElementById("tree");
    container.innerHTML =
      '<div class="tree-toolbar">' +
        '<span class="tree-legend">' + (TREE_FOCUS_LABELS[state.treeFocus] || TREE_FOCUS_LABELS.all) + '</span>' +
        '<span class="tree-focus" id="tree-focus"></span>' +
        '<button id="tzm" title="zoom out">\u2212</button>' +
        '<button id="tzr" title="reset zoom">100%</button>' +
        '<button id="tzp" title="zoom in">+</button>' +
      '</div>';
    var scale = 1;
    buildTreeData(function (data) {
      var roots = (data && data.roots) || [];
      if (!roots.length) { container.innerHTML = '<div class="empty">no hierarchy</div>'; return; }
      if (state.treeFocus === "symbols") roots = roots.map(stripFiles);

      var focusBar = document.getElementById("tree-focus");
      var focuses = ["all", "repos", "files", "symbols"];
      if (treeHasPackages(roots)) focuses.push("packages");
      focuses.forEach(function (f) {
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = f;
        if (f === (state.treeFocus || "all")) b.classList.add("active");
        b.addEventListener("click", function () { setTreeFocus(f); });
        focusBar.appendChild(b);
      });

      if (state.treeFocus === "packages" && !treeHasPackages(roots)) {
        container.innerHTML = '<div class="empty">no packages in this codebase</div>';
        return;
      }

      // Render at natural size with a fixed readable font; the #tree container
      // scrolls and the toolbar zooms. No viewBox scaling — that shrank the
      // whole tree (and its text) to fit, making labels 2-4px.
      var svg = d3.select("#tree").append("svg");
      var g = svg.append("g");
      var rootH = d3.hierarchy({ name: "workspace", children: roots });
      // Collapse per focus mode: repos keeps one directory level; files expand
      // dirs and collapse file nodes (hiding symbol leaves); symbols strip the
      // file layer and expand dirs; the default keeps the compact repo view.
      rootH.each(function (d) {
        if (collapseForFocus(d)) { d._children = d.children; d.children = null; }
      });
      var tree = d3.tree().nodeSize([26, 0]);
      update(rootH);

      function update(source) {
        var data = tree(rootH);
        var nodes = data.descendants();
        var links = data.links();
        // Horizontal depth separation: ~380px per level (graphify's tree uses
        // ~400px/level) so sibling columns of labels never overlap.
        nodes.forEach(function (d) { d.y = d.depth * 380; });
        // Compute bounds, then size the svg at natural scale (readable text).
        var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
        nodes.forEach(function (d) {
          if (d.x < minX) minX = d.x; if (d.x > maxX) maxX = d.x;
          if (d.y < minY) minY = d.y; if (d.y > maxY) maxY = d.y;
        });
        if (!nodes.length) return;
        var pad = 24;
        var labelRoom = 300; // room for the longest name/type label to the right
        g.attr("transform", "translate(" + (pad - minY) + "," + (pad - minX) + ") scale(" + scale + ")");
        svg.attr("width", ((maxY - minY) + pad * 2 + labelRoom) * scale)
           .attr("height", ((maxX - minX) + pad * 2) * scale);
        g.selectAll(".link").data(links).join("path")
          .attr("class", "link")
          .attr("d", function (d) {
            return "M" + d.source.y + "," + d.source.x + "C" + (d.source.y + d.target.y) / 2 + "," + d.source.x +
              " " + (d.source.y + d.target.y) / 2 + "," + d.target.x + " " + d.target.y + "," + d.target.x;
          });
        var node = g.selectAll(".node").data(nodes, function (d) { return d.data.id || d.data.name + ":" + d.depth + ":" + d.x; }).join("g")
          .attr("class", "node").attr("transform", function (d) { return "translate(" + d.y + "," + d.x + ")"; });
        node.each(function (d) {
          var g = d3.select(this);
          g.selectAll("circle").remove();
          g.selectAll("text").remove();
          g.append("circle").attr("r", 5)
            .attr("fill", function () {
              if (d.data.leaf) return TYPE_COLORS[d.data.type] || KIND_COLORS.symbol;
              if (d.data.type === "package" || d.data.type === "target") return KIND_COLORS.package;
              return d.depth === 0 ? KIND_COLORS.repo : KIND_COLORS.file;
            });
          var txt = g.append("text").attr("x", 9).attr("y", 4).attr("class", "name");
          txt.append("tspan").text(d.data.name.length > 46 ? d.data.name.slice(0, 45) + "…" : d.data.name);
          if (d.data.leaf && d.data.type) {
            txt.append("tspan").attr("class", "typ").attr("dx", 5).text(TYPE_LABEL[d.data.type] || d.data.type);
          }
          var n = countLeaves(d);
          if (n > 0) g.append("text").attr("x", 9).attr("y", 17).attr("class", "cnt").text("(" + n + ")");
        });
        node.on("click", function (event, d) {
          if (d.data.leaf && d.data.id) { focusNode(d.data.id); return; }
          if (d.children) { d._children = d.children; d.children = null; }
          else if (d._children) { d.children = d._children; d._children = null; }
          update(d);
        });
      }
      function setScale(k) {
        scale = Math.max(0.15, Math.min(3, k));
        update(rootH);
      }
      document.getElementById("tzp").onclick = function () { setScale(scale * 1.25); };
      document.getElementById("tzm").onclick = function () { setScale(scale / 1.25); };
      document.getElementById("tzr").onclick = function () { setScale(1); };
      function countLeaves(d) {
        if (d.data.leaf) return 1;
        var kids = d.children || d._children || [];
        return kids.reduce(function (s, k) { return s + countLeaves(k); }, 0);
      }
    });
  }

  // ---- callflow (mermaid) ----
  function mermaidSafe(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/\[/g, "&#91;").replace(/\]/g, "&#93;")
      .replace(/\(/g, "&#40;").replace(/\)/g, "&#41;")
      .replace(/\{/g, "&#123;").replace(/\}/g, "&#125;")
      .replace(/#/g, "&#35;");
  }
  function shortName(s) { s = String(s); return s.length > 46 ? s.slice(0, 45) + "…" : s; }
  var MAX_CF = 8;
  function buildMermaid(d) {
    var selfId = "self";
    var lines = ["flowchart LR"];
    var callers = (d.callers || []).slice(0, MAX_CF);
    var callees = (d.callees || []).slice(0, MAX_CF);
    lines.push("  " + selfId + '["' + mermaidSafe(shortName(d.node.name)) + '"]:::self');
    callers.forEach(function (c, i) {
      lines.push('  c' + i + '["' + mermaidSafe(shortName(c.node.name)) + '"]:::caller --> ' + selfId);
    });
    callees.forEach(function (c, i) {
      lines.push('  ' + selfId + ' --> g' + i + '["' + mermaidSafe(shortName(c.node.name)) + '"]:::callee');
    });
    lines.push("  classDef self fill:#141b24,stroke:#34d3a6,stroke-width:2px,color:#e7eef6");
    lines.push("  classDef caller fill:#18212c,stroke:#6ee7c7,color:#c9d4e2");
    lines.push("  classDef callee fill:#18212c,stroke:#e0b15a,color:#c9d4e2");
    return lines.join("\n");
  }
  function renderCallflow(id) {
    var box = document.getElementById("callflow");
    box.innerHTML = '<div class="empty">loading…</div>';
    getDetail(id, function (d) {
      if (!window.mermaid) { box.innerHTML = '<div class="empty">mermaid not loaded</div>'; return; }
      var code = buildMermaid(d);
      var callers = (d.callers || []).slice(0, MAX_CF);
      var callees = (d.callees || []).slice(0, MAX_CF);
      var more = "";
      if ((d.callers || []).length > MAX_CF || (d.callees || []).length > MAX_CF) {
        more = '<div class="empty" style="margin-bottom:8px">showing ' + MAX_CF + ' of ' +
          (d.callers || []).length + ' callers / ' + (d.callees || []).length + " callees</div>";
      }
      box.innerHTML = "";
      window.mermaid.render("cf-out", code).then(function (res) {
        box.innerHTML = more + '<div class="mermaid">' + res.svg + "</div>";
        var bySrc = { self: d.node.id };
        callers.forEach(function (c, i) { bySrc["c" + i] = c.node.id; });
        callees.forEach(function (c, i) { bySrc["g" + i] = c.node.id; });
        var gs = box.querySelectorAll('g.node[id^="flowchart-"]');
        for (var i = 0; i < gs.length; i++) {
          var g = gs[i];
          var m = /^flowchart-([^-]+)-\d+$/.exec(g.id);
          if (!m) continue;
          var target = bySrc[m[1]];
          if (target == null) continue;
          g.style.cursor = "pointer";
          (function (tid) { g.addEventListener("click", function () { cfClick(tid); }); })(target);
        }
      }).catch(function (err) {
        box.innerHTML = '<div class="empty">render error: ' + esc(err.message) + "</div>";
      });
    });
  }
  function cfClick(id) {
    state.selected = id;
    showDetail(id);
    renderCallflow(id);
  }
  function cfGo() {
    var v = document.getElementById("cf-symbol").value.trim();    if (!v) return;
    var notFound = function () {
      document.getElementById("callflow").innerHTML =
        '<div class="empty">No symbol named “' + esc(v) + '”. Try a function name like <code>demo_describe</code>.</div>';
    };
    if (EMBEDDED) {
      var n = null;
      state.nodes.forEach(function (x) { if (x.name === v || x.qname === v) n = n || x; });
      if (n) renderCallflow(n.id); else notFound();
      return;
    }
    api("/api/search?q=" + encodeURIComponent(v)).then(function (r) {
      if (r.symbols && r.symbols.length) renderCallflow(r.symbols[0].id);
      else notFound();
    });
  }

  // ---- impact highlight ----
  function showImpact(id) {
    switchTab("graph");
    var apply = function (ids) {
      var note = document.getElementById("impact-note");
      var ib = document.getElementById("impact-btn");
      if (!ids.length) {
        if (note) note.textContent = "nothing depends on this symbol";
        if (ib) ib.textContent = "show dependents";
        return;
      }
      if (state.network) {
        var present = ids.filter(function (x) { return state._nodesDS && state._nodesDS.get(x); });
        state.network.selectNodes(present.length ? present : [id]);
        state.network.fit({ nodes: present.length ? present : [id], animation: { duration: 400 } });
      }
      if (note) note.textContent = ids.length + " dependents highlighted";
      if (ib) ib.textContent = "re-run";
    };
    var missing = function (ids) {
      return ids.some(function (x) { return !(state._nodesDS && state._nodesDS.get(x)); });
    };
    if (EMBEDDED) {
      var seen = new Set([id]);
      var frontier = [id];
      for (var depth = 0; depth < 2 && frontier.length; depth++) {
        var next = [];
        frontier.forEach(function (f) {
          state.edges.forEach(function (e) {
            if (e.dst === f && !seen.has(e.src)) { seen.add(e.src); next.push(e.src); }
          });
        });
        frontier = next;
      }
      var deps = Array.from(seen).filter(function (x) { return x !== id; });
      if (missing(deps)) loadFullGraph(function () { apply(deps); });
      else apply(deps);
      return;
    }
    api("/api/impact/" + encodeURIComponent(id) + "?depth=2").then(function (r) {
      var deps = (r.results || []).map(function (x) { return x.node.id; });
      if (missing(deps)) loadFullGraph(function () { apply(deps); });
      else apply(deps);
    }).catch(function () {
      var note = document.getElementById("impact-note");
      if (note) note.textContent = "dependents lookup failed";
    });
  }

  // ---- list-first source explorer ----
  function explorePath(parent, name) {
    return parent ? parent + "/" + name : String(name || "");
  }
  function exploreKind(item) {
    if (item.kind === "file" || item.type === "file") return "file";
    if (item.kind === "symbol" || item.leaf) return "symbol";
    return item.kind || item.type || "item";
  }
  function exploreTreeNode(node, parentPath, depth) {
    var kind = exploreKind(node);
    var path = kind === "file" ? explorePath(parentPath, node.name) :
      (kind === "symbol" ? parentPath : explorePath(parentPath, node.name));
    var item = Object.assign({}, node, {
      kind: kind,
      file: node.file || (kind === "file" || kind === "symbol" ? path : "")
    });
    if (item.id && (kind === "file" || kind === "symbol")) exploreItems.set(item.id, item);

    var children = node.children || [];
    var expanded = depth < 1;
    var toggle = children.length
      ? '<button class="explore-tree-toggle" type="button" data-tree-toggle aria-expanded="' + (expanded ? "true" : "false") +
        '" aria-label="' + (expanded ? "Collapse " : "Expand ") + esc(node.name) + '">' + (expanded ? "▾" : "▸") + "</button>"
      : '<span class="explore-tree-toggle-spacer" aria-hidden="true"></span>';
    var row;
    if (item.id && (kind === "file" || kind === "symbol")) {
      var label = kind === "symbol" && node.type ? node.name + " · " + node.type : node.name;
      row = '<button class="explore-tree-item" type="button" data-explore-id="' + esc(item.id) +
        '" aria-label="Select ' + esc(kind) + " " + esc(node.name) +
        (item.file ? " in " + esc(item.file) : "") + '">' + esc(label) + "</button>";
    } else {
      row = '<span class="explore-tree-label">' + esc(node.name) + "</span>";
    }
    var nested = children.length
      ? '<ul class="explore-tree-children"' + (expanded ? "" : " hidden") + ">" +
        children.map(function (child) { return exploreTreeNode(child, path, depth + 1); }).join("") + "</ul>"
      : "";
    return '<li class="explore-tree-node">' + toggle + row + nested + "</li>";
  }
  function renderExploreTree(roots) {
    var tree = document.getElementById("explore-tree");
    if (!tree) return;
    exploreRoots = roots || [];
    exploreItems.clear();
    tree.innerHTML = exploreRoots.length
      ? '<ul class="explore-tree-list">' + exploreRoots.map(function (root) {
        return exploreTreeNode(root, "", 0);
      }).join("") + "</ul>"
      : '<p class="explore-status">No project hierarchy is available.</p>';
    consumePendingExploreSelection();
  }
  function consumePendingExploreSelection() {
    var id = state.pendingExploreId;
    if (!id) return;
    state.pendingExploreId = null;
    var item = exploreItems.get(id);
    if (item) { selectExploreItem(item); return; }
    // Graph/overview node not in the search/tree index (e.g. embedded export cap or a
    // node only present in the graph). Build a minimal item; /api/node fills in the rest.
    var n = nodeById(id);
    selectExploreItem(n || { id: id, name: id, kind: "symbol" });
  }
  function openInExplore(id) {
    state.pendingExploreId = id;
    switchTab("explore");
  }
  function embeddedExploreResults(query) {
    var matches = [];
    function walk(node, parentPath) {
      var kind = exploreKind(node);
      var path = kind === "file" ? explorePath(parentPath, node.name) :
        (kind === "symbol" ? parentPath : explorePath(parentPath, node.name));
      if (node.id && (kind === "file" || kind === "symbol")) {
        var item = Object.assign({}, node, {
          kind: kind,
          file: node.file || path
        });
        var text = [item.name, item.qname, item.file].join(" ").toLowerCase();
        if (text.indexOf(query.toLowerCase()) >= 0) matches.push(item);
      }
      (node.children || []).forEach(function (child) { walk(child, path); });
    }
    exploreRoots.forEach(function (root) { walk(root, ""); });
    return matches;
  }
  function renderExploreResults(items, query, truncated) {
    var results = document.getElementById("explore-results");
    if (!results) return;
    if (!query) {
      results.innerHTML = "";
      return;
    }
    if (!items.length && truncated) {
      results.innerHTML = '<p class="explore-status" role="status">More matches exist beyond the first 100; refine the query with a file or symbol name.</p>';
      return;
    }
    if (!items.length) {
      results.innerHTML = '<p class="explore-status" role="status">No files or symbols match “' + esc(query) + '”.</p>';
      return;
    }
    var visible = items.slice(0, 100);
    var countText = truncated
      ? "More matches exist beyond the first 100; refine the query with a file or symbol name."
      : items.length > visible.length
      ? "Showing first " + visible.length + " of " + items.length + " results."
      : items.length + (items.length === 1 ? " result." : " results.");
    results.innerHTML = '<p class="explore-status" role="status">' + countText + "</p>" + visible.map(function (item) {
      if (item.id) exploreItems.set(item.id, item);
      var label = item.qname || item.name || item.id;
      var location = item.file || item.repo || "";
      if (item.line) location += ":" + item.line;
      return '<button class="explore-result" type="button" role="option" aria-selected="false" data-explore-id="' +
        esc(item.id) + '"><span class="explore-result-name">' + esc(label) + '</span><span class="explore-result-meta">' +
        esc((item.kind || "item") + (location ? " · " + location : "")) + "</span></button>";
    }).join("");
  }
  function searchExplore(query) {
    var version = ++exploreSearchVersion;
    var input = document.getElementById("explore-search");
    var results = document.getElementById("explore-results");
    if (!query) {
      if (results) results.innerHTML = "";
      if (input) input.removeAttribute("aria-busy");
      return;
    }
    if (input) input.setAttribute("aria-busy", "true");
    if (results) results.innerHTML = '<p class="explore-status" role="status">Searching…</p>';
    var search = EMBEDDED
      ? Promise.resolve({ symbols: embeddedExploreResults(query) })
      : api("/api/search?q=" + encodeURIComponent(query) + "&limit=100");
    search.then(function (payload) {
      if (version !== exploreSearchVersion) return;
      var items = (payload.symbols || []).filter(function (item) {
        return item.kind === "file" || item.kind === "symbol";
      });
      renderExploreResults(items, query, !!payload.truncated);
    }).catch(function () {
      if (version !== exploreSearchVersion) return;
      if (results) results.innerHTML = '<p class="explore-status" role="status">Search failed. Try again.</p>';
    }).finally(function () {
      if (version === exploreSearchVersion && input) input.removeAttribute("aria-busy");
    });
  }
  function renderRelationshipRows(rows, direction, truncated) {
    rows = rows || [];
    var limitedNote = EMBEDDED
      ? '<p class="explore-status" role="note">This standalone export includes only embedded relationships; missing edges may reflect export limits.</p>'
      : "";
    var truncatedNote = truncated
      ? '<p class="explore-status" role="status">More ' + esc(direction) +
        " exist; response is capped at 100 and later relationships are omitted.</p>"
      : "";
    if (!rows || !rows.length) {
      return limitedNote + truncatedNote + '<p class="explore-status">' +
        (EMBEDDED ? "No " + esc(direction) + " are available in this export." :
          "No " + esc(direction) + " found in the current index.") + "</p>";
    }
    return limitedNote + truncatedNote + '<ul class="explore-relationship-list">' + rows.map(function (row) {
      var node = row.node || {};
      var edge = row.edge || {};
      var location = edge.file ? edge.file + (edge.line ? ":" + edge.line : "") : "";
      var label = node.qname || node.name || node.id || "Unknown symbol";
      var relation = edgeKindLabel(edge.kind);
      return '<li><button class="explore-relationship" type="button" data-explore-id="' + esc(node.id || "") +
        '" aria-label="Select ' + esc(label) + ', ' + esc(relation) +
        (location ? ", at " + esc(location) : "") + '"><span class="explore-result-name">' + esc(label) +
        '</span><span class="explore-result-meta">' + esc(relation + (location ? " · " + location : "")) +
        "</span></button></li>";
    }).join("") + "</ul>";
  }
  function renderExploreDetail(detail) {
    var empty = document.getElementById("explore-empty");
    var selected = document.getElementById("explore-selected");
    var title = document.getElementById("explore-title");
    var location = document.getElementById("explore-location");
    var callers = document.getElementById("explore-callers");
    var callees = document.getElementById("explore-callees");
    var mapToggle = document.getElementById("explore-map-toggle");
    var node = (detail && detail.node) || exploreSelectedItem || {};
    closeExploreMap();
    exploreCurrentDetail = detail;
    if (empty) empty.hidden = true;
    if (selected) selected.hidden = false;
    if (title) title.textContent = node.qname || node.name || node.id || "Selected item";
    if (location) {
      var file = node.file || (exploreSelectedItem && exploreSelectedItem.file) || "";
      location.textContent = file + (node.line ? ":" + node.line : "");
    }
    var isSymbol = exploreKind(node) === "symbol";
    var unavailable = detail && detail.relationshipUnavailable;
    if (callers) callers.innerHTML = !isSymbol
      ? '<p class="explore-status">Caller and callee relationships are available for symbols.</p>'
      : unavailable
        ? '<p class="explore-status">Relationship data is unavailable for this item in the standalone export.</p>'
        : renderRelationshipRows(detail.callers || [], "callers", detail.callers_truncated);
    if (callees) callees.innerHTML = !isSymbol
      ? '<p class="explore-status">Caller and callee relationships are available for symbols.</p>'
      : unavailable
        ? '<p class="explore-status">Relationship data is unavailable for this item in the standalone export.</p>'
        : renderRelationshipRows(detail.callees || [], "callees", detail.callees_truncated);
    if (mapToggle) mapToggle.hidden = !isSymbol || unavailable ||
      !((detail.callers || []).length || (detail.callees || []).length);
  }
  function closeExploreMap() {
    var map = document.getElementById("explore-map");
    var toggle = document.getElementById("explore-map-toggle");
    if (exploreMapNetwork) {
      exploreMapNetwork.destroy();
      exploreMapNetwork = null;
    }
    if (map) {
      map.hidden = true;
      map.innerHTML = "";
    }
    if (toggle) {
      toggle.textContent = "Show local map";
      toggle.setAttribute("aria-expanded", "false");
    }
  }
  function openExploreMap() {
    var detail = exploreCurrentDetail;
    var map = document.getElementById("explore-map");
    var toggle = document.getElementById("explore-map-toggle");
    var center = detail && detail.node;
    if (!map || !toggle || !center || !center.id || typeof vis === "undefined") return false;

    var byId = new Map();
    var edgesByKey = new Map();
    byId.set(center.id, center);
    function addRows(rows, direction) {
      (rows || []).forEach(function (row) {
        var node = row.node;
        if (!node || !node.id) return;
        byId.set(node.id, node);
        var edge = row.edge || {};
        var from = edge.src || (direction === "caller" ? node.id : center.id);
        var to = edge.dst || (direction === "caller" ? center.id : node.id);
        var key = String(from) + "\u0000" + String(to) + "\u0000" + String(edge.kind || "CALLS");
        edgesByKey.set(key, {
          from: from,
          to: to,
          kind: edge.kind || "CALLS",
          file: edge.file || "",
          line: edge.line || ""
        });
      });
    }
    addRows(detail.callers, "caller");
    addRows(detail.callees, "callee");
    if (byId.size < 2 || !edgesByKey.size) return false;

    var index = 0;
    var nodes = Array.from(byId.values()).map(function (node) {
      var isCenter = node.id === center.id;
      var angle = (2 * Math.PI * index++) / Math.max(1, byId.size - 1);
      var label = node.name || node.qname || node.id;
      return {
        id: node.id,
        label: label,
        title: (node.qname || label) + (node.file ? "\n" + node.file + (node.line ? ":" + node.line : "") : ""),
        x: isCenter ? 0 : Math.cos(angle) * 220,
        y: isCenter ? 0 : Math.sin(angle) * 160,
        fixed: isCenter,
        size: isCenter ? 22 : 14,
        color: isCenter
          ? { background: "#34d3a6", border: "#6ee7c7" }
          : { background: "#51606f", border: "#93a1b0" },
        font: { color: textColor(), size: 13 }
      };
    });
    var edges = Array.from(edgesByKey.values()).map(function (edge, edgeIndex) {
      var location = edge.file ? " · " + edge.file + (edge.line ? ":" + edge.line : "") : "";
      return {
        id: "local-" + edgeIndex,
        from: edge.from,
        to: edge.to,
        color: { color: edgeKindColor(edge.kind), opacity: 0.9 },
        width: 2,
        arrows: { to: { enabled: true, scaleFactor: 0.55 } },
        title: edgeKindLabel(edge.kind) + location,
        smooth: { type: "continuous" }
      };
    });
    map.innerHTML = "";
    map.hidden = false;
    toggle.textContent = "Hide local map (" + nodes.length + " nodes)";
    toggle.setAttribute("aria-expanded", "true");
    try {
      var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      exploreMapNetwork = new vis.Network(map, {
        nodes: new vis.DataSet(nodes),
        edges: new vis.DataSet(edges)
      }, {
        physics: reduceMotion ? { enabled: false } : {
          solver: "forceAtlas2Based",
          forceAtlas2Based: { gravitationalConstant: -45, centralGravity: 0.04, springLength: 150, damping: 0.45 },
          stabilization: { iterations: 120, fit: true }
        },
        interaction: { hover: true, keyboard: { enabled: true }, navigationButtons: false },
        nodes: { shape: "dot", borderWidth: 2 },
        edges: { selectionWidth: 3 }
      });
      if (!reduceMotion) {
        exploreMapNetwork.once("stabilizationIterationsDone", function () {
          if (exploreMapNetwork) {
            exploreMapNetwork.setOptions({ physics: { enabled: false } });
            exploreMapNetwork.fit({ animation: false });
          }
        });
      }
      var itemsById = byId;
      exploreMapNetwork.on("click", function (params) {
        if (!params.nodes.length) return;
        var item = itemsById.get(params.nodes[0]);
        if (item && item.id !== center.id) selectExploreItem(item);
      });
    } catch (error) {
      closeExploreMap();
      return false;
    }
    return true;
  }
  function selectExploreItem(item) {
    if (!item || !item.id) return;
    closeExploreMap();
    var mapToggle = document.getElementById("explore-map-toggle");
    if (mapToggle) mapToggle.hidden = true;
    exploreSelectedItem = item;
    state.selected = item.id;
    var version = ++exploreSelectionVersion;
    var empty = document.getElementById("explore-empty");
    var selected = document.getElementById("explore-selected");
    if (empty) { empty.hidden = false; empty.textContent = "Loading selected item…"; }
    if (selected) selected.hidden = true;
    if (EMBEDDED) {
      var embeddedDetail = computeDetail(item.id);
      if (!embeddedDetail) {
        renderExploreDetail({ node: item, callers: [], callees: [], relationshipUnavailable: true });
      } else {
        embeddedDetail.node = Object.assign({}, item, embeddedDetail.node);
        renderExploreDetail(embeddedDetail);
      }
      return;
    }
    api("/api/node/" + encodeURIComponent(item.id)).then(function (detail) {
      if (version !== exploreSelectionVersion) return;
      renderExploreDetail(detail);
    }).catch(function () {
      if (version !== exploreSelectionVersion) return;
      if (empty) { empty.hidden = false; empty.textContent = "Could not load this item. Try selecting it again."; }
      if (selected) selected.hidden = true;
    });
  }
  function initExplore() {
    var search = document.getElementById("explore-search");
    var results = document.getElementById("explore-results");
    var tree = document.getElementById("explore-tree");
    var main = document.getElementById("explore-main");
    if (!search || !results || !tree || !main) return;
    search.addEventListener("input", function () {
      window.clearTimeout(exploreSearchTimer);
      exploreSearchVersion += 1;
      var query = search.value.trim();
      if (!query) { searchExplore(""); return; }
      results.innerHTML = '<p class="explore-status" role="status">Searching…</p>';
      exploreSearchTimer = window.setTimeout(function () { searchExplore(query); }, 140);
    });
    results.addEventListener("click", function (event) {
      var button = event.target.closest("[data-explore-id]");
      if (!button) return;
      results.querySelectorAll('[role="option"]').forEach(function (option) {
        option.setAttribute("aria-selected", option === button ? "true" : "false");
      });
      selectExploreItem(exploreItems.get(button.getAttribute("data-explore-id")));
    });
    results.addEventListener("keydown", function (event) {
      var options = Array.from(results.querySelectorAll('[role="option"]'));
      var current = options.indexOf(document.activeElement);
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (!options.length) return;
        event.preventDefault();
        var next = event.key === "ArrowDown"
          ? (current + 1) % options.length
          : (current <= 0 ? options.length - 1 : current - 1);
        options[next].focus();
      } else if ((event.key === "Enter" || event.key === " ") && current >= 0) {
        event.preventDefault();
        options[current].click();
      }
    });
    tree.addEventListener("click", function (event) {
      var toggle = event.target.closest("[data-tree-toggle]");
      if (toggle) {
        var list = toggle.parentElement.querySelector(":scope > ul");
        if (!list) return;
        list.hidden = !list.hidden;
        toggle.setAttribute("aria-expanded", list.hidden ? "false" : "true");
        toggle.setAttribute("aria-label", (list.hidden ? "Expand " : "Collapse ") +
          toggle.parentElement.querySelector(".explore-tree-label, .explore-tree-item").textContent);
        toggle.textContent = list.hidden ? "▸" : "▾";
        return;
      }
      var button = event.target.closest("[data-explore-id]");
      if (button) selectExploreItem(exploreItems.get(button.getAttribute("data-explore-id")));
    });
    main.addEventListener("click", function (event) {
      var button = event.target.closest(".explore-relationship[data-explore-id]");
      if (button) selectExploreItem(exploreItems.get(button.getAttribute("data-explore-id")) || {
        id: button.getAttribute("data-explore-id"),
        name: button.querySelector(".explore-result-name").textContent,
        kind: "symbol"
      });
    });
    var mapToggle = document.getElementById("explore-map-toggle");
    if (mapToggle) {
      mapToggle.addEventListener("click", function () {
        if (!document.getElementById("explore-map").hidden) {
          closeExploreMap();
        } else if (!openExploreMap()) {
          mapToggle.hidden = true;
        }
      });
    }
    if (EMBEDDED) {
      state.nodes = (EMBEDDED.graph && EMBEDDED.graph.nodes) || [];
      state.edges = (EMBEDDED.graph && EMBEDDED.graph.edges) || [];
      buildIndex();
      renderExploreTree((EMBEDDED.tree && EMBEDDED.tree.roots) || []);
    } else {
      tree.innerHTML = '<p class="explore-status" role="status">Loading project hierarchy…</p>';
      api("/api/tree").then(function (payload) {
        renderExploreTree(payload.roots || []);
      }).catch(function () {
        tree.innerHTML = '<p class="explore-status" role="status">Project hierarchy failed to load.</p>';
      });
    }
  }

  // ---- tabs / search / theme / recolor / resize ----
  var TAB_HINTS = {
    overview: "repositories, symbols, and project summary",
    explore: "search or browse files and symbols",
    graph: "dependency graph — drill repos, files, symbols, or view everything"
  };
  function switchTab(name) {
    if (name !== "overview" && name !== "explore" && name !== "graph") return;
    state.tab = name;
    document.querySelectorAll(".tabs button").forEach(function (b) {
      var on = b.getAttribute("data-tab") === name;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".tab").forEach(function (t) { t.classList.remove("active"); });
    var panel = document.getElementById("tab-" + name);
    if (!panel) return;
    panel.classList.add("active");
    var hint = document.getElementById("hint");
    if (hint) hint.textContent = TAB_HINTS[name] || "";
    if (name === "overview" && !state._ovDrawn) { state._ovDrawn = true; renderOverview(); }
    if (name === "explore") consumePendingExploreSelection();
    if (name === "graph" && !state.graphDrawn) { state.graphDrawn = true; setGraphMode("repos"); }
    if (state.network) state.network.redraw();
  }

  function setColorBy(by) {
    state.colorBy = by;
    state.hiddenGroups.clear();
    rebuildGroups();
    if (state._nodesDS) {
      var updates = state.nodes.map(function (n) { return { id: n.id, color: colorFor(n), hidden: !visible(n) }; });
      state._nodesDS.update(updates);
    }
    renderLegend();
  }

  function loadGraph(cb) {
    if (EMBEDDED) {
      state.nodes = EMBEDDED.graph.nodes;
      state.edges = EMBEDDED.graph.edges;
      state.total = state.nodes.length;
      cb();
      return;
    }
    api("/api/graph?limit=" + state.loadLimit).then(function (g) {
      state.nodes = g.nodes; state.edges = g.edges; state.total = g.total || g.nodes.length; cb();
    }).catch(function (err) {
      reportGraphError("graph error: " + err.message);
    });
  }

  function loadFullGraph(cb) {
    if (EMBEDDED || state.nodes.length >= state.total) { cb(); return; }
    var prev = state.loadLimit;
    state.loadLimit = state.total;
    api("/api/graph?limit=" + state.loadLimit).then(function (g) {
      state.nodes = g.nodes; state.edges = g.edges; state.total = g.total || g.nodes.length;
      buildIndex();
      state._treeDrawn = false;
      renderGraph();
      updateShowAllLabel();
      cb();
    }).catch(function (err) {
      state.loadLimit = prev;
      reportGraphError("graph error: " + err.message);
      cb();
    });
  }

  function updateShowAllLabel() {
    var b = document.getElementById("show-all");
    if (!b) return;
    b.textContent = state.nodes.length >= state.total ? "show fewer" : "show more";
  }

  function showAll() {
    if (state.graphMode === "symbols") {
      state.showAllSymbols = !state.showAllSymbols;
      renderSymbolsLevel();
      return;
    }
    if (state.nodes.length >= state.total) state.loadLimit = 600;
    else state.loadLimit = state.total;
    loadGraph(function () {
      buildIndex();
      state._treeDrawn = false;
      renderGraph();
      updateShowAllLabel();
    });
  }

  function initResizer() {
    var resizer = document.getElementById("resizer");
    var aside = document.querySelector("aside");
    if (!resizer || !aside) return;
    resizer.addEventListener("mousedown", function (e) {
      e.preventDefault();
      resizer.classList.add("active");
      function move(ev) {
        var w = window.innerWidth - ev.clientX;
        if (w < 320) w = 320;
        if (w > window.innerWidth * 0.7) w = window.innerWidth * 0.7;
        aside.style.width = w + "px";
        if (state.network) state.network.redraw();
      }
      function up() {
        resizer.classList.remove("active");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        if (state.network) state.network.redraw();
      }
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }

  // ---- init ----
  function init() {
    document.querySelectorAll(".tabs button").forEach(function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-tab")); });
    });
    initExplore();
    bindGraphControls();
    switchTab("overview");
    var params = new URLSearchParams(window.location.search);
    var wanted = params.get("tab");
    if (wanted === "overview") switchTab("overview");
    else if (wanted === "explore") switchTab("explore");
    else if (wanted === "graph") switchTab("graph");
    else if (wanted === "tree" || wanted === "callflow") switchTab("explore");
  }

  function bindGraphControls() {
    var search = document.getElementById("search");
    var colorBy = document.getElementById("color-by");
    var showAll = document.getElementById("show-all");
    var back = document.getElementById("cluster-back");
    if (search) search.addEventListener("input", function () {
      state.search = search.value.trim();
      applyVisibility();
    });
    if (colorBy) colorBy.addEventListener("change", function () { setColorBy(colorBy.value); });
    if (showAll) showAll.addEventListener("click", showAll);
    if (back) back.addEventListener("click", backCluster);
    document.querySelectorAll("#level-switch button").forEach(function (b) {
      b.addEventListener("click", function () { setGraphMode(b.getAttribute("data-level")); });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
