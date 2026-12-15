// What the power flow card shows, from the states of HA: pure functions,
// tested with node --test (tests/frontend/).

// The entities of the owner's home; a card's `entities` overrides them
export const DEFAULTS = {
  mode: "sensor.zhyvlennia_rezhym",
  // The preferred input of the home's ATS: the home is on the grid while it is on
  grid_home_relay: "switch.rele_misto_kvartira",
  // The backup input of the ATS: always on, the home goes over when the grid goes
  inverter_home_relay: "switch.rele_invertor_dim",
  grid_inverter_relay: "switch.serverna_rele_invertor",
  grid_present: "binary_sensor.zhyvlennia_merezha_ye",
  home_power: "sensor.grid_main_load_em0_power",
  grid_power: "sensor.grid_main_load_em1_power",
  sun_power: "sensor.livoltek_pv_power",
  // kW, "+" is a discharge; it shows a flow only while the charge changes
  battery_flow: "sensor.zhyvlennia_batareia_potuzhnist_skhema",
  battery_charge: "sensor.zhyvlennia_zariad",
  battery_hours_left: "sensor.zhyvlennia_batareia_hodyn",
  battery_hours_to_full: "sensor.batareia_do_povnogo_zariadu",
};

// Below this power (kW) nothing flows
const THRESHOLD = 0.05;
// The inverter's exchange with the grid is a difference of two meter reports
// that come apart, and the idle inverter takes 40-50 W through its relay: below
// this (kW) the exchange does not flow, so the wire does not flicker
const EXCHANGE_THRESHOLD = 0.15;
const DASH = "—";

export const KEYS = {
  nodes: ["grid", "sun", "inv", "home", "bat"],
  wires: ["gridInv", "gridHome", "sun", "invHome", "invBat"],
};

const known = (stateObj) =>
  stateObj && !["unavailable", "unknown"].includes(stateObj.state) ? stateObj : null;

const onOff = (stateObj) => (known(stateObj) ? stateObj.state === "on" : null);

const number = (stateObj) => {
  const value = known(stateObj) ? Number(stateObj.state) : NaN;
  return Number.isFinite(value) ? value : null;
};

const kilowatts = (stateObj) => {
  const value = number(stateObj);
  return value !== null && stateObj.attributes.unit_of_measurement === "W" ? value / 1000 : value;
};

export function readings(states, entities) {
  const of = (key) => states[entities[key]];
  return {
    mode: known(of("mode"))?.state ?? null,
    gridHome: onOff(of("grid_home_relay")),
    inverterHome: onOff(of("inverter_home_relay")),
    gridInverter: onOff(of("grid_inverter_relay")),
    gridPresent: onOff(of("grid_present")),
    homeKw: kilowatts(of("home_power")),
    gridKw: kilowatts(of("grid_power")),
    sunKw: kilowatts(of("sun_power")),
    batteryKw: kilowatts(of("battery_flow")),
    charge: number(of("battery_charge")),
    hoursLeft: number(of("battery_hours_left")),
    hoursToFull: number(of("battery_hours_to_full")),
  };
}

// A power without its sign (the words tell the direction): by 10 W, in W below
// 1 kW, else in kW with one decimal; tenths from whole watts, no binary 1.1499…
export const power = (kilowatts) => {
  const watts = Math.round((Math.abs(kilowatts) * 1000) / 10) * 10;
  if (watts < 1000) return `${watts} Вт`;
  const tenths = Math.round(watts / 100);
  return `${Math.floor(tenths / 10)},${tenths % 10} кВт`;
};

const decimal = (value, step) =>
  String(Number((Math.round(Math.abs(value) / step) * step).toFixed(1))).replace(".", ",");

export const hours = (value) => `≈${decimal(value, 0.5)} год`;

const flows = (kilowatts, threshold = THRESHOLD) =>
  kilowatts !== null && Math.abs(kilowatts) > threshold;

// The faster the more power, as in the mockup; in 0.05 s steps, so small
// changes of the power do not restart the animation
const speed = (kilowatts) => Math.round(Math.max(0.35, 1.6 - Math.abs(kilowatts) * 0.35) * 20) / 20;

const wire = (status, kilowatts = null, reverse = false) => ({
  status,
  speed: status === "flow" ? speed(kilowatts ?? 0) : null,
  reverse,
});

export function flowModel(r) {
  const noGrid = r.gridPresent === false;
  // The ATS keeps the home on the grid while the grid's relay is on. Without
  // the grid the inverter feeds the home, whatever the relays show; an unknown
  // grid relay tells nothing, the inverter's relay does not stand in for it
  const homeFromGrid = r.gridHome === true && !noGrid;
  const homeFromInv = noGrid || (r.gridHome === false && r.inverterHome === true);
  const gridToInv = r.gridInverter === true && !noGrid;
  // What the home takes from the grid straight: unknown with an unknown relay
  let homeGridKw = null;
  if (homeFromGrid) homeGridKw = r.homeKw;
  else if (r.gridHome === false) homeGridKw = 0;
  // The inverter's exchange with the grid: "+" it takes, "−" it gives the sun
  const exchangeKw = r.gridKw === null || homeGridKw === null ? null : r.gridKw - homeGridKw;
  const exchanging = gridToInv && flows(exchangeKw, EXCHANGE_THRESHOLD);
  const giving = exchanging && exchangeKw < 0;

  // The sensor sees a discharge only once the charge falls; with no grid
  // behind the inverter feeding the home, the battery covers what the sun lacks.
  // Without the grid the cloud's sun often goes too: unknown counts as none
  let batKw = r.batteryKw;
  const lacking = r.homeKw === null ? null : r.homeKw - (r.sunKw ?? 0);
  // A charge only from the sensor
  if (homeFromInv && (noGrid || r.gridInverter === false) && lacking > THRESHOLD) {
    batKw = Math.max(r.batteryKw ?? 0, lacking);
  }
  const discharging = flows(batKw) && batKw > 0;
  const charging = flows(batKw) && batKw < 0;
  const sunFlows = r.sunKw > THRESHOLD;

  const wires = {
    gridInv: wire(exchanging ? "flow" : gridToInv ? "idle" : "off", exchangeKw, giving),
    gridHome: wire(homeFromGrid ? "flow" : "off", r.homeKw),
    sun: wire(sunFlows ? "flow" : "idle", r.sunKw),
    invHome: wire(homeFromInv ? "flow" : "off", r.homeKw),
    invBat: wire(flows(batKw) ? "flow" : "idle", batKw, discharging),
  };

  let gridLines = [DASH];
  if (noGrid) gridLines = ["немає"];
  else if (r.gridPresent && r.gridKw < -THRESHOLD) gridLines = [`віддає ${power(r.gridKw)}`];
  else if (r.gridPresent) gridLines = [flows(r.gridKw) ? power(r.gridKw) : "є"];

  let sunLines = [DASH];
  if (r.sunKw !== null) sunLines = [sunFlows ? power(r.sunKw) : "немає"];

  let invLines = [DASH];
  if (homeFromInv) invLines = ["живить дім"];
  else if (homeFromGrid) invLines = ["у резерві", ...(giving ? [`віддає ${power(exchangeKw)}`] : [])];

  const charge = r.charge === null ? DASH : `${Math.round(r.charge)} %`;
  // The sensor's own power, only while it shows the flow the wire does: the
  // card's estimate of a discharge has no number
  const sensorPower = flows(r.batteryKw) && (r.batteryKw > 0) === discharging ? ` ${power(r.batteryKw)}` : "";
  const batLines = [charge + (discharging ? ` · віддає${sensorPower}` : charging ? ` · заряд${sensorPower}` : "")];
  if (discharging && r.hoursLeft !== null) batLines.push(`вистачить ${hours(r.hoursLeft)}`);
  if (charging && r.hoursToFull !== null) batLines.push(`до повного ${hours(r.hoursToFull)}`);

  return {
    title: (r.mode ?? DASH) + (noGrid ? " · світла немає" : ""),
    nodes: {
      grid: { lines: gridLines, dim: noGrid },
      sun: { lines: sunLines, dim: sunLines[0] === "немає" },
      inv: { lines: invLines, dim: false },
      home: { lines: [r.homeKw === null ? DASH : power(r.homeKw)], dim: false },
      bat: { lines: batLines, dim: false },
    },
    wires,
  };
}

// The hint by the title: a card's own text for its tap, nothing without a tap
export const tapHint = ({ navigation_path, navigation_hint }) =>
  navigation_path ? (navigation_hint ?? "дотик — детальніше") : "";

// The wide scheme's values (14 of 900 units) are 11 px from a card this wide
const WIDE_FROM_PX = 760;

// The layout for a card's width; null while it is hidden (no width)
export const layoutFor = (width) => (width ? (width < WIDE_FROM_PX ? "narrow" : "wide") : null);

// The scheme of the mockup, and a narrower one for a phone whose captions sit
// above and below the circles: node centres, the viewBox, where each caption goes
const LAYOUTS = {
  wide: {
    viewBox: [900, 370],
    centres: { grid: [230, 70], sun: [670, 70], inv: [450, 190], home: [230, 310], bat: [670, 310] },
    // Beside the circle, away from the wires: the left column to the left
    captions: { grid: "left", sun: "right", inv: "right", home: "left", bat: "right" },
    lineHeight: 19,
  },
  narrow: {
    viewBox: [600, 550],
    centres: { grid: [130, 100], sun: [470, 100], inv: [300, 250], home: [130, 400], bat: [470, 400] },
    captions: { grid: "above", sun: "above", inv: "right", home: "below", bat: "below" },
    lineHeight: 26,
  },
};
const RADIUS = 34;
const ICONS = {
  grid: "mdi:transmission-tower",
  sun: "mdi:solar-panel",
  inv: "mdi:sine-wave",
  home: "mdi:home",
  bat: "mdi:battery-high",
};
const NAMES = { grid: "Мережа", sun: "Сонце", inv: "Інвертор", home: "Дім", bat: "Батарея" };
// Value lines under a name: the battery needs two
const LINES = 2;

function paths({ centres }) {
  const [g, s, i, h, b] = KEYS.nodes.map((key) => centres[key]);
  const r = RADIUS;
  return {
    gridInv: `M ${g[0] + r} ${g[1]} L ${i[0] - 20} ${g[1]} Q ${i[0]} ${g[1]} ${i[0]} ${i[1] - r}`,
    gridHome: `M ${g[0]} ${g[1] + r} L ${h[0]} ${h[1] - r}`,
    sun: `M ${s[0] - r} ${s[1]} L ${i[0] + 20} ${s[1]} Q ${i[0]} ${s[1]} ${i[0]} ${i[1] - r}`,
    invHome: `M ${i[0]} ${i[1] + r} Q ${i[0]} ${h[1]} ${i[0] - 20} ${h[1]} L ${h[0] + r} ${h[1]}`,
    invBat: `M ${i[0]} ${i[1] + r} Q ${i[0]} ${b[1]} ${i[0] + 20} ${b[1]} L ${b[0] - r} ${b[1]}`,
  };
}

// Where a node's caption starts (x, the label's baseline) and how it is anchored
function caption(layout, key) {
  const [x, y] = layout.centres[key];
  const step = layout.lineHeight;
  switch (layout.captions[key]) {
    case "left":
      return { x: x - 48, y: y - 2, anchor: "end" };
    case "right":
      return { x: x + 48, y: y - 2, anchor: "start" };
    // A name and one value above the circle: the top nodes have one value line
    case "above":
      return { x, y: y - RADIUS - 14 - step, anchor: "middle" };
    default:
      return { x, y: y + RADIUS + step + 4, anchor: "middle" };
  }
}

function node(layout, key) {
  const [x, y] = layout.centres[key];
  const { x: tx, y: ty, anchor } = caption(layout, key);
  const text = (cls, id, n, content = "") =>
    `<text class="${cls}" id="${id}" x="${tx}" y="${ty + n * layout.lineHeight}" text-anchor="${anchor}">${content}</text>`;
  const lines = Array.from({ length: LINES }, (_, n) => text("node-value", `node-${key}-line-${n}`, n + 1)).join("");
  return `<g class="node" id="node-${key}">
    <circle cx="${x}" cy="${y}" r="${RADIUS}"/>
    <foreignObject x="${x - 20}" y="${y - 20}" width="40" height="40"><ha-icon icon="${ICONS[key]}"></ha-icon></foreignObject>
    ${text("node-label", `node-${key}-label`, 0, NAMES[key])}${lines}
  </g>`;
}

export function skeleton(name) {
  const layout = LAYOUTS[name];
  const d = paths(layout);
  const wires = KEYS.wires
    .map(
      (key) => `<path class="wire" id="wire-${key}" d="${d[key]}"/>
    <path class="dots${key === "sun" ? " sun" : ""}" id="dots-${key}" d="${d[key]}"/>`,
    )
    .join("");
  const [width, height] = layout.viewBox;
  return `<svg class="${name}" viewBox="0 0 ${width} ${height}" xmlns="http://www.w3.org/2000/svg">${wires}${KEYS.nodes
    .map((key) => node(layout, key))
    .join("")}</svg>`;
}
