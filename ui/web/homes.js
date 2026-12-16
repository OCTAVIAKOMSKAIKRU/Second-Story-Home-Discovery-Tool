/* Homes components. Two modes:
   budget: the buyer's price ceiling and how the snapshot splits against it.
   cards:  listings ranked by monthly cost against income, with shortlist toggles.
   Every figure is computed in Python (logic/affordability.py); this file only draws and animates. */
export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  const root = rootOf(parentElement, 'ss-homes');
  const ui = UI[data.key] || (UI[data.key] = { shown: 12, open: {}, animated: false });
  const first = data.animate && !ui.animated; ui.animated = true;
  const LBL = { comfortable: 'Comfortable', stretch: 'Stretch', over: 'Over budget', unknown: 'Price on request' };
  const SEEN = { live: 'Seen for sale ', recent: 'Last seen ', under_offer: 'Under offer, seen ', stale: 'Not seen since ', sold: 'Sold, seen ' };
  const seenText = r => SEEN[r.availability] + r.seen.replace(/^on /, '');
  const pct = v => (v * 100).toFixed(1).replace('.0', '') + '%';
  // Motion engine: GSAP when it loaded and motion is welcome; otherwise motion.js (which renders final values when CALM).
  const G = !CALM && (typeof GSAP_LIB !== 'undefined' && GSAP_LIB);
  const M = G ? {
    countTo: (el, v, fmt, delay) => { const o = { v: 0 }; el.textContent = fmt(0); G.to(o, { v, duration: 1.2, delay: delay || 0, ease: 'expo.out', onUpdate: () => { el.textContent = fmt(o.v); } }); },
    rise: (nodes, each) => G.from(nodes, { y: 22, opacity: 0, duration: .7, ease: 'expo.out', stagger: (each || 60) / 1000, clearProps: 'transform,opacity' }),
    grow: (el, prop, from, to, delay) => { el.style[prop] = to; G.from(el, { [prop]: from, duration: 1.1, delay: delay || 0, ease: 'expo.out' }); },
  } : { countTo, rise, grow };

  if (data.mode === 'budget') {
    const c = data.counts, tot = Math.max(1, data.total);
    root.innerHTML = `
      <div class="hero"><span class="k">Your ceiling at ${pct(data.max_share)} of gross income</span>
        <b class="big" data-v="${data.ceiling}"></b>
        <p>Repayment of about <strong>${R0(data.repay_budget)}</strong> a month over ${data.term} years at ${data.rate}%,
        plus your ${R0(data.extras)} monthly extras, with a ${R0(data.deposit)} deposit.</p></div>
      <div class="split" role="img" aria-label="${c.comfortable} comfortable, ${c.stretch} stretch, ${c.over} over budget, ${c.unknown} price on request">
        ${['comfortable', 'stretch', 'over', 'unknown'].map(v => `<i class="${v}" style="--w:${(c[v] / tot) * 100}%"></i>`).join('')}</div>
      <div class="lg">${['comfortable', 'stretch', 'over', 'unknown'].map(v => `<span><i class="${v}"></i>${LBL[v]} <b>${c[v]}</b></span>`).join('')}</div>`;
    if (first) { M.countTo(root.querySelector('.big'), data.ceiling, R0, .15); if (G) G.from(root.querySelector('.hero'), { y: 18, opacity: 0, duration: .8, ease: 'expo.out' }); }
    else root.querySelector('.big').textContent = R0(data.ceiling);
    if (first) root.querySelectorAll('.split i').forEach((n, i) => M.grow(n, 'width', '0%', n.style.getPropertyValue('--w'), .3 + i * .12));
    else root.querySelectorAll('.split i').forEach(n => n.style.width = n.style.getPropertyValue('--w'));
    return;
  }

  // cards
  const scale = v => Math.min(100, (v / 0.5) * 100);          // bar runs 0..50% of income
  const card = r => {
    const known = r.verdict !== 'unknown';
    const facts = [r.beds ? `${r.beds} bed` : null, r.baths ? `${r.baths} bath` : null, r.parking ? `${r.parking} parking` : null].filter(Boolean).join(' · ');
    return `<article class="card ${r.verdict}" data-id="${esc(r.id)}">
      <header><span class="chip ${r.verdict}">${LBL[r.verdict]}</span>${r.availability === 'stale' || r.availability === 'sold' ? '<span class="chip gone">Likely gone</span>' : ''}${r.availability === 'under_offer' ? '<span class="chip offer">Under offer</span>' : ''}${r.reduced ? '<span class="tag">Price reduced</span>' : ''}${r.rent_local && r.buy_minus_rent <= 0 ? `<span class="tag" title="Median advertised rent of ${r.rent_n} similar homes (${esc(r.rent_band)}) in this suburb.">≤ local rent</span>` : ''}${r.kw_power ? '<span class="tag" title="The listing text mentions solar, inverter, backup or battery. Not verified.">Mentions backup power</span>' : ''}</header>
      <p class="seen ${r.availability}"><i aria-hidden="true"></i>${esc(seenText(r))}</p>
      <h3>${esc(r.title)}</h3><p class="where">${esc(r.suburb || 'Suburb unknown')}${r.town ? ', ' + esc(r.town) : ''}${facts ? ' · ' + esc(facts) : ''}</p>
      <div class="nums"><div><span>Price</span><b>${known ? R0(r.price) : '—'}</b></div>
        <div><span>Per month, all-in</span><b class="m" data-v="${known ? r.monthly_total : 0}">${known ? '' : '—'}</b></div></div>
      ${known ? `<div class="bar" role="img" aria-label="${pct(r.share)} of your gross income">
          <i style="--w:${scale(r.share)}%"></i><s class="t25" style="left:${scale(data.comfortable)}%"></s><s class="t30" style="left:${scale(data.max)}%"></s></div>
        <p class="share"><b>${pct(r.share)}</b> of gross income · bank guideline ${pct(data.max)}</p>` : '<p class="share">Ask the agent for the price before comparing.</p>'}
      ${known ? `<button type="button" class="more" aria-expanded="${!!ui.open[r.id]}" data-open="${esc(r.id)}">Cost breakdown</button>
      <dl class="bd" ${ui.open[r.id] ? '' : 'hidden'}>
        <dt>Bond repayment</dt><dd>${R0(r.repayment)}</dd><dt>Your monthly extras</dt><dd>${R0(r.extras)}</dd>
        <dt>Transfer duty</dt><dd>${R0(r.transfer_duty)}</dd><dt>Cash upfront (deposit + duty)</dt><dd>${R0(r.upfront_cash)}</dd>
        <dt>Income that keeps it under ${pct(data.max)}</dt><dd>${R0(r.income_needed)}</dd>
        ${r.deposit_gap > 0 ? `<dt>Extra deposit to get there</dt><dd>${R0(r.deposit_gap)}</dd>` : ''}
        <dt>Interest over the term</dt><dd>${R0(r.total_interest)}</dd>
        ${r.rent_local ? `<dt>Similar homes here rent for <em>median, ${esc(r.rent_band)}, ${r.rent_n} adverts</em></dt><dd>${R0(r.rent_local)}</dd>
        <dt>Buying vs that rent, a month</dt><dd>${r.buy_minus_rent <= 0 ? R0(-r.buy_minus_rent) + ' less' : R0(r.buy_minus_rent) + ' more'}</dd>` : ''}
        ${r.my_rent ? `<dt>Vs the ${R0(r.my_rent)} rent you pay now</dt><dd>${r.buy_minus_my_rent <= 0 ? R0(-r.buy_minus_my_rent) + ' less' : R0(r.buy_minus_my_rent) + ' more'}</dd>` : ''}
        ${r.rent_local ? '' : `<dt>Rent benchmark <em>assumption</em></dt><dd>${R0(r.rent_benchmark)}</dd>`}</dl>` : ''}
      <footer><button type="button" class="sl" data-sl="${esc(r.id)}" aria-pressed="${r.shortlisted}">${r.shortlisted ? 'Shortlisted ✓' : 'Shortlist'}</button>
        <button type="button" class="pv" data-pv="${esc(r.id)}">Preview</button></footer></article>`;
  };
  function draw(anim) {
    const rows = data.rows.slice(0, ui.shown);
    root.innerHTML = rows.length ? `<div class="grid">${rows.map(card).join('')}</div>
      ${data.rows.length > ui.shown ? `<button type="button" class="showmore">Show ${Math.min(12, data.rows.length - ui.shown)} more of ${data.rows.length - ui.shown}</button>` : ''}
      <div class="sr sr-live" aria-live="polite"></div>` : '<p class="none">No listings match these filters.</p>';
    root.querySelectorAll('.card').forEach(c => {
      const m = c.querySelector('.m'); if (m && m.dataset.v > 0) { if (anim) M.countTo(m, Number(m.dataset.v), R0, .2); else m.textContent = R0(Number(m.dataset.v)); }
      const b = c.querySelector('.bar i'); if (b) { if (anim && !CALM) M.grow(b, 'width', '0%', b.style.getPropertyValue('--w'), .25); else b.style.width = b.style.getPropertyValue('--w'); }
    });
    if (anim) M.rise(root.querySelectorAll('.card'), 50);
  }
  draw(first);
  root.onclick = e => {
    const t = e.target.closest('button'); if (!t) return;
    if (t.dataset.open) { ui.open[t.dataset.open] = !ui.open[t.dataset.open]; const dl = t.nextElementSibling; dl.hidden = !ui.open[t.dataset.open]; t.setAttribute('aria-expanded', !dl.hidden); return; }
    if (t.dataset.pv) { setTriggerValue('preview', t.dataset.pv); return; }
    if (t.dataset.sl) { t.disabled = true; t.textContent = 'Saving…'; setTriggerValue('toggle', t.dataset.sl); return; }
    if (t.classList.contains('showmore')) { const from = ui.shown; ui.shown += 12; draw(false); M.rise([].slice.call(root.querySelectorAll('.card'), from), 40); announce(root, 'More listings shown'); }
  };
}
