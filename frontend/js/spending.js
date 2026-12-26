// ═══════════════════════════════════════════
//  SPENDING TAB
//  The month picker drives the whole tab. Left empty at sign-in, it is set
//  by the Cash Flow card from GET /api/cashflow's default month (Home's
//  report month), or by Home's links before the tab opens.
// ═══════════════════════════════════════════
async function loadSpendingTab() {
  const picker = document.getElementById('spending-month');
  if (picker.value) {
    const month = picker.value;
    await Promise.all([loadCashflowCard(), loadSpendingSummary(month), loadTransactions(month)]);
    return;
  }
  const month = await loadCashflowCard();
  if (month) {
    await Promise.all([loadSpendingSummary(month), loadTransactions(month)]);
  } else if (!picker.value) {
    document.getElementById('transactions-tbody').innerHTML =
      '<tr><td colspan="5" class="empty-state">Failed to load transactions.</td></tr>';
  }
}

async function loadSpendingSummary(month) {
  try {
    const summary = await apiFetch(`${API}/spending/summary?month=${encodeURIComponent(month)}`);
    if (document.getElementById('spending-month').value !== month) return;
    renderChart('account-bar-chart', {
      type: 'bar',
      data: {
        labels: summary.by_account.map(a => a.account_name),
        datasets: [{
          label: 'Spending',
          data: summary.by_account.map(a => Math.abs(a.total)),
          backgroundColor: PALETTE,
        }],
      },
      options: { responsive: true, plugins: { legend: { display: false } } },
    });
  } catch (e) { /* toast already shown */ }
}

// ───── Cash Flow card ─────
// Dollars and cents, minus before the dollar sign; only this card uses it.
function cfMoney(v) {
  const cents = Math.round(v * 100);
  const text = (Math.abs(cents) / 100).toLocaleString('en-US',
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${cents < 0 ? '-' : ''}$${text}`;
}

function cfRate(rate) {
  return rate == null ? '—' : `${rate.toFixed(1)}%`;
}

function cfShortMonth(ym) {
  const [year, month] = ym.split('-').map(Number);
  const name = new Date(year, month - 1, 1).toLocaleString('en-US', { month: 'short' });
  return `${name} ${year}`;
}

// Each load gets a number; only the latest may draw, so a slow earlier
// response never replaces newer figures. The same goes for the lists.
let cashflowLoad = 0;
let cashflowDetailLoad = 0;
let cashflowData = null;
let cashflowOpenKey = null;

function clearCashflowContent() {
  cashflowData = null;
  cashflowOpenKey = null;
  cashflowDetailLoad++;
  if (charts['cashflow-bar-chart']) {
    charts['cashflow-bar-chart'].destroy();
    delete charts['cashflow-bar-chart'];
  }
  ['cf-month-title', 'cf-figures', 'cf-table-body', 'cf-spending-title', 'cf-spending-list',
   'cf-income-title', 'cf-income-list'].forEach(id => { document.getElementById(id).innerHTML = ''; });
  document.getElementById('cf-content').hidden = true;
}

function showCashflowMessage(html) {
  clearCashflowContent();
  const message = document.getElementById('cf-message');
  message.innerHTML = html;
  message.hidden = false;
}

// Loads the card for the picker's month, or for the API's default month
// when the picker is empty, and sets the picker to it. Returns the month
// drawn, or null when this load failed or was overtaken by a newer one.
async function loadCashflowCard() {
  const picker = document.getElementById('spending-month');
  const requested = picker.value;
  const load = ++cashflowLoad;
  showCashflowMessage('Loading…');
  let data;
  try {
    data = await apiFetch(requested
      ? `${API}/cashflow?month=${encodeURIComponent(requested)}` : `${API}/cashflow`);
  } catch (e) {
    if (load !== cashflowLoad) return null;
    showCashflowMessage('Could not load cash flow.' +
      '<button type="button" class="btn secondary" onclick="loadSpendingTab()">Retry</button>');
    return null;
  }
  if (load !== cashflowLoad) return null;
  if (!requested) picker.value = data.month || currentMonthStr();
  if (!data.month) {
    showCashflowMessage('No full month of transactions yet.');
  } else {
    renderCashflow(data);
  }
  return picker.value;
}

function renderCashflow(data) {
  clearCashflowContent();
  cashflowData = data;
  const monthName = homeMonth(data.month);
  const chosen = data.months[data.months.length - 1];
  document.getElementById('cf-message').hidden = true;
  document.getElementById('cf-content').hidden = false;

  document.getElementById('cf-month-title').textContent = monthName;
  const figure = (label, value, cls = '') =>
    `<div class="cf-figure"><div class="label">${label}</div><div class="value ${cls}">${value}</div></div>`;
  document.getElementById('cf-figures').innerHTML =
    figure('Income', cfMoney(chosen.income)) +
    figure('Spending', cfMoney(chosen.spending)) +
    figure('Net', cfMoney(chosen.net), chosen.net >= 0 ? 'cf-good' : 'cf-bad') +
    figure('Savings rate', cfRate(chosen.savings_rate));

  const row = (label, m, cls) => {
    const blank = m.has_transactions === false;
    const cell = text => `<td>${blank ? '—' : text}</td>`;
    return `<tr class="${cls}"><td>${label}</td>${cell(cfMoney(m.income))}${cell(cfMoney(m.spending))}` +
      `${cell(cfMoney(m.net))}${cell(cfRate(m.savings_rate))}</tr>`;
  };
  document.getElementById('cf-table-body').innerHTML =
    data.months.map(m => row(cfShortMonth(m.month), m, m.month === data.month ? 'cf-chosen' : '')).join('') +
    row('12 months', data.totals, 'cf-totals');

  document.getElementById('cf-spending-title').textContent = `Spending by category — ${monthName}`;
  document.getElementById('cf-income-title').textContent = `Income by category — ${monthName}`;
  document.getElementById('cf-spending-list').innerHTML =
    renderCashflowCategories('spending', data.categories.spending, chosen.spending, monthName);
  document.getElementById('cf-income-list').innerHTML =
    renderCashflowCategories('income', data.categories.income, chosen.income, monthName);

  // The figures, table, and lists above don't depend on Chart.js loading.
  try {
    renderChart('cashflow-bar-chart', {
      type: 'bar',
      data: {
        labels: data.months.map(m => cfShortMonth(m.month)),
        datasets: [
          { label: 'Income', data: data.months.map(m => m.income), backgroundColor: '#30d158' },
          { label: 'Spending', data: data.months.map(m => m.spending), backgroundColor: '#ff453a' },
        ],
      },
      options: {
        responsive: true,
        plugins: {
          legend: { display: true, position: 'bottom' },
          tooltip: { callbacks: { label: ctx => `${ctx.dataset.label}: ${cfMoney(ctx.parsed.y)}` } },
        },
        scales: { y: { ticks: { callback: v => cfMoney(v) } } },
      },
    });
  } catch (e) { console.error('Cash flow chart:', e); }
}

function renderCashflowCategories(kind, entries, monthTotal, monthName) {
  if (!entries.length) {
    return `<div class="cf-message">No ${kind} in ${monthName}.</div>`;
  }
  const withShare = kind === 'spending';
  return entries.map((entry, index) => {
    const share = monthTotal > 0 ? 100 * entry.amount / monthTotal : null;
    const width = share != null && entry.amount > 0 ? Math.min(share, 100) : 0;
    const bar = width > 0 ? `<span class="cf-bar-fill" style="width:${width}%;"></span>` : '';
    const shareCell = withShare
      ? `<span class="cf-cat-share">${share == null ? '—' : `${Math.round(share)}%`}</span>` : '';
    return `<button type="button" class="cf-cat-row${withShare ? '' : ' cf-no-share'}" id="cf-row-${kind}-${index}"
              aria-expanded="false" onclick="toggleCashflowDetail('${kind}', ${index})">
        <span class="cf-cat-name">${escapeHtml(entry.category)}</span>
        <span class="cf-bar-track">${bar}</span>
        <span class="cf-cat-amount">${cfMoney(entry.amount)}</span>${shareCell}
      </button>
      <div class="cf-detail" id="cf-detail-${kind}-${index}" hidden></div>`;
  }).join('');
}

// Opens the list of transactions behind a category's figure under its row;
// a second click closes it, and opening one closes any other.
async function toggleCashflowDetail(kind, index) {
  if (!cashflowData) return;
  const key = `${kind}-${index}`;
  const load = ++cashflowDetailLoad;
  document.querySelectorAll('#cashflow-card .cf-detail').forEach(el => { el.innerHTML = ''; el.hidden = true; });
  document.querySelectorAll('#cashflow-card .cf-cat-row').forEach(el => el.setAttribute('aria-expanded', 'false'));
  if (cashflowOpenKey === key) {
    cashflowOpenKey = null;
    return;
  }
  cashflowOpenKey = key;
  const entry = cashflowData.categories[kind][index];
  const month = cashflowData.month;
  const box = document.getElementById(`cf-detail-${key}`);
  document.getElementById(`cf-row-${key}`).setAttribute('aria-expanded', 'true');
  box.hidden = false;
  box.innerHTML = '<div class="cf-muted">Loading…</div>';
  let detail;
  try {
    detail = await apiFetch(`${API}/cashflow/transactions?month=${encodeURIComponent(month)}` +
      `&kind=${encodeURIComponent(kind)}&category=${encodeURIComponent(entry.category)}`);
  } catch (e) {
    if (load !== cashflowDetailLoad) return;
    box.innerHTML = '<div class="cf-muted">Could not load these transactions.</div>';
    return;
  }
  if (load !== cashflowDetailLoad) return;
  const sameCategory = stored => (stored || 'Uncategorized') === entry.category;
  const rows = detail.transactions.map(t => `
    <tr>
      <td>${escapeHtml(t.date)}</td>
      <td>${escapeHtml(t.description)}${sameCategory(t.category) ? ''
        : `<span class="cf-stored">${escapeHtml(t.category || 'Uncategorized')}</span>`}</td>
      <td>${escapeHtml(t.account_name)}</td>
      <td class="cf-num">${cfMoney(t.amount)}</td>
      <td class="cf-num">${cfMoney(t.counted)}</td>
    </tr>`).join('');
  box.innerHTML = `
    <table>
      <thead><tr><th>Date</th><th>Description</th><th>Account</th><th class="cf-num">Amount</th><th class="cf-num">Counted</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="cf-muted">No transactions.</td></tr>'}</tbody>
    </table>
    <div class="cf-detail-total">Total ${cfMoney(detail.total)}</div>`;
}

async function loadTransactions(month) {
  const tbody = document.getElementById('transactions-tbody');
  tbody.innerHTML = '<tr><td colspan="5" class="empty-state">Loading…</td></tr>';
  try {
    const txs = await apiFetch(`${API}/transactions?month=${encodeURIComponent(month)}`);
    if (document.getElementById('spending-month').value !== month) return;
    if (txs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-state">No transactions for this month. Import a CSV above.</td></tr>';
      return;
    }
    const catOptions = categories.map(c => `<option value="${c.name}">${c.name}</option>`).join('');
    tbody.innerHTML = txs.map(t => {
      const account = accounts.find(a => a.id === t.account_id);
      const amountClass = t.amount < 0 ? 'amount-neg' : 'amount-pos';
      return `
        <tr>
          <td>${t.date}</td>
          <td>${t.description}</td>
          <td>${account ? account.name : t.account_id}</td>
          <td class="${amountClass}">$${t.amount.toFixed(2)}</td>
          <td>
            <select onchange="patchTransactionCategory(${t.id}, this.value)">
              ${catOptions.replace(`value="${t.category}"`, `value="${t.category}" selected`)}
            </select>
          </td>
        </tr>
      `;
    }).join('');
  } catch (e) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-state">Failed to load transactions.</td></tr>';
  }
}

async function patchTransactionCategory(id, category) {
  try {
    await apiFetch(`${API}/transactions/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ category }),
    });
    showToast('✅ Category updated');
    // The card's figures and lists follow the new category; same month.
    loadCashflowCard();
  } catch (e) { /* toast already shown */ }
}

// Selecting from one picker clears the other so the two inputs never both
// contribute files; also shows how many importable files are queued.
const IMPORT_ENDPOINTS = { csv: 'csv', xlsx: 'xlsx', pdf: 'pdf' };

function fileExtension(name) {
  const dot = name.lastIndexOf('.');
  return dot === -1 ? '' : name.slice(dot + 1).toLowerCase();
}

function clearOtherFileInput(otherId) {
  document.getElementById(otherId).value = '';
  resetImportReview('csv');
  const files = selectedFilesFor('csv');
  const supported = files.filter(f => IMPORT_ENDPOINTS[fileExtension(f.name)]);
  const hint = document.getElementById('csv-file-hint');
  hint.textContent = files.length
    ? `${files.length} file(s) selected, ${supported.length} importable (.csv/.xlsx/.pdf).`
    : '';
}

function clearOtherHoldingsInput(otherId) {
  document.getElementById(otherId).value = '';
  resetImportReview('hold');
  const files = selectedFilesFor('hold');
  const supported = files.filter(f => IMPORT_ENDPOINTS[fileExtension(f.name)]);
  const hint = document.getElementById('hold-file-hint');
  hint.textContent = files.length
    ? `${files.length} file(s) selected, ${supported.length} importable (.csv/.xlsx/.pdf).`
    : '';
}

// ───── Per-file detect + confirm import flow (shared by Spending + Holdings) ─────
//
// Production bug this replaces: one global account <select> was applied to
// EVERY file in a multi-file batch, so statements from different accounts all
// landed on whichever single account happened to be selected. Now each file
// is run through POST /api/import/detect first, the user confirms (or fixes)
// the account per file in a review table, and only then does the import loop
// run — using each row's confirmed account_id.

const IMPORT_FLOWS = {
  csv: {
    fileInputIds: ['csv-file', 'csv-folder'],
    hintId: 'csv-file-hint',
    reviewId: 'csv-review',
    reviewTbodyId: 'csv-review-tbody',
    detectBtnId: 'csv-detect-btn',
    importAllBtnId: 'csv-import-all-btn',
    statusId: 'csv-status',
    summaryId: 'csv-summary',
    // Transactions can go to any account.
    accountFilter: () => true,
    noAccountsMsg: 'No accounts exist yet — create one first.',
    importRequest(file, ext, accountId) {
      const params = new URLSearchParams({ account_id: accountId });
      if (ext !== 'pdf') {
        // Column mapping only applies to tabular formats.
        params.set('date_column', document.getElementById('csv-date-col').value.trim() || 'date');
        params.set('description_column', document.getElementById('csv-desc-col').value.trim() || 'description');
        params.set('amount_column', document.getElementById('csv-amount-col').value.trim() || 'amount');
        const categoryCol = document.getElementById('csv-category-col').value.trim();
        if (categoryCol) params.set('category_column', categoryCol);
      }
      return `${API}/import/${IMPORT_ENDPOINTS[ext]}?${params.toString()}`;
    },
    afterImport() { loadSpendingTab(); },
  },
  hold: {
    fileInputIds: ['hold-file', 'hold-folder'],
    hintId: 'hold-file-hint',
    reviewId: 'hold-review',
    reviewTbodyId: 'hold-review-tbody',
    detectBtnId: 'hold-detect-btn',
    importAllBtnId: 'hold-import-all-btn',
    statusId: 'hold-status',
    summaryId: 'hold-summary',
    // Holdings only make sense on investment/retirement accounts; both the
    // dropdown options AND the detect candidates are filtered to these types
    // (the detect endpoint doesn't know use-context, so the frontend must).
    accountFilter: a => a.type === 'investment' || a.type === 'retirement',
    noAccountsMsg: 'No investment/retirement accounts exist yet — create one first.',
    importRequest(file, ext, accountId) {
      const params = new URLSearchParams({ account_id: accountId });
      if (ext !== 'pdf') {
        params.set('symbol_column', document.getElementById('hold-symbol-col').value.trim() || 'Symbol');
        const sharesCol = document.getElementById('hold-shares-col').value.trim();
        const priceCol = document.getElementById('hold-price-col').value.trim();
        const descCol = document.getElementById('hold-desc-col').value.trim();
        if (sharesCol) params.set('shares_column', sharesCol);
        if (priceCol) params.set('price_column', priceCol);
        if (descCol) params.set('description_column', descCol);
      }
      return `${API}/import/holdings?${params.toString()}`;
    },
    afterImport(lastAccountId) {
      loadInvestmentsTab();
      if (lastAccountId) loadHoldings(lastAccountId);
    },
  },
};

// Per-flow review state: null, or
// { rows: [{ file, ext, snippet, needsAttention }], skippedFiles: [name] }
const importReviewState = { csv: null, hold: null };

function selectedFilesFor(flowKey) {
  const flow = IMPORT_FLOWS[flowKey];
  return flow.fileInputIds.flatMap(id => Array.from(document.getElementById(id).files));
}

function resetImportReview(flowKey) {
  const flow = IMPORT_FLOWS[flowKey];
  importReviewState[flowKey] = null;
  document.getElementById(flow.reviewId).classList.remove('active');
  document.getElementById(flow.reviewTbodyId).innerHTML = '';
  document.getElementById(flow.importAllBtnId).disabled = true;
}

function setImportStatus(flowKey, text, cls) {
  const el = document.getElementById(IMPORT_FLOWS[flowKey].statusId);
  el.textContent = text;
  el.className = `status-msg${cls ? ' ' + cls : ''}`;
}

// Phase 1: detect — called by both import forms' onsubmit.
async function detectImportAccounts(flowKey) {
  const flow = IMPORT_FLOWS[flowKey];
  const detectBtn = document.getElementById(flow.detectBtnId);
  const summaryEl = document.getElementById(flow.summaryId);
  summaryEl.className = 'import-summary';
  summaryEl.innerHTML = '';
  resetImportReview(flowKey);
  setImportStatus(flowKey, '');

  const eligibleAccounts = accounts.filter(flow.accountFilter);
  if (!eligibleAccounts.length) {
    setImportStatus(flowKey, flow.noAccountsMsg, 'error');
    return;
  }

  const files = selectedFilesFor(flowKey);
  if (!files.length) {
    setImportStatus(flowKey, 'Choose at least one file (.csv, .xlsx, or .pdf).', 'error');
    return;
  }

  // Partition: importable files vs junk (e.g. .DS_Store in folder uploads).
  const importable = [];
  const skippedFiles = [];
  for (const f of files) {
    if (IMPORT_ENDPOINTS[fileExtension(f.name)]) importable.push(f);
    else skippedFiles.push(f.name);
  }
  if (!importable.length) {
    setImportStatus(flowKey, 'No importable files found (need .csv, .xlsx, or .pdf).', 'error');
    return;
  }

  detectBtn.disabled = true;
  const rows = [];
  try {
    for (let i = 0; i < importable.length; i++) {
      const f = importable[i];
      setImportStatus(flowKey, `Detecting accounts… file ${i + 1} of ${importable.length}: ${f.name}`);
      const formData = new FormData();
      formData.append('file', f);
      let snippet = '';
      let candidates = [];
      let detectError = null;
      try {
        const resp = await fetch(`${API}/import/detect`, {
          method: 'POST',
          credentials: 'include',
          body: formData,
        });
        if (resp.status === 401) {
          showLoginScreen();
          showToast('Session expired — please sign in again');
          return;
        }
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
          const detail = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
          throw new Error(detail || `HTTP ${resp.status}`);
        }
        const result = await resp.json();
        snippet = result.snippet || '';
        candidates = result.candidates || [];
      } catch (e) {
        detectError = e.message || 'Detection failed';
      }
      // Only offer candidates the user is allowed to pick in this flow
      // (e.g. no checking accounts as holdings-import targets).
      const eligibleIds = new Set(eligibleAccounts.map(a => a.id));
      const usable = candidates.filter(c => eligibleIds.has(c.account_id));
      // Candidates arrive sorted by score desc; a real tie at the top (or no
      // candidate at all) means we must NOT guess — flag for manual choice.
      const tie = usable.length >= 2 && usable[0].score === usable[1].score;
      const preselectedId = (!detectError && usable.length && !tie) ? usable[0].account_id : null;
      rows.push({
        file: f,
        ext: fileExtension(f.name),
        snippet,
        detectError,
        preselectedId,
        needsAttention: preselectedId === null,
      });
    }
  } finally {
    detectBtn.disabled = false;
  }

  importReviewState[flowKey] = { rows, skippedFiles };
  renderImportReview(flowKey, eligibleAccounts);
  const flagged = rows.filter(r => r.needsAttention).length;
  setImportStatus(
    flowKey,
    flagged
      ? `Detection done — ${flagged} file(s) need a manual account choice below.`
      : 'Detection done — review the suggested accounts below, then click Import All.',
    flagged ? 'error' : 'success'
  );
}

function renderImportReview(flowKey, eligibleAccounts) {
  const flow = IMPORT_FLOWS[flowKey];
  const state = importReviewState[flowKey];
  const tbody = document.getElementById(flow.reviewTbodyId);

  const optionsHtml = (selectedId) =>
    `<option value="">— choose account —</option>` +
    eligibleAccounts.map(a =>
      `<option value="${a.id}" ${a.id === selectedId ? 'selected' : ''}>${escapeHtml(accountDisplayName(a))} (${escapeHtml(a.type)})</option>`
    ).join('');

  tbody.innerHTML = state.rows.map((row, i) => {
    const preview = row.detectError
      ? `⚠️ ${escapeHtml(row.detectError)}`
      : escapeHtml(row.snippet.length > 80 ? row.snippet.slice(0, 80) + '…' : row.snippet);
    const warnNote = row.needsAttention
      ? `<span class="review-warn-note">${row.detectError ? 'Detection failed' : 'No clear match'} — choose an account manually</span>`
      : '';
    return `
      <tr id="${flowKey}-review-row-${i}" class="${row.needsAttention ? 'review-warn' : ''}">
        <td>${escapeHtml(row.file.name)}</td>
        <td><span class="review-snippet">${preview || '(empty file)'}</span>${warnNote}</td>
        <td>
          <select id="${flowKey}-review-select-${i}" onchange="onReviewSelectionChange('${flowKey}', ${i})">
            ${optionsHtml(row.preselectedId)}
          </select>
        </td>
      </tr>
    `;
  }).join('');

  document.getElementById(flow.reviewId).classList.add('active');
  updateImportAllButton(flowKey);
}

function onReviewSelectionChange(flowKey, index) {
  const select = document.getElementById(`${flowKey}-review-select-${index}`);
  const rowEl = document.getElementById(`${flowKey}-review-row-${index}`);
  rowEl.classList.toggle('review-warn', !select.value);
  updateImportAllButton(flowKey);
}

function updateImportAllButton(flowKey) {
  const flow = IMPORT_FLOWS[flowKey];
  const state = importReviewState[flowKey];
  const allChosen = !!state && state.rows.every((_, i) =>
    document.getElementById(`${flowKey}-review-select-${i}`).value !== '');
  document.getElementById(flow.importAllBtnId).disabled = !allChosen;
}

// Phase 2: import every reviewed file with its CONFIRMED per-file account.
async function runConfirmedImport(flowKey) {
  const flow = IMPORT_FLOWS[flowKey];
  const state = importReviewState[flowKey];
  if (!state) return;

  const importAllBtn = document.getElementById(flow.importAllBtnId);
  const detectBtn = document.getElementById(flow.detectBtnId);
  const summaryEl = document.getElementById(flow.summaryId);

  // Re-validate: every row must have a confirmed account.
  const confirmed = state.rows.map((row, i) => ({
    ...row,
    accountId: document.getElementById(`${flowKey}-review-select-${i}`).value,
  }));
  if (confirmed.some(r => !r.accountId)) {
    setImportStatus(flowKey, 'Every file needs an account selected before importing.', 'error');
    return;
  }

  importAllBtn.disabled = true;
  detectBtn.disabled = true;

  let totalImported = 0;
  let totalSkippedRows = 0;
  let filesOk = 0;
  let lastAccountId = null;
  const errors = []; // { name, message }

  for (let i = 0; i < confirmed.length; i++) {
    const row = confirmed[i];
    setImportStatus(flowKey, `Importing file ${i + 1} of ${confirmed.length}: ${row.file.name}…`);

    const formData = new FormData();
    formData.append('file', row.file);

    try {
      const resp = await fetch(flow.importRequest(row.file, row.ext, row.accountId), {
        method: 'POST',
        credentials: 'include',
        body: formData,
      });
      if (resp.status === 401) {
        showLoginScreen();
        showToast('Session expired — please sign in again');
        return;
      }
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
        // FastAPI validation errors return detail as a list of objects.
        const detail = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
        throw new Error(detail || `HTTP ${resp.status}`);
      }
      const result = await resp.json();
      totalImported += result.rows_imported;
      totalSkippedRows += result.rows_skipped;
      filesOk += 1;
      lastAccountId = row.accountId;
    } catch (e) {
      errors.push({ name: row.file.name, message: e.message || 'Import failed' });
    }
  }

  detectBtn.disabled = false;

  // Aggregate summary.
  const anyFailed = errors.length > 0;
  setImportStatus(
    flowKey,
    anyFailed
      ? `⚠️ Done with errors: ${filesOk} of ${confirmed.length} file(s) imported.`
      : `✅ Imported ${totalImported} rows from ${filesOk} file(s) (${totalSkippedRows} rows skipped).`,
    anyFailed ? 'error' : 'success'
  );

  if (confirmed.length > 1 || anyFailed || state.skippedFiles.length) {
    const items = [];
    items.push(`<li class="file-ok">Files processed: ${filesOk}/${confirmed.length} — ${totalImported} rows imported, ${totalSkippedRows} rows skipped</li>`);
    for (const err of errors) {
      items.push(`<li class="file-err">❌ ${escapeHtml(err.name)}: ${escapeHtml(err.message)}</li>`);
    }
    for (const name of state.skippedFiles) {
      items.push(`<li class="file-skip">⏭️ ${escapeHtml(name)}: unsupported file type, not uploaded</li>`);
    }
    summaryEl.innerHTML = `<strong>Import summary</strong><ul>${items.join('')}</ul>`;
    summaryEl.className = 'import-summary active';
  }

  for (const id of flow.fileInputIds) document.getElementById(id).value = '';
  document.getElementById(flow.hintId).textContent = '';
  resetImportReview(flowKey);
  if (filesOk > 0) flow.afterImport(lastAccountId);
}

async function submitCsvImport(event) {
  event.preventDefault();
  await detectImportAccounts('csv');
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

