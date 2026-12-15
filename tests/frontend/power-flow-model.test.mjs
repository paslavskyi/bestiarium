// The flow model of the power flow card: the brief's acceptance criteria.

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  DEFAULTS,
  flowModel,
  hours,
  layoutFor,
  power,
  readings,
  skeleton,
  tapHint,
} from "../../custom_components/bestiarium_mode/frontend/power-flow-model.js";

// A calm home: the three relays on, the grid there, nothing flowing
const CALM = {
  mode: "Звичайний",
  gridHome: true,
  inverterHome: true,
  gridInverter: true,
  gridPresent: true,
  homeKw: 0,
  gridKw: 0,
  sunKw: 0,
  batteryKw: 0,
  charge: 91,
  hoursLeft: null,
  hoursToFull: null,
};

const model = (overrides) => flowModel({ ...CALM, ...overrides });

// What HA would hold for the calm home, by the default entities
const CALM_STATES = {
  [DEFAULTS.mode]: { state: "Звичайний", attributes: {} },
  [DEFAULTS.grid_home_relay]: { state: "on", attributes: {} },
  [DEFAULTS.inverter_home_relay]: { state: "on", attributes: {} },
  [DEFAULTS.grid_inverter_relay]: { state: "on", attributes: {} },
  [DEFAULTS.grid_present]: { state: "on", attributes: {} },
  [DEFAULTS.home_power]: { state: "1200", attributes: { unit_of_measurement: "W" } },
  [DEFAULTS.grid_power]: { state: "1500", attributes: { unit_of_measurement: "W" } },
  [DEFAULTS.sun_power]: { state: "1.8", attributes: { unit_of_measurement: "kW" } },
  [DEFAULTS.battery_flow]: { state: "0", attributes: { unit_of_measurement: "kW" } },
  [DEFAULTS.battery_charge]: { state: "91", attributes: { unit_of_measurement: "%" } },
  [DEFAULTS.battery_hours_left]: { state: "7.5", attributes: { unit_of_measurement: "h" } },
  [DEFAULTS.battery_hours_to_full]: { state: "unknown", attributes: {} },
};

// The home's two Shelly Pro EM channels in W, the rest as the calm home
const metered = (homeW, gridW, overrides = {}) =>
  flowModel(
    readings(
      {
        ...CALM_STATES,
        [DEFAULTS.home_power]: { state: String(homeW), attributes: { unit_of_measurement: "W" } },
        [DEFAULTS.grid_power]: { state: String(gridW), attributes: { unit_of_measurement: "W" } },
        ...overrides,
      },
      DEFAULTS,
    ),
  );

const off = { state: "off", attributes: {} };

test("DEV-018 criterion 1: the home on the grid, the inverter gives the sun to the grid", () => {
  const m = metered(2700, 1300);
  assert.equal(m.wires.gridHome.status, "flow");
  assert.equal(m.wires.invHome.status, "off");
  assert.equal(m.wires.gridInv.status, "flow");
  assert.equal(m.wires.gridInv.reverse, true);
  assert.deepEqual(m.nodes.inv.lines, ["у резерві", "віддає 1,4 кВт"]);
  assert.deepEqual(m.nodes.grid.lines, ["1,3 кВт"]);
  assert.equal(m.title, "Звичайний");
});

test("DEV-018 criterion 2: a negative grid reading is a feed into the grid", () => {
  const m = metered(1100, -200);
  assert.deepEqual(m.nodes.grid.lines, ["віддає 200 Вт"]);
  assert.deepEqual(m.nodes.inv.lines, ["у резерві", "віддає 1,3 кВт"]);
  assert.equal(m.wires.gridInv.status, "flow");
  assert.equal(m.wires.gridInv.reverse, true);
});

test("DEV-018 criterion 3: the grid beyond the home charges through the inverter", () => {
  const m = metered(1400, 4600);
  assert.equal(m.wires.gridInv.status, "flow");
  assert.equal(m.wires.gridInv.reverse, false);
  assert.equal(m.wires.gridInv.speed, model({ gridHome: false, gridKw: 3.2 }).wires.gridInv.speed);
  assert.equal(m.wires.gridHome.status, "flow");
  assert.deepEqual(m.nodes.inv.lines, ["у резерві"]);
  assert.deepEqual(m.nodes.grid.lines, ["4,6 кВт"]);
});

test("DEV-018 criterion 4: powerful cuts the inverter off the grid, the home on the grid", () => {
  // The grid below the home: no feed shown, the inverter is off the grid
  const m = model({ mode: "Потужний", gridInverter: false, homeKw: 2.7, gridKw: 1.3 });
  assert.equal(m.wires.gridInv.status, "off");
  assert.equal(m.wires.gridHome.status, "flow");
  assert.equal(m.wires.invHome.status, "off");
  assert.deepEqual(m.nodes.inv.lines, ["у резерві"]);
});

test("DEV-018 criterion 5: self-sufficiency feeds the home from the inverter", () => {
  const m = model({
    mode: "Самозабезпечення",
    gridHome: false,
    gridInverter: false,
    homeKw: 1.2,
    gridKw: 0,
  });
  assert.equal(m.wires.invHome.status, "flow");
  assert.equal(m.wires.gridHome.status, "off");
  assert.equal(m.wires.gridInv.status, "off");
  assert.deepEqual(m.nodes.inv.lines, ["живить дім"]);
  // No grid behind the inverter: the battery covers the home (DEV-014-03, 1)
  assert.equal(m.wires.invBat.status, "flow");
  assert.equal(m.wires.invBat.reverse, true);
});

test("DEV-018 criterion 6: without the grid the home is on the inverter, its relay on or unknown", () => {
  for (const gridHome of ["on", "unavailable"]) {
    const m = metered(1200, 0, {
      [DEFAULTS.grid_present]: off,
      [DEFAULTS.grid_home_relay]: { state: gridHome, attributes: {} },
    });
    assert.equal(m.wires.invHome.status, "flow", gridHome);
    assert.equal(m.wires.gridHome.status, "off", gridHome);
    assert.equal(m.wires.gridInv.status, "off", gridHome);
    assert.deepEqual(m.nodes.grid, { lines: ["немає"], dim: true });
    assert.deepEqual(m.nodes.inv.lines, ["живить дім"]);
  }
});

test("DEV-018 criterion 7: an unknown grid relay tells nothing of the home's source", () => {
  const { [DEFAULTS.grid_home_relay]: _, ...missing } = CALM_STATES;
  for (const states of [
    { ...CALM_STATES, [DEFAULTS.grid_home_relay]: { state: "unavailable", attributes: {} } },
    { ...CALM_STATES, [DEFAULTS.grid_home_relay]: { state: "unknown", attributes: {} } },
    missing,
  ]) {
    // The inverter's relay on does not stand in for it
    const m = flowModel(readings(states, DEFAULTS));
    assert.equal(m.wires.gridHome.status, "off");
    assert.equal(m.wires.invHome.status, "off");
    assert.deepEqual(m.nodes.inv.lines, ["—"]);
    // The inverter on the grid by its own relay, its exchange unknown
    assert.equal(m.wires.gridInv.status, "idle");
    assert.deepEqual(m.nodes.grid.lines, ["1,5 кВт"]);
  }
});

test("DEV-018 criterion 8: the grid relay switches the home between the grid and the inverter", () => {
  const cut = metered(500, 0, {
    [DEFAULTS.grid_home_relay]: off,
    [DEFAULTS.grid_inverter_relay]: off,
  });
  assert.equal(cut.wires.invHome.status, "flow");
  assert.equal(cut.wires.gridHome.status, "off");
  const back = metered(500, 500);
  assert.equal(back.wires.gridHome.status, "flow");
  assert.equal(back.wires.invHome.status, "off");
});

test("both home relays off with the grid there: no home wire, no inverter text", () => {
  const m = model({ gridHome: false, inverterHome: false, homeKw: 0, gridKw: 1.5 });
  assert.equal(m.wires.gridHome.status, "off");
  assert.equal(m.wires.invHome.status, "off");
  assert.deepEqual(m.nodes.inv.lines, ["—"]);
  // The home takes nothing from the grid: all of it goes to the inverter
  assert.equal(m.wires.gridInv.status, "flow");
  assert.equal(m.wires.gridInv.reverse, false);
});

test("the idle inverter's draw and the meters' jitter are no exchange", () => {
  // The idle inverter takes 40-50 W, the two meters report apart: no flicker
  for (const exchange of [0.03, 0.05, 0.07, 0.1, -0.1]) {
    const m = model({ homeKw: 1.2, gridKw: 1.2 + exchange });
    assert.equal(m.wires.gridInv.status, "idle", exchange);
    assert.deepEqual(m.nodes.inv.lines, ["у резерві"], exchange);
  }
  const taking = model({ homeKw: 1.2, gridKw: 1.4 });
  assert.equal(taking.wires.gridInv.status, "flow");
  assert.equal(taking.wires.gridInv.reverse, false);
  assert.deepEqual(taking.nodes.inv.lines, ["у резерві"]);
  const giving = model({ homeKw: 1.2, gridKw: 1.0 });
  assert.equal(giving.wires.gridInv.status, "flow");
  assert.equal(giving.wires.gridInv.reverse, true);
  assert.deepEqual(giving.nodes.inv.lines, ["у резерві", "віддає 200 Вт"]);
});

test("the grid node keeps the meter's threshold: a feed into the grid is a fact", () => {
  assert.deepEqual(model({ homeKw: 1.2, gridKw: -0.1 }).nodes.grid.lines, ["віддає 100 Вт"]);
  assert.deepEqual(model({ homeKw: 1.2, gridKw: 0.1 }).nodes.grid.lines, ["100 Вт"]);
  for (const gridKw of [0.04, -0.04]) {
    assert.deepEqual(model({ homeKw: 1.2, gridKw }).nodes.grid.lines, ["є"], gridKw);
  }
});

test("an unknown home on the grid leaves the exchange unknown", () => {
  const m = model({ homeKw: null, gridKw: -0.5 });
  assert.equal(m.wires.gridInv.status, "idle");
  assert.deepEqual(m.nodes.inv.lines, ["у резерві"]);
  assert.deepEqual(m.nodes.grid.lines, ["віддає 500 Вт"]);
});

test("the grid relay is a default the card can override", () => {
  assert.equal(DEFAULTS.grid_home_relay, "switch.rele_misto_kvartira");
  const entities = { ...DEFAULTS, grid_home_relay: "switch.other_relay" };
  const states = { ...CALM_STATES, "switch.other_relay": off };
  assert.equal(readings(states, entities).gridHome, false);
  assert.equal(readings(CALM_STATES, DEFAULTS).gridHome, true);
});

test("criterion 3: powerful with solar charging", () => {
  const m = model({
    gridInverter: false,
    homeKw: 1.2,
    gridKw: 1.2,
    sunKw: 1.8,
    batteryKw: -0.6,
    hoursToFull: 1.5,
  });
  assert.equal(m.wires.gridHome.status, "flow");
  assert.equal(m.wires.gridInv.status, "off");
  assert.equal(m.wires.sun.status, "flow");
  assert.equal(m.wires.invBat.status, "flow");
  assert.equal(m.wires.invBat.reverse, false);
  assert.deepEqual(m.nodes.bat.lines, ["91 % · заряд 600 Вт", "до повного ≈1,5 год"]);
});

test("criterion 4: self-sufficiency without sun discharges the battery into the home", () => {
  const m = model({
    gridHome: false,
    gridInverter: false,
    homeKw: 0.9,
    batteryKw: 0.9,
    hoursLeft: 7.5,
  });
  assert.equal(m.wires.invBat.status, "flow");
  assert.equal(m.wires.invBat.reverse, true);
  assert.equal(m.wires.invHome.status, "flow");
  assert.deepEqual(m.nodes.bat.lines, ["91 % · віддає 900 Вт", "вистачить ≈7,5 год"]);
});

test("criterion 4: without a grid behind the inverter the battery discharges before its sensor sees it", () => {
  const selfSufficient = model({ gridHome: false, gridInverter: false, homeKw: 1.2 });
  assert.equal(selfSufficient.wires.invBat.status, "flow");
  assert.equal(selfSufficient.wires.invBat.reverse, true);
  assert.equal(selfSufficient.nodes.bat.lines[0], "91 % · віддає");
  // The home on the grid, or the grid behind the inverter: no exception
  assert.equal(model({ homeKw: 1.2 }).wires.invBat.status, "idle");
  assert.equal(model({ gridInverter: false, homeKw: 1.2 }).wires.invBat.status, "idle");
  assert.equal(model({ gridHome: false, homeKw: 1.2 }).wires.invBat.status, "idle");
  for (const gridHome of [true, false, null]) {
    for (const gridInverter of [true, false]) {
      const outage = model({ gridPresent: false, gridHome, gridInverter, homeKw: 1.2 });
      assert.equal(outage.wires.invBat.status, "flow");
      assert.equal(outage.wires.invBat.reverse, true);
    }
  }
  // A charge only from the sensor: the sun's surplus may meet a full battery
  assert.equal(
    model({ gridHome: false, gridInverter: false, homeKw: 1.2, sunKw: 1.8 }).wires.invBat.status,
    "idle",
  );
});

test("the battery exception never overrides a charge the sensor sees", () => {
  const m = model({
    gridHome: false,
    gridInverter: false,
    homeKw: 1.0,
    sunKw: 1.05,
    batteryKw: -0.4,
    hoursToFull: 2,
  });
  assert.equal(m.wires.invBat.status, "flow");
  assert.equal(m.wires.invBat.reverse, false);
  assert.equal(m.wires.invBat.speed, model({ batteryKw: -0.4 }).wires.invBat.speed);
  assert.deepEqual(m.nodes.bat.lines, ["91 % · заряд 400 Вт", "до повного ≈2 год"]);
});

test("the scheme is narrow while the wide captions would be under 11 px", () => {
  assert.equal(layoutFor(375), "narrow");
  assert.equal(layoutFor(700), "narrow");
  assert.equal(layoutFor(800), "wide");
  // Hidden: no width to choose by
  assert.equal(layoutFor(0), null);
});

test("without the grid an unknown sun counts as none: the battery gives", () => {
  // No light, often no internet: the cloud's sun and battery flow go unavailable
  const states = {
    ...CALM_STATES,
    [DEFAULTS.mode]: { state: "Самозабезпечення", attributes: {} },
    [DEFAULTS.grid_home_relay]: { state: "off", attributes: {} },
    [DEFAULTS.grid_inverter_relay]: { state: "off", attributes: {} },
    [DEFAULTS.grid_present]: { state: "off", attributes: {} },
    [DEFAULTS.sun_power]: { state: "unavailable", attributes: {} },
    [DEFAULTS.battery_flow]: { state: "unavailable", attributes: {} },
  };
  const m = flowModel(readings(states, DEFAULTS));
  assert.equal(m.wires.invBat.status, "flow");
  assert.equal(m.wires.invBat.reverse, true);
  assert.equal(m.nodes.bat.lines[0], "91 % · віддає");
  // The grid back and the home on it: no exception
  const backed = flowModel(
    readings(
      {
        ...states,
        [DEFAULTS.grid_home_relay]: { state: "on", attributes: {} },
        [DEFAULTS.grid_inverter_relay]: { state: "on", attributes: {} },
        [DEFAULTS.grid_present]: { state: "on", attributes: {} },
      },
      DEFAULTS,
    ),
  );
  assert.equal(backed.wires.invBat.status, "idle");
  // An unknown home: no exception
  assert.equal(model({ gridPresent: false, homeKw: null, sunKw: null }).wires.invBat.status, "idle");
});

test("criterion 5: no grid feeds the home from the inverter whatever the relays", () => {
  const m = model({ mode: "Потужний", gridPresent: false, inverterHome: false, homeKw: 1.2 });
  assert.equal(m.wires.invHome.status, "flow");
  assert.equal(m.wires.gridHome.status, "off");
  assert.equal(m.wires.gridInv.status, "off");
  assert.deepEqual(m.nodes.grid, { lines: ["немає"], dim: true });
  assert.equal(m.title, "Потужний · світла немає");
});

test("criterion 6: a zero battery flow is an idle wire", () => {
  const m = model({ homeKw: 1.2, sunKw: 1.8 });
  assert.equal(m.wires.invBat.status, "idle");
  assert.deepEqual(m.nodes.bat.lines, ["91 %"]);
});

test("criterion 7: unavailable sun shows a dash and an idle wire", () => {
  const states = {
    ...CALM_STATES,
    [DEFAULTS.sun_power]: { state: "unavailable", attributes: {} },
  };
  const m = flowModel(readings(states, DEFAULTS));
  assert.deepEqual(m.nodes.sun.lines, ["—"]);
  assert.equal(m.wires.sun.status, "idle");
  assert.deepEqual(m.nodes.home.lines, ["1,2 кВт"]);
  assert.deepEqual(m.nodes.grid.lines, ["1,5 кВт"]);
});

test("criterion 7: missing entity is unavailable", () => {
  const { [DEFAULTS.home_power]: _, ...states } = CALM_STATES;
  const r = readings(states, DEFAULTS);
  assert.equal(r.homeKw, null);
  assert.deepEqual(flowModel(r).nodes.home.lines, ["—"]);
  assert.equal(readings({}, DEFAULTS).mode, null);
  assert.equal(flowModel(readings({}, DEFAULTS)).title, "—");
});

test("criterion 9: numbers use a decimal comma", () => {
  assert.equal(power(1.25), "1,3 кВт");
  assert.equal(hours(7.5), "≈7,5 год");
  assert.equal(hours(3), "≈3 год");
});

test("criterion 10: no estimate without a flow or with an unknown estimate", () => {
  assert.deepEqual(
    model({ gridHome: false, gridInverter: false, homeKw: 0.9, batteryKw: 0.9 }).nodes.bat.lines,
    ["91 % · віддає 900 Вт"],
  );
  assert.deepEqual(model({ hoursLeft: 7.5, hoursToFull: 1.5 }).nodes.bat.lines, ["91 %"]);
  assert.equal(readings(CALM_STATES, DEFAULTS).hoursToFull, null);
});

test("watts are converted by their unit", () => {
  const r = readings(CALM_STATES, DEFAULTS);
  assert.equal(r.homeKw, 1.2);
  assert.equal(r.sunKw, 1.8);
  assert.equal(r.inverterHome, true);
  assert.equal(r.gridHome, true);
  assert.equal(r.charge, 91);
});

test("an unknown inverter relay with the home on the grid keeps the inverter in reserve", () => {
  const m = model({ inverterHome: null, homeKw: 1.2, gridKw: 1.2 });
  assert.equal(m.wires.gridHome.status, "flow");
  assert.equal(m.wires.invHome.status, "off");
  assert.deepEqual(m.nodes.inv.lines, ["у резерві"]);
  // Off the grid's relay with the inverter's unknown: nothing is claimed
  const unknown = model({ gridHome: false, inverterHome: null, homeKw: 1.2 });
  assert.equal(unknown.wires.gridHome.status, "off");
  assert.equal(unknown.wires.invHome.status, "off");
  assert.deepEqual(unknown.nodes.inv.lines, ["—"]);
});

test("unknown grid presence trusts the relays", () => {
  const m = model({ gridPresent: null, homeKw: 1.2, gridKw: 1.5 });
  assert.equal(m.wires.gridHome.status, "flow");
  assert.equal(m.wires.invHome.status, "off");
  assert.equal(m.wires.gridInv.status, "flow");
  assert.deepEqual(m.nodes.grid, { lines: ["—"], dim: false });
  assert.equal(m.title, "Звичайний");
});

test("below the threshold is no flow", () => {
  const m = model({ sunKw: 0.02, batteryKw: -0.01 });
  assert.deepEqual(m.nodes.sun, { lines: ["немає"], dim: true });
  assert.equal(m.wires.sun.status, "idle");
  assert.equal(m.wires.invBat.status, "idle");
});

test("speed follows the power", () => {
  assert.equal(model({ sunKw: 0.5 }).wires.sun.speed, 1.45);
  assert.equal(model({ sunKw: 5 }).wires.sun.speed, 0.35);
  assert.equal(model({}).wires.sun.speed, null);
});

for (const [layout, viewBox] of [
  ["wide", "0 0 900 370"],
  ["narrow", "0 0 600 550"],
]) {
  test(`${layout} skeleton has every wire and node`, () => {
    const svg = skeleton(layout);
    assert.match(svg, new RegExp(`viewBox="${viewBox}"`));
    for (const key of ["gridInv", "gridHome", "sun", "invHome", "invBat"]) {
      assert.match(svg, new RegExp(`id="wire-${key}"`));
      assert.match(svg, new RegExp(`id="dots-${key}"`));
    }
    for (const key of ["grid", "sun", "inv", "home", "bat"]) {
      assert.match(svg, new RegExp(`id="node-${key}"`));
      assert.match(svg, new RegExp(`id="node-${key}-line-1"`));
    }
  });
}

const PATH = "/dashboard-power/engineering";

test("DEV-020 criterion 1: a card's own hint is the hint of its tap", () => {
  assert.equal(tapHint({ navigation_path: PATH, navigation_hint: "дотик — електрика" }), "дотик — електрика");
});

test("DEV-020 criterion 2: a tap without a hint has a neutral hint", () => {
  assert.equal(tapHint({ navigation_path: PATH }), "дотик — детальніше");
});

test("DEV-020 criterion 3: no tap, no hint, whatever the card's hint", () => {
  assert.equal(tapHint({}), "");
  assert.equal(tapHint({ navigation_hint: "дотик — електрика" }), "");
});

test("an empty hint hides the hint of a tap", () => {
  assert.equal(tapHint({ navigation_path: PATH, navigation_hint: "" }), "");
});

// DEV-024 (FR-041): every power by one rule, the battery's from its sensor

test("FR-041 criterion 1: below 1 kW a power is in watts, by 10 W", () => {
  assert.deepEqual(model({ sunKw: 0.724 }).nodes.sun.lines, ["720 Вт"]);
  assert.equal(power(0.725), "730 Вт");
  assert.equal(power(0.994), "990 Вт");
  assert.equal(power(0.06), "60 Вт");
});

test("FR-041 criterion 2: from 1 kW a power is in kW with one decimal", () => {
  assert.deepEqual(model({ sunKw: 1.24 }).nodes.sun.lines, ["1,2 кВт"]);
  assert.deepEqual(model({ sunKw: 0.996 }).nodes.sun.lines, ["1,0 кВт"]);
  assert.equal(power(2), "2,0 кВт");
  assert.equal(power(10.5), "10,5 кВт");
  // Tenths by whole watts: 1.15 is no binary 1.1499…
  assert.equal(power(1.15), "1,2 кВт");
  assert.equal(power(1.05), "1,1 кВт");
  // The direction is in the words: no sign
  assert.equal(power(-0.6), "600 Вт");
  assert.equal(power(-1.24), "1,2 кВт");
});

test("FR-041 criterion 3: the home, the grid and the inverter's exchange by the same rule", () => {
  const m = model({ homeKw: 0.486, gridKw: -2.3 });
  assert.deepEqual(m.nodes.home.lines, ["490 Вт"]);
  assert.deepEqual(m.nodes.grid.lines, ["віддає 2,3 кВт"]);
  assert.deepEqual(m.nodes.inv.lines, ["у резерві", "віддає 2,8 кВт"]);
  assert.deepEqual(model({ homeKw: 0.486, gridKw: 0.2 }).nodes.inv.lines, ["у резерві", "віддає 290 Вт"]);
});

test("FR-041: a power in W and in kW reads the same", () => {
  const reading = (state, unit) => ({ state, attributes: { unit_of_measurement: unit } });
  const inWatts = {
    ...CALM_STATES,
    [DEFAULTS.home_power]: reading("486", "W"),
    [DEFAULTS.sun_power]: reading("724", "W"),
    [DEFAULTS.battery_flow]: reading("-540", "W"),
  };
  const inKilowatts = {
    ...CALM_STATES,
    [DEFAULTS.home_power]: reading("0.486", "kW"),
    [DEFAULTS.sun_power]: reading("0.724", "kW"),
    [DEFAULTS.battery_flow]: reading("-0.54", "kW"),
  };
  const watts = flowModel(readings(inWatts, DEFAULTS));
  assert.deepEqual(watts.nodes, flowModel(readings(inKilowatts, DEFAULTS)).nodes);
  assert.deepEqual(watts.nodes.home.lines, ["490 Вт"]);
  assert.deepEqual(watts.nodes.sun.lines, ["720 Вт"]);
  assert.equal(watts.nodes.bat.lines[0], "91 % · заряд 540 Вт");
});

test("FR-041 criterion 4: the battery's power is in its caption, the second line as it was", () => {
  const charging = model({ charge: 98, sunKw: 1.8, batteryKw: -0.54, hoursToFull: 1.5 });
  assert.deepEqual(charging.nodes.bat.lines, ["98 % · заряд 540 Вт", "до повного ≈1,5 год"]);
  const discharging = model({ charge: 98, gridInverter: false, homeKw: 1.2, batteryKw: 1.2, hoursLeft: 7.5 });
  assert.deepEqual(discharging.nodes.bat.lines, ["98 % · віддає 1,2 кВт", "вистачить ≈7,5 год"]);
});

test("FR-041 criterion 5: below the flow's threshold only the charge", () => {
  for (const batteryKw of [0.04, -0.04, 0]) {
    assert.deepEqual(model({ charge: 98, batteryKw, hoursLeft: 7.5 }).nodes.bat.lines, ["98 %"], batteryKw);
  }
});

test("FR-041 criterion 5: the card's own estimate of a discharge has no number", () => {
  const outage = { gridPresent: false, homeKw: 1.2 };
  // The sensor does not see the discharge yet, or sees a charge: no number
  for (const batteryKw of [null, 0, -0.3]) {
    assert.deepEqual(model({ ...outage, batteryKw }).nodes.bat.lines, ["91 % · віддає"], batteryKw);
  }
  // The sensor sees it: its own value, not the estimate
  assert.equal(model({ ...outage, batteryKw: 0.8 }).nodes.bat.lines[0], "91 % · віддає 800 Вт");
  assert.equal(model({ ...outage, batteryKw: 1.5 }).nodes.bat.lines[0], "91 % · віддає 1,5 кВт");
});
