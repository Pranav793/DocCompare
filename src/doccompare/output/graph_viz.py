"""Interactive HTML visualization of the call graph.

Generates a self-contained HTML file with a D3.js force-directed graph.
Nodes are color-coded by reachability, sized by fan-in, and filterable.
"""

from __future__ import annotations

import json

from doccompare.models.call_graph import CallGraph
from doccompare.models.code_map import CodeMap


def render_call_graph_html(code_map: CodeMap, call_graph: CallGraph) -> str:
    """Render an interactive call graph visualization as self-contained HTML."""
    entry_set = set(call_graph.entry_points)
    reachable_set = set(call_graph.reachable)
    unreachable_set = set(call_graph.unreachable)

    # Build file lookup for each symbol
    sym_file: dict[str, str] = {}
    sym_kind: dict[str, str] = {}
    for f in code_map.files:
        for sym in f.all_public_symbols:
            sym_file[sym.qualified_name] = f.file_path
            sym_kind[sym.qualified_name] = sym.kind.value

    nodes: list[dict] = []
    for name in call_graph.all_symbols:
        fi = call_graph.fan_in.get(name, 0)
        fo = call_graph.fan_out.get(name, 0)

        if name in entry_set:
            group = "entry_point"
        elif name in unreachable_set:
            group = "unreachable"
        else:
            group = "reachable"

        nodes.append({
            "id": name,
            "group": group,
            "fan_in": fi,
            "fan_out": fo,
            "file": sym_file.get(name, "?"),
            "kind": sym_kind.get(name, "?"),
        })

    # Only include edges where both endpoints are in the node set,
    # otherwise D3 forceLink produces NaN positions and nothing renders
    node_ids = {n["id"] for n in nodes}
    edges: list[dict] = []
    seen_edges: set[tuple[str, str]] = set()
    for e in call_graph.edges:
        if e.caller not in node_ids or e.callee not in node_ids:
            continue
        pair = (e.caller, e.callee)
        if pair not in seen_edges:
            seen_edges.add(pair)
            edges.append({"source": e.caller, "target": e.callee})

    # Group unreachable by file for the sidebar breakdown
    unreachable_by_file: dict[str, list[str]] = {}
    for name in sorted(unreachable_set):
        fp = sym_file.get(name, "(unknown)")
        unreachable_by_file.setdefault(fp, []).append(name)

    graph_data = json.dumps({"nodes": nodes, "links": edges})
    unreachable_data = json.dumps(unreachable_by_file)
    entry_points_data = json.dumps(sorted(entry_set))

    return _HTML_TEMPLATE.replace("__GRAPH_DATA__", graph_data).replace(
        "__UNREACHABLE_DATA__", unreachable_data
    ).replace(
        "__ENTRY_POINTS_DATA__", entry_points_data
    ).replace(
        "__STATS__", json.dumps({
            "total": len(call_graph.all_symbols),
            "entry_points": len(entry_set),
            "reachable": len(reachable_set),
            "unreachable": len(unreachable_set),
            "edges": len(edges),
        })
    )


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Call Graph — doccompare</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
       background: #0d1117; color: #c9d1d9; display: flex; height: 100vh; overflow: hidden; }

#sidebar { width: 360px; min-width: 360px; background: #161b22; border-right: 1px solid #30363d;
           display: flex; flex-direction: column; overflow: hidden; }
#sidebar h1 { font-size: 1.1rem; padding: 16px; border-bottom: 1px solid #30363d; color: #f0f6fc; }

.stats { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; padding: 12px 16px;
         border-bottom: 1px solid #30363d; }
.stat { text-align: center; }
.stat .num { font-size: 1.5rem; font-weight: 700; }
.stat .label { font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.5px; color: #8b949e; }
.stat.entry .num { color: #f0883e; }
.stat.reach .num { color: #3fb950; }
.stat.unreach .num { color: #f85149; }
.stat.edges .num { color: #58a6ff; }

.filters { padding: 12px 16px; border-bottom: 1px solid #30363d; }
.filters label { display: flex; align-items: center; gap: 8px; margin-bottom: 6px;
                 font-size: 0.85rem; cursor: pointer; }
.filters input[type="checkbox"] { accent-color: #58a6ff; }

.search-wrap { position: relative; margin-top: 8px; }
#search { width: 100%; padding: 8px 12px; background: #0d1117; border: 1px solid #30363d;
          border-radius: 6px; color: #c9d1d9; font-size: 0.85rem; }
#search:focus { outline: none; border-color: #58a6ff; }
#search-results { position: absolute; top: 100%; left: 0; right: 0; max-height: 260px;
                  overflow-y: auto; background: #1c2128; border: 1px solid #30363d;
                  border-top: none; border-radius: 0 0 6px 6px; z-index: 20; display: none; }
#search-count { font-size: 0.7rem; color: #8b949e; margin-top: 4px; }
.sr-item { padding: 6px 12px; cursor: pointer; font-size: 0.8rem;
           font-family: 'SF Mono', Monaco, monospace; display: flex; align-items: center; gap: 8px; }
.sr-item:hover, .sr-item.active { background: #30363d; }
.sr-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.sr-file { font-size: 0.65rem; color: #8b949e; margin-left: auto; }
.sr-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

#details { padding: 12px 16px; border-bottom: 1px solid #30363d; min-height: 120px; }
#details h3 { font-size: 0.85rem; color: #8b949e; margin-bottom: 8px; }
#details .name { font-size: 1rem; font-weight: 600; color: #f0f6fc; word-break: break-all; }
#details .meta { font-size: 0.8rem; color: #8b949e; margin-top: 4px; }
#details .badge { display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 0.7rem;
                  font-weight: 600; margin-top: 6px; }
.badge.entry_point { background: #f0883e22; color: #f0883e; }
.badge.reachable { background: #3fb95022; color: #3fb950; }
.badge.unreachable { background: #f8514922; color: #f85149; }

#unreachable-list { flex: 1; overflow-y: auto; padding: 12px 16px; }
#unreachable-list h3 { font-size: 0.85rem; color: #8b949e; margin-bottom: 8px;
                       position: sticky; top: 0; background: #161b22; padding-bottom: 4px; }
.file-group { margin-bottom: 12px; }
.file-group .file-name { font-size: 0.75rem; color: #58a6ff; margin-bottom: 4px;
                         font-family: 'SF Mono', Monaco, monospace; }
.file-group .sym { font-size: 0.75rem; color: #f85149; padding-left: 12px; cursor: pointer;
                   font-family: 'SF Mono', Monaco, monospace; }
.file-group .sym:hover { color: #f0f6fc; }

#graph { flex: 1; position: relative; }
svg { width: 100%; height: 100%; }

.link { stroke: #30363d; stroke-opacity: 0.5; }
.link.highlighted { stroke: #58a6ff; stroke-opacity: 1; stroke-width: 2.5px; }

.node circle { stroke: #0d1117; stroke-width: 1.5px; cursor: pointer; transition: r 0.2s; }
.node text { font-size: 10px; fill: #c9d1d9; pointer-events: none;
             text-shadow: 0 0 3px #0d1117, 0 0 6px #0d1117; }
.node.hover circle { stroke: #f0f6fc; stroke-width: 3px; }
.node.search-match circle { stroke: #58a6ff; stroke-width: 3px; }
.node.dimmed { opacity: 0.12; }
.link.dimmed { opacity: 0.03; }

.legend { position: absolute; bottom: 16px; right: 16px; background: #161b22ee;
          border: 1px solid #30363d; border-radius: 8px; padding: 12px 16px; font-size: 0.75rem; }
.legend-item { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.legend-dot { width: 10px; height: 10px; border-radius: 50%; }

.tooltip { position: absolute; pointer-events: none; background: #1c2128; border: 1px solid #30363d;
           border-radius: 6px; padding: 8px 12px; font-size: 0.8rem; display: none; z-index: 10;
           max-width: 400px; }
</style>
</head>
<body>

<div id="sidebar">
  <h1>Call Graph Explorer</h1>
  <div class="stats">
    <div class="stat entry"><div class="num" id="s-entry"></div><div class="label">Entry Points</div></div>
    <div class="stat reach"><div class="num" id="s-reach"></div><div class="label">Reachable</div></div>
    <div class="stat unreach"><div class="num" id="s-unreach"></div><div class="label">Unreachable</div></div>
    <div class="stat edges"><div class="num" id="s-edges"></div><div class="label">Call Edges</div></div>
  </div>
  <div class="filters">
    <label><input type="checkbox" id="f-entry" checked> Entry points</label>
    <label><input type="checkbox" id="f-reach" checked> Reachable</label>
    <label><input type="checkbox" id="f-unreach" checked> Unreachable</label>
    <label><input type="checkbox" id="f-labels"> Show all labels</label>
    <div class="search-wrap">
      <input type="text" id="search" placeholder="Search symbols..." autocomplete="off">
      <div id="search-results"></div>
    </div>
    <div id="search-count"></div>
  </div>
  <div id="details">
    <h3>Select a node</h3>
    <div class="meta">Click a node to see details, or search above</div>
  </div>
  <div id="unreachable-list">
    <h3>Unreachable Symbols by File</h3>
  </div>
</div>

<div id="graph">
  <div class="legend">
    <div class="legend-item"><div class="legend-dot" style="background:#f0883e"></div> Entry point</div>
    <div class="legend-item"><div class="legend-dot" style="background:#3fb950"></div> Reachable</div>
    <div class="legend-item"><div class="legend-dot" style="background:#f85149"></div> Unreachable</div>
    <div style="margin-top:6px; color:#8b949e; font-size:0.7rem">Node size = fan-in · Scroll to zoom</div>
  </div>
  <div class="tooltip" id="tooltip"></div>
</div>

<script src="https://d3js.org/d3.v7.min.js"></script>
<script>
function initGraph() {
const graphData = __GRAPH_DATA__;
const unreachableData = __UNREACHABLE_DATA__;
const entryPointsData = __ENTRY_POINTS_DATA__;
const stats = __STATS__;

document.getElementById('s-entry').textContent = stats.entry_points;
document.getElementById('s-reach').textContent = stats.reachable;
document.getElementById('s-unreach').textContent = stats.unreachable;
document.getElementById('s-edges').textContent = stats.edges;

// Populate unreachable list
const listEl = document.getElementById('unreachable-list');
for (const [file, syms] of Object.entries(unreachableData).sort()) {
  const group = document.createElement('div');
  group.className = 'file-group';
  group.innerHTML = `<div class="file-name">${file} (${syms.length})</div>`;
  for (const sym of syms) {
    const el = document.createElement('div');
    el.className = 'sym';
    el.textContent = sym;
    el.onclick = () => { focusNode(sym); };
    group.appendChild(el);
  }
  listEl.appendChild(group);
}

const colors = { entry_point: '#f0883e', reachable: '#3fb950', unreachable: '#f85149' };
const container = document.getElementById('graph');
const width = container.clientWidth;
const height = container.clientHeight;

const zoom = d3.zoom().scaleExtent([0.05, 12]).on('zoom', ({transform}) => g.attr('transform', transform));
const svg = d3.select('#graph').append('svg')
  .attr('viewBox', [0, 0, width, height])
  .call(zoom);

const g = svg.append('g');
const tooltip = document.getElementById('tooltip');

// Bigger nodes: base 8px, entry points 12px, scale with fan-in
function nodeRadius(d) {
  const base = d.group === 'entry_point' ? 12 : 8;
  return Math.max(base, Math.min(30, base + Math.sqrt(d.fan_in) * 4));
}

const simulation = d3.forceSimulation(graphData.nodes)
  .force('link', d3.forceLink(graphData.links).id(d => d.id).distance(100))
  .force('charge', d3.forceManyBody().strength(-200))
  .force('center', d3.forceCenter(width / 2, height / 2))
  .force('collision', d3.forceCollide().radius(d => nodeRadius(d) + 4))
  .force('x', d3.forceX(width / 2).strength(0.03))
  .force('y', d3.forceY(height / 2).strength(0.03));

const link = g.append('g').selectAll('line')
  .data(graphData.links).join('line').attr('class', 'link')
  .attr('marker-end', 'url(#arrow)');

svg.append('defs').append('marker')
  .attr('id', 'arrow').attr('viewBox', '0 -3 6 6')
  .attr('refX', 16).attr('refY', 0)
  .attr('markerWidth', 6).attr('markerHeight', 6)
  .attr('orient', 'auto')
  .append('path').attr('d', 'M0,-3L6,0L0,3').attr('fill', '#30363d');

const node = g.append('g').selectAll('g')
  .data(graphData.nodes).join('g').attr('class', 'node')
  .call(d3.drag().on('start', dragstart).on('drag', dragged).on('end', dragend));

node.append('circle')
  .attr('r', d => nodeRadius(d))
  .attr('fill', d => colors[d.group]);

// Short label: just the function/class name (last part)
function shortName(id) {
  const parts = id.split('.');
  return parts[parts.length - 1];
}

node.append('text')
  .attr('dx', d => nodeRadius(d) + 4)
  .attr('dy', '0.35em')
  .text(d => shortName(d.id))
  .style('display', 'none');

// Entry points and high fan-in always show labels
node.filter(d => d.group === 'entry_point' || d.fan_in >= 3).select('text').style('display', 'block');

simulation.on('tick', () => {
  link.attr('x1', d => d.source.x).attr('y1', d => d.source.y)
      .attr('x2', d => d.target.x).attr('y2', d => d.target.y);
  node.attr('transform', d => `translate(${d.x},${d.y})`);
});

// --- Hover ---
node.on('mouseover', function(event, d) {
  tooltip.style.display = 'block';
  tooltip.innerHTML = `<strong>${d.id}</strong><br><span style="color:#58a6ff">${d.file}</span><br>${d.kind} · fan-in: ${d.fan_in} · fan-out: ${d.fan_out}`;
  d3.select(this).classed('hover', true);

  const connected = new Set();
  connected.add(d.id);
  graphData.links.forEach(l => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    if (s === d.id) connected.add(t);
    if (t === d.id) connected.add(s);
  });
  node.classed('dimmed', n => !connected.has(n.id));
  link.classed('dimmed', l => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    return s !== d.id && t !== d.id;
  });
  link.classed('highlighted', l => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    return s === d.id || t === d.id;
  });
}).on('mousemove', function(event) {
  tooltip.style.left = (event.pageX + 14) + 'px';
  tooltip.style.top = (event.pageY - 24) + 'px';
}).on('mouseout', function() {
  tooltip.style.display = 'none';
  d3.select(this).classed('hover', false);
  node.classed('dimmed', false);
  link.classed('dimmed', false);
  link.classed('highlighted', false);
});

// --- Click for details ---
node.on('click', function(event, d) {
  showDetails(d);
});

function showDetails(d) {
  const det = document.getElementById('details');
  const callers = graphData.links.filter(l => (typeof l.target === 'object' ? l.target.id : l.target) === d.id)
    .map(l => typeof l.source === 'object' ? l.source.id : l.source);
  const callees = graphData.links.filter(l => (typeof l.source === 'object' ? l.source.id : l.source) === d.id)
    .map(l => typeof l.target === 'object' ? l.target.id : l.target);

  det.innerHTML = `<div class="name">${d.id}</div>
    <div class="meta">${d.file} · ${d.kind}</div>
    <span class="badge ${d.group}">${d.group.replace('_', ' ')}</span>
    <div class="meta" style="margin-top:8px">Fan-in: ${d.fan_in} · Fan-out: ${d.fan_out}</div>
    ${callers.length ? '<div class="meta" style="margin-top:6px"><strong>Called by:</strong><br>' + callers.map(c => `<span class="detail-link" data-name="${c}" style="color:#3fb950;font-family:monospace;font-size:0.75rem;cursor:pointer">${c}</span>`).join('<br>') + '</div>' : ''}
    ${callees.length ? '<div class="meta" style="margin-top:6px"><strong>Calls:</strong><br>' + callees.map(c => `<span class="detail-link" data-name="${c}" style="color:#58a6ff;font-family:monospace;font-size:0.75rem;cursor:pointer">${c}</span>`).join('<br>') + '</div>' : ''}
    ${!callers.length && !callees.length ? '<div class="meta" style="margin-top:6px;color:#f85149">No call edges — isolated symbol</div>' : ''}`;
  // Make callers/callees clickable
  det.querySelectorAll('.detail-link').forEach(el => {
    el.addEventListener('click', () => focusNode(el.dataset.name));
  });
}

// --- Zoom to node ---
function focusNode(name) {
  const d = graphData.nodes.find(n => n.id === name);
  if (!d) return;
  const scale = 3;
  svg.transition().duration(600).call(
    zoom.transform,
    d3.zoomIdentity.translate(width / 2, height / 2).scale(scale).translate(-d.x, -d.y)
  );
  // Highlight it
  node.classed('search-match', n => n.id === name);
  setTimeout(() => node.classed('search-match', false), 3000);
  showDetails(d);
}

// --- Zoom to fit a set of nodes ---
function zoomToFit(matchedNodes, padding) {
  if (!matchedNodes.length) return;
  padding = padding || 60;
  if (matchedNodes.length === 1) { focusNode(matchedNodes[0].id); return; }
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const d of matchedNodes) {
    const r = nodeRadius(d);
    if (d.x - r < x0) x0 = d.x - r;
    if (d.y - r < y0) y0 = d.y - r;
    if (d.x + r > x1) x1 = d.x + r;
    if (d.y + r > y1) y1 = d.y + r;
  }
  const bw = x1 - x0 + padding * 2;
  const bh = y1 - y0 + padding * 2;
  const scale = Math.min(width / bw, height / bh, 4);
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  svg.transition().duration(600).call(
    zoom.transform,
    d3.zoomIdentity.translate(width / 2, height / 2).scale(scale).translate(-cx, -cy)
  );
}

// --- Search with results dropdown ---
const searchInput = document.getElementById('search');
const searchResults = document.getElementById('search-results');
const searchCount = document.getElementById('search-count');
let activeResultIdx = -1;

function doSearch() {
  const q = searchInput.value.toLowerCase().trim();
  searchResults.innerHTML = '';
  activeResultIdx = -1;

  if (!q) {
    searchResults.style.display = 'none';
    searchCount.textContent = '';
    node.classed('search-match', false);
    node.classed('dimmed', false);
    link.classed('dimmed', false);
    applyFilters();
    return;
  }

  const matches = graphData.nodes.filter(d =>
    d.id.toLowerCase().includes(q) || d.file.toLowerCase().includes(q)
  );

  searchCount.textContent = `${matches.length} match${matches.length !== 1 ? 'es' : ''}`;

  // Dim non-matching, highlight matching
  const matchIds = new Set(matches.map(m => m.id));
  node.classed('search-match', d => matchIds.has(d.id));
  node.classed('dimmed', d => !matchIds.has(d.id));
  node.select('text').style('display', d => matchIds.has(d.id) ? 'block' : 'none');

  // Connected edges
  link.classed('dimmed', l => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    return !matchIds.has(s) && !matchIds.has(t);
  });

  if (matches.length > 0 && matches.length <= 30) {
    searchResults.style.display = 'block';
    for (const m of matches.slice(0, 30)) {
      const item = document.createElement('div');
      item.className = 'sr-item';
      item.innerHTML = `<div class="sr-dot" style="background:${colors[m.group]}"></div>` +
        `<span class="sr-name">${m.id}</span>` +
        `<span class="sr-file">${m.file.split('/').pop()}</span>`;
      item.addEventListener('click', () => {
        focusNode(m.id);
        searchResults.style.display = 'none';
      });
      searchResults.appendChild(item);
    }
  } else {
    searchResults.style.display = 'none';
  }

  // Auto-zoom to fits all matches
  if (matches.length > 0 && matches.length <= 50) {
    zoomToFit(matches);
  }
}

searchInput.addEventListener('input', doSearch);

// Keyboard navigation for search results
searchInput.addEventListener('keydown', function(e) {
  const items = searchResults.querySelectorAll('.sr-item');
  if (!items.length) return;
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    activeResultIdx = Math.min(activeResultIdx + 1, items.length - 1);
    items.forEach((el, i) => el.classList.toggle('active', i === activeResultIdx));
    items[activeResultIdx].scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    activeResultIdx = Math.max(activeResultIdx - 1, 0);
    items.forEach((el, i) => el.classList.toggle('active', i === activeResultIdx));
    items[activeResultIdx].scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'Enter' && activeResultIdx >= 0) {
    e.preventDefault();
    items[activeResultIdx].click();
  } else if (e.key === 'Escape') {
    searchResults.style.display = 'none';
    node.classed('search-match', false);
    node.classed('dimmed', false);
    link.classed('dimmed', false);
    applyFilters();
  }
});

// Close dropdown on outside click
document.addEventListener('click', function(e) {
  if (!e.target.closest('.search-wrap')) searchResults.style.display = 'none';
});

// --- Checkbox filters ---
function applyFilters() {
  const showEntry = document.getElementById('f-entry').checked;
  const showReach = document.getElementById('f-reach').checked;
  const showUnreach = document.getElementById('f-unreach').checked;
  const showLabels = document.getElementById('f-labels').checked;

  node.style('display', d => {
    if (!showEntry && d.group === 'entry_point') return 'none';
    if (!showReach && d.group === 'reachable') return 'none';
    if (!showUnreach && d.group === 'unreachable') return 'none';
    return null;
  });

  node.select('text').style('display', d => {
    if (showLabels) return 'block';
    if (d.group === 'entry_point') return 'block';
    if (d.fan_in >= 3) return 'block';
    return 'none';
  });

  const visible = new Set();
  node.each(function(d) { if (d3.select(this).style('display') !== 'none') visible.add(d.id); });
  link.style('display', l => {
    const s = typeof l.source === 'object' ? l.source.id : l.source;
    const t = typeof l.target === 'object' ? l.target.id : l.target;
    return visible.has(s) && visible.has(t) ? null : 'none';
  });
}

document.getElementById('f-entry').onchange = applyFilters;
document.getElementById('f-reach').onchange = applyFilters;
document.getElementById('f-unreach').onchange = applyFilters;
document.getElementById('f-labels').onchange = applyFilters;

function dragstart(event, d) { if (!event.active) simulation.alphaTarget(0.3).restart(); d.fx = d.x; d.fy = d.y; }
function dragged(event, d) { d.fx = event.x; d.fy = event.y; }
function dragend(event, d) { if (!event.active) simulation.alphaTarget(0); d.fx = null; d.fy = null; }
} // end initGraph

// Boot
if (typeof d3 !== 'undefined') {
  initGraph();
} else {
  var s = document.createElement('script');
  s.src = 'https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js';
  s.onload = function() { initGraph(); };
  s.onerror = function() {
    document.getElementById('graph').innerHTML =
      '<div style="padding:40px;color:#f85149;font-size:1.1rem">' +
      '<h2>Could not load D3.js</h2>' +
      '<p style="margin-top:12px;color:#8b949e">This visualization needs internet to load D3.js.</p>' +
      '<p style="margin-top:8px;color:#8b949e">Try: <code style="background:#161b22;padding:4px 8px;border-radius:4px">python -m http.server 8000</code> then open <code style="background:#161b22;padding:4px 8px;border-radius:4px">http://localhost:8000/call_graph.html</code></p></div>';
  };
  document.head.appendChild(s);
}
</script>
</body>
</html>"""
