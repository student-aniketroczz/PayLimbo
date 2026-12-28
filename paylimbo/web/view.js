/* Drawing functions shared by the dashboard and the report file. Each returns HTML. */
const V = (() => {
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const count = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

  function verdict(s) {
    return s.failed ? `${s.failed} of ${s.runs} checkouts ended with a problem` : `All ${s.runs} checkouts ended correctly`;
  }

  function about(d) {
    const who = d.customer === 'browser' ? 'a real browser' : 'direct calls';
    const bugs = d.bugs.length ? `Bugs switched on: ${d.bugs.join(', ')}.` : d.shop_name === 'Your shop' ? '' : 'No bugs switched on.';
    let html = `<p>${esc(d.shop_name)}, tested with ${who} on ${esc(d.created || 'an unknown date')}. ${esc(bugs)}</p>`;
    const c = d.changes;
    if (c && c.fixed.length) html += `<p class="fixed">Fixed since the last run: ${esc(c.fixed.join('; '))}</p>`;
    if (c && c.new.length) html += `<p class="new">New since the last run: ${esc(c.new.join('; '))}</p>`;
    return html;
  }

  function groups(s) {
    return s.groups.map((g, i) => `<button type="button" class="group" data-i="${i}"><b>${esc(g.title)}</b><i>${esc(g.where)}</i><span>${esc(g.hint)}</span><small>${count(g.cases.length, 'run')}</small></button>`).join('');
  }

  function grid(d, names, journey, chosen) {
    const here = d.cases.map((c, i) => ({...c, i})).filter(c => c.journey === journey && c.plan.length < 2);
    const cell = (c, span = 1) => `<td colspan="${span}"><button type="button" data-i="${c.i}" class="${c.problems.length ? 'bad' : ''}" aria-pressed="${c.i === chosen}">${c.problems.length ? esc(c.problems[0].title) : 'Correct'}</button></td>`;
    const steps = [...new Set(here.filter(c => c.plan.length).map(c => c.plan[0][0]))];
    const faults = Object.keys(names.faults).filter(f => here.some(c => c.plan.length && c.plan[0][1] === f));
    return `<table><thead><tr><th scope="col">Step that breaks</th>${faults.map(f => `<th scope="col">${esc(names.faults[f])}</th>`).join('')}</tr></thead><tbody>` +
      steps.map(n => `<tr><th scope="row">${esc(names.messages[n])}</th>` + faults.map(f => {
        const c = here.find(c => c.plan.length && c.plan[0][0] === n && c.plan[0][1] === f);
        return c ? cell(c) : '<td class="na"></td>';
      }).join('') + '</tr>').join('') +
      `<tr><th scope="row">Nothing breaks</th>${cell(here.find(c => !c.plan.length), faults.length)}</tr></tbody></table>`;
  }

  function title(c, names) {
    return c.plan.map(([m, f]) => `${names.messages[m]}: ${names.faults[f].toLowerCase()}`).join(', and ') || 'Normal checkout';
  }

  function replay(d, index, names) {
    const c = d.cases[index];
    const net = c.bank.reduce((t, e) => t + (e.kind === 'debit' ? e.amount : -e.amount), 0);
    const bank = c.bank.length ? c.bank.map(e => `₹${e.amount} ${e.kind === 'debit' ? 'debited' : 'refunded'}`).join(', ') : 'No money moved';
    const shop = c.shop.length ? c.shop.map(o => `Order ${esc(o.status)}${o.shipments ? ', ' + count(o.shipments, 'item') + ' shipped' : ''}`).join('<br>') : 'No order';
    const tone = c.problems.length ? 'red' : 'green';
    const hints = [...new Set(d.summary.groups.filter(g => g.cases.includes(index)).map(g => g.hint))];
    return `<h2>${esc(title(c, names))}</h2>` +
      (c.problems.length ? c.problems.map(p => `<p class="why bad">${esc(p.text)}</p>`).join('') + `<p class="hint">Likely fix: ${esc(hints.join(' '))}</p>`
        : '<p class="why">The three records agree.</p>') +
      `<div class="slips"><div class="slip"><h3>What the customer saw</h3><p>${esc(c.screen)}</p></div>
       <div class="slip"><h3>What the shop saved</h3><p class="${tone}">${shop}</p></div>
       <div class="slip"><h3>What the bank did</h3><p class="${tone}">${bank}${c.bank.length > 1 ? `<br>Net ₹${net}` : ''}</p></div></div>
       <div class="story${c.picture ? ' has-picture' : ''}">${c.picture ? `<figure><img src="${esc(c.picture)}" alt="The shop’s page at the end of this checkout"><figcaption>The customer’s screen</figcaption></figure>` : ''}<div class="lanes">${lanes(c.events)}</div></div>`;
  }

  /* Three vertical lines (phone, shop, bank) with each message drawn between them. */
  function lanes(events) {
    const X = {phone: 150, shop: 480, bank: 810}, W = 960;
    const BAD = '#bf2438', BLUE = '#1f4fa3', RULE = '#b9c8da';
    const tail = {lost: 'lost on the way', held: 'stuck on the way', reply_lost: 'reply lost', repeat: 'sent again', same: 'at the same moment', late: 'arrives late', slow: 'reply is slow', fake: 'fake, sent by a cheat'};
    let y = 62, out = '';
    for (const e of events) {
      if (e.type === 'message') {
        const a = X[e.from], b = X[e.to], dir = Math.sign(b - a), broken = e.outcome !== 'ok';
        const stops = e.outcome === 'lost' || e.outcome === 'held';
        const end = stops ? a + (b - a) * .62 : b - dir * 9, col = broken ? BAD : BLUE;
        const far = Math.abs(b - a) > 400;   /* phone to bank passes the shop: keep the words off its line */
        out += `<text x="${far ? (a + X.shop) / 2 : (a + b) / 2}" y="${y - 7}" text-anchor="middle" class="${broken ? 'broken' : ''}">${esc(e.text)}${broken ? ` (${tail[e.outcome]})` : ''}</text>
          <line x1="${a}" y1="${y}" x2="${end}" y2="${y}" stroke="${col}" stroke-width="2.5" ${stops ? 'stroke-dasharray="7 5"' : ''}/>` +
          (stops ? `<path d="M${end - 6} ${y - 6}l12 12m0 -12l-12 12" stroke="${col}" stroke-width="3"/>`
                 : `<path d="M${end + dir * 7} ${y}l${-dir * 12} -6v12z" fill="${col}"/>`);
        y += 38;
      } else if (e.type === 'record') {
        const bad = ['cancelled', 'failed', 'error', 'debit'].includes(e.tone), good = ['paid', 'shipped', 'refund', 'refunded'].includes(e.tone);
        const x = X[e.who], w = e.text.length * 7.6 + 24;
        out += `<rect x="${x - w / 2}" y="${y - 20}" width="${w}" height="26" rx="3" fill="${bad ? '#fbe3e6' : good ? '#dff1e8' : '#e6edf6'}"/>
          <text x="${x}" y="${y - 2}" text-anchor="middle" font-weight="600">${esc(e.text)}</text>`;
        y += 36;
      } else {
        const w = e.text.length * 7.6 + 40;
        out += `<line x1="20" y1="${y - 6}" x2="${W - 20}" y2="${y - 6}" stroke="${RULE}" stroke-dasharray="2 5"/>
          <rect x="${W / 2 - w / 2}" y="${y - 19}" width="${w}" height="26" fill="#fff"/>
          <text x="${W / 2}" y="${y - 1}" text-anchor="middle" class="time">${esc(e.text)}</text>`;
        y += 38;
      }
    }
    const head = Object.entries({phone: 'Customer’s phone', shop: 'Shop', bank: 'Bank'}).map(([k, t]) =>
      `<line x1="${X[k]}" y1="36" x2="${X[k]}" y2="${y - 14}" stroke="${RULE}" stroke-width="2"/><text x="${X[k]}" y="26" text-anchor="middle" class="head">${t}</text>`).join('');
    return `<svg viewBox="0 0 ${W} ${y}" role="img" aria-label="Step by step replay of this checkout">${head}${out}</svg>`;
  }

  /* The whole report file */
  function report(d, names) {
    const s = d.summary;
    return `<h2 class="big">${verdict(s)}</h2><div id="about">${about(d)}</div><div id="groups">${groups(s)}</div>` +
      Object.entries(names.journeys).map(([k, name]) => `<h2>${esc(name)}</h2><div class="scroll">${grid(d, names, k, -1)}</div>`).join('') +
      [...new Set(s.groups.map(g => g.cases[0]))].map(i => `<section class="page">${replay(d, i, names)}</section>`).join('');
  }

  return {esc, verdict, about, groups, grid, replay, report};
})();
