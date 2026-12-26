// ═══════════════════════════════════════════
//  CONFIG
// ═══════════════════════════════════════════
const API = '/api';

// ═══════════════════════════════════════════
//  STATE
// ═══════════════════════════════════════════
let accounts = [];
let categories = [];
let charts = {}; // chart.js instances keyed by canvas id

function currentMonthStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

// ═══════════════════════════════════════════
//  LOGIN
// ═══════════════════════════════════════════
document.getElementById('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const username = document.getElementById('login-username').value.trim();
  const password = document.getElementById('login-password').value;
  const errorEl = document.getElementById('pin-error');
  errorEl.textContent = '';
  try {
    const resp = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ username, password }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ detail: 'Login failed' }));
      throw new Error(err.detail || 'Login failed');
    }
    document.getElementById('pin-overlay').classList.remove('active');
    document.getElementById('app').style.display = 'block';
    startIdleTracker();
    initApp();
  } catch (err) {
    errorEl.textContent = err.message || 'Invalid username or password.';
  }
});

// Show the login gate and hide the app (used on idle logout and any 401).
function showLoginScreen() {
  stopIdleTracker();
  document.getElementById('app').style.display = 'none';
  document.getElementById('pin-overlay').classList.add('active');
  document.getElementById('login-password').value = '';
  document.getElementById('pin-error').textContent = '';
  setTimeout(() => document.getElementById('login-username').focus(), 100);
}

// ═══════════════════════════════════════════
//  IDLE AUTO-LOGOUT
//  Backend enforces the real 5-minute idle timeout (sessions.last_active_at);
//  this client-side tracker exists for UX: warn at 4 minutes, proactively
//  log out at 5 so the user sees the login screen immediately instead of
//  hitting a surprise 401 on their next click.
// ═══════════════════════════════════════════
const IDLE_WARNING_MS = 4 * 60 * 1000;
const IDLE_LOGOUT_MS = 5 * 60 * 1000;
const IDLE_EVENTS = ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll', 'wheel', 'click'];
let idleWarningTimer = null;
let idleLogoutTimer = null;
let idleTrackerActive = false;

function clearIdleTimers() {
  clearTimeout(idleWarningTimer);
  clearTimeout(idleLogoutTimer);
  document.getElementById('idle-warning').classList.remove('show');
}

function resetIdleTimers() {
  if (!idleTrackerActive) return;
  clearIdleTimers();
  idleWarningTimer = setTimeout(() => {
    document.getElementById('idle-warning').classList.add('show');
  }, IDLE_WARNING_MS);
  idleLogoutTimer = setTimeout(idleLogout, IDLE_LOGOUT_MS);
}

async function idleLogout() {
  // Kill the server session, then show login immediately — don't wait for
  // the next API call to 401. Session is already idle-dead server-side
  // anyway, so a failed network call here changes nothing.
  try {
    await fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
  } catch (e) { /* offline or already expired — login screen either way */ }
  showLoginScreen();
  showToast('Signed out due to inactivity');
}

function startIdleTracker() {
  idleTrackerActive = true;
  resetIdleTimers();
}

function stopIdleTracker() {
  idleTrackerActive = false;
  clearIdleTimers();
}

// Any user activity resets the idle clock. Passive listeners: these fire
// constantly during normal use and must never block scrolling/input.
IDLE_EVENTS.forEach(evt =>
  document.addEventListener(evt, resetIdleTimers, { passive: true })
);

// ═══════════════════════════════════════════
//  TOAST
// ═══════════════════════════════════════════
function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2500);
}

// ═══════════════════════════════════════════
//  API HELPERS
// ═══════════════════════════════════════════
async function apiFetch(url, options = {}) {
  try {
    const resp = await fetch(url, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      credentials: 'include',
      ...options,
    });
    if (resp.status === 401) {
      // Session expired (idle or absolute) — back to the login screen.
      showLoginScreen();
      showToast('Session expired — please sign in again');
      throw new Error('Session expired');
    }
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ detail: 'Request failed' }));
      throw new Error(err.detail || `HTTP ${resp.status}`);
    }
    const text = await resp.text();
    return text ? JSON.parse(text) : null;
  } catch (e) {
    console.error('API Error:', e);
    if (e.message !== 'Session expired') {
      showToast(`⚠️ ${e.message || 'Could not reach server'}`);
    }
    throw e;
  }
}

// ═══════════════════════════════════════════
//  TABS
// ═══════════════════════════════════════════
function showTab(name) {
  document.querySelectorAll('.tab-page').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(`tab-${name}`).classList.add('active');
  document.querySelector(`.tab-btn[data-tab="${name}"]`).classList.add('active');

  if (name === 'home') loadHomeTab();
  if (name === 'spending') loadSpendingTab();
  if (name === 'budget') loadBudgetTab();
  if (name === 'networth') loadNetWorthTab();
  if (name === 'investments') loadInvestmentsTab();
  if (name === 'rental') loadRentalTab();
  if (name === 'retirement') loadRetirementTab();
}

function toggleInline(id) {
  document.getElementById(id).classList.toggle('active');
}

// ═══════════════════════════════════════════
//  ACCOUNTS / CATEGORIES (shared state)
// ═══════════════════════════════════════════
// 529 plans are owned by an adult but FOR a named child beneficiary; show
// the beneficiary alongside the account name wherever accounts are listed,
// e.g. "NY 529 College Savings - Caylee".
function accountDisplayName(a) {
  return a.beneficiary ? `${a.name} - ${a.beneficiary}` : a.name;
}

async function loadAccounts() {
  try {
    accounts = await apiFetch(`${API}/accounts`);
    renderAccountSelects();
    renderManageAccounts();
  } catch (e) { /* toast already shown */ }
}

// ───── Manage Accounts (Net Worth tab): inline edit + delete ─────
function renderManageAccounts() {
  const tbody = document.getElementById('manage-accounts-tbody');
  if (!accounts.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-state">No accounts yet.</td></tr>';
    return;
  }
  tbody.innerHTML = accounts.map(a => `
    <tr>
      <td>
        <input type="text" class="acct-edit-input" id="acct-name-${a.id}" value="${escapeHtml(a.name)}">
        ${a.type === '529' || a.beneficiary ? `
        <input type="text" class="acct-edit-input" id="acct-beneficiary-${a.id}"
               value="${escapeHtml(a.beneficiary || '')}" placeholder="Beneficiary (e.g. Caylee)"
               style="margin-top:0.25rem; font-size:0.85em; color:var(--muted);">` : ''}
      </td>
      <td>${TYPE_LABELS[a.type] || a.type}</td>
      <td><input type="text" class="acct-edit-input" id="acct-owner-${a.id}" value="${escapeHtml(a.owner || '')}" placeholder="—"></td>
      <td><input type="text" class="acct-edit-input" id="acct-aliases-${a.id}" value="${escapeHtml(a.aliases || '')}" placeholder="e.g. Metro, ...1111"></td>
      <td style="white-space:nowrap;">
        <button type="button" class="btn-link" onclick="saveAccountEdits(${a.id})">Save</button>
        <button type="button" class="btn-link" style="color:var(--bad);" onclick="deleteAccount(${a.id})">Delete</button>
      </td>
    </tr>
  `).join('');
}

async function saveAccountEdits(accountId) {
  const name = document.getElementById(`acct-name-${accountId}`).value.trim();
  const owner = document.getElementById(`acct-owner-${accountId}`).value.trim();
  const aliases = document.getElementById(`acct-aliases-${accountId}`).value.trim();
  if (!name) { showToast('⚠️ Account name cannot be empty'); return; }
  const body = { name, owner: owner || null, aliases: aliases || null };
  const beneficiaryEl = document.getElementById(`acct-beneficiary-${accountId}`);
  if (beneficiaryEl) body.beneficiary = beneficiaryEl.value.trim() || null;
  try {
    const updated = await apiFetch(`${API}/accounts/${accountId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    const idx = accounts.findIndex(a => a.id === accountId);
    if (idx !== -1) accounts[idx] = updated;
    renderAccountSelects();
    renderManageAccounts();
    showToast(`✅ Account "${updated.name}" updated`);
  } catch (e) { /* toast already shown (includes backend error message) */ }
}

async function deleteAccount(accountId) {
  const account = accounts.find(a => a.id === accountId);
  if (!confirm(`Delete account "${account ? account.name : accountId}"? This cannot be undone.`)) return;
  try {
    // apiFetch surfaces the backend's detail message (e.g. "Cannot delete:
    // N transactions reference this account") in a toast on failure.
    await apiFetch(`${API}/accounts/${accountId}`, { method: 'DELETE' });
    accounts = accounts.filter(a => a.id !== accountId);
    renderAccountSelects();
    renderManageAccounts();
    showToast('✅ Account deleted');
  } catch (e) { /* toast already shown */ }
}

function renderAccountSelects() {
  const optionsFor = (list, emptyMsg) => list.length
    ? list.map(a => `<option value="${a.id}">${accountDisplayName(a)} (${a.type})</option>`).join('')
    : `<option value="">${emptyMsg}</option>`;

  const fill = (id, list, emptyMsg) => {
    const el = document.getElementById(id);
    const prev = el.value;
    el.innerHTML = optionsFor(list, emptyMsg);
    if (list.some(a => String(a.id) === prev)) el.value = prev;
  };

  fill('nw-account', accounts, 'No accounts yet — create one below');
  fill('re-account',
       accounts.filter(a => a.type === 'real_estate'),
       'No real estate accounts yet — create one below');
  fill('rental-account',
       accounts.filter(a => a.type === 'real_estate'),
       'No real estate accounts yet');
}

async function loadCategories() {
  try {
    categories = await apiFetch(`${API}/categories`);
  } catch (e) { /* toast already shown */ }
}

async function createAccountInline(prefix) {
  const name = document.getElementById(`${prefix}-new-account-name`).value.trim();
  const type = document.getElementById(`${prefix}-new-account-type`).value;
  if (!name) { showToast('⚠️ Enter an account name'); return; }
  try {
    const account = await apiFetch(`${API}/accounts`, {
      method: 'POST',
      body: JSON.stringify({ name, type }),
    });
    accounts.push(account);
    renderAccountSelects();
    renderManageAccounts();
    if (prefix === 'nw') document.getElementById('nw-account').value = account.id;
    document.getElementById(`${prefix}-new-account-name`).value = '';
    document.getElementById(`${prefix}-new-account`).classList.remove('active');
    showToast(`✅ Account "${account.name}" created`);
  } catch (e) { /* toast already shown */ }
}

// ═══════════════════════════════════════════
//  CHART HELPER
// ═══════════════════════════════════════════
function renderChart(canvasId, config) {
  if (charts[canvasId]) charts[canvasId].destroy();
  const ctx = document.getElementById(canvasId).getContext('2d');
  charts[canvasId] = new Chart(ctx, config);
}

const PALETTE = ['#3498db', '#e74c3c', '#2ecc71', '#f39c12', '#9b59b6', '#1abc9c',
                  '#34495e', '#e67e22', '#16a085', '#c0392b', '#2980b9', '#8e44ad',
                  '#27ae60', '#d35400', '#7f8c8d'];

