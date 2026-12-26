// ═══════════════════════════════════════════
//  BUDGET TAB
// ═══════════════════════════════════════════
async function loadBudgetTab() {
  const month = document.getElementById('budget-month').value || currentMonthStr();
  document.getElementById('budget-month').value = month;

  const tbody = document.getElementById('budget-tbody');
  tbody.innerHTML = '<tr><td colspan="4" class="empty-state">Loading…</td></tr>';

  try {
    const [budgets, summary] = await Promise.all([
      apiFetch(`${API}/budgets?month=${month}`),
      apiFetch(`${API}/spending/summary?month=${month}`),
    ]);

    const actualByCategory = {};
    // `spent` counts card charges and bank outflows as spending and refunds against it.
    summary.by_category.forEach(c => { actualByCategory[c.category] = c.spent; });

    const spendingCategories = categories.filter(c => !c.is_income);
    if (spendingCategories.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-state">No categories found.</td></tr>';
      return;
    }

    tbody.innerHTML = spendingCategories.map(cat => {
      const budget = budgets.find(b => b.category_id === cat.id);
      const budgetAmount = budget ? budget.amount : 0;
      const actual = actualByCategory[cat.name] || 0;
      const pct = budgetAmount > 0 ? Math.max(0, Math.min((actual / budgetAmount) * 100, 100)) : 0;
      const over = budgetAmount > 0 && actual > budgetAmount;
      return `
        <tr class="${over ? 'budget-row over' : ''}">
          <td>${cat.name}</td>
          <td>
            <input type="number" class="budget-amount-input" step="0.01"
                   value="${budgetAmount || ''}" placeholder="0.00"
                   onchange="saveBudget(${cat.id}, '${month}', this.value)">
          </td>
          <td>${actual < 0 ? '-' : ''}$${Math.abs(actual).toFixed(2)}</td>
          <td>
            <div class="progress-track">
              <div class="progress-fill ${over ? 'over' : ''}" style="width:${pct}%;"></div>
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-state">Failed to load budgets.</td></tr>';
  }
}

async function saveBudget(categoryId, month, amount) {
  const value = parseFloat(amount);
  if (isNaN(value) || value < 0) { showToast('⚠️ Enter a valid budget amount'); return; }
  try {
    await apiFetch(`${API}/budgets`, {
      method: 'POST',
      body: JSON.stringify({ category_id: categoryId, month, amount: value }),
    });
    showToast('✅ Budget saved');
    loadBudgetTab();
  } catch (e) { /* toast already shown */ }
}

