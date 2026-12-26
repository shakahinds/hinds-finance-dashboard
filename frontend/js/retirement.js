// ═══════════════════════════════════════════
//  RETIREMENT TAB
// ═══════════════════════════════════════════
let retirementHasLinkedAccounts = false;
let retirementData = null;
const RET_DEFAULT_PEOPLE = [{ name: 'Shaka' }, { name: 'Candy' }];
const fmt0 = v => `$${Math.round(v).toLocaleString()}`;
// Ages in a projection row, '—' once a person is past their plan-to age.
const rowAges = (data, row) => data.people.map(p => {
  const age = row.ages[p.name];
  return age <= p.life_expectancy ? age : '—';
});
const fmtShort = v => {
  const a = Math.abs(v);
  if (a >= 1e6) return `$${(v / 1e6).toFixed(a >= 1e7 ? 1 : 2)}M`;
  if (a >= 1e3) return `$${Math.round(v / 1e3)}K`;
  return fmt0(v);
};

async function loadRetirementTab() {
  try {
    const [accountsData, data, baseline] = await Promise.all([
      apiFetch(`${API}/retirement/accounts`),
      apiFetch(`${API}/retirement`),
      apiFetch(`${API}/spending/baseline`),
    ]);
    renderSpendingBaseline(baseline);
    retirementHasLinkedAccounts = accountsData.has_linked_accounts;
    renderRetirementAccounts(accountsData, data);
    document.getElementById('ret-balance-fallback').style.display =
      retirementHasLinkedAccounts ? 'none' : 'block';
    renderPeopleForm(data ? data.people : RET_DEFAULT_PEOPLE);
    updateConversionInputs();
    if (data) {
      if (!retirementHasLinkedAccounts) {
        document.getElementById('ret-balance').value = data.current_balance;
      }
      document.getElementById('ret-spending').value = data.retirement_spending_monthly ?? '';
      document.getElementById('ret-other-income').value = data.other_income_monthly;
      for (const [id, key] of HOUSEHOLD_INPUTS) document.getElementById(id).value = data[key];
      document.getElementById('ret-conv-strategy').value = data.roth_conversion_strategy;
      document.getElementById('ret-withdrawal-order').value = data.withdrawal_order;
      document.getElementById('ret-spending-pattern').value = data.spending_pattern;
      document.getElementById('ret-conv-bracket').value = String(data.roth_conversion_bracket_pct);
      document.getElementById('ret-conv-stop').value = data.roth_conversion_stop_age ?? '';
      renderRetirementProjection(data);
    }
  } catch (e) { /* toast already shown */ }
}

// [input id, field] for the household's numeric assumptions.
const HOUSEHOLD_INPUTS = [
  ['ret-return', 'annual_return_pct'],
  ['ret-volatility', 'return_volatility_pct'],
  ['ret-inflation', 'inflation_pct'],
  ['ret-health-inflation', 'healthcare_inflation_pct'],
  ['ret-state-tax', 'state_tax_rate_pct'],
  ['ret-heir-tax', 'heir_tax_rate_pct'],
  ['ret-cg-tax', 'capital_gains_tax_rate_pct'],
  ['ret-cost-basis', 'taxable_cost_basis_pct'],
  ['ret-conv-amount', 'roth_conversion_annual'],
  ['ret-rsu-tax', 'rsu_vest_tax_rate_pct'],
  ['ret-guardrail-cut', 'guardrail_cut_pct'],
  ['ret-guardrail-trigger', 'guardrail_trigger_pct'],
];

function updateConversionInputs() {
  const strategy = document.getElementById('ret-conv-strategy').value;
  document.getElementById('ret-conv-bracket-wrap').style.display = strategy === 'fill_bracket' ? '' : 'none';
  document.getElementById('ret-conv-amount-wrap').style.display = strategy === 'fixed' ? '' : 'none';
  document.getElementById('ret-conv-stop-wrap').style.display = strategy === 'none' ? 'none' : '';
}

const PERSON_FIELDS = [
  ['birth_year', 'Birth year', 1],
  ['retirement_age', 'Retire at (age)', 1],
  ['life_expectancy', 'Plan to age', 1],
  ['contrib_pretax_monthly', 'Pre-tax $/mo (incl. match)', 0.01],
  ['contrib_roth_monthly', 'Roth $/mo', 0.01],
  ['contrib_taxable_monthly', 'Taxable $/mo', 0.01],
  ['ss_claim_age', 'SS claim age (62–70)', 1],
  ['ss_monthly_benefit', 'SS $/mo at that age (ssa.gov)', 1],
  ['pre_medicare_health_monthly', 'Health insurance $/mo until 65', 1],
];

function renderPeopleForm(people) {
  const el = document.getElementById('ret-people');
  const field = (i, p, [key, label, step]) => {
    const v = p[key] ?? (key === 'life_expectancy' ? 95 : '');
    return `<div><label for="ret-p${i}-${key}">${label}</label>
      <input type="number" id="ret-p${i}-${key}" step="${step}" value="${v}"></div>`;
  };
  el.innerHTML = people.map((p, i) => {
    const meta = p.current_age == null ? '' :
      `<span style="color:var(--muted); font-weight:400; font-size:0.8rem;">age ${p.current_age} · RMDs at ${p.rmd_age}</span>`;
    const review = p.needs_review ? ' <span class="ret-badge">needs review</span>' : '';
    const pairs = [];
    for (let k = 0; k < PERSON_FIELDS.length; k += 2) pairs.push(PERSON_FIELDS.slice(k, k + 2));
    return `<div class="ret-person" data-name="${p.name}">
      <h4><span>${p.name}${review}</span>${meta}</h4>
      ${pairs.map(pair => `<div class="form-row">${pair.map(f => field(i, p, f)).join('')}</div>`).join('')}
    </div>`;
  }).join('');
}

function readPeopleForm() {
  return [...document.querySelectorAll('#ret-people .ret-person')].map((card, i) => {
    const person = { name: card.dataset.name };
    for (const [key] of PERSON_FIELDS) {
      const raw = document.getElementById(`ret-p${i}-${key}`).value;
      person[key] = raw === '' ? null : Number(raw);
    }
    return person;
  }).filter(p => p.birth_year != null).map(p => ({
    ...p,
    life_expectancy: p.life_expectancy ?? 95,
    contrib_pretax_monthly: p.contrib_pretax_monthly ?? 0,
    contrib_roth_monthly: p.contrib_roth_monthly ?? 0,
    contrib_taxable_monthly: p.contrib_taxable_monthly ?? 0,
    pre_medicare_health_monthly: p.pre_medicare_health_monthly ?? 0,
  }));
}

// Today's spending from transactions, offered as the retirement spending goal.
function renderSpendingBaseline(b) {
  const el = document.getElementById('ret-baseline');
  if (!b || !b.months_used) { el.style.display = 'none'; return; }
  const monthName = ym => new Date(`${ym}-01T00:00:00`).toLocaleString(undefined, { month: 'short', year: 'numeric' });
  const label = c => c === 'Transfer' ? 'Payments to people' : c;
  const uncategorized = b.by_category.find(c => c.category === 'Uncategorized');
  const ef = b.emergency_fund;
  const efLine = ef && ef.months_covered != null
    ? `<div style="margin-top:0.4rem;">🛟 Emergency fund: <strong>${fmt0(ef.balance)}</strong> covers
       <strong style="color:${ef.months_covered >= 6 ? 'var(--good)' : ef.months_covered >= 3 ? '#f39c12' : 'var(--bad)'};">
       ${ef.months_covered} months</strong> of typical spending (3–6 is the usual target).</div>` : '';
  el.innerHTML = `
    <div>🧾 <strong>Your spending, ${monthName(b.window_start)} – ${monthName(b.window_end)}</strong>
      (${b.months_used} month${b.months_used === 1 ? '' : 's'} of checking + credit card transactions):
      typical month <strong>${fmt0(b.median_monthly)}</strong> (average ${fmt0(b.average_monthly)}),
      <strong>${fmt0(b.median_monthly_ex_mortgage)}</strong> without the mortgage.</div>
    <button type="button" class="btn secondary" onclick="useBaselineSpending(${Math.round(b.median_monthly)})">Use ${fmtShort(b.median_monthly)}/mo</button>
    <button type="button" class="btn secondary" onclick="useBaselineSpending(${Math.round(b.median_monthly_ex_mortgage)})">Use ${fmtShort(b.median_monthly_ex_mortgage)}/mo (mortgage paid off)</button>
    ${efLine}
    <details><summary>Average by category · card payments and transfers between your accounts are left out</summary>
      <div style="margin-top:0.35rem; columns: 2; column-gap: 2rem;">
        ${b.by_category.map(c => `<div style="display:flex; justify-content:space-between;"><span>${label(c.category)}</span><span>${fmt0(c.average_monthly)}</span></div>`).join('')}
      </div>
      ${uncategorized && uncategorized.average_monthly > 0.2 * b.average_monthly
        ? `<div style="margin-top:0.35rem;">${fmt0(uncategorized.average_monthly)}/mo is uncategorized — categorizing it on the Spending tab shows what will and won't continue in retirement.</div>` : ''}
    </details>`;
  el.style.display = 'block';
}

function useBaselineSpending(amount) {
  document.getElementById('ret-spending').value = amount;
  showToast('Spending goal filled in — Save & Project to apply');
}

async function useRentalIncome() {
  const property = accounts.find(a => a.type === 'real_estate');
  if (!property) { showToast('No real estate account yet'); return; }
  try {
    const summary = await apiFetch(`${API}/rental/summary?account_id=${property.id}`);
    const months = (summary.monthly_cashflow || []).length;
    if (!months) { showToast('No rental transactions this year yet'); return; }
    document.getElementById('ret-other-income').value = Math.round(summary.net_profit / months);
    showToast(`Average net rental income over ${months} month${months === 1 ? '' : 's'} — save to apply`);
  } catch (e) { /* toast already shown */ }
}

function renderRetirementAccounts(accountsData, plan) {
  const listEl = document.getElementById('ret-accounts-list');
  const noBalance = '<span style="color:var(--muted);">⚠️ no balance on file — add one in Net Worth</span>';
  // Accounts with a contribution-source breakdown (e.g. a 401k holding
  // Before-tax + Roth 401(k) + Company Match money) show an inline sub-list
  // of sources under the account row instead of just one lump number.
  const sourcesLine = a => !a.has_source_breakdown ? '' :
    `<div style="color:var(--muted); font-size:0.85rem; padding:0 0 0.35rem 1rem;">
       ${a.sources.map(s => `${s.source_name}: ${fmt0(s.balance)}`).join(' | ')}
     </div>`;
  const ownerTag = a => a.needs_owner
    ? ` <span class="ret-badge">⚠️ owner "${a.owner || 'none'}" isn't a person in the plan — counted under ${plan.people[0].name}</span>`
    : (a.owner ? ` <span style="color:var(--muted); font-size:0.85em;">(${a.owner})</span>` : '');
  const row = a =>
    `<div style="display:flex; justify-content:space-between; gap:1rem; padding:0.35rem 0;">
       <span>${a.name}${ownerTag(a)}</span>
       <span>${a.balance == null ? noBalance : fmt0(a.balance)}</span>
     </div>${sourcesLine(a)}`;

  // Unclassified retirement accounts bucket as pretax (matches backend).
  // Breakdown accounts can hold BOTH pretax and roth money; they are listed
  // in the section of their larger bucket (their sub-list shows the split).
  const bucketOf = a => a.has_source_breakdown
    ? (a.roth_balance > a.pretax_balance ? 'roth' : 'pretax')
    : (a.tax_treatment === 'roth' ? 'roth' : 'pretax');
  const pretax = accountsData.accounts.filter(a => bucketOf(a) === 'pretax');
  const roth = accountsData.accounts.filter(a => bucketOf(a) === 'roth');

  // RMD notice per person, within 10 years of their RMD age.
  const rmdNotice = (plan ? plan.people : [])
    .filter(p => p.pretax_total > 0 && p.years_until_rmd <= 10)
    .map(p => {
      const y = p.years_until_rmd;
      const when = y > 0 ? `${y} year${y === 1 ? '' : 's'} away` : 'already in effect';
      return `<p style="color:var(--muted); font-size:0.85rem; margin:0.25rem 0 0.5rem;">
        ℹ️ ${p.name}'s Required Minimum Distributions start at age ${p.rmd_age} — ${when}</p>`;
    }).join('');

  document.getElementById('ret-total-pretax').textContent = fmt0(accountsData.pretax_total);
  document.getElementById('ret-total-roth').textContent = fmt0(accountsData.roth_total);
  document.getElementById('ret-total-taxable').textContent = fmt0(accountsData.taxable_investable_total);

  if (!accountsData.has_linked_accounts) {
    listEl.innerHTML = '<p class="empty-state">No retirement or investment accounts yet — add them in Accounts, then log balances in Net Worth. Using manual balance entry below until then.</p>';
    return;
  }

  // Unvested stock units: not a balance yet, but the projection adds each
  // vest to the brokerage after tax.
  const vests = (plan && plan.rsu_vests) || [];
  const rsuTotal = vests.reduce((sum, v) => sum + v.value, 0);
  const rsuLine = !vests.length ? '' :
    `<div style="margin-top:0.5rem; color:var(--muted); font-size:0.9rem;">
      Unvested stock units: <strong>${fmt0(rsuTotal)}</strong> today, vesting
      ${vests.map(v => `${fmtShort(v.value)} in ${v.year}`).join(', ')} — added to the brokerage in the
      projection after ${plan.rsu_vest_tax_rate_pct}% tax at vest.
    </div>`;
  listEl.innerHTML = `
    <h3 style="margin-bottom:0.25rem;">Pre-Tax (401k/IRA)</h3>
    ${rmdNotice}
    ${pretax.length ? pretax.map(row).join('') : '<p class="empty-state">None</p>'}
    <h3 style="margin-top:1rem; margin-bottom:0.25rem;">Roth</h3>
    ${roth.length ? roth.map(row).join('') : '<p class="empty-state">None</p>'}
    <div style="margin-top:1rem; color:var(--muted); font-size:0.9rem;">
      Taxable investable assets (brokerage — retirement-relevant, not tax-advantaged):
      <strong>${fmt0(accountsData.taxable_investable_total)}</strong>
    </div>${rsuLine}`;
}

// Chart.js plugin: labeled vertical lines at chosen x indices.
const retMarkersPlugin = {
  id: 'retMarkers',
  afterDatasetsDraw(chart, _args, opts) {
    const { ctx, chartArea, scales } = chart;
    // Put each label on the first line where it overlaps no label already drawn.
    const placed = [];
    (opts.markers || []).map(m => ({ ...m, x: scales.x.getPixelForValue(m.index) }))
      .sort((a, b) => a.x - b.x)
      .forEach(m => {
        ctx.save();
        ctx.strokeStyle = m.color; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(m.x, chartArea.top); ctx.lineTo(m.x, chartArea.bottom); ctx.stroke();
        ctx.setLineDash([]); ctx.fillStyle = m.color; ctx.font = '11px -apple-system, sans-serif';
        ctx.textAlign = m.x > chartArea.right - 120 ? 'right' : 'left';
        const width = ctx.measureText(m.label).width;
        const x0 = ctx.textAlign === 'left' ? m.x + 4 : m.x - 4 - width;
        const box = { x0: x0 - 4, x1: x0 + width + 4 };
        let level = 0;
        while (placed.some(p => p.level === level && p.x0 < box.x1 && box.x0 < p.x1)) level++;
        placed.push({ ...box, level });
        ctx.fillText(m.label, m.x + (ctx.textAlign === 'left' ? 4 : -4), chartArea.top + 12 + level * 13);
        ctx.restore();
      });
  },
};

function renderRetirementProjection(data) {
  retirementData = data;
  if (!data) return;
  const projection = data.projection || [];
  const summary = data.summary;
  const nominal = document.getElementById('ret-nominal').checked;
  const infl = 1 + data.inflation_pct / 100;
  const scale = i => nominal ? 1 : 1 / Math.pow(infl, i);  // projection is nominal
  const mcScale = i => nominal ? Math.pow(infl, i) : 1;    // MC bands are real

  renderRetirementHeadline(data);
  renderRetirementWarnings(data);

  const markers = [];
  const idxOfYear = y => projection.findIndex(p => p.year === y);
  data.people.forEach(p => {
    const lastWork = idxOfYear(p.birth_year + p.retirement_age);
    if (lastWork > 0) markers.push({ index: lastWork, label: `${p.name} retires`, color: '#3498db' });
    const rmd = idxOfYear(p.birth_year + p.rmd_age);
    const beforeDepletion = !summary.depletion_year || p.birth_year + p.rmd_age < summary.depletion_year;
    if (rmd > 0 && p.pretax_total > 0 && beforeDepletion) markers.push({ index: rmd, label: `${p.name} RMDs`, color: '#9b59b6' });
  });
  if (summary.depletion_year) {
    markers.push({ index: idxOfYear(summary.depletion_year), label: 'Money runs out', color: '#ff453a' });
  }
  // RSU vests come from the projection rows, which already move stale or
  // undated vests to next year and drop vests after the plan ends.
  let rsuMarkers = 0;
  projection.forEach((p, i) => {
    if (i === 0 || !(p.rsu_vest_after_tax > 0)) return;
    markers.push({ index: i, label: `RSUs vest +${fmtShort(p.rsu_vest_after_tax * scale(i))}`, color: '#1abc9c' });
    rsuMarkers++;
  });

  const stacked = (label, key, color) => ({
    label, data: projection.map((p, i) => p[key] * scale(i)),
    borderColor: color, backgroundColor: color + '55', fill: true, tension: 0.25,
    pointRadius: 0, stack: 'buckets',
  });
  const datasets = [
    stacked('Pre-tax', 'pretax_balance', '#f39c12'),
    stacked('Roth', 'roth_balance', '#2ecc71'),
    stacked('Taxable', 'taxable_balance', '#3498db'),
  ];
  const mc = data.monte_carlo;
  if (mc) {
    const band = (label, key, dash) => ({
      label, data: mc.bands_real.map((b, i) => b[key] * mcScale(i)),
      borderColor: '#e5e5ea', borderDash: dash, borderWidth: 1.5, fill: false,
      pointRadius: 0, tension: 0.25, stack: label,
    });
    datasets.push(band('Typical markets (median)', 'p50', [2, 3]));
    datasets.push(band('Bad markets (10th pct)', 'p10', [6, 4]));
  }

  renderChart('retirement-line-chart', {
    type: 'line',
    data: { labels: projection.map(p => `${p.year} (${rowAges(data, p).join('/')})`), datasets },
    options: {
      responsive: true,
      aspectRatio: 2.4,
      interaction: { mode: 'index', intersect: false },
      scales: {
        y: { stacked: true, ticks: { callback: v => fmtShort(v) } },
        x: { ticks: { maxTicksLimit: 12 } },
      },
      plugins: {
        legend: { display: true },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${fmt0(c.raw)}` } },
        retMarkers: { markers },
      },
    },
    plugins: [retMarkersPlugin],
  });
  const names = data.people.map(p => p.name).join('/');
  document.getElementById('ret-chart-note').textContent =
    `Ages shown as ${names}. ${nominal ? 'Nominal dollars.' : `Today's dollars (${data.inflation_pct}% inflation).`}` +
    (mc ? ` Dashed lines: median and 10th-percentile outcome of ${mc.runs.toLocaleString()} simulated markets.` : '') +
    (rsuMarkers ? ' RSU markers show the amount added to the brokerage after tax at vest.' : '');

  renderRetirementYearTable(data);
  renderConversionComparison(data);
  renderSpendingPatternComparison(data);
}

function renderSpendingPatternComparison(data) {
  const card = document.getElementById('ret-pattern-card');
  const other = data.other_spending_pattern;
  if (!other || !data.monte_carlo) { card.style.display = 'none'; return; }
  const byPattern = {
    [data.spending_pattern]: { summary: data.summary, success: data.monte_carlo.success_pct },
    [other.spending_pattern]: { summary: other.summary, success: other.success_pct },
  };
  const c = byPattern.constant, s = byPattern.smile;
  const selected = ' <span class="ret-badge">in use</span>';
  document.getElementById('ret-pattern-h-constant').innerHTML =
    'Keeps pace with inflation' + (data.spending_pattern === 'constant' ? selected : '');
  document.getElementById('ret-pattern-h-smile').innerHTML =
    'Spending smile' + (data.spending_pattern === 'smile' ? selected : '');
  const successCell = v => `<strong style="color:${v >= 85 ? 'var(--good)' : v >= 70 ? '#f39c12' : 'var(--bad)'};">${Math.round(v)}%</strong>`;
  const lasts = x => x.depletion_year ? `until ${x.depletion_year}` : 'through the plan';
  const rows = [
    ['Chance of success', successCell(c.success), successCell(s.success)],
    ['Money lasts', lasts(c.summary), lasts(s.summary)],
    ['After-tax wealth at the end', fmt0(c.summary.after_tax_wealth_at_plan_end_real), fmt0(s.summary.after_tax_wealth_at_plan_end_real)],
    ['Lifetime taxes and penalties', fmt0(c.summary.lifetime_taxes_real), fmt0(s.summary.lifetime_taxes_real)],
  ];
  document.getElementById('ret-pattern-tbody').innerHTML =
    rows.map(r => `<tr>${r.map((v, i) => `<td${i ? '' : ' style="text-align:left;"'}>${v}</td>`).join('')}</tr>`).join('');
  card.style.display = 'block';
}

function renderConversionComparison(data) {
  const card = document.getElementById('ret-compare-card');
  const w = data.without_conversions;
  if (!w) { card.style.display = 'none'; return; }
  const s = data.summary;
  const money = v => fmt0(v);
  const diff = (a, b, goodWhenHigher) => {
    const d = a - b;
    if (Math.abs(d) < 0.5) return '<span style="color:var(--muted);">—</span>';
    const good = goodWhenHigher ? d > 0 : d < 0;
    return `<span style="color:${good ? 'var(--good)' : 'var(--bad)'};">${d > 0 ? '+' : '−'}${fmt0(Math.abs(d))}</span>`;
  };
  const pct = v => v == null ? '—' : `${Math.round(v)}%`;
  const lasts = x => x.depletion_year ? `until ${x.depletion_year}` : 'through the plan';
  const rows = [
    ['After-tax wealth at the end', money(s.after_tax_wealth_at_plan_end_real), money(w.after_tax_wealth_at_plan_end_real),
      diff(s.after_tax_wealth_at_plan_end_real, w.after_tax_wealth_at_plan_end_real, true)],
    ['Lifetime taxes and penalties', money(s.lifetime_taxes_real), money(w.lifetime_taxes_real),
      diff(s.lifetime_taxes_real, w.lifetime_taxes_real, false)],
    ['Largest yearly RMD', money(s.peak_rmd_real), money(w.peak_rmd_real), diff(s.peak_rmd_real, w.peak_rmd_real, false)],
    ['Total RMDs', money(s.total_rmds_real), money(w.total_rmds_real), diff(s.total_rmds_real, w.total_rmds_real, false)],
    ['Total converted to Roth', money(s.total_roth_conversions_real), money(0), ''],
    ['Chance of success', pct(data.monte_carlo && data.monte_carlo.success_pct), pct(data.without_conversions_success_pct), ''],
    ['Money lasts', lasts(s), lasts(w), ''],
  ];
  document.getElementById('ret-compare-tbody').innerHTML =
    rows.map(r => `<tr>${r.map((c, i) => `<td${i ? '' : ' style="text-align:left;"'}>${c}</td>`).join('')}</tr>`).join('');
  const gain = s.after_tax_wealth_at_plan_end_real - w.after_tax_wealth_at_plan_end_real;
  document.getElementById('ret-compare-verdict').innerHTML = Math.abs(gain) < 1000
    ? 'Converting makes little difference to what you end up with.'
    : gain > 0
      ? `<strong style="color:var(--good);">Converting comes out ahead by ${fmtShort(gain)}</strong> in after-tax wealth (today's dollars), mostly by paying tax at lower rates now instead of on large RMDs later.`
      : `<strong style="color:var(--bad);">Converting leaves you ${fmtShort(-gain)} worse off</strong> in after-tax wealth (today's dollars) — the tax paid now costs more than the later RMD tax it saves. Try a lower bracket.`;
  card.style.display = 'block';
}

function renderRetirementHeadline(data) {
  const s = data.summary;
  const set = (id, v) => { document.getElementById(id).textContent = v; };
  const agesText = row => data.people.map((p, i) => [p.name, rowAges(data, row)[i]])
    .filter(([, a]) => a !== '—').map(([n, a]) => `${n} ${a}`).join(', ');
  const lastRow = data.projection[data.projection.length - 1];
  if (!s.drawdown_configured) {
    set('ret-lasts', 'Set a spending goal');
    set('ret-lasts-sub', 'Enter retirement spending per month below');
    set('ret-success', '—');
    set('ret-success-sub', 'Needs a spending goal');
  } else if (s.depletion_year) {
    set('ret-lasts', `Until ${s.depletion_year}`);
    set('ret-lasts-sub', agesText({ ages: s.depletion_ages }));
  } else {
    set('ret-lasts', 'Through the plan');
    set('ret-lasts-sub', `${agesText(lastRow)} · ${fmtShort(s.balance_at_plan_end_real)} left (today's $)`);
  }
  document.getElementById('ret-lasts').style.color =
    s.drawdown_configured ? (s.depletion_year ? 'var(--bad)' : 'var(--good)') : '';
  if (data.monte_carlo) {
    const pct = data.monte_carlo.success_pct;
    set('ret-success', `${Math.round(pct)}%`);
    set('ret-success-sub', `of ${data.monte_carlo.runs.toLocaleString()} simulated markets last through the plan`);
    document.getElementById('ret-success').style.color =
      pct >= 85 ? 'var(--good)' : pct >= 70 ? '#f39c12' : 'var(--bad)';
  } else {
    document.getElementById('ret-success').style.color = '';
  }
  if (s.balance_at_first_retirement_real != null) {
    set('ret-at-retirement', fmtShort(s.balance_at_first_retirement_real));
    const coverage = s.income_coverage_pct != null
      ? ` · SS + other income covers ${Math.round(s.income_coverage_pct)}% of spending` : '';
    set('ret-at-retirement-sub', `end of ${s.first_retirement_year}${coverage}`);
  } else {
    set('ret-at-retirement', fmtShort(data.current_balance));
    set('ret-at-retirement-sub', 'already retired');
  }
}

function renderRetirementWarnings(data) {
  const warnings = [];
  data.people.filter(p => p.needs_review).forEach(p => warnings.push(
    `${p.name}'s numbers were copied from the old single-person plan — check them and save.`));
  if (data.summary.first_penalty_year) warnings.push(
    `Pre-tax money is withdrawn before age 59½ starting ${data.summary.first_penalty_year}, so a 10% penalty is applied. ` +
    `Adding taxable savings for those years avoids it (the 401(k) Rule of 55 isn't modeled).`);
  data.people.filter(p => p.retirement_age < 64 && !p.pre_medicare_health_monthly).forEach(p => warnings.push(
    `${p.name} retires before Medicare at 65 but has no health insurance cost entered — ` +
    `unsubsidized coverage for someone in their late 50s or early 60s is often $1,000–1,500 a month.`));
  if (!data.people.some(p => p.ss_claim_age && p.ss_monthly_benefit)) warnings.push(
    'No Social Security entered — add each person\'s estimate from their ssa.gov statement.');
  document.getElementById('ret-warnings').innerHTML =
    warnings.map(w => `<div class="ret-warning">⚠️ ${w}</div>`).join('');
}

function renderRetirementYearTable(data) {
  // Compact amounts so all columns fit; hover shows the exact figure.
  const compact = v => {
    const a = Math.abs(v);
    return a >= 1e6 ? `$${(v / 1e6).toFixed(2)}M` : a >= 1e3 ? `$${(v / 1e3).toFixed(1)}K` : fmt0(v);
  };
  const cell = v => v ? `<span title="${fmt0(v)}">${compact(v)}</span>` : '<span style="color:var(--muted);">—</span>';
  let drawdownSeen = false;
  document.getElementById('ret-year-tbody').innerHTML = data.projection.slice(1).map(p => {
    const classes = [];
    const warning = f => f === 'shortfall' || f.includes('penalty');
    if (p.flags.some(warning)) classes.push('flagged');
    if (p.phase === 'drawdown' && !drawdownSeen) { classes.push('drawdown-start'); drawdownSeen = true; }
    const note = f => f === 'shortfall' ? `<span style="color:var(--bad);">⚠️ short ${compact(p.shortfall)}</span>`
      : f.startsWith('RSUs vest') ? `<span style="color:var(--muted);">RSUs vest ${compact(p.rsu_vest)}</span>`
      : f.startsWith('Guardrail') ? `<span style="color:#f39c12;">${f.replace('Guardrail: spending cut', 'Guardrail −')}</span>`
      : `<span style="color:var(--bad);">${f.replace(': 10% early-withdrawal penalty', ': 10% penalty')}</span>`;
    const notes = p.flags.map(note).join('; ');
    return `<tr class="${classes.join(' ')}">
      <td>${p.year}</td><td>${rowAges(data, p).join('/')}</td>
      <td>${cell(p.need)}</td><td>${cell(p.healthcare)}</td><td>${cell(p.ss_income + p.other_income)}</td><td>${cell(p.rmd)}</td>
      <td>${cell(p.roth_conversion)}</td><td>${cell(p.withdrawal_taxable)}</td><td>${cell(p.withdrawal_pretax)}</td><td>${cell(p.withdrawal_roth)}</td>
      <td>${cell(p.taxes + p.penalties)}</td><td>${p.phase === 'drawdown' ? `${p.federal_marginal_rate}%` : cell(0)}</td><td>${cell(p.balance_real)}</td>
      <td>${notes}</td></tr>`;
  }).join('');
}

async function submitRetirement(event) {
  event.preventDefault();
  const statusEl = document.getElementById('ret-status');
  statusEl.textContent = '';
  statusEl.className = 'status-msg';
  const num = id => parseFloat(document.getElementById(id).value);
  const spendingRaw = document.getElementById('ret-spending').value;

  const stopRaw = document.getElementById('ret-conv-stop').value;
  const payload = {
    ...Object.fromEntries(HOUSEHOLD_INPUTS.map(([id, key]) => [key, num(id)])),
    roth_conversion_strategy: document.getElementById('ret-conv-strategy').value,
    withdrawal_order: document.getElementById('ret-withdrawal-order').value,
    spending_pattern: document.getElementById('ret-spending-pattern').value,
    roth_conversion_bracket_pct: num('ret-conv-bracket'),
    roth_conversion_stop_age: stopRaw === '' ? null : parseInt(stopRaw),
    retirement_spending_monthly: spendingRaw === '' ? null : parseFloat(spendingRaw),
    other_income_monthly: num('ret-other-income') || 0,
    people: readPeopleForm(),
  };
  if (!retirementHasLinkedAccounts) payload.current_balance = num('ret-balance');

  const optional = ['people', 'retirement_spending_monthly', 'roth_conversion_stop_age',
    'roth_conversion_strategy', 'withdrawal_order', 'spending_pattern'];
  const scalars = Object.entries(payload).filter(([k]) => !optional.includes(k));
  const badPerson = payload.people.find(p => p.retirement_age == null);
  if (scalars.some(([, v]) => isNaN(v)) || !payload.people.length || badPerson) {
    statusEl.textContent = badPerson
      ? `Enter ${badPerson.name}'s retirement age.`
      : 'Fill in the assumptions and at least one person\'s birth year.';
    statusEl.className = 'status-msg error';
    return;
  }

  try {
    const data = await apiFetch(`${API}/retirement`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    statusEl.textContent = '✅ Projection updated.';
    statusEl.className = 'status-msg success';
    renderPeopleForm(data.people);
    renderRetirementProjection(data);
    const accountsData = await apiFetch(`${API}/retirement/accounts`);
    renderRetirementAccounts(accountsData, data);
  } catch (e) {
    statusEl.textContent = `⚠️ ${e.message}`;
    statusEl.className = 'status-msg error';
  }
}

