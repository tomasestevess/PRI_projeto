// Search page: form -> /api/search (cards) -> /api/points (small dots on the map and ranks in the baseline).
// The search is kept in the URL, so a page can be reloaded or linked.
"use strict";

const $ = id => document.getElementById(id);
const form = $("form");
const CATEGORIES = {
  "tourism and heritage": ["Património e turismo", "#8e3fa8"],
  "leisure": ["Lazer", "#3c8d2f"],
  "transport": ["Transportes", "#0f8a8a"],
  "food and drink": ["Comida e bebida", "#d9480f"],
  "shops": ["Lojas", "#a37b00"],
  "public parking": ["Estacionamento", "#5c6670"],
};
const TYPES = {
  attraction: "atração", museum: "museu", castle: "castelo ou palácio", memorial: "memorial", viewpoint: "miradouro",
  gallery: "galeria", church: "igreja", monument: "monumento", bus_stop: "paragem de autocarro", station: "estação",
  subway: "metro", restaurant: "restaurante", cafe: "café", bar: "bar", fast_food: "fast food", pub: "pub",
  ice_cream: "gelataria", convenience: "mercearia", supermarket: "supermercado", bakery: "padaria",
  parking: "estacionamento", park: "parque", beach: "praia",
};

let options;             // from /api/options
let bbox = "";           // "south,west,north,east" of the searched area, empty for everywhere
let searched = null;     // parameters of the results on the page (the form may already have changed)
let running = null;      // AbortController of the current search
let selected = null;     // id of the selected listing
let opening = null;      // AbortController of the listing being opened
let viewBefore = null;   // map view before a listing was opened, to go back to it
const cards = new Map(); // listing id -> {data, element, marker}

// An element with its children; text always goes in as text, never as HTML
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.flat().filter(c => c !== null && c !== undefined));
  return node;
}
const marked = parts => parts.map(([text, hit]) => hit ? el("mark", {}, text) : text);
const euros = price => price == null ? "s/ preço" : `€${Math.round(price)}`;
const plural = (n, one, many) => `${n.toLocaleString("pt-PT")} ${n === 1 ? one : many}`;

async function api(path, params, signal) {
  const response = await fetch(`/api/${path}?${params}`, {signal});
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || "O servidor não conseguiu responder.");
  return body;
}

// --- Map ---

const map = L.map("map", {zoomControl: false}).setView([40.15, -8.9], 8);
L.control.zoom({position: "topright"}).addTo(map);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).addTo(map);
const canvas = L.canvas({padding: 0.3});
const dots = L.layerGroup().addTo(map);   // results after the cards
const pins = L.layerGroup().addTo(map);   // results with a card
const around = L.layerGroup().addTo(map); // circle and POIs of the selected listing
const legend = L.control({position: "bottomleft"});
legend.onAdd = () => el("div", {className: "legend", hidden: true});
legend.addTo(map);

const swatch = color => {
  const dot = el("span", {className: "dot"});
  dot.style.background = color;
  return dot;
};

function drawLegend(pois) {
  const box = legend.getContainer();
  const row = (symbol, text) => el("div", {}, symbol, text);
  box.hidden = !cards.size;
  box.replaceChildren();
  if (pois) {
    const present = Object.entries(CATEGORIES).filter(([c]) => pois.some(p => p.category === c));
    box.append(row(el("span", {className: "dot ring"}), "500 m à volta do alojamento"),
               ...present.map(([, [label, color]]) => row(swatch(color), label)));
  } else {
    box.append(row(swatch("#1d4b9e"), `Os ${options.cards} primeiros, com preço por noite`),
               row(swatch("#7f97c4"), "Resultados seguintes"));
  }
  box.append(el("p", {}, "O Airbnb só dá posições aproximadas: as distâncias podem falhar por uns 150 m."));
}

function drawPin(data) {
  const marker = L.marker([data.lat, data.lon], {
    icon: L.divIcon({className: "pin", html: el("span", {}, euros(data.price))}),
    zIndexOffset: 1000 - data.rank * 10, alt: `${data.rank}. ${data.name}`, riseOnHover: true,
  }).addTo(pins);
  marker.on("mouseover", () => highlight(data.id, true));
  marker.on("mouseout", () => highlight(data.id, false));
  marker.on("click", () => {
    if (selected !== data.id) select(data.id, data.rank);
    cards.get(data.id).element.scrollIntoView({block: "nearest"});
  });
  return marker;
}

function drawDots(points) {
  for (const [id, lat, lon, price, rank] of points) {
    L.circleMarker([lat, lon], {renderer: canvas, radius: 4, weight: 1, color: "#fff", fillColor: "#5f7fb8",
                                fillOpacity: .75})
      .bindTooltip(`${rank}.º · ${euros(price)}`)
      .on("click", () => select(id, rank))
      .addTo(dots);
  }
}

function highlight(id, on) {
  const {element, marker} = cards.get(id);
  element.classList.toggle("hot", on);
  marker.getElement()?.classList.toggle("hot", on);
  marker.setZIndexOffset(on || selected === id ? 5000 : 1000 - cards.get(id).data.rank * 10);
}

// --- Cards ---

const poiType = poi => TYPES[poi.type] || poi.type;

function reviewLine(review) {
  const [year, month] = review.date.split("-");
  const score = review.score.toLocaleString("pt-PT", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  return el("p", {className: "quote"}, "“", marked(review.text), "” ",
            el("span", {className: "source"}, `Review de ${month}/${year}${review.translated ? ", traduzida" : ""} · `,
               el("span", {className: "score", title: "Pontuação desta review para a pesquisa, no Solr"},
                  `pontuação ${score}`)));
}

function drawCard(data) {
  const photo = el("div", {className: "photo"});
  if (data.photo) {
    const image = el("img", {src: data.photo, alt: "", loading: "lazy", referrerPolicy: "no-referrer"});
    image.onerror = () => image.remove(); // leaves the pattern of .photo
    photo.append(image);
  }
  photo.append(el("span", {className: "rank"}, data.rank));
  const meta = [data.area && data.city && data.area !== data.city ? `${data.area}, ${data.city}` : data.area || data.city,
                data.guests && plural(data.guests, "pessoa", "pessoas"),
                data.review_count ? `★\u00a0${data.rating?.toFixed(2) ?? "–"} (${plural(data.review_count, "review", "reviews")})`
                                  : "sem reviews"];
  const body = el("div", {className: "body"},
    el("div", {className: "head"},
      el("button", {type: "button", className: "title", ariaExpanded: "false"}, data.name || "Sem título"),
      el("span", {className: "price"}, euros(data.price), el("small", {}, " /noite"))),
    el("div", {className: "meta"}, meta.filter(Boolean).join(" · ")),
    el("div", {className: "delta", hidden: true}),
    data.reviews.length ? reviewLine(data.reviews[0])
      : data.description.length ? el("p", {className: "quote"}, marked(data.description), " ",
                                     el("span", {className: "source"}, "Descrição")) : null,
    data.location?.length ? data.location.map(p => el("p", {className: "near"}, el("b", {}, p.name),
                                                       ` (${p.concept}) a ${p.distance} m`))
      : data.poi ? el("p", {className: "near"}, el("b", {}, data.poi.name), ` (${poiType(data.poi)}) a ${data.poi.distance} m`)
      : null,
    data.signals.length ? signalLine(data.signals) : null);
  const element = el("li", {className: "card"}, photo, body);
  element.addEventListener("mouseenter", () => highlight(data.id, true));
  element.addEventListener("mouseleave", () => highlight(data.id, false));
  element.addEventListener("click", event => {
    if (event.target.closest(".details") || getSelection().toString()) return;
    if (selected === data.id) close(); else select(data.id, data.rank);
  });
  return element;
}

// Aspect signal of the listing for each aspect that the query asks for: share of reviews that praise it minus share
// that complain, smoothed, from -1 to 1 (0 without reviews)
const signed = value => (value > 0 ? "+" : value < 0 ? "−" : "") +
  Math.abs(value).toLocaleString("pt-PT", {minimumFractionDigits: 2, maximumFractionDigits: 2});
function signalLine(signals) {
  return el("p", {className: "signal", title: "Reviews que elogiam o aspeto menos as que se queixam, suavizado; de −1 a 1"},
            signals.flatMap(({aspect, value}, i) => [i ? " · " : "", `Reviews sobre ${aspect}: `,
              el("b", {className: value > 0 ? "up" : value < 0 ? "down" : ""}, signed(value))]));
}

// Change of each card against the baseline: the same query and filters in both systems
function drawDeltas(ranks) {
  for (const [id, rank] of Object.entries(ranks)) {
    const card = cards.get(id);
    if (!card) continue;
    const node = card.element.querySelector(".delta");
    const change = rank === null ? null : rank - card.data.rank;
    const base = systemName(options.baseline, true);
    node.textContent = change === null ? `Fora do top ${options.depth} do ${base}`
      : change === 0 ? `Mesmo lugar que no ${base}`
      : `${change > 0 ? "▲" : "▼"} ${plural(Math.abs(change), "lugar", "lugares")} vs. ${base}`;
    node.classList.add(change > 0 ? "up" : change < 0 ? "down" : "same");
    node.hidden = false;
  }
}

// --- Selected listing: 500 m circle, POIs on the map and more evidence in the card ---

function unselect() {
  opening?.abort();
  around.clearLayers();
  dots.addTo(map);
  const id = selected;
  selected = null;
  map.closePopup();
  const card = cards.get(id);
  if (card) {
    card.element.classList.remove("selected");
    card.element.querySelector(".title").ariaExpanded = "false";
    card.element.querySelector(".details")?.remove();
    card.marker.getElement()?.classList.remove("selected");
  }
  if (card) highlight(id, false);
  drawLegend();
}

// Closes the selected listing and goes back to the view of the results
function close() {
  const view = viewBefore;
  unselect();
  viewBefore = null;
  if (view) moveMap(() => map.setView(view.center, view.zoom));
}

async function select(id, rank) {
  viewBefore ??= {center: map.getCenter(), zoom: map.getZoom()};
  unselect();
  selected = id;
  opening = new AbortController();
  const {signal} = opening;
  const card = cards.get(id);
  if (card) {
    card.element.classList.add("selected");
    card.element.querySelector(".title").ariaExpanded = "true";
    card.marker.getElement()?.classList.add("selected");
    card.marker.setZIndexOffset(5000);
  }
  let answer;
  try {
    answer = await api(`listing/${encodeURIComponent(id)}`, `${searched}&rank=${rank}`, signal);
  } catch (error) {
    if (error.name !== "AbortError") showStatus(error.message, true);
    return;
  }
  if (signal.aborted) return;
  const {listing, pois} = answer;
  dots.remove(); // so only the POIs are small dots
  const center = [listing.lat, listing.lon];
  const circle = L.circle(center, {radius: 500, color: "#f2b632", weight: 3, fillOpacity: .06, interactive: false})
    .addTo(around);
  // Farthest first, so the nearest POIs stay on top
  for (const poi of pois.filter(p => p.lat !== null).reverse()) {
    L.circleMarker([poi.lat, poi.lon], {radius: 6, weight: 1.5, color: "#fff", fillOpacity: 1,
                                        fillColor: CATEGORIES[poi.category]?.[1] || "#333"})
      .bindTooltip(el("span", {}, `${poi.name} (${poiType(poi)}), ${poi.distance} m`)).addTo(around);
  }
  drawLegend(pois);
  moveMap(() => map.fitBounds(circle.getBounds(), {padding: [20, 20]}));
  if (card) {
    card.element.append(drawDetails(listing, pois, signal));
    card.element.scrollIntoView({block: "nearest"});
  } else { // a small dot has no card
    L.circleMarker(center, {radius: 7, color: "#16233b", weight: 2, fillColor: "#f2b632", fillOpacity: 1}).addTo(around);
    const popup = L.popup({maxWidth: 300, offset: [0, -4], autoPan: false}).setLatLng(center).setContent(
      el("div", {className: "popup"}, el("b", {}, `${rank}. ${listing.name}`),
         `${euros(listing.price)} /noite · ${listing.area || listing.city}`,
         listing.reviews.length ? reviewLine(listing.reviews[0]) : el("p", {}, marked(listing.description)),
         airbnbLink(listing))).openOn(map);
    popup.on("remove", () => { if (selected === id) close(); });
  }
}

const airbnbLink = listing => listing.url
  ? el("a", {href: listing.url, target: "_blank", rel: "noopener noreferrer"}, "Ver no Airbnb") : null;

// The first review is already in the card; the button asks the server for the next ones, 20 at a time
function moreReviews(listing, list, signal) {
  let shown = listing.reviews.length;
  const button = el("button", {type: "button", className: "chip more"}, "Mostrar mais");
  button.hidden = shown >= listing.matching_reviews;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const answer = await api(`listing/${encodeURIComponent(listing.id)}/reviews`, `${searched}&start=${shown}`, signal);
      list.append(...answer.reviews.map(reviewLine));
      shown += answer.reviews.length;
      button.hidden = !answer.reviews.length || shown >= answer.found;
    } catch (error) {
      if (error.name !== "AbortError") showStatus(error.message, true);
    }
    button.disabled = false;
  });
  return button;
}

function drawDetails(listing, pois, signal) {
  const box = el("div", {className: "details"});
  const others = listing.reviews.slice(1);
  if (listing.reviews.length) {
    if (others.length) {
      const list = el("div", {}, others.map(reviewLine));
      box.append(el("h3", {}, `${plural(listing.matching_reviews, "review corresponde", "reviews correspondem")} à pesquisa`),
                 list, moreReviews(listing, list, signal));
    }
    if (listing.description.length) {
      box.append(el("h3", {}, "Descrição"), el("p", {className: "quote"}, marked(listing.description)));
    }
  }
  for (const [category, [label, color]] of Object.entries(CATEGORIES)) {
    const here = pois.filter(p => p.category === category).slice(0, 6);
    if (!here.length) continue;
    box.append(el("h3", {className: "category"}, swatch(color), label),
               el("ul", {className: "pois"}, here.map(p =>
                 el("li", {}, el("span", {}, p.name), el("span", {}, `${p.distance} m`)))));
  }
  if (!pois.length) box.append(el("p", {}, "Não há locais registados a menos de 500 m."));
  box.append(similarListings(listing, signal), el("p", {}, airbnbLink(listing)));
  return box;
}

// The nearest listings of the same city by the vector of the description (dense), asked after the details open
function similarListings(listing, signal) {
  const list = el("ul", {className: "similar"}, el("li", {className: "wait"}, "A procurar…"));
  api(`listing/${encodeURIComponent(listing.id)}/similar`, "", signal).then(answer => {
    list.replaceChildren(...answer.similar.map(s => el("li", {},
      s.url ? el("a", {href: s.url, target: "_blank", rel: "noopener noreferrer"}, s.name || "Sem título")
            : el("span", {}, s.name || "Sem título"),
      el("span", {}, [s.area, euros(s.price)].filter(Boolean).join(" · ")),
      el("span", {className: "score", title: "Cosseno entre os vetores das descrições"},
         `${Math.round(s.similarity * 100)}%`))));
    if (!answer.similar.length) list.replaceChildren(el("li", {}, "Nenhum."));
  }).catch(error => {
    if (error.name !== "AbortError") list.replaceChildren(el("li", {className: "wait"}, error.message));
  });
  return el("div", {}, el("h3", {title: "Pesquisa semântica a partir do vetor deste alojamento (nome, amenities e "
                                         + "descrição), sem usar a pesquisa"}, "Alojamentos semelhantes"), list);
}

// --- Search ---

// The label of a system; short leaves out the part in brackets ("setup 2 (M2)" -> "setup 2")
const systemName = (id, short) => {
  const label = options.systems.find(s => s.id === id)?.label || id;
  return short ? label.replace(/ \(.*\)$/, "") : label;
};

// Which aspect the query asks for and what the chosen system does with it
function aspectNote(answer, system) {
  if (!answer.aspects.length) {
    return answer.boosts ? ` A pesquisa não pede nenhum aspeto, por isso o ${systemName(system, true)} não usa os sinais.` : "";
  }
  const names = answer.aspects.join(" e ");
  return answer.boosts ? ` Aspeto pedido: ${names}; o score sobe até 50% com o sinal das reviews.`
    : ` Aspeto pedido: ${names} (este sistema não usa o sinal; o P4 aspetos usa).`;
}

// The place that P3 read from the query (final system): the concepts near the listing and the municipalities
function locationNote(answer) {
  const place = answer.location;
  if (!place) return "";
  const where = place.municipalities.length ? ` em ${place.municipalities.join(", ")}` : "";
  return ` Localização lida da pesquisa: ${place.concepts.join(" e ")} a menos de ${place.radius} m${where}.`;
}

function showStatus(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

// Moves the map without offering "search this area", which is for the moves of the user
let ownMove = false;
function moveMap(move) {
  ownMove = true;
  move();
  setTimeout(() => { ownMove = false; }, 600);
}
map.on("movestart", () => { if (!ownMove && searched) $("search-area").hidden = false; });

function formParams() {
  const params = new URLSearchParams();
  for (const [name, value] of new FormData(form)) if (value.trim()) params.set(name, value.trim());
  if (!params.has("near")) params.delete("distance");
  if (bbox) params.set("bbox", bbox);
  return params;
}

async function search({keepView = false} = {}) {
  const params = formParams();
  $("clear-area").hidden = !bbox;
  const hasPois = options.systems.find(s => s.id === $("system").value).pois;
  ["near-label", "distance-label"].forEach(id => $(id).classList.toggle("off", !hasPois));
  if (!params.has("q")) return showStatus("Escreve uma pesquisa ou escolhe um exemplo.");
  running?.abort();
  running = new AbortController();
  const {signal} = running;
  history.replaceState(null, "", `?${params}`);
  document.body.classList.add("loading");
  showStatus("A pesquisar…");
  try {
    const answer = await api("search", params, signal);
    searched = params.toString();
    unselect();
    viewBefore = null;
    [dots, pins].forEach(layer => layer.clearLayers());
    cards.clear();
    for (const data of answer.results) cards.set(data.id, {data, element: drawCard(data), marker: drawPin(data)});
    $("cards").replaceChildren(...[...cards.values()].map(c => c.element));
    document.querySelector(".results").scrollTop = 0;
    $("search-area").hidden = true;
    $("notice").hidden = !answer.near_ignored;
    $("notice").textContent = `O ${systemName(params.get("system"), true)} não tem os locais à volta, por isso ignora o `
      + `filtro “Perto de”. O ${systemName(options.baseline, true)}, com que é comparado, aplica-o.`;
    const system = params.get("system") || options.baseline;
    showStatus(answer.found ? `${plural(answer.found, "resultado", "resultados")} em `
      + `${answer.seconds.toLocaleString("pt-PT")} s com o ${systemName(system)}.` + locationNote(answer)
      + aspectNote(answer, system)
      : "Sem resultados. Tira um filtro ou usa outras palavras.");
    drawLegend();
    if (cards.size && !keepView) {
      moveMap(() => map.fitBounds(answer.results.map(r => [r.lat, r.lon]), {padding: [50, 50], maxZoom: 16}));
    }
    document.body.classList.remove("loading");
    if (!answer.found) return;
    const rest = await api("points", params, signal);
    drawDots(rest.points);
    if (rest.baseline_ranks) drawDeltas(rest.baseline_ranks);
  } catch (error) {
    if (error.name === "AbortError") return; // a newer search is running
    document.body.classList.remove("loading");
    showStatus(error.message, true);
  }
}

function fillForm(values) {
  for (const field of form.elements) {
    if (!field.name || field.name === "system" && !values.system) continue;
    field.value = values[field.name] ?? (field.name === "distance" ? 500 : "");
  }
}

async function start() {
  try {
    options = await api("options", "");
  } catch (error) {
    return showStatus(error.message, true);
  }
  const choose = (id, entries) => $(id).append(...entries.map(([value, text]) => new Option(text, value)));
  choose("system", options.systems.map(s => [s.id, systemName(s.id)]));
  options.systems.forEach((s, i) => { $("system").options[i].title = s.description; });
  choose("city", Object.entries(options.cities));
  choose("near", Object.entries(options.near));
  choose("distance", options.distances.map(d => [d, `${d} m`]));
  $("system").value = options.baseline;
  $("distance").value = 500;
  $("examples").append(...options.examples.map(example => {
    const button = el("button", {type: "button", className: "chip", title: example.q}, example.label);
    button.addEventListener("click", () => { bbox = ""; fillForm(example); search(); });
    return button;
  }));
  form.addEventListener("submit", event => { event.preventDefault(); search({keepView: !!bbox}); });
  // A filter or another system applies at once; the text waits for the button or Enter
  form.addEventListener("change", event => {
    if (event.target.id !== "q" && $("q").value.trim()) search({keepView: !!bbox});
  });
  $("search-area").addEventListener("click", () => {
    const b = map.getBounds();
    bbox = [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()].map(x => x.toFixed(5)).join(",");
    search({keepView: true});
  });
  $("clear-area").addEventListener("click", () => { bbox = ""; search(); });
  const url = new URLSearchParams(location.search);
  bbox = url.get("bbox") || "";
  if (url.has("q")) {
    fillForm(Object.fromEntries(url));
    if (bbox) {
      const [south, west, north, east] = bbox.split(",").map(Number);
      moveMap(() => map.fitBounds([[south, west], [north, east]]));
    }
    search({keepView: !!bbox});
  } else {
    showStatus("Escreve uma pesquisa ou escolhe um exemplo.");
    $("q").focus();
  }
}
start();
