// ═══════════════════════════════════════════
//  INIT (after PIN unlock)
// ═══════════════════════════════════════════
let pickerListenersBound = false;

async function initApp() {
  // The Spending tab sets its own month when it opens (see loadSpendingTab).
  document.getElementById('spending-month').value = '';
  document.getElementById('budget-month').value = currentMonthStr();
  document.getElementById('nw-month').value = currentMonthStr();

  // initApp runs again after every sign-in; bind the listeners only once.
  if (!pickerListenersBound) {
    pickerListenersBound = true;
    document.getElementById('spending-month').addEventListener('change', loadSpendingTab);
    document.getElementById('budget-month').addEventListener('change', loadBudgetTab);
  }

  await Promise.all([loadAccounts(), loadCategories()]);
  showTab('home');
}

document.addEventListener('DOMContentLoaded', () => {
  setTimeout(() => document.getElementById('login-username').focus(), 100);
});
