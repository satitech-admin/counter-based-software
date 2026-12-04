'use strict';
document.querySelector('[data-print]')?.addEventListener('click', () => window.print());
const filters = document.querySelector('[data-filters]');
if (filters) {
  const current = JSON.parse(filters.dataset.filters);
  for (const select of filters.querySelectorAll('select')) select.value = current[select.name] || '';
}
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
const sale = document.querySelector('#sale-form');
if (sale) {
  const status = document.querySelector('#save-status');
  const associate = sale.elements.associate;
  if (associate) associate.value = sale.dataset.associate;
  let timer;
  let active = null;
  let edited = false;
  let submitting = false;
  function totals() {
    const payments = ['cash', 'upi', 'card', 'other', 'credit'];
    const cents = payments.reduce((sum, key) => {
      const value = sale.elements[key].value;
      if (!/^\d{1,8}(\.\d{1,2})?$/.test(value)) return sum;
      const [whole, fraction = ''] = value.split('.');
      return sum + Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
    }, 0);
    document.querySelector('#sale-total').textContent = new Intl.NumberFormat('en-IN', {style:'currency',currency:'INR'}).format(cents / 100);
  }
  function saveDraft() {
    if (active || !edited || submitting) return;
    edited = false;
    status.textContent = 'Saving draft…';
    active = (async () => {
      try {
        const response = await fetch('/draft', {method:'POST',body:new URLSearchParams(new FormData(sale))});
        const result = await response.json();
        if (!response.ok) {
          status.textContent = result.message;
          return;
        }
        sale.elements.revision.value = result.message;
        status.textContent = 'Draft saved to server';
      } catch {
        edited = true;
        status.textContent = 'Draft pending sync. Keep this tab open.';
      }
    })().finally(() => {
      active = null;
      if (edited && navigator.onLine && !submitting) {
        clearTimeout(timer);
        timer = setTimeout(saveDraft, 3000);
      }
    });
  }
  sale.addEventListener('input', () => {
    edited = true;
    totals();
    clearTimeout(timer);
    timer = setTimeout(saveDraft, 600);
  });
  window.addEventListener('online', saveDraft);
  sale.addEventListener('submit', async event => {
    event.preventDefault();
    if (submitting) return;
    submitting = true;
    clearTimeout(timer);
    const button = sale.querySelector('button');
    button.disabled = true;
    status.textContent = 'Confirming sale…';
    await active;
    try {
      const response = await fetch('/sale', {method:'POST',headers:{'X-Sai-JSON':'1'},body:new URLSearchParams(new FormData(sale))});
      const result = await response.json();
      if (response.ok) {
        const params = new URLSearchParams({shift: sale.elements.shift.value, msg: result.message});
        window.location.assign('/entry?' + params);
        return;
      }
      status.textContent = result.message;
    } catch {
      status.textContent = 'Confirmation unavailable. Keep this tab open and retry when connected.';
    }
    submitting = false;
    button.disabled = false;
  });
  totals();
}

const billImport = document.querySelector('#bill-import');
if (billImport) {
  billImport.addEventListener('submit', async event => {
    const file = billImport.querySelector('[data-excel]').files[0];
    if (!file) return;
    event.preventDefault();
    const status = document.querySelector('#import-status');
    if (file.size > 160000) {
      status.textContent = 'Choose an Excel file under 160 KB.';
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      billImport.elements.excel.value = reader.result.split(',')[1];
      billImport.submit();
    };
    reader.onerror = () => { status.textContent = 'Could not read the workbook.'; };
    reader.readAsDataURL(file);
  });
}
