#!/usr/bin/env node
'use strict';

// Install the locked Playwright dependency in scripts/ (see RELEASE_HANDOFF.md).
// Set CHROME_PATH to use an installed Chromium browser.
// Run from the checkout with node scripts/verify_dashboard_browser.cjs [--site path/to/docs].
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { once } = require('node:events');
const { parseArgs } = require('node:util');

const root = path.resolve(__dirname, '..');
const inventory = JSON.parse(fs.readFileSync(path.join(root, 'evidence/dashboard_inventory.json')));
const prefix = '/utah-wui-exposure-analysis/';
const viewports = [[1366, 768], [1920, 1080], [1280, 720], [768, 1024], [390, 844], [360, 800],
  [320, 568, true], [844, 390, true]];
const counties = ['salt-lake', 'utah', 'washington'];
const initial = [...counties, 'exposure'];
const facilities = ['fire', 'police', 'schools', 'shelters', 'hospitals'];
const layerPath = id => 'assets/data/' + id + '.json';
const input = (page, id) => page.locator('#wui-input-' + id);
const legend = (page, id) => page.locator('[data-legend-layer="' + id + '"]');

// Serve only the dashboard assets, under the same subpath as GitHub Pages.
function dashboardServer(folder) {
  const site = fs.realpathSync(folder);
  const review = path.join(site, '..', 'review.json');
  if (path.basename(site) === 'docs' && fs.existsSync(review) &&
      JSON.parse(fs.readFileSync(review)).dashboard_reconciliation?.required) {
    throw Error('Staged analytical results require dashboard reconciliation');
  }
  const types = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
                  '.json': 'application/json', '.png': 'image/png' };
  return http.createServer((req, res) => {
    const name = req.url.split('?')[0];
    if (name === '/favicon.ico') return res.writeHead(204).end();
    const file = name === prefix ? 'index.html' : name.slice(prefix.length);
    const type = types[path.extname(file)];
    if (req.method === 'GET' && name.startsWith(prefix) && type &&
        (file === 'index.html' || /^assets\/[\w./-]+$/.test(file)) && !file.includes('..')) {
      const local = path.join(site, file);
      if (fs.existsSync(local) && fs.realpathSync(local).startsWith(site + path.sep)) {
        res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' });
        return fs.createReadStream(local).on('error', () => res.destroy()).pipe(res);
      }
    }
    res.writeHead(404).end();
  });
}

// Check Leaflet's actual layer contents, including individual SVG fills keyed by feature ID.
async function checkPolygons(page, enabled) {
  const counts = await page.evaluate(colors => {
    const counts = {};
    const seen = new Set();
    dashboardMap.eachLayer(layer => {
      if (layer instanceof L.GeoJSON) {
        if (!layer.getTooltip()) throw Error('Missing polygon tooltip');
        if (layer.getLayers()[0]?.feature.properties.GEOID20 && !layer.getPopup()) {
          throw Error('Missing exposure popups');
        }
      }
      if (!(layer instanceof L.Polygon)) return;
      const { id, properties: p } = layer.feature;
      const key = p.GEOID20 ? 'exposure' : p.WUI_POLYGON_ID ? 'wui' :
        p.COUNTY_NAME.toLowerCase().replaceAll(' ', '-');
      if (!layer.getBounds().isValid() || typeof id !== 'string' || seen.has(key + ':' + id)) {
        throw Error('Invalid or duplicate ' + key + ' feature ' + id);
      }
      seen.add(key + ':' + id);
      if (key === 'exposure') {
        const color = colors[p.WUI_EXPOSURE_CLASS];
        if (!color || layer.getElement()?.getAttribute('fill') !== color) {
          throw Error('Exposure color mismatch for ' + p.GEOID20);
        }
      }
      counts[key] = (counts[key] || 0) + 1;
    });
    return counts;
  }, inventory.colors);
  assert.deepEqual(counts, Object.fromEntries(enabled.map(id => [id, inventory.layers[id].count])));
}

// Use Leaflet's bound renderers, including features outside the initial extent.
async function checkBlockMeasurements(page) {
  const small = await page.evaluate(() => {
    const small = [];
    const fields = element => Object.fromEntries(Array.from(element.querySelectorAll('tr'),
      row => [row.cells[0].textContent.trim(), row.cells[1].textContent.trim()]));
    dashboardMap.eachLayer(group => {
      if (!(group instanceof L.GeoJSON) || !group.getLayers()[0]?.feature.properties.GEOID20) return;
      group.eachLayer(layer => {
        const p = layer.feature.properties;
        const popup = fields(group.getPopup().getContent()(layer));
        const tooltip = fields(group.getTooltip().getContent()(layer));
        const percent = 'Block Group Area in WUI (%):';
        const area = popup['Block Group Area in WUI (km²):'];
        if (popup[percent] !== p.PERCENT_WUI.toLocaleString() || tooltip[percent] !== popup[percent] ||
            popup['WUI Area Exposure Class:'] !== p.WUI_EXPOSURE_CLASS ||
            popup['Estimated Exposed Population in Block Group:'] !== p.EST_ACS_POP_EXPOSED.toLocaleString() ||
            popup['Estimated Housing Units Exposed:'] !== p.EST_ACS_HOUSING_EXPOSED.toLocaleString()) {
          throw Error('Incorrect block group measurements for ' + p.GEOID20);
        }
        if (area === 'Less than 0.01 km²') small.push(p.GEOID20);
        else if (area !== p.EXPOSED_AREA_KM2.toLocaleString()) {
          throw Error('Incorrect area for ' + p.GEOID20);
        }
      });
    });
    return small.sort();
  });
  assert.deepEqual(small, ['490351128311', '490532705023', '490532707022', '490532716002']);
}

async function checkOverlay(page) {
  await input(page, 'hazard').check();
  const image = page.locator('img.leaflet-image-layer');
  await image.waitFor();
  await legend(page, 'hazard').waitFor();
  const info = page.locator('button[aria-controls=wui-info-hazard]');
  for (const state of ['visible', 'hidden']) {
    await info.click();
    await page.locator('#wui-info-hazard').waitFor({ state });
  }
  const overlay = await image.evaluate(async img => {
    await img.decode();
    let bounds;
    dashboardMap.eachLayer(layer => {
      if (!(layer instanceof L.ImageOverlay) || layer.getElement() !== img) return;
      const box = layer.getBounds();
      bounds = [[box.getSouth(), box.getWest()], [box.getNorth(), box.getEast()]];
    });
    return { width: img.naturalWidth, height: img.naturalHeight, bounds, opacity: Number(img.style.opacity) };
  });
  const { width, height, bounds, opacity } = inventory.hazard;
  assert.deepEqual(overlay, { width, height, bounds, opacity });
  const slider = page.locator('#wui-opacity-hazard');
  await slider.press('ArrowLeft');
  const percent = Math.round(opacity * 100) - 1;
  assert.equal(await image.evaluate(img => Number(img.style.opacity)), percent / 100);
  assert.equal(await page.locator('#wui-opacity-value-hazard').innerText(), percent + '%');
  await input(page, 'hazard').uncheck();
  await image.waitFor({ state: 'detached' });
  await legend(page, 'hazard').waitFor({ state: 'hidden' });
  assert.ok(await slider.isDisabled());
}

// Hold WUI until the checkbox has been turned off. Re-enabling it must reuse the one response.
async function checkPending(page, url) {
  const request = url + layerPath('wui');
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  await page.route(request, async route => {
    await gate;
    await route.continue();
  }, { times: 1 });
  const control = input(page, 'wui');
  try {
    await Promise.all([page.waitForRequest(request), control.check()]);
    await control.uncheck();
  } finally {
    release();
  }
  await page.locator('#wui-row-wui[aria-busy="false"]').waitFor({ state: 'attached' });
  assert.ok(!await control.isChecked());
  await checkPolygons(page, initial);
}

// Find a visible SVG feature rather than assuming a fixed screen coordinate.
async function featureDetails(page, facility, expected) {
  const point = await page.waitForFunction(({ facility, name }) => {
    const rect = dashboardMap.getContainer().getBoundingClientRect();
    const candidates = new Set();
    dashboardMap.eachLayer(layer => {
      if (facility ? layer instanceof L.CircleMarker : layer.feature?.properties.GEOID20) {
        if (!name || layer.getTooltip().getContent().includes(name + ' |')) candidates.add(layer.getElement());
      }
    });
    for (let y = rect.top + 80; y < rect.bottom - 80; y += 24) {
      for (let x = rect.left + 80; x < rect.right - 80; x += 24) {
        if (candidates.has(document.elementFromPoint(x, y))) return { x, y };
      }
    }
    if (facility) {
      for (const el of candidates) {
        const box = el.getBoundingClientRect();
        const x = box.left + box.width / 2;
        const y = box.top + box.height / 2;
        if (document.elementFromPoint(x, y) === el) return { x, y };
      }
    }
  }, { facility, name: expected?.name });
  const { x, y } = await point.jsonValue();
  await page.mouse.move(x, y);
  const hasText = facility ? /Hospitals\/Medical Facilities/ : /Block Group GEOID/;
  const preview = page.locator('.leaflet-tooltip').filter({ hasText }).first();
  await preview.waitFor();
  // A visible tooltip can still be clipped by Leaflet's overflow boundary.
  const fits = await preview.evaluate(el => {
    const map = el.closest('.leaflet-container').getBoundingClientRect();
    const content = document.createRange();
    content.selectNodeContents(el);
    return [el.getBoundingClientRect(), ...content.getClientRects()].every(box =>
      box.left >= map.left && box.right <= map.right &&
      box.top >= map.top && box.bottom <= map.bottom);
  });
  assert.ok(fits, 'Clipped ' + (facility ? 'facility' : 'block group') + ' preview');
  await page.mouse.click(x, y);
  const popup = page.locator('.leaflet-popup-content');
  await popup.waitFor();
  const chooser = popup.locator('.wui-facility-chooser button').first();
  if (facility && await chooser.isVisible()) await chooser.click();
  assert.match(await popup.innerText(), facility ? /Facility Type/ : /Block Group GEOID/);
  if (expected) {
    assert.equal((await popup.locator('h4').innerText()).trim(), expected.name);
    assert.equal(await popup.getByText(expected.distance, { exact: true }).count(), 1);
  }
  await page.waitForFunction(() => {
    const content = document.querySelector('.leaflet-popup-content[role=region]');
    if (!content) return false;
    const rect = content.getBoundingClientRect();
    return content.scrollWidth <= content.clientWidth &&
      rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight;
  });
  await checkNotice(page);
  await page.locator('.leaflet-popup-close-button').click();
  await popup.waitFor({ state: 'detached' });
}

async function checkNotice(page) {
  const notice = page.locator('#wui-basemap-status');
  await notice.getByRole('button', { name: 'Retry basemap' }).click({ trial: true });
  assert.ok(await notice.evaluate(el => {
    const map = dashboardMap.getContainer().getBoundingClientRect();
    const row = el.getBoundingClientRect();
    return row.top >= map.bottom && row.bottom <= innerHeight &&
      row.left >= 0 && row.right <= innerWidth && el.scrollWidth <= el.clientWidth;
  }), 'Basemap warning covers the map or extends beyond the viewport');
}

// Keep the mouse checks above and exercise a real tap in a touch-only context.
async function checkTouchRecovery(page, tile) {
  await page.locator('#wui-sidebar-toggle').tap();
  await input(page, 'imagery').tap();
  await page.locator('#wui-sidebar-close').tap();
  await page.locator('#wui-sidebar').waitFor({ state: 'hidden' });

  // Center on a known block group. Catch even a preview that flashes before the popup opens.
  const point = await page.evaluate(() => {
    const center = [40.4770182, -111.8968772];
    dashboardMap.setView(center, 15, { animate: false });
    dashboardMap.on('tooltipopen', ({ tooltip }) => {
      const el = tooltip.getElement();
      if (el.matches('.wui-detail-tooltip') && el.checkVisibility()) window.testPreviewShown = true;
    });
    const box = dashboardMap.getContainer().getBoundingClientRect();
    const offset = dashboardMap.latLngToContainerPoint(center);
    return { x: box.left + offset.x, y: box.top + offset.y };
  });
  await page.touchscreen.tap(point.x, point.y);
  const popup = page.getByRole('region', { name: 'Map feature details' });
  await popup.waitFor();
  assert.match(await popup.innerText(), /490351128311/);
  assert.ok(!await page.evaluate(() => window.testPreviewShown), 'Duplicate touch preview');
  const notice = page.locator('#wui-basemap-status');
  const retry = notice.getByRole('button', { name: 'Retry basemap' });
  await checkNotice(page);
  await popup.press('End');
  await page.waitForFunction(() => {
    const content = document.querySelector('.leaflet-popup-content');
    const row = content.querySelector('tr:last-child').getBoundingClientRect();
    const box = content.getBoundingClientRect();
    return content.scrollWidth <= content.clientWidth && row.bottom <= box.bottom + 1 &&
      row.bottom <= document.querySelector('#wui-basemap-status').getBoundingClientRect().top;
  });

  // A failed retry must keep the warning and the selected feature accessible.
  const imagery = request => tile.test(request.url()) && request.url().includes('/World_Imagery/');
  await Promise.all([page.waitForRequest(imagery), retry.press('Enter')]);
  await notice.getByText(/Basemap incomplete/).waitFor();
  assert.ok(await retry.evaluate(el => el === document.activeElement));
  assert.ok(await popup.isVisible());

  // Only the selected layer recovers. Return a local one-pixel tile without contacting Esri.
  const body = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
  await page.route(tile, route => imagery(route.request())
    ? route.fulfill({ contentType: 'image/png', body }) : route.abort());
  await Promise.all([page.waitForRequest(imagery), retry.press('Enter')]);
  await notice.waitFor({ state: 'hidden' });
  await page.waitForFunction(() => {
    const map = dashboardMap.getContainer();
    const image = map.querySelector('img.leaflet-tile-loaded[src*="World_Imagery"]');
    return image?.naturalWidth && dashboardMap.getSize().y === map.clientHeight;
  });
  assert.match(await popup.innerText(), /490351128311/);
  assert.ok(await popup.evaluate(el => el === document.activeElement &&
    el.scrollHeight - el.scrollTop - el.clientHeight <= 1), 'Retry lost popup focus or scroll position');
  await page.locator('.leaflet-popup-close-button').tap();
  await popup.waitFor({ state: 'detached' });
}

async function checkViews(page) {
  const select = page.locator('#wui-map-view');
  for (const id of [...counties, 'all']) {
    const before = await page.evaluate(() => dashboardMap.getCenter());
    if (id === 'all') await page.locator('.dashboard-reset-view-button').click();
    else await select.selectOption(id);
    await page.waitForFunction(({ id, before }) => document.querySelector('#wui-map-view').value === id &&
      !dashboardMap.getCenter().equals(before) && dashboardMap.getBounds().contains(dashboardViewBounds[id]),
      { id, before });
  }
}

async function checkFullscreenState(page, full) {
  const label = full ? 'Exit fullscreen map' : 'Open fullscreen map';
  const button = page.getByRole('button', { name: label, exact: true });
  await button.waitFor();
  assert.equal(await button.getAttribute('title'), label);
  assert.ok(await page.evaluate(full => document.fullscreenElement ===
    (full ? document.getElementById('wui-app') : null), full));
}

// Override just one operation for a single click, then restore the native method.
async function denyFullscreen(page, exiting, failure) {
  const method = exiting ? 'exitFullscreen' : 'requestFullscreen';
  await page.evaluate(({ method, failure }) => {
    const target = method === 'exitFullscreen' ? document : document.getElementById('wui-app');
    Object.defineProperty(target, method, { configurable: true, value() {
      if (failure === 'event') {
        target.dispatchEvent(new Event('webkitfullscreenerror', { bubbles: true }));
        return;
      }
      const error = new TypeError('Fullscreen denied for this test');
      if (failure === 'throw') throw error;
      return Promise.reject(error);
    } });
  }, { method, failure });
  try {
    await page.locator('.dashboard-fullscreen-button').click();
    const notice = page.locator('#wui-fullscreen-status');
    await notice.waitFor();
    assert.match(await notice.innerText(), exiting ? /could not exit fullscreen/i : /fullscreen unavailable/i);
    await checkFullscreenState(page, exiting);
    await page.locator('#wui-basemap-status button').click({ trial: true });
    assert.ok(await notice.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 &&
        rect.bottom <= document.querySelector('.wui-body').getBoundingClientRect().top;
    }), 'Fullscreen message overlaps the map or exceeds the viewport');
  } finally {
    await page.evaluate(method => {
      const target = method === 'exitFullscreen' ? document : document.getElementById('wui-app');
      delete target[method];
    }, method);
  }
}

async function checkFullscreen(page, exerciseDenials) {
  const button = page.locator('.dashboard-fullscreen-button');
  const dismiss = page.getByRole('button', { name: 'Dismiss fullscreen message' });
  await checkFullscreenState(page, false);
  for (const full of [true, false]) {
    await button.click();
    await checkFullscreenState(page, full);
  }
  if (!exerciseDenials) return;
  const zoom = await page.evaluate(() => dashboardMap.getZoom());
  await denyFullscreen(page, false, 'reject');
  await dismiss.press('Enter');
  assert.ok(await button.evaluate(el => document.activeElement === el));
  assert.ok(await page.locator('#wui-fullscreen-status').isHidden());
  await denyFullscreen(page, false, 'event');
  await dismiss.click();
  await denyFullscreen(page, false, 'throw');
  assert.equal(await page.evaluate(() => dashboardMap.getZoom()), zoom);
  assert.equal(await page.locator('#wui-map-view').inputValue(), 'all');
  await checkPolygons(page, initial);
  await button.press('Space');
  await checkFullscreenState(page, true);
  assert.ok(await dismiss.isHidden());
  await denyFullscreen(page, true, 'reject');
  await dismiss.click();
  await denyFullscreen(page, true, 'throw');
  // Exit outside the control to exercise the same state change as browser Escape.
  await page.evaluate(() => document.exitFullscreen());
  await checkFullscreenState(page, false);
  assert.ok(await dismiss.isHidden());
  assert.ok(await page.locator('#wui-fullscreen-status').isHidden());
}

async function checkUnavailableFullscreen(page, url) {
  // Test browser-enforced policy and missing APIs on independent document loads.
  await page.route(url, async route => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), 'permissions-policy': 'fullscreen=()' } });
  }, { times: 1 });
  for (const mode of ['policy', 'missing']) {
    if (mode === 'missing') {
      await page.addInitScript(() => {
        for (const key of ['requestFullscreen', 'webkitRequestFullscreen', 'mozRequestFullScreen', 'msRequestFullscreen']) {
          Object.defineProperty(Element.prototype, key, { value: undefined });
        }
      });
    }
    await page.goto(url, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.testDashboardReady);
    assert.equal(await page.evaluate(() => document.fullscreenEnabled), mode !== 'policy');
    assert.ok(await page.locator('.dashboard-fullscreen-control').isHidden());
    assert.ok(await page.locator('#wui-fullscreen-status').isHidden());
    await checkPolygons(page, initial);
    await checkViews(page);
  }
}

// Runs in the page. Compare against the original response, independent of the app's renderer.
function checkFacilityPopups({ id, records }) {
  const labels = new Map([
    ['Distance to WUI:', 'Straight-Line Distance to WUI:'],
    ['Block Group WUI:', 'Block Group Area in WUI (%):'],
    ['WUI Proximity:', 'WUI Proximity Category:'],
    ['WUI Proximity Screen:', 'One-Mile Proximity Screening:']
  ]);
  function fields(popup) {
    const values = new Map();
    for (const row of popup.querySelectorAll('tr')) {
      if (row.cells.length !== 2) throw Error('Invalid facility row in ' + popup.id);
      const label = row.cells[0].textContent.trim();
      const value = row.cells[1].textContent.trim();
      if (!label || !value || values.has(label)) {
        throw Error('Invalid or duplicate field ' + label + ' in ' + popup.id);
      }
      values.set(label, value);
    }
    if (values.size !== 12) throw Error('Expected 12 facility fields in ' + popup.id);
    return values;
  }

  // Even a name and coordinates together can repeat. Consume each source popup ID once.
  const originals = new Map();
  const template = document.createElement('template');
  for (const record of records) {
    template.innerHTML = record.popup;
    const original = template.content.firstElementChild;
    if (!original?.id || originals.has(original.id)) throw Error('Missing or duplicate source ID in ' + id);
    originals.set(original.id, { original, record });
  }
  const counts = [];
  const boundaries = [];
  let inside = 0;
  let nearby = 0;
  dashboardMap.eachLayer(layer => {
    if (!(layer instanceof L.MarkerClusterGroup)) return;
    const markers = layer.getLayers();
    counts.push(markers.length);
    for (const marker of markers) {
      if (!(marker instanceof L.CircleMarker) || !marker.getTooltip() || !marker.getPopup()) {
        throw Error('Missing facility symbol, tooltip or popup');
      }
      const popup = marker.getPopup().getContent()(marker);
      const source = originals.get(popup.id);
      if (!source) throw Error('Unexpected or repeated ' + id + ' popup ' + popup.id);
      originals.delete(popup.id);
      const { original, record } = source;
      const name = original.querySelector('h4').textContent.trim();
      const { lat, lng } = marker.getLatLng();
      if (lat !== record.position[0] || lng !== record.position[1] || marker.getTooltip().getContent() !== record.tooltip ||
          popup.querySelector('h4').textContent.trim() !== name) {
        throw Error('Mismatched ' + id + ' marker or title for ' + name);
      }
      const expected = fields(original);
      const actual = fields(popup);
      const isInside = expected.get('WUI Status:') === 'Inside High-Risk WUI';
      const miles = expected.get('Distance to WUI:');
      if (!/^\d+\.\d{2} miles$/.test(miles) || (isInside && miles !== '0.00 miles') ||
          !expected.get('Block Group WUI:')?.endsWith('%') ||
          !expected.has('WUI Proximity:') || !expected.has('WUI Proximity Screen:')) {
        throw Error('Invalid source measurements for ' + name);
      }
      if (isInside) inside++;
      else if (expected.get('WUI Proximity:') === 'Within 1 Mile of WUI') nearby++;
      for (const [key, value] of expected) {
        const label = labels.get(key) || key;
        const shown = actual.get(label);
        // Check both sides of each rounded boundary against explicit examples below.
        if (key === 'Distance to WUI:' && !isInside && /^[015]\.00 miles$/.test(value)) {
          boundaries.push([name, id, value, shown]);
        } else if (shown !== value) {
          throw Error(`${id} / ${name} / ${label} expected "${value}", got "${shown}"`);
        }
      }
    }
  });
  if (originals.size) throw Error('Unmatched ' + id + ' popups: ' + originals.size);
  return { counts, boundaries, inside, nearby };
}

async function checkFacilities(page, url, detailed, mobile) {
  const boundaryCases = [];
  let insideCount = 0;
  let nearbyCount = 0;
  const cluster = page.locator('.wui-facility-cluster').first();
  for (const id of facilities) {
    const control = input(page, id);
    let load = control;
    if (detailed && id === 'fire') {
      await control.click();
      load = page.locator('#wui-row-fire .wui-load-status button');
      await load.waitFor();
      assert.ok(!await control.isChecked() && !await cluster.isVisible());
      assert.ok(!await legend(page, id).isVisible());
    }
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url() === url + layerPath(id) && r.status() === 200),
      load.click()
    ]);
    if (load !== control) await load.waitFor({ state: 'hidden' });
    await legend(page, id).waitFor();
    await cluster.waitFor();
    assert.ok(await control.isChecked());
    const records = await response.json();
    const { counts, boundaries, inside, nearby } = await page.evaluate(checkFacilityPopups, { id, records });
    assert.deepEqual(counts, [inventory.layers[id].count], id + ' marker count');
    boundaryCases.push(...boundaries);
    insideCount += inside;
    nearbyCount += nearby;
    if (detailed && id === 'hospitals') {
      const zoom = await page.evaluate(() => dashboardMap.getZoom());
      // After a resize, the first cluster in DOM order can sit outside the map.
      const clickable = await page.waitForFunction(() =>
        Array.from(document.querySelectorAll('.wui-facility-cluster')).find(el => {
          const rect = el.getBoundingClientRect();
          return document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2) === el;
        }));
      await clickable.asElement().click();
      await page.waitForFunction(zoom => dashboardMap.getZoom() > zoom &&
        !document.querySelector('.leaflet-zoom-anim, .leaflet-cluster-anim'), zoom);
      await featureDetails(page, true);
    }
    if (id === 'hospitals') {
      if (mobile) await page.locator('#wui-sidebar-close').click();
      // A single cluster click may still leave all symbols clustered on small screens.
      const sample = { name: 'Home Instead', distance: 'Just over 5 mi' };
      await page.evaluate(name => {
        dashboardMap.eachLayer(group => {
          if (!(group instanceof L.MarkerClusterGroup)) return;
          const marker = group.getLayers().find(m => m.getTooltip().getContent().includes(name + ' |'));
          dashboardMap.setView(marker.getLatLng(), 17, { animate: false });
        });
      }, sample.name);
      await featureDetails(page, true, sample);
      if (mobile) await page.locator('#wui-sidebar-toggle').click();
    }
    await control.uncheck();
    await cluster.waitFor({ state: 'hidden' });
    await legend(page, id).waitFor({ state: 'hidden' });
  }
  // Include controls on the other side of each rounding boundary.
  assert.equal(insideCount, 27);
  assert.equal(nearbyCount, 178);
  assert.deepEqual(boundaryCases.sort(), [
    ['Canyon View Elementary School', 'shelters', '1.00 miles', 'Just over 1 mi'],
    ["Goldminer's Daughter", 'schools', '0.00 miles', 'Less than 0.01 mi'],
    ['Granite Elementary School', 'shelters', '1.00 miles', '1.00 miles'],
    ['Home Instead', 'hospitals', '5.00 miles', 'Just over 5 mi'],
    ['Monte Vista School', 'schools', '5.00 miles', '5.00 miles'],
    ['Paramount Health and Rehabilitation', 'hospitals', '5.00 miles', 'Just over 5 mi'],
    ['Park View School', 'schools', '1.00 miles', '1.00 miles'],
    ['Valley View Middle', 'schools', '1.00 miles', '1.00 miles']
  ]);
}

async function checkExposureHelp(page) {
  const button = page.locator('button[aria-controls=wui-info-exposure]');
  const help = page.locator('#wui-info-exposure');
  await button.click();
  await help.waitFor({ state: 'visible' });
  assert.equal(await button.getAttribute('aria-expanded'), 'true');
  // Area overlap is mapped. Population and housing are estimates within a block group.
  const text = (await help.innerText()).replace(/\s+/g, ' ').replaceAll('’', "'").trim();
  assert.equal(text,
    "The percentage of each Census block group's mapped area that overlaps the high-risk wildland–urban interface (WUI). " +
    'Population and housing estimates use 2024 American Community Survey five-year estimates and ' +
    'assume an even distribution within each block group. ' +
    'These estimates cannot identify the locations of individual people or buildings.');
  await button.click();
  await help.waitFor({ state: 'hidden' });
  assert.equal(await button.getAttribute('aria-expanded'), 'false');
}

async function checkControls(page, mobile) {
  const sidebar = page.locator('#wui-sidebar');
  if (mobile) {
    assert.equal(await sidebar.getAttribute('aria-hidden'), 'true');
    await page.locator('#wui-sidebar-toggle').click();
    assert.equal(await sidebar.getAttribute('aria-hidden'), 'false');
  }
  await checkExposureHelp(page);
  for (const id of ['imagery', 'topographic']) {
    await input(page, id).check();
    const sources = await page.evaluate(() => {
      const sources = [];
      dashboardMap.eachLayer(layer => {
        if (layer instanceof L.TileLayer) sources.push(layer.getTileUrl({ x: 0, y: 0, z: 0 }));
      });
      return sources;
    });
    assert.equal(sources.length, 1);
    assert.match(sources[0], id === 'imagery' ? /World_Imagery/ : /World_Topo_Map/);
  }
  for (const id of initial) {
    await input(page, id).uncheck();
    await legend(page, id).waitFor({ state: 'hidden' });
    await checkPolygons(page, initial.filter(key => key !== id));
    await input(page, id).check();
    await legend(page, id).waitFor();
  }
  for (const state of ['hidden', 'visible']) {
    await page.locator('button[aria-controls=wui-legend]').click();
    await page.locator('#wui-legend').waitFor({ state });
  }
}

async function verifyPage(page, url, width, touch) {
  const detailed = width === 1366;
  const mobile = width <= 850;
  const errors = [];
  const data = [];
  const favicon = new URL('/favicon.ico', url).href;
  const tile = /^https:\/\/server\.arcgisonline\.com\/ArcGIS\/rest\/services\/World_(Topo_Map|Imagery)\/MapServer\/tile\/\d+\/\d+\/\d+$/;
  const fire = url + layerPath('fire');
  let failedFire = 0;
  let png = 0;
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => {
    if (message.type() !== 'error') return;
    const source = message.location().url;
    if (tile.test(source) || (detailed && source === fire)) return;
    errors.push(source + ' ' + message.text());
  });
  page.on('requestfailed', request => {
    if (!tile.test(request.url())) errors.push(request.url() + ' ' + request.failure().errorText);
  });
  page.on('response', response => {
    const target = response.url();
    if (detailed && target === fire && response.status() === 503) failedFire++;
    else if (response.status() !== 200 && target !== favicon) {
      errors.push(target + ' ' + response.status());
    } else if (target === url + 'assets/hazard.png') png++;
    else if (target.startsWith(url + 'assets/data/') || ['fetch', 'xhr'].includes(response.request().resourceType())) {
      data.push(target);
    }
  });
  // Never contact Esri. Simulate missing tiles and verify the dashboard reports the outage.
  await page.route('**/*', route => {
    const target = route.request().url();
    if (target.startsWith(url) || target === favicon) return route.continue();
    return route.abort();
  });
  if (detailed) await page.route(fire, route => route.fulfill({ status: 503 }), { times: 1 });
  // The app catches layer errors and may emit wui-ready after a failure.
  await page.addInitScript(() => {
    window.addEventListener('wui-ready', () => { window.testDashboardReady = true; });
  });
  await page.goto(url, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => window.testDashboardReady);
  assert.deepEqual(errors, []);
  await page.locator('#wui-basemap-status button').waitFor();
  assert.deepEqual(data.sort(), initial.map(id => url + layerPath(id)).sort());
  assert.equal(await page.locator('#wui-map-view').inputValue(), 'north');
  for (const id of initial) assert.ok(await input(page, id).isChecked(), 'Inactive initial layer: ' + id);
  assert.ok(await page.evaluate(() => {
    const links = document.querySelectorAll('.portfolio-phase-nav a');
    return document.documentElement.scrollWidth <= innerWidth && links.length === 3 &&
      Array.from(links).every(a => {
        const rect = a.getBoundingClientRect();
        return rect.width && rect.left >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight;
      });
  }), 'Phase navigation does not fit the viewport');
  await checkPolygons(page, initial);
  if (touch) {
    await checkTouchRecovery(page, tile);
    assert.deepEqual(errors, []);
    return;
  }
  await checkBlockMeasurements(page);
  await featureDetails(page, false);
  await checkViews(page);
  const exerciseFullscreen = detailed || width === 390;
  await checkFullscreen(page, exerciseFullscreen);
  await checkControls(page, mobile);
  if (detailed) await checkPending(page, url);
  await input(page, 'wui').check();
  await legend(page, 'wui').waitFor();
  await checkPolygons(page, [...initial, 'wui']);
  await checkOverlay(page);
  await input(page, 'wui').uncheck();
  await checkFacilities(page, url, detailed, mobile);
  if (mobile) {
    await page.locator('#wui-sidebar-close').click();
    assert.equal(await page.locator('#wui-sidebar').getAttribute('aria-hidden'), 'true');
  }
  assert.deepEqual(errors, []);
  assert.equal(failedFire, detailed ? 1 : 0);
  assert.equal(png, 1, 'Expected one hazard image response');
  assert.deepEqual(data.sort(), Object.keys(inventory.layers).map(id => url + layerPath(id)).sort());
  if (exerciseFullscreen) {
    await checkUnavailableFullscreen(page, url);
    assert.deepEqual(errors, []);
    console.log('Verified fullscreen denial, recovery, permissions policy and missing APIs at width ' + width);
  }
}

async function main() {
  const { values } = parseArgs({ options: { site: { type: 'string' }, help: { type: 'boolean' } } });
  if (values.help) {
    console.log('Usage: node scripts/verify_dashboard_browser.cjs [--site path/to/docs]');
    return;
  }
  const { chromium } = require('playwright');
  const server = dashboardServer(values.site || path.join(root, 'docs'));
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const url = 'http://127.0.0.1:' + server.address().port + prefix;
  let browser;
  try {
    browser = await chromium.launch({
      executablePath: process.env.CHROME_PATH,
      args: ['--disable-gpu', '--disable-background-networking']
    });
    console.log('Chromium ' + browser.version());
    const completed = new Set();
    for (const [width, height, touch = false] of viewports) {
      const page = await browser.newPage({ viewport: { width, height }, isMobile: touch, hasTouch: touch });
      const size = width + 'x' + height;
      console.log('Checking ' + size);
      try {
        await verifyPage(page, url, width, touch);
        completed.add(size);
      } catch (error) {
        console.error('Dashboard check failed at ' + size);
        const dir = process.env.WUI_BROWSER_ARTIFACT_DIR;
        if (dir) {
          try {
            const file = path.join(dir, 'dashboard-' + size + '.png');
            await page.screenshot({ path: file, timeout: 5000 });
            console.error('Saved screenshot: ' + file);
          } catch (captureError) {
            console.error('Screenshot unavailable:', captureError.message);
          }
        }
        throw error;
      }
      await page.close();
    }
    assert.ok(completed.size >= 8, 'Expected at least eight distinct dashboard viewports');
    console.log(`PASS: ${completed.size} viewports, ${Object.keys(inventory.layers).length} JSON layers, ` +
      'measurements, exposure help, hazard, controls, retry, pending toggle and touch recovery. Esri tiles blocked.');
  } finally {
    server.close();
    await browser?.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
