// ═══════════════════════════════════════════
//  INVESTMENTS TAB
// ═══════════════════════════════════════════
const INVESTMENT_TYPES = ['investment', 'retirement', 'real_estate'];

async function loadInvestmentsTab() {
  await loadAccounts(); // refresh account list + selects
  loadEquityGrants(); // independent of the accounts table — fire and forget
  const tbody = document.getElementById('inv-accounts-tbody');
  const invAccounts = accounts.filter(a => INVESTMENT_TYPES.includes(a.type));
  if (invAccounts.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-state">No investment, retirement, or real estate accounts yet.</td></tr>';
    return;
  }
  tbody.innerHTML = invAccounts.map(a =>
    `<tr><td>${a.name}</td><td>${TYPE_LABELS[a.type] || a.type}</td><td>${a.owner || '—'}</td>
     <td id="inv-balance-${a.id}">…</td><td id="inv-asof-${a.id}">—</td></tr>`
  ).join('');

  try {
    const data = await apiFetch(`${API}/networth`);
    // Most recent snapshot per account (snapshots are ordered by month asc).
    const latest = {};
    (data.snapshots || []).forEach(s => {
      if (!latest[s.account_id] || s.month > latest[s.account_id].month) latest[s.account_id] = s;
    });
    invAccounts.forEach(a => {
      const snap = latest[a.id];
      const balEl = document.getElementById(`inv-balance-${a.id}`);
      const asOfEl = document.getElementById(`inv-asof-${a.id}`);
      if (snap) {
        balEl.textContent = `$${snap.balance.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        asOfEl.textContent = snap.month;
      } else {
        balEl.textContent = 'No snapshot';
      }
    });
  } catch (e) { /* toast already shown */ }
}

async function loadEquityGrants() {
  // Equity Compensation card: unvested RSUs are shown here but deliberately
  // NOT counted in net worth (not owned/sellable yet). The card stays hidden
  // when there are no grants on file.
  const card = document.getElementById('equity-comp-card');
  try {
    const data = await apiFetch(`${API}/equity-grants`);
    const hasGrants = data.accounts.some(a => a.grants.length > 0);
    card.style.display = hasGrants ? 'block' : 'none';
    if (!hasGrants) return;

    const fmt0 = v => `$${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
    const qty = v => v.toLocaleString(undefined, { maximumFractionDigits: 3 });
    const tbody = document.getElementById('equity-grants-tbody');
    tbody.innerHTML = data.accounts.map(acct => acct.grants.map(g => `
      <tr>
        <td>${g.award_year} Year End Award${data.accounts.length > 1 ? ` <span style="color:var(--muted); font-size:0.85em;">(${acct.account_name})</span>` : ''}</td>
        <td>$${g.grant_price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
        <td>${qty(g.vested_quantity)}</td>
        <td>${qty(g.unvested_quantity)}</td>
        <td>${qty(g.vested_quantity + g.unvested_quantity)}</td>
        <td>${fmt0(g.current_value)}</td>
        <td>${g.next_vest_date || '—'}</td>
      </tr>`).join('')).join('');

    const s = data.summary;
    document.getElementById('equity-summary').innerHTML = `
      <strong>Total unvested: ${fmt0(s.total_unvested_value)}</strong>
      <span style="color:var(--muted);">— not included in net worth (unvested shares aren't owned yet)</span>
      ${s.total_vested_value > 0 ? `<br>Total vested: ${fmt0(s.total_vested_value)} (counted in net worth via the account balance)` : ''}
      ${s.next_vest_date ? `<br>Next vest date: ${s.next_vest_date}` : ''}`;
  } catch (e) { /* toast already shown */ }
}

async function submitHoldingsImport(event) {
  event.preventDefault();
  await detectImportAccounts('hold');
}

async function loadHoldings(accountId) {
  try {
    const holdings = await apiFetch(`${API}/holdings?account_id=${accountId}`);
    const wrap = document.getElementById('holdings-table-wrap');
    const tbody = document.getElementById('holdings-tbody');
    const account = accounts.find(a => String(a.id) === String(accountId));
    document.getElementById('holdings-table-title').textContent =
      `Holdings${account ? ` — ${account.name}` : ''}`;
    wrap.style.display = 'block';
    if (holdings.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-state">No holdings for this account.</td></tr>';
      return;
    }
    const num = (v, digits = 2) => v == null ? '—'
      : v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
    tbody.innerHTML = holdings.map(h => `
      <tr>
        <td>${h.symbol}</td>
        <td>${h.description || '—'}</td>
        <td>${h.shares == null ? '—' : h.shares.toLocaleString(undefined, { maximumFractionDigits: 4 })}</td>
        <td>${h.price == null ? '—' : '$' + num(h.price)}</td>
        <td>${h.value == null ? '—' : '$' + num(h.value)}</td>
        <td>${h.as_of_date}</td>
      </tr>
    `).join('');
  } catch (e) { /* toast already shown */ }
}

async function createRealEstateAccount() {
  const name = document.getElementById('re-new-account-name').value.trim();
  if (!name) { showToast('⚠️ Enter an account name'); return; }
  try {
    const account = await apiFetch(`${API}/accounts`, {
      method: 'POST',
      body: JSON.stringify({ name, type: 'real_estate' }),
    });
    accounts.push(account);
    renderAccountSelects();
    document.getElementById('re-account').value = account.id;
    document.getElementById('re-new-account-name').value = '';
    document.getElementById('re-new-account').classList.remove('active');
    showToast(`✅ Account "${account.name}" created`);
    loadInvestmentsTab();
  } catch (e) { /* toast already shown */ }
}

async function submitRealEstate(event) {
  event.preventDefault();
  const statusEl = document.getElementById('re-status');
  statusEl.textContent = '';
  statusEl.className = 'status-msg';

  const accountId = document.getElementById('re-account').value;
  const value = parseFloat(document.getElementById('re-value').value);
  if (!accountId) { statusEl.textContent = 'Select or create a real estate account first.'; statusEl.className = 'status-msg error'; return; }
  if (isNaN(value)) { statusEl.textContent = 'Enter a valid value.'; statusEl.className = 'status-msg error'; return; }

  try {
    await apiFetch(`${API}/networth`, {
      method: 'POST',
      body: JSON.stringify({ month: currentMonthStr(), account_id: parseInt(accountId), balance: value }),
    });
    statusEl.textContent = '✅ Value saved for this month.';
    statusEl.className = 'status-msg success';
    document.getElementById('re-value').value = '';
    loadInvestmentsTab();
  } catch (e) {
    statusEl.textContent = `⚠️ ${e.message}`;
    statusEl.className = 'status-msg error';
  }
}

