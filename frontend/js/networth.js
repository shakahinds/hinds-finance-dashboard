// ═══════════════════════════════════════════
//  NET WORTH TAB
// ═══════════════════════════════════════════
function monthStr(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function monthsAgo(n) {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth() - n, 1);
}

function netWorthRange() {
  const range = document.getElementById('nw-range').value;
  const now = new Date();
  switch (range) {
    case 'this_month':
      return { start: monthStr(now), end: monthStr(now) };
    case 'last_month': {
      const lm = monthsAgo(1);
      return { start: monthStr(lm), end: monthStr(lm) };
    }
    case '90_days':
      return { start: monthStr(monthsAgo(3)), end: monthStr(now) };
    case '1_year':
      return { start: monthStr(monthsAgo(12)), end: monthStr(now) };
    case 'ytd':
      return { start: `${now.getFullYear()}-01`, end: monthStr(now) };
    case 'last_year': {
      const y = now.getFullYear() - 1;
      return { start: `${y}-01`, end: `${y}-12` };
    }
    case 'custom': {
      const start = document.getElementById('nw-range-start').value;
      const end = document.getElementById('nw-range-end').value;
      if (!start || !end) return null; // wait until both chosen
      return { start, end };
    }
  }
  return null;
}

function onNetWorthRangeChange() {
  const isCustom = document.getElementById('nw-range').value === 'custom';
  document.getElementById('nw-custom-range').style.display = isCustom ? 'grid' : 'none';
  loadNetWorthData();
}

async function loadNetWorthTab() {
  if (!document.getElementById('nw-month').value) {
    document.getElementById('nw-month').value = currentMonthStr();
  }
  loadInsurancePolicies(); // independent card — fire and forget
  await loadNetWorthData();
}

async function loadNetWorthData(isRetry = false) {
  const range = netWorthRange();
  if (!range) return; // custom range with missing dates
  try {
    const params = new URLSearchParams({ start_month: range.start, end_month: range.end });
    const data = await apiFetch(`${API}/networth?${params.toString()}`);
    // A malformed response (missing/invalid totals) is treated exactly like
    // a fetch failure: error state, never an uncaught render exception.
    if (!data || typeof data !== 'object' || !data.totals || typeof data.totals !== 'object') {
      throw new Error('Malformed /api/networth response');
    }
    renderNetWorthSummary(data);
    renderNetWorthByType(data);
    renderNetWorthChart(data);
  } catch (e) {
    // One automatic retry after 1.5s smooths over transient failures (e.g.
    // the backend restarting while the page is open). After that, show an
    // explicit tappable error state — never leave the boxes on the stale
    // placeholder with no way to recover.
    if (!isRetry) {
      setTimeout(() => loadNetWorthData(true), 1500);
    } else {
      renderNetWorthSummaryError();
    }
  }
}

function renderNetWorthSummaryError() {
  for (const id of ['nw-total-assets', 'nw-total-liabilities', 'nw-total-net']) {
    const el = document.getElementById(id);
    el.textContent = 'Error — tap to retry';
    el.classList.add('stat-error');
    el.style.color = ''; // clear inline color (net worth box) so .stat-error wins
    el.onclick = retryNetWorthData;
  }
  document.getElementById('nw-unvested-note').style.display = 'none';
}

function clearNetWorthSummaryError() {
  for (const id of ['nw-total-assets', 'nw-total-liabilities', 'nw-total-net']) {
    const el = document.getElementById(id);
    el.classList.remove('stat-error');
    el.onclick = null;
  }
}

function retryNetWorthData() {
  for (const id of ['nw-total-assets', 'nw-total-liabilities', 'nw-total-net']) {
    document.getElementById(id).textContent = '…';
  }
  loadNetWorthData();
}

function renderNetWorthSummary(data) {
  // Defensive: a missing/malformed payload is an error state, never an
  // uncaught exception and never a silently blank/zeroed summary.
  const totals = data && data.totals;
  if (!totals || typeof totals !== 'object'
      || typeof totals.assets !== 'number'
      || typeof totals.liabilities !== 'number'
      || typeof totals.net_worth !== 'number') {
    renderNetWorthSummaryError();
    return;
  }
  clearNetWorthSummaryError();
  const fmt = v => `$${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  document.getElementById('nw-total-assets').textContent = fmt(totals.assets);
  document.getElementById('nw-total-liabilities').textContent = fmt(totals.liabilities);
  const netEl = document.getElementById('nw-total-net');
  netEl.textContent = fmt(totals.net_worth);
  netEl.style.color = totals.net_worth >= 0 ? 'var(--good)' : 'var(--bad)';
  // Unvested equity comp is reported separately by the API and deliberately
  // NOT part of net_worth — show it as an explicit annotation, never folded in.
  const noteEl = document.getElementById('nw-unvested-note');
  const unvested = data.unvested_equity_value || 0;
  if (unvested > 0) {
    noteEl.textContent = `+ ${fmt(unvested)} in unvested equity comp (not included)`;
    noteEl.style.display = 'block';
  } else {
    noteEl.style.display = 'none';
  }
}

const TYPE_LABELS = {
  checking: 'Checking', savings: 'Savings', credit: 'Credit',
  investment: 'Investment', retirement: 'Retirement', loan: 'Loan',
  real_estate: 'Real Estate', insurance: 'Insurance',
  '529': '529 College Savings', liabilities: 'Liabilities',
};

const POLICY_TYPE_LABELS = { term: 'Term', whole_life: 'Whole Life', disability: 'Disability (LTD)' };

async function loadInsurancePolicies() {
  // Insurance card: coverage (face amount) is informational ONLY and never
  // part of net worth; whole-life cash value is the only asset figure, and
  // it already flows into net worth via the account's normal snapshots.
  // The card stays hidden when there are no policies on file.
  const card = document.getElementById('insurance-card');
  try {
    const data = await apiFetch(`${API}/insurance-policies`);
    const hasPolicies = data.accounts.some(a => a.policies.length > 0);
    card.style.display = hasPolicies ? 'block' : 'none';
    if (!hasPolicies) return;

    const fmt0 = v => `$${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
    const tbody = document.getElementById('insurance-policies-tbody');
    // Disability policies replace income monthly rather than paying a lump
    // sum: show their monthly_benefit in the coverage column (face_amount is
    // null for them) and N/A cash value (like term — no asset).
    const coverageCell = p => {
      if (p.policy_type === 'disability') {
        return `${fmt0(p.monthly_benefit || 0)}<span style="font-size:0.8em;">/mo benefit</span>`;
      }
      return p.face_amount == null
        ? '—'
        : `${fmt0(p.face_amount)} <span style="font-size:0.8em;">coverage</span>`;
    };
    tbody.innerHTML = data.accounts.map(acct => acct.policies.map(p => `
      <tr>
        <td>${escapeHtml(p.insured_name)} <span style="color:var(--muted); font-size:0.85em;">(${escapeHtml(acct.account_name)})</span></td>
        <td>${POLICY_TYPE_LABELS[p.policy_type] || p.policy_type}</td>
        <td style="color:var(--muted);">${coverageCell(p)}</td>
        <td>${p.policy_type === 'whole_life'
          ? `<strong class="amount-pos">${fmt0(acct.cash_value)}</strong>`
          : '<span style="color:var(--muted);">N/A</span>'}</td>
        <td>${p.status ? escapeHtml(p.status.replace(/_/g, ' ')) : '—'}</td>
      </tr>`).join('')).join('');

    const s = data.summary;
    const disabilityPart = s.total_disability_monthly_benefit > 0
      ? `&nbsp;·&nbsp; Disability benefit: <span style="color:var(--muted);">${fmt0(s.total_disability_monthly_benefit)}/mo</span>`
      : '';
    document.getElementById('insurance-summary').innerHTML = `
      Total term coverage: <span style="color:var(--muted);">${fmt0(s.total_term_coverage)}</span>
      &nbsp;·&nbsp; Total whole life coverage: <span style="color:var(--muted);">${fmt0(s.total_whole_life_coverage)}</span>${disabilityPart}
      &nbsp;·&nbsp; <strong>Whole life cash value (in net worth): ${fmt0(s.total_whole_life_cash_value)}</strong>`;
  } catch (e) { /* toast already shown */ }
}

function renderNetWorthByType(data) {
  const tbody = document.getElementById('nw-by-type-tbody');
  const byType = data.by_type || [];
  if (byType.length === 0) {
    tbody.innerHTML = '<tr><td colspan="2" class="empty-state">No data for this range.</td></tr>';
    return;
  }
  tbody.innerHTML = byType.map(row => {
    const cls = row.total < 0 ? 'amount-neg' : 'amount-pos';
    return `<tr>
      <td>${TYPE_LABELS[row.type] || row.type}</td>
      <td class="${cls}">$${row.total.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
    </tr>`;
  }).join('');
}

function renderNetWorthChart(data) {
  renderChart('networth-line-chart', {
    type: 'line',
    data: {
      labels: data.net_worth_by_month.map(m => m.month),
      datasets: [{
        label: 'Net Worth',
        data: data.net_worth_by_month.map(m => m.net_worth),
        borderColor: '#3498db',
        backgroundColor: 'rgba(52,152,219,0.15)',
        fill: true,
        tension: 0.3,
      }],
    },
    options: { responsive: true, plugins: { legend: { display: false } } },
  });
}

async function submitNetWorth(event) {
  event.preventDefault();
  const statusEl = document.getElementById('nw-status');
  statusEl.textContent = '';
  statusEl.className = 'status-msg';

  const accountId = document.getElementById('nw-account').value;
  const month = document.getElementById('nw-month').value;
  const balance = parseFloat(document.getElementById('nw-balance').value);

  if (!accountId) { statusEl.textContent = 'Select or create an account first.'; statusEl.className = 'status-msg error'; return; }
  if (!month || isNaN(balance)) { statusEl.textContent = 'Fill in month and balance.'; statusEl.className = 'status-msg error'; return; }

  try {
    await apiFetch(`${API}/networth`, {
      method: 'POST',
      body: JSON.stringify({ month, account_id: parseInt(accountId), balance }),
    });
    statusEl.textContent = '✅ Balance saved.';
    statusEl.className = 'status-msg success';
    document.getElementById('nw-balance').value = '';
    loadNetWorthTab();
  } catch (e) {
    statusEl.textContent = `⚠️ ${e.message}`;
    statusEl.className = 'status-msg error';
  }
}

