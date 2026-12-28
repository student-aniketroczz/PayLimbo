const $ = id => document.getElementById(id);
const wait = ms => new Promise(r => setTimeout(r, ms));
const all = (box, sel) => [...$(box).querySelectorAll(sel)];
let info, shop, result, chosen;

async function api(path, body) {
  let reply;
  try { reply = await fetch('api/' + path, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}); }
  catch { throw new Error('PayLimbo is not answering. Is it still running in the terminal?'); }
  const data = await reply.json();
  if (!reply.ok) throw new Error(data.detail || 'Something went wrong in PayLimbo.');
  return data;
}

async function start() {
  info = await api('info');
  $('shops').innerHTML = info.shops.map(s => `<label><input type="radio" name="shop" value="${s.id}"><span>${V.esc(s.name)}</span></label>`).join('');
  all('shops', 'input').forEach(i => i.onchange = () => pickShop(i.value));
  $('browser').onchange = () => { $('show').disabled = !$('browser').checked; };
  $('all-on').onclick = () => all('bugs', 'input').forEach(i => i.checked = true);
  $('all-off').onclick = () => all('bugs', 'input').forEach(i => i.checked = false);
  $('run').onclick = run;
  pickShop(info.shops[0].id);
  showHistory();
}

function pickShop(id) {
  shop = info.shops.find(s => s.id === id);
  all('shops', 'input').forEach(i => i.checked = i.value === id);
  $('bugbox').hidden = !shop.bugs.length;
  $('browserbox').hidden = !shop.page;
  $('links').innerHTML = shop.page ? `Try it yourself: <a href="${V.esc(shop.page)}" target="_blank">open the shop</a> and <a href="${V.esc(shop.phone)}" target="_blank">the UPI app</a>` : '';
  $('bugs').innerHTML = shop.bugs.map(b =>
    `<label class="bug"><input type="checkbox" value="${b.id}" checked><b>${V.esc(b.title)}</b><span>${V.esc(b.text)}</span></label>`).join('');
}

async function showHistory() {
  const runs = await api('runs');
  $('history').innerHTML = runs.length ? runs.map(r =>
    `<button type="button" class="past" data-id="${r.id}"><b>${V.esc(r.shop_name)}</b><span>${r.failed ? r.failed + ' of ' + r.runs + ' failed' : 'All correct'}</span><small>${V.esc(r.created)}${r.customer === 'browser' ? ', browser' : ''}</small></button>`).join('')
    : '<p class="empty">Each run is saved here.</p>';
  all('history', '.past').forEach(b => b.onclick = () => openRun(b.dataset.id).catch(fail));
}

const fail = e => { $('verdict').textContent = e.message; };

async function run() {
  const body = {shop: shop.id, bugs: all('bugs', 'input:checked').map(i => i.value), browser: !!shop.page && $('browser').checked, show: $('show').checked};
  $('run').disabled = true; $('bar').hidden = false; $('bar').removeAttribute('value'); $('after').hidden = true;
  $('verdict').textContent = 'Recording a normal checkout';
  try {
    await api('run', body);
    for (;;) {
      const s = await api('status');
      if (s.error) throw new Error(s.error);
      if (s.total) { $('bar').max = s.total; $('bar').value = s.done; $('verdict').textContent = `Checkout ${s.done} of ${s.total}`; }
      if (!s.running) { await openRun(s.run_id); break; }
      await wait(120);
    }
    showHistory();
  } catch (e) { fail(e); }
  $('run').disabled = false; $('bar').hidden = true;
}

async function openRun(id) {
  result = await api('runs/' + id);
  const s = result.summary;
  $('verdict').textContent = V.verdict(s);
  $('about').innerHTML = V.about(result) + `<p><a href="api/runs/${id}/report" target="_blank">Open the report</a> or <a href="api/runs/${id}/report?download=true">download it</a></p>`;
  $('groups').innerHTML = V.groups(s);
  all('groups', '.group').forEach(b => b.onclick = () => choose(s.groups[b.dataset.i].cases[0], true));
  $('after').hidden = false;
  choose(s.groups.length ? s.groups[0].cases[0] : 0);
}

function choose(index, scroll) {
  chosen = index;
  const journey = result.cases[index].journey;
  $('tabs').innerHTML = Object.entries(info.journeys).map(([k, name]) => {
    const bad = result.cases.filter(c => c.journey === k && c.problems.length).length;
    return `<button type="button" data-k="${k}" aria-pressed="${k === journey}">${V.esc(name)} (${bad ? bad + ' failed' : 'all correct'})</button>`;
  }).join('');
  all('tabs', 'button').forEach(b => b.onclick = () => {
    const here = result.cases.map((c, i) => ({c, i})).filter(x => x.c.journey === b.dataset.k);
    choose((here.find(x => x.c.problems.length) || here[0]).i);
  });
  $('grid').innerHTML = V.grid(result, info, journey, chosen);
  all('grid', 'button').forEach(b => b.onclick = () => choose(+b.dataset.i));
  $('replay').innerHTML = V.replay(result, index, info);
  if (scroll) $('replay').scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
}

start().catch(fail);
