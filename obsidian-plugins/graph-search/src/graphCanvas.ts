/** Interactive D3 force-directed graph canvas with zoom-to-cursor, pan, drag, rotate, and hover focus. */

import { drag as d3Drag } from "d3-drag";
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceRadial,
  forceSimulation,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { select } from "d3-selection";
import { zoom as d3Zoom, zoomIdentity, type ZoomTransform } from "d3-zoom";
import type { DirectChunkHit, GraphDocHit, GraphSearchResults } from "./graphSearch";

export type GraphHit = DirectChunkHit | GraphDocHit;

interface SimNode extends SimulationNodeDatum {
  id: string;
  label: string;
  kind: "query" | "direct" | "graph";
  hop: number;
  hit?: GraphHit;
  r: number;
}

interface SimLink extends SimulationLinkDatum<SimNode> {
  kind: "query" | "link" | "tag";
  label: string;
}

export interface GraphCanvasCallbacks {
  onSelect: (hit: GraphHit) => void;
  onOpenEditor: (hit: GraphHit) => void;
  onDepthChange?: (depth: number) => void;
}

function truncate(text: string, maxLen: number): string {
  return text.length <= maxLen ? text : `${text.slice(0, maxLen - 1)}…`;
}

export class SearchGraphCanvas {
  private container: HTMLElement;
  private callbacks: GraphCanvasCallbacks;
  private selectedPath: string | null = null;
  private simulation: Simulation<SimNode, SimLink> | null = null;
  private nodeGroups: Map<string, SVGGElement> = new Map();

  constructor(container: HTMLElement, callbacks: GraphCanvasCallbacks) {
    this.container = container;
    this.callbacks = callbacks;
  }

  destroy(): void {
    if (this.simulation) {
      this.simulation.stop();
      this.simulation = null;
    }
    this.nodeGroups.clear();
  }

  setSelected(filePath: string | null): void {
    this.selectedPath = filePath;
    for (const [id, g] of this.nodeGroups.entries()) {
      g.classList.toggle("is-selected", id === filePath);
    }
  }

  render(
    query: string,
    results: GraphSearchResults,
    selectedPath: string | null,
    linkDepth = 1
  ): void {
    this.destroy();
    this.container.empty();
    this.selectedPath = selectedPath;

    if (results.direct.length === 0 && results.related.length === 0) {
      this.container.createDiv({
        cls: "graph-search-empty",
        text: "Run a search to explore matching notes and their link/tag neighborhood as an interactive graph.",
      });
      return;
    }

    const width = 680;
    const height = 520;
    const cx = width / 2;
    const cy = height / 2;

    // 1. Build nodes (Query center -> Semantic inner ring -> Hop 1 / Hop 2 / Hop 3 outer rings)
    const nodes: SimNode[] = [
      {
        id: "__query__",
        label: truncate(query, 24),
        kind: "query",
        hop: 0,
        r: 22,
        x: cx,
        y: cy,
        fx: cx,
        fy: cy,
      },
    ];

    const innerRadius = 125;
    const ringRadiusForHop = (hop: number) => innerRadius + hop * 88;

    results.direct.forEach((hit, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(1, results.direct.length) - Math.PI / 2;
      nodes.push({
        id: hit.filePath,
        label: truncate(hit.title, 26),
        kind: "direct",
        hop: 0,
        hit,
        r: Math.max(11, Math.min(18, 17 - idx)),
        x: cx + innerRadius * Math.cos(angle),
        y: cy + innerRadius * Math.sin(angle),
      });
    });

    results.related.forEach((hit, idx) => {
      const hop = hit.hop || 1;
      const rad = ringRadiusForHop(hop);
      const angle =
        (2 * Math.PI * idx) / Math.max(1, results.related.length) - Math.PI / 2 + hop * 0.4;
      nodes.push({
        id: hit.filePath,
        label: truncate(hit.title, 24),
        kind: "graph",
        hop,
        hit,
        r: hop === 1 ? 11 : hop === 2 ? 9 : 7.5,
        x: cx + rad * Math.cos(angle),
        y: cy + rad * Math.sin(angle),
      });
    });

    const nodeIds = new Set(nodes.map((n) => n.id));
    const links: SimLink[] = [];

    for (const hit of results.direct) {
      links.push({ source: "__query__", target: hit.filePath, kind: "query", label: "semantic" });
    }
    for (const edge of results.edges) {
      if (nodeIds.has(edge.from) && nodeIds.has(edge.to)) {
        links.push({
          source: edge.from,
          target: edge.to,
          kind: edge.kind,
          label: edge.label,
        });
      }
    }

    // Adjacency map for instant hover neighborhood highlighting
    const neighbors = new Map<string, Set<string>>();
    for (const n of nodes) neighbors.set(n.id, new Set([n.id]));
    for (const l of links) {
      const s = String(l.source);
      const t = String(l.target);
      neighbors.get(s)?.add(t);
      neighbors.get(t)?.add(s);
    }

    // 2. Toolbar with Legend + Link Neighbor Depth selector + Rotate controls + Reset
    const toolbar = this.container.createDiv({ cls: "graph-search-graph-toolbar" });
    toolbar.createSpan({
      cls: "graph-search-legend",
      text: "● Semantic  ○ Link Neighbor  — Link  ┄ Tag",
    });

    const controls = toolbar.createDiv({ cls: "graph-search-controls" });
    if (this.callbacks.onDepthChange) {
      const depthWrap = controls.createDiv({
        cls: "graph-search-depth-group",
        attr: { title: "Obsidian link neighbor traversal depth (hops)" },
      });
      depthWrap.createSpan({ cls: "graph-search-depth-label", text: "Depth:" });
      for (const d of [1, 2, 3]) {
        const btn = depthWrap.createEl("button", {
          cls: `graph-search-depth-btn${linkDepth === d ? " is-active" : ""}`,
          text: String(d),
        });
        btn.addEventListener("click", () => {
          this.callbacks.onDepthChange?.(d);
        });
      }
    }

    let rotationDeg = 0;
    let currentTransform: ZoomTransform = zoomIdentity;

    const rotLeftBtn = controls.createEl("button", {
      cls: "graph-search-mini-btn",
      text: "↺",
      attr: { title: "Rotate counter-clockwise 30°" },
    });
    const rotSlider = controls.createEl("input", {
      type: "range",
      cls: "graph-search-rot-slider",
      attr: { min: "-180", max: "180", value: "0", title: "Rotate graph" },
    });
    const rotRightBtn = controls.createEl("button", {
      cls: "graph-search-mini-btn",
      text: "↻",
      attr: { title: "Rotate clockwise 30°" },
    });
    const resetBtn = controls.createEl("button", {
      cls: "graph-search-mini-btn",
      text: "Reset",
      attr: { title: "Reset zoom, pan, and rotation" },
    });

    // 3. Build D3 SVG layers
    const svgSel = select(this.container)
      .append("svg")
      .attr("class", "graph-search-svg")
      .attr("viewBox", `0 0 ${width} ${height}`)
      .attr("preserveAspectRatio", "xMidYMid meet");

    const zoomLayer = svgSel.append("g").attr("class", "graph-search-zoom-layer");
    const rotateLayer = zoomLayer.append("g").attr("class", "graph-search-rotate-layer");
    const edgeLayer = rotateLayer.append("g").attr("class", "graph-search-edges");
    const edgeLabelLayer = rotateLayer.append("g").attr("class", "graph-search-edge-labels");
    const nodeLayer = rotateLayer.append("g").attr("class", "graph-search-nodes");

    const linkSel = edgeLayer
      .selectAll<SVGLineElement, SimLink>("line")
      .data(links)
      .enter()
      .append("line")
      .attr("class", (d) => `graph-search-edge is-${d.kind}-edge`);

    linkSel.append("title").text((d) =>
      d.kind === "tag" ? `Shared tag: ${d.label}` : d.kind === "link" ? "Obsidian link" : "Semantic match"
    );

    const edgeLabelSel = edgeLabelLayer
      .selectAll<SVGTextElement, SimLink>("text")
      .data(links.filter((l) => l.kind === "tag"))
      .enter()
      .append("text")
      .attr("class", "graph-search-edge-label")
      .attr("text-anchor", "middle")
      .text((d) => d.label);

    const nodeSel = nodeLayer
      .selectAll<SVGGElement, SimNode>("g")
      .data(nodes)
      .enter()
      .append("g")
      .attr(
        "class",
        (d) =>
          `graph-search-node is-${d.kind}${d.kind === "graph" ? ` is-hop-${d.hop}` : ""}${d.id === this.selectedPath ? " is-selected" : ""}`
      );

    nodeSel.each((d, i, group) => {
      if (d.hit) this.nodeGroups.set(d.id, group[i]);
    });

    nodeSel.append("circle").attr("r", (d) => d.r);

    // Keep labels inside a counter-rotated <g> so text stays horizontal while graph rotates!
    const labelWrapSel = nodeSel
      .append("g")
      .attr("class", "graph-search-label-wrap");

    labelWrapSel
      .append("text")
      .attr("y", (d) => d.r + 14)
      .attr("text-anchor", "middle")
      .attr("class", "graph-search-node-label")
      .text((d) => d.label);

    nodeSel.append("title").text((d) => {
      if (d.kind === "query") return `Query: ${query}`;
      if (d.hit?.kind === "direct") {
        const parts: string[] = [];
        if (d.hit.denseRank !== undefined) parts.push(`sem #${d.hit.denseRank}`);
        if (d.hit.bm25Rank !== undefined) parts.push(`bm25 #${d.hit.bm25Rank}`);
        return `${d.hit.title}${d.hit.heading ? ` › ${d.hit.heading}` : ""} (${parts.join(" · ") || "RRF"})`;
      }
      if (d.hit?.kind === "graph") {
        const reasons = [
          `hop ${d.hit.hop}`,
          ...d.hit.viaLinks.map((l) => `via [[${l}]]`),
          ...d.hit.sharedTags.map((t) => `tag: ${t}`),
        ];
        return `${d.hit.title} (${reasons.join(", ")})`;
      }
      return d.label;
    });

    // Apply rotation cleanly while counter-rotating text labels so they remain upright
    const applyRotation = (deg: number) => {
      rotationDeg = ((deg + 180) % 360 + 360) % 360 - 180;
      rotSlider.value = String(Math.round(rotationDeg));
      rotateLayer.attr("transform", `rotate(${rotationDeg}, ${cx}, ${cy})`);
      labelWrapSel.attr("transform", `rotate(${-rotationDeg})`);
      edgeLabelSel.attr("transform", (d) => {
        const s = d.source as SimNode;
        const t = d.target as SimNode;
        const mx = ((s.x ?? cx) + (t.x ?? cx)) / 2;
        const my = ((s.y ?? cy) + (t.y ?? cy)) / 2;
        return `rotate(${-rotationDeg}, ${mx}, ${my})`;
      });
    };

    // 4. D3 Zoom & Pan (zoom-to-cursor + smooth drag-pan)
    const zoomBehavior = d3Zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.35, 4])
      .on("zoom", (event) => {
        currentTransform = event.transform;
        zoomLayer.attr("transform", currentTransform.toString());
      });

    svgSel.call(zoomBehavior).on("dblclick.zoom", null);

    rotLeftBtn.addEventListener("click", () => applyRotation(rotationDeg - 30));
    rotRightBtn.addEventListener("click", () => applyRotation(rotationDeg + 30));
    rotSlider.addEventListener("input", () => applyRotation(Number(rotSlider.value)));
    resetBtn.addEventListener("click", () => {
      applyRotation(0);
      svgSel.call(zoomBehavior.transform, zoomIdentity);
      // Release any pinned nodes (except query) and gently re-heat layout
      for (const n of nodes) {
        if (n.kind !== "query") {
          n.fx = null;
          n.fy = null;
        }
      }
      this.simulation?.alpha(0.5).restart();
    });

    // 5. D3 Force Simulation
    const simulation = forceSimulation<SimNode>(nodes)
      .force(
        "link",
        forceLink<SimNode, SimLink>(links)
          .id((d) => d.id)
          .distance((l) => (l.kind === "query" ? 130 : l.kind === "link" ? 115 : 145))
          .strength((l) => (l.kind === "query" ? 0.55 : l.kind === "link" ? 0.4 : 0.2))
      )
      .force("charge", forceManyBody<SimNode>().strength(-320))
      .force("collide", forceCollide<SimNode>().radius((d) => d.r + 32))
      .force(
        "radial",
        forceRadial<SimNode>(
          (d) => (d.kind === "query" ? 0 : d.kind === "direct" ? innerRadius : ringRadiusForHop(d.hop)),
          cx,
          cy
        ).strength((d) => (d.kind === "query" ? 1 : 0.35))
      )
      .force("center", forceCenter(cx, cy).strength(0.05));

    this.simulation = simulation;

    // 6. Live Node Dragging (respects current graph rotation!)
    let draggedMoved = false;
    const dragBehavior = d3Drag<SVGGElement, SimNode>()
      .on("start", (event, d) => {
        draggedMoved = false;
        if (!event.active) simulation.alphaTarget(0.25).restart();
        d.fx = d.x;
        d.fy = d.y;
      })
      .on("drag", (event, d) => {
        draggedMoved = true;
        // Convert screen delta in zoom space back through inverse rotation angle
        const rad = (-rotationDeg * Math.PI) / 180;
        const dx = event.dx;
        const dy = event.dy;
        const rx = dx * Math.cos(rad) - dy * Math.sin(rad);
        const ry = dx * Math.sin(rad) + dy * Math.cos(rad);
        d.fx = (d.fx ?? d.x ?? cx) + rx;
        d.fy = (d.fy ?? d.y ?? cy) + ry;
      })
      .on("end", (event, d) => {
        if (!event.active) simulation.alphaTarget(0);
        if (d.kind !== "query") {
          d.fx = null;
          d.fy = null;
        }
      });

    nodeSel.call(dragBehavior);

    // 7. Hover neighborhood focus + click preview + double-click open in editor
    nodeSel
      .on("mouseenter", (_event, hovered) => {
        const connected = neighbors.get(hovered.id) || new Set([hovered.id]);
        nodeSel.classed("is-dimmed", (n) => !connected.has(n.id));
        linkSel.classed("is-dimmed", (l) => {
          const s = (l.source as SimNode).id;
          const t = (l.target as SimNode).id;
          return s !== hovered.id && t !== hovered.id;
        });
        linkSel.classed("is-highlighted", (l) => {
          const s = (l.source as SimNode).id;
          const t = (l.target as SimNode).id;
          return s === hovered.id || t === hovered.id;
        });
      })
      .on("mouseleave", () => {
        nodeSel.classed("is-dimmed", false);
        linkSel.classed("is-dimmed", false).classed("is-highlighted", false);
      })
      .on("click", (event, d) => {
        event.stopPropagation();
        if (draggedMoved || !d.hit) return;
        this.setSelected(d.hit.filePath);
        this.callbacks.onSelect(d.hit);
      })
      .on("dblclick", (event, d) => {
        event.stopPropagation();
        if (!d.hit) return;
        this.callbacks.onOpenEditor(d.hit);
      });

    // 8. Tick handler
    simulation.on("tick", () => {
      linkSel
        .attr("x1", (d) => (d.source as SimNode).x ?? cx)
        .attr("y1", (d) => (d.source as SimNode).y ?? cy)
        .attr("x2", (d) => (d.target as SimNode).x ?? cx)
        .attr("y2", (d) => (d.target as SimNode).y ?? cy);

      edgeLabelSel
        .attr("x", (d) => (((d.source as SimNode).x ?? cx) + ((d.target as SimNode).x ?? cx)) / 2)
        .attr("y", (d) => (((d.source as SimNode).y ?? cy) + ((d.target as SimNode).y ?? cy)) / 2 - 4);

      if (rotationDeg !== 0) {
        edgeLabelSel.attr("transform", (d) => {
          const mx = (((d.source as SimNode).x ?? cx) + ((d.target as SimNode).x ?? cx)) / 2;
          const my = (((d.source as SimNode).y ?? cy) + ((d.target as SimNode).y ?? cy)) / 2;
          return `rotate(${-rotationDeg}, ${mx}, ${my})`;
        });
      }

      nodeSel.attr("transform", (d) => `translate(${d.x ?? cx}, ${d.y ?? cy})`);
    });
  }
}
