// ═══════════════════════════════════════════
//  RENTAL TAB
// ═══════════════════════════════════════════
const fmtMoney = v => `$${(v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

async function loadRentalTab() {
  await loadAccounts();
  if (!document.getElementById('rental-year').value) {
    document.getElementById('rental-year').value = new Date().getFullYear();
  }
  const accountId = document.getElementById('rental-account').value;
  if (!accountId) {
    document.getElementById('rental-txn-tbody').innerHTML =
      '<tr><td colspan="5" class="empty-state">Create a real estate account in the Investments tab first.</td></tr>';
    return;
  }
  await Promise.all([loadRentalConfig(accountId), loadRentalSummary(accountId)]);
}

async function loadRentalConfig(accountId) {
  try {
    const cfg = await apiFetch(`${API}/rental/config?account_id=${accountId}`);
    document.getElementById('rental-cfg-rent').value = cfg.monthly_rent ?? '';
    document.getElementById('rental-cfg-price').value = cfg.purchase_price ?? '';
    document.getElementById('rental-cfg-notes').value = cfg.notes ?? '';
  } catch (e) { /* toast already shown */ }
}

async function submitRentalConfig(event) {
  event.preventDefault();
  const statusEl = document.getElementById('rental-cfg-status');
  statusEl.textContent = ''; statusEl.className = 'status-msg';
  const accountId = document.getElementById('rental-account').value;
  if (!accountId) { statusEl.textContent = 'Select a real estate account first.'; statusEl.className = 'status-msg error'; return; }
  const rent = document.getElementById('rental-cfg-rent').value;
  const price = document.getElementById('rental-cfg-price').value;
  try {
    await apiFetch(`${API}/rental/config`, {
      method: 'POST',
      body: JSON.stringify({
        account_id: parseInt(accountId),
        monthly_rent: rent === '' ? null : parseFloat(rent),
        purchase_price: price === '' ? null : parseFloat(price),
        notes: document.getElementById('rental-cfg-notes').value || null,
      }),
    });
    statusEl.textContent = '✅ Config saved.'; statusEl.className = 'status-msg success';
    loadRentalSummary(accountId);
  } catch (e) {
    statusEl.textContent = `⚠️ ${e.message}`; statusEl.className = 'status-msg error';
  }
}

async function loadRentalSummary(accountId) {
  const year = document.getElementById('rental-year').value || new Date().getFullYear();
  try {
    const data = await apiFetch(`${API}/rental/summary?account_id=${accountId}&year=${year}`);
    document.getElementById('rental-income').textContent = fmtMoney(data.annualized_income);
    document.getElementById('rental-expenses').textContent = fmtMoney(data.annualized_expenses);
    document.getElementById('rental-profit').textContent = fmtMoney(data.annualized_net_profit);
    document.getElementById('rental-value').textContent = data.property_value ? fmtMoney(data.property_value) : '—';
    document.getElementById('rental-gross-yield').textContent = data.gross_rental_yield_pct != null ? `${data.gross_rental_yield_pct}%` : '—';
    document.getElementById('rental-net-yield').textContent = data.net_rental_yield_pct != null ? `${data.net_rental_yield_pct}%` : '—';

    renderChart('rental-expense-chart', {
      type: 'pie',
      data: {
        labels: data.expense_by_category.map(c => c.category),
        datasets: [{ data: data.expense_by_category.map(c => c.total), backgroundColor: PALETTE }],
      },
      options: { responsive: true, plugins: { legend: { position: 'bottom' } } },
    });

    renderChart('rental-cashflow-chart', {
      type: 'bar',
      data: {
        labels: data.monthly_cashflow.map(m => m.month),
        datasets: [
          { label: 'Income', data: data.monthly_cashflow.map(m => m.income), backgroundColor: '#30d158' },
          { label: 'Expenses', data: data.monthly_cashflow.map(m => -m.expenses), backgroundColor: '#ff453a' },
        ],
      },
      options: { responsive: true, plugins: { legend: { position: 'bottom' } }, scales: { x: { stacked: true }, y: { stacked: true } } },
    });

    renderRentalTransactions(data.transactions);
  } catch (e) { /* toast already shown */ }
}

function renderRentalTransactions(transactions) {
  const tbody = document.getElementById('rental-txn-tbody');
  if (!transactions || transactions.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-state">No rent/expense entries logged for this year yet.</td></tr>';
    return;
  }
  tbody.innerHTML = transactions.slice().reverse().map(t => {
    const amountClass = t.amount < 0 ? 'amount-neg' : 'amount-pos';
    return `
      <tr>
        <td>${t.date}</td>
        <td>${t.description}</td>
        <td>${t.category || '—'}</td>
        <td class="${amountClass}">${fmtMoney(t.amount)}</td>
        <td><button class="btn-link" onclick="deleteRentalTransaction(${t.id})">Delete</button></td>
      </tr>
    `;
  }).join('');
}

async function submitRentalTransaction(event) {
  event.preventDefault();
  const statusEl = document.getElementById('rental-txn-status');
  statusEl.textContent = ''; statusEl.className = 'status-msg';
  const accountId = document.getElementById('rental-account').value;
  if (!accountId) { statusEl.textContent = 'Select a real estate account first.'; statusEl.className = 'status-msg error'; return; }

  const payload = {
    account_id: parseInt(accountId),
    date: document.getElementById('rental-txn-date').value.trim(),
    description: document.getElementById('rental-txn-desc').value.trim(),
    amount: parseFloat(document.getElementById('rental-txn-amount').value),
    category: document.getElementById('rental-txn-category').value.trim() || null,
  };
  if (!payload.date || !payload.description || isNaN(payload.amount)) {
    statusEl.textContent = 'Fill in date, description, and amount.'; statusEl.className = 'status-msg error'; return;
  }

  try {
    await apiFetch(`${API}/transactions`, { method: 'POST', body: JSON.stringify(payload) });
    statusEl.textContent = '✅ Entry added.'; statusEl.className = 'status-msg success';
    document.getElementById('rental-txn-desc').value = '';
    document.getElementById('rental-txn-amount').value = '';
    document.getElementById('rental-txn-category').value = '';
    loadRentalSummary(accountId);
  } catch (e) {
    statusEl.textContent = `⚠️ ${e.message}`; statusEl.className = 'status-msg error';
  }
}

async function deleteRentalTransaction(id) {
  const accountId = document.getElementById('rental-account').value;
  try {
    await apiFetch(`${API}/transactions/${id}`, { method: 'DELETE' });
    showToast('✅ Entry deleted');
    loadRentalSummary(accountId);
  } catch (e) { /* toast already shown */ }
}

