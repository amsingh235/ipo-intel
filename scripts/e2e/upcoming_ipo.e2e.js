// Browser smoke test of the 'study an upcoming IPO' workflow (UI on :3000, API on :8000).
// Creates a TEST_ IPO. Run against a non-production DB, or clean up afterwards with:
//   DELETE child rows (subscription_snapshot, gmp_observation) then ipo/company WHERE legal_name LIKE 'TEST\_%'.
// Usage: NODE_PATH=$(npm root -g) node scripts/e2e/upcoming_ipo.e2e.js [screenshot_dir]
// E2E through the real UI: create upcoming IPO -> Add data (final subscription, GMP) -> Predictions tab.
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1440, height: 1000 } });
  const errs = []; p.on('console', m => { if (m.type() === 'error') errs.push(m.text().slice(0, 200)); });
  await p.goto('http://localhost:3000/pipeline', { waitUntil: 'networkidle' });
  const f = (l, v) => p.getByLabel(l, { exact: false }).first().fill(v);
  await f('Company name', 'TEST_E2E Industries Ltd');
  await f('Open date', '2026-12-16'); await f('Close date', '2026-12-18'); await f('Listing date', '2026-12-23');
  await f('Price band low', '95'); await f('Price band high', '100'); await f('Issue size', '500');
  await f('Fresh issue', '200'); await f('Offer for sale', '300');
  const [resp] = await Promise.all([
    p.waitForResponse(r => r.url().endsWith('/api/ipos') && r.request().method() === 'POST'),
    p.locator('form').filter({ has: p.getByLabel('Company name', { exact: false }) }).locator('button[type=submit], button:not([type])').last().click(),
  ]);
  const created = await resp.json(); console.log('create', resp.status(), created.id, 'status', created.status, 'ofs', created.ofs_fraction);
  await p.goto(`http://localhost:3000/company/${created.id}`, { waitUntil: 'networkidle' });
  await p.getByRole('button', { name: 'Add data', exact: true }).or(p.getByRole('tab', { name: 'Add data' })).first().click();
  // final subscription
  await p.getByLabel('Final reading', { exact: false }).selectOption('true');
  await f('Times subscribed', '45');
  await f('As of', '2026-12-18T17:00');
  const [r2] = await Promise.all([p.waitForResponse(r => r.url().includes('/subscription')), p.getByRole('button', { name: 'Save snapshot' }).click()]);
  console.log('subscription', r2.status());
  await f('Observed on', '2026-12-22'); await f('Tracker', 'TEST tracker'); await f('GMP low', '30'); await f('GMP high', '34');
  await p.getByLabel('Timing', { exact: false }).selectOption('listing_eve');
  const [r3] = await Promise.all([p.waitForResponse(r => r.url().includes('/gmp')), p.getByRole('button', { name: 'Save quote' }).click()]);
  console.log('gmp', r3.status());
  await p.screenshot({ path: (process.argv[2] || '.') + '/e2e_adddata.png', fullPage: true });
  await p.getByRole('button', { name: 'Predictions', exact: true }).or(p.getByRole('tab', { name: 'Predictions' })).first().click();
  await p.waitForTimeout(2500);
  await p.getByRole('button', { name: 'Stage B', exact: true }).or(p.getByRole('tab', { name: 'Stage B' })).first().click().catch(() => {});
  await p.waitForTimeout(1500);
  await p.screenshot({ path: (process.argv[2] || '.') + '/e2e_stageB.png', fullPage: true });
  const pr = await (await p.request.get(`http://localhost:8000/api/ipos/${created.id}/predictions`)).json();
  for (const k of ['A', 'B', 'L']) { const v = pr[k]; console.log(k, v ? `${v.evidence_status} median=${v.median_gain} i80=${v.interval80 && [v.interval80.lo.toFixed(3), v.interval80.hi.toFixed(3)]} p>0=${v.probabilities.gain_gt_0}` : null); }
  console.log('ID', created.id, 'errors', JSON.stringify(errs));
  await b.close();
})();
