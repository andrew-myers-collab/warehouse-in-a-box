// Usage: node adapters/pallet_plan.js <pick-list.csv>
// Calls the pallet-wave-estimator layer model through its public modules and prints the plan as JSON.
// The sibling folder is WIB_REPOS/pallet-wave-estimator (WIB_REPOS defaults to "..").
'use strict';
const fs = require('fs');
const path = require('path');

const dir = path.resolve(process.env.WIB_REPOS || '..', 'pallet-wave-estimator');
const E = require(path.join(dir, 'estimator.js'));
const S = require(path.join(dir, 'stacking.js'));
const U = require(path.join(dir, 'units.js'));

const file = process.argv[2];
if (!file) {
  console.error('usage: node adapters/pallet_plan.js <pick-list.csv>');
  process.exit(2);
}
const lines = E.linesFromCsv(fs.readFileSync(file, 'utf8'));
const d = U.settingsToMetric(U.defaultSettings('metric'), 'metric');
const limits = { palletLengthCm: d.palletL, palletWidthCm: d.palletW, maxHeightCm: d.maxH, maxWeightKg: d.wt, orientation: 'upright' };
const r = S.estimate(lines, limits, { consolidate: false });

const pallets = r.pallets.map((p) => ({
  id: p.id,
  orders: p.orders,
  cases: p.cases,
  layers: p.layers.map((l) => ({ order: l.order, item: l.item, cases: l.cases })),
}));
// unplacedLines from the estimator are 1-based line numbers; add the line data.
const unplacedLines = r.unplacedLines.map((n) => ({
  line: n, order: lines[n - 1].order, item: lines[n - 1].item, cases: Number(lines[n - 1].qty),
}));
console.log(JSON.stringify({ pallets, unplacedLines }));
