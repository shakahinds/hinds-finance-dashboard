// ═══════════════════════════════════════════
//  HOME TAB
//  Whole dollars, minus before the dollar sign; only Home uses this format.
// ═══════════════════════════════════════════
const HOME_BLOCKS = ['networth', 'cashflow', 'budget', 'retirement', 'attention'];
const HOME_CAPTIONS = {
  networth: 'Net worth', cashflow: 'Income and spending', budget: 'Budget',
  retirement: 'Chance of success', attention: 'Needs attention',
};

function homeMoney(v) {
  const dollars = Math.round(v);
  return `${dollars < 0 ? '-' : ''}$${Math.abs(dollars).toLocaleString('en-US')}`;
}

function homeChange(v) {
  return `${Math.round(v) >= 0 ? '+' : ''}${homeMoney(v)}`;
}

function homeMonth(ym, withYear = true) {
  const [year, month] = ym.split('-').map(Number);
  const name = new Date(year, month - 1, 1).toLocaleString('en-US', { month: 'long' });
  return withYear ? `${name} ${year}` : name;
}

function homeLink(label, tab, month) {
  const arg = month ? `, '${month}'` : '';
  return `<button class="btn-link" onclick="openFromHome('${tab}'${arg})">${escapeHtml(label)}</button>`;
}

function openFromHome(tab, month) {
  if (month && tab === 'spending') document.getElementById('spending-month').value = month;
  if (month && tab === 'budget') document.getElementById('budget-month').value = month;
  showTab(tab);
}

function setHomeBlock(key, body, link = '') {
  document.getElementById(`home-${key}`).innerHTML =
    `<div class="home-caption">${HOME_CAPTIONS[key]}</div>${body}` +
    (link ? `<div class="home-links">${link}</div>` : '');
}

// Each load gets a number; only the latest one may draw, so a slow earlier
// response never replaces newer figures or the error state.
let homeLoad = 0;

async function loadHomeTab() {
  const load = ++homeLoad;
  document.getElementById('home-error').style.display = 'none';
  document.getElementById('home-grid').style.display = '';
  HOME_BLOCKS.forEach(key => setHomeBlock(key, '<div class="home-line home-muted">Loading…</div>'));
  let home;
  try {
    home = await apiFetch(`${API}/home`);
  } catch (e) {
    if (load !== homeLoad) return;
    HOME_BLOCKS.forEach(key => { document.getElementById(`home-${key}`).innerHTML = ''; });
    document.getElementById('home-grid').style.display = 'none';
    document.getElementById('home-error').style.display = '';
    return;
  }
  if (load !== homeLoad) return;
  renderHomeNetWorth(home.net_worth);
  renderHomeCashFlow(home.month, home.cash_flow);
  renderHomeBudget(home.month, home.budget);
  renderHomeRetirement(home.retirement);
  renderHomeAttention(home.attention);
}

function renderHomeNetWorth(nw) {
  if (!nw) {
    setHomeBlock('networth', '<div class="home-line home-muted">No balances on file yet.</div>');
    return;
  }
  const change = (v, span) => v == null ? '' :
    `<div class="home-line ${v >= 0 ? 'home-good' : 'home-bad'}">${homeChange(v)} in ${span}</div>`;
  setHomeBlock('networth',
    `<div class="home-big">${homeMoney(nw.total)}</div>
     <div class="home-line home-muted">as of ${homeMonth(nw.as_of_month)}</div>
     ${change(nw.change_1m, '1 month')}${change(nw.change_12m, '12 months')}`,
    homeLink('Open Net Worth', 'networth'));
}

function renderHomeCashFlow(month, flow) {
  if (!flow) {
    setHomeBlock('cashflow', '<div class="home-line home-muted">No full month of transactions yet.</div>');
    return;
  }
  const prev = flow.previous;
  // moreIsGood: more income is good for the household, more spending is not.
  const figure = (label, value, before, moreIsGood) => {
    let note;
    if (!prev) {
      note = `<span class="home-muted">no ${homeMonth(previousMonth(month), false)} transactions to compare</span>`;
    } else {
      const diff = Math.round(value - before);
      const name = homeMonth(prev.month, false);
      if (diff === 0) note = `<span class="home-muted">same as ${name}</span>`;
      else {
        const good = (diff > 0) === moreIsGood;
        note = `<span class="${good ? 'home-good' : 'home-bad'}">${homeMoney(Math.abs(diff))} ${diff > 0 ? 'more' : 'less'} than ${name}</span>`;
      }
    }
    return `<div class="home-figure"><span>${label}</span><span class="home-amount">${homeMoney(value)}</span></div>
            <div class="home-line" style="text-align:right;">${note}</div>`;
  };
  setHomeBlock('cashflow',
    `<h2>${homeMonth(month)}</h2>
     ${figure('Income', flow.income, prev && prev.income, true)}
     ${figure('Spending', flow.spending, prev && prev.spending, false)}`,
    homeLink('Open Spending', 'spending', month));
}

function previousMonth(ym) {
  const [year, month] = ym.split('-').map(Number);
  const d = new Date(year, month - 2, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function renderHomeBudget(month, budget) {
  if (!budget) {
    setHomeBlock('budget', '<div class="home-line home-muted">No full month of transactions yet.</div>');
    return;
  }
  const link = homeLink('Open Budget', 'budget', month);
  const n = budget.categories.length;
  if (n === 0) {
    setHomeBlock('budget',
      `<h2>${homeMonth(month)}</h2><div class="home-line home-muted">No budgets set for ${homeMonth(month)}.</div>`,
      link);
    return;
  }
  // The bar follows the actual share, so $100.25 of $100 is full and red;
  // only the label is rounded. A refund can make it negative: an empty bar.
  // Red compares the API's cent amounts, not the share: 163.89 / 163.89
  // computes to just over 100 in floating point.
  const share = 100 * budget.spent / budget.budgeted;
  const overBudget = budget.spent > budget.budgeted;
  const over = budget.categories.filter(c => c.over);
  const summary = over.length
    ? `<div class="home-line">${budget.over_count} of ${n} categories over budget</div>` +
      over.map(c => `<div class="home-line home-bad">${escapeHtml(c.category)}: ${homeMoney(c.spent - c.budget)} over</div>`).join('')
    : `<div class="home-line home-good">All ${n} categories within budget</div>`;
  setHomeBlock('budget',
    `<h2>${homeMonth(month)}</h2>
     <div class="home-figure"><span>${homeMoney(budget.spent)} of ${homeMoney(budget.budgeted)} budgeted</span>
       <span class="home-amount">${Math.round(share)}%</span></div>
     <div class="progress-track"><div class="progress-fill ${overBudget ? 'over' : ''}" style="width:${Math.min(Math.max(share, 0), 100)}%;"></div></div>
     ${summary}`,
    link);
}

function renderHomeRetirement(ret) {
  const link = homeLink('Open Retirement', 'retirement');
  if (!ret) {
    setHomeBlock('retirement', '<div class="home-line home-muted">No retirement plan saved yet.</div>', link);
    return;
  }
  if (ret.success_pct == null) {
    setHomeBlock('retirement',
      '<div class="home-line home-muted">Set a spending goal on the Retirement tab to see this.</div>', link);
    return;
  }
  // Same thresholds and colors as the Retirement tab's "Chance of success".
  const pct = ret.success_pct;
  const color = pct >= 85 ? 'var(--good)' : pct >= 70 ? '#f39c12' : 'var(--bad)';
  setHomeBlock('retirement',
    `<div class="home-big" style="color:${color};">${Math.round(pct)}%</div>
     <div class="home-line home-muted">of ${ret.runs.toLocaleString('en-US')} simulated markets last through ${ret.plan_end_year}</div>`,
    link);
}

function renderHomeAttention(items) {
  if (!items.length) {
    setHomeBlock('attention', '<div class="home-line home-muted">Nothing needs attention.</div>');
    return;
  }
  const text = item => {
    const one = item.count === 1;
    if (item.kind === 'accounts_without_balance') {
      return one ? '1 account has no balance on file' : `${item.count} accounts have no balance on file`;
    }
    if (item.kind === 'stale_balances') {
      return `${item.count} ${one ? 'balance is' : 'balances are'} older than ${homeMonth(item.month)}`;
    }
    return `${item.count} ${one ? 'transaction' : 'transactions'} in ${homeMonth(item.month)} ${one ? 'has' : 'have'} no category`;
  };
  const target = item => item.kind === 'uncategorized_transactions'
    ? ['spending', item.month] : ['networth', null];
  setHomeBlock('attention',
    `<ul class="home-attention">${items.map(item => {
      const [tab, month] = target(item);
      return `<li class="home-line">${homeLink(text(item), tab, month)}</li>`;
    }).join('')}</ul>`);
}

