import Graph from "graphology";
import Sigma from "sigma";
import {paperYear, yearColor, withinYear} from "./research-map-time.js";

const graph = new Graph({type: "undirected"});
const canvas = document.querySelector("#research-map-canvas");
const details = document.querySelector("#research-map-details");
const summaryElement = document.querySelector("#research-map-summary");
const searchInput = document.querySelector("#research-map-search");
const topicFilter = document.querySelector("#research-map-topic-filter");
const resetButton = document.querySelector("#research-map-reset");
const colorMode = document.querySelector("#research-map-color");
const yearSlider = document.querySelector("#research-map-year");
const yearLabel = document.querySelector("#research-map-year-label");
const includeUndated = document.querySelector("#research-map-undated");
const yearLegend = document.querySelector("#research-map-year-legend");
const visibleStatus = document.querySelector("#research-map-visible");
const baseUrl = new URL("./", import.meta.url);

let renderer;
let graphData;
let selectedNode = null;
let minYear;
let maxYear;

function element(tag, properties = {}) {
  const node = document.createElement(tag);
  Object.assign(node, properties);
  return node;
}

function paperNodes() {
  return graphData.nodes.filter((node) => node.type === "Paper");
}

function paperLink(paper) {
  const link = element("a", {href: paper.url, textContent: paper.title, target: "_blank", rel: "noopener"});
  return link;
}

function showPaperDetails(paper) {
  details.replaceChildren();
  details.append(element("h2", {textContent: paper.title}));
  details.append(element("p", {textContent: paper.abstract}));
  const metadata = element("p", {className: "research-map-meta"});
  const date = paperYear(paper);
  metadata.textContent = `Topic: ${paper.topic_label} | ${date.source}${date.year === null ? "" : `: ${paper.date}`} | Map connections: ${paper.degree}`;
  details.append(metadata, paperLink(paper));
  if (date.year !== null) {
    const source = element("p");
    source.append(element("a", {href: paper.date_source, textContent: "Verify date source", target: "_blank", rel: "noopener"}));
    details.append(source);
  } else if (paper.date_status === "review") {
    details.append(element("p", {className: "research-map-meta", textContent: "Date needs review; excluded from the dated timeline."}));
  }

  const related = graph.neighbors(paper.id)
    .map((id) => graphData.nodes.find((node) => node.id === id))
    .filter((node) => node && node.type === "Paper" && !graph.getNodeAttribute(node.id, "hidden"))
    .sort((left, right) => right.degree - left.degree)
    .slice(0, 6);
  if (related.length) {
    details.append(element("h3", {textContent: "Related papers"}));
    const list = element("ul");
    related.forEach((relatedPaper) => {
      const item = element("li");
      item.append(paperLink(relatedPaper));
      list.append(item);
    });
    details.append(list);
  }
}

function showTopicDetails(topic) {
  details.replaceChildren();
  details.append(element("h2", {textContent: topic.label}));
  const visibleIds = topic.paper_ids.filter((id) => !graph.getNodeAttribute(id, "hidden"));
  details.append(element("p", {textContent: `${visibleIds.length} of ${topic.paper_count} papers shown | Keywords: ${topic.keywords.join(", ")}`}));
  const list = element("ul");
  visibleIds.slice(0, 15).forEach((id) => {
    const paper = graphData.nodes.find((node) => node.id === id);
    if (paper) {
      const item = element("li");
      const button = element("button", {type: "button", textContent: paper.title});
      button.addEventListener("click", () => selectNode(paper.id));
      item.append(button);
      list.append(item);
    }
  });
  details.append(list);
}

function selectNode(nodeId) {
  selectedNode = nodeId;
  const node = graphData.nodes.find((item) => item.id === nodeId);
  if (!node) return;
  if (node.type === "Paper") showPaperDetails(node);
  else showTopicDetails(node);

  // Sigma normalizes graph coordinates for its camera. Reuse its display
  // coordinates and retain the user's zoom instead of imposing a fixed ratio.
  const displayNode = renderer.getNodeDisplayData(nodeId);
  if (!displayNode) return;
  const camera = renderer.getCamera();
  camera.animate(
    {x: displayNode.x, y: displayNode.y, ratio: camera.getState().ratio},
    {duration: 280},
  );
}

function applyFilters() {
  const query = searchInput.value.trim().toLocaleLowerCase();
  const topic = topicFilter.value;
  let visible = 0;
  let unknown = 0;
  const cutoff = Number(yearSlider.value);
  yearLabel.textContent = maxYear === undefined ? "No dated papers" : String(cutoff);
  yearSlider.setAttribute("aria-valuetext", `Through ${yearLabel.textContent}`);
  graph.forEachNode((id, attributes) => {
    if (attributes.kind === "Topic") return;
    const matchesQuery = !query || `${attributes.title} ${attributes.topic_label}`.toLocaleLowerCase().includes(query);
    const matchesTopic = !topic || String(attributes.topic_id) === topic;
    const year = paperYear(attributes).year;
    const shown = matchesQuery && matchesTopic && withinYear(year, cutoff, includeUndated.checked);
    graph.setNodeAttribute(id, "hidden", !shown);
    graph.setNodeAttribute(id, "color", colorMode.value === "year" ? yearColor(year, minYear, maxYear) : attributes.topicColor);
    if (shown) { visible += 1; if (year === null) unknown += 1; }
  });
  graph.forEachNode((id, attributes) => {
    if (attributes.kind !== "Topic") return;
    graph.setNodeAttribute(id, "hidden", !graph.neighbors(id).some((neighbor) => !graph.getNodeAttribute(neighbor, "hidden")));
    graph.setNodeAttribute(id, "color", colorMode.value === "year" ? "#454545" : attributes.topicColor);
  });
  graph.forEachEdge((edge, attributes, source, target) => {
    graph.setEdgeAttribute(edge, "hidden", graph.getNodeAttribute(source, "hidden") || graph.getNodeAttribute(target, "hidden"));
  });
  visibleStatus.textContent = `${visible} of ${paperNodes().length} papers shown (${unknown} with unknown years).`;
  yearLegend.hidden = colorMode.value !== "year";
  if (selectedNode) {
    if (graph.getNodeAttribute(selectedNode, "hidden")) {
      selectedNode = null;
      details.textContent = "Select a paper or topic to inspect it.";
    } else {
      const node = graphData.nodes.find((item) => item.id === selectedNode);
      if (node.type === "Paper") showPaperDetails(node);
      else showTopicDetails(node);
    }
  }
  renderer.refresh();
}

function initializeTimeControls() {
  const years = paperNodes().map((node) => paperYear(node).year).filter((year) => year !== null);
  minYear = years.length ? Math.min(...years) : undefined;
  maxYear = years.length ? Math.max(...years) : undefined;
  yearSlider.min = String(minYear ?? 0);
  yearSlider.max = String(maxYear ?? 0);
  yearSlider.value = String(maxYear ?? 0);
  yearSlider.disabled = !years.length || minYear === maxYear;
  yearLegend.replaceChildren();
  if (years.length) {
    yearLegend.append(element("span", {textContent: String(minYear)}));
    const ramp = element("span", {className: "research-map-year-ramp"});
    ramp.style.background = `linear-gradient(to right, ${yearColor(minYear, minYear, maxYear)}, ${yearColor(maxYear, minYear, maxYear)})`;
    yearLegend.append(ramp, element("span", {textContent: String(maxYear)}));
  }
  yearLegend.append(element("span", {textContent: "Gray: year unknown · Dark gray: topic hubs"}));
}

function populateTopics(summary) {
  [...summary.topics]
    .sort((left, right) => right.paper_count - left.paper_count)
    .forEach((topic) => topicFilter.append(element("option", {value: String(topic.id), textContent: `${topic.label} (${topic.paper_count})`})));
}

function renderSummary(summary) {
  summaryElement.textContent = `${summary.paper_count} papers, ${summary.topic_count} topic groups, ${summary.unclustered_paper_count} papers outside a stable cluster, and ${summary.similarity_edge_count} semantic connections.`;
}

async function initialize() {
  try {
    const [graphResponse, summaryResponse] = await Promise.all([
      fetch(new URL("research_graph.json", baseUrl)),
      fetch(new URL("research_summary.json", baseUrl)),
    ]);
    if (!graphResponse.ok || !summaryResponse.ok) throw new Error("The research-map data files could not be loaded.");
    graphData = await graphResponse.json();
    const summary = await summaryResponse.json();
    graphData.nodes.forEach((node) => graph.addNode(node.id, {...node, topicColor: node.color, kind: node.type, type: "circle"}));
    graphData.edges.forEach((edge) => graph.addEdgeWithKey(edge.id, edge.source, edge.target, edge));
    renderer = new Sigma(graph, canvas, {renderEdgeLabels: false, labelDensity: 0.06, labelGridCellSize: 100, defaultEdgeColor: "#d7e0e5"});
    renderer.on("clickNode", ({node}) => selectNode(node));
    renderer.on("enterNode", ({node}) => canvas.setAttribute("aria-label", graph.getNodeAttribute(node, "label")));
    populateTopics(summary);
    renderSummary(summary);
    initializeTimeControls();
    applyFilters();
    searchInput.addEventListener("input", applyFilters);
    topicFilter.addEventListener("change", applyFilters);
    colorMode.addEventListener("change", applyFilters);
    yearSlider.addEventListener("input", applyFilters);
    includeUndated.addEventListener("change", applyFilters);
    resetButton.addEventListener("click", () => {
      searchInput.value = "";
      topicFilter.value = "";
      colorMode.value = "topic";
      yearSlider.value = String(maxYear ?? 0);
      includeUndated.checked = true;
      selectedNode = null;
      details.textContent = "Select a paper or topic to inspect it.";
      applyFilters();
      renderer.getCamera().animatedReset({duration: 300});
    });
  } catch (error) {
    canvas.textContent = error.message;
    console.error(error);
  }
}

initialize();
