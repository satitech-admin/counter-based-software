'use strict';
const passwordToggle = document.querySelector('[data-toggle-password]');
if (passwordToggle) {
  const passwordFields = passwordToggle.closest('form').querySelectorAll('input[type=password]');
  passwordToggle.hidden = false;
  passwordToggle.setAttribute('aria-pressed','false');
  passwordToggle.addEventListener('click', () => {
    const show = passwordFields[0].type === 'password';
    for (const field of passwordFields) field.type = show ? 'text' : 'password';
    passwordToggle.textContent = show ? 'Hide password' : 'Show password';
    passwordToggle.setAttribute('aria-pressed',String(show));
  });
}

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
  const payments = ['cash', 'upi', 'card', 'other', 'credit'];
  const moneyFormat = new Intl.NumberFormat('en-IN', {style:'currency',currency:'INR'});
  const sku = sale.querySelector('#quick-sku');
  const qty = sale.querySelector('#quick-qty');
  const dueDisplay = sale.querySelector('#bill-due');
  const itemStatus = sale.querySelector('#quick-status');
  const catalogue = Array.from(sale.querySelectorAll('#quick-catalogue option'));
  const prices = new Map(catalogue.map(item => [item.value, Number(item.dataset.price)]));
  const priceOf = value => {
    if (!value) return 0;
    if (!/^\d{1,8}(\.\d{1,2})?$/.test(value)) return null;
    const [whole, fraction = ''] = value.split('.');
    return Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  };
  function billItems() {
    const result = new Map();
    for (const line of sale.elements.items.value.split(/\r?\n/).filter(line => line.trim())) {
      const parts = line.split(',').map(part => part.trim());
      if (parts.length !== 2 || !prices.has(parts[0]) || !/^[1-9]\d{0,4}$/.test(parts[1]) || result.has(parts[0])) return null;
      result.set(parts[0], Number(parts[1]));
    }
    return result;
  }
  function amountDue() {
    if (!dueDisplay) return null;
    const list = billItems();
    if (!list?.size) return null;
    const subtotal = Array.from(list).reduce((sum,[code,number])=>sum+prices.get(code)*number,0);
    const discount = priceOf(sale.elements.discount.value.trim());
    return discount === null || discount >= subtotal || !Number.isSafeInteger(subtotal) ? null : subtotal-discount;
  }
  function totals() {
    const paid = payments.map(key => priceOf(sale.elements[key].value.trim()));
    const valid = paid.every(value=>value !== null);
    const sum = valid ? paid.reduce((total,value)=>total+value,0) : null;
    document.querySelector('#sale-total').textContent = valid ? moneyFormat.format(sum / 100) : 'Check payment amounts';
    if (dueDisplay) {
      const due = amountDue();
      dueDisplay.textContent = due === null ? 'Add valid bill items to calculate the total'
        : 'Bill total ' + moneyFormat.format(due / 100) + (sum === due ? ' · payments match' : '');
    }
  }
  function addItem() {
    const raw = sku.value.trim();
    const exact = catalogue.find(item=>item.value===raw);
    const matches = catalogue.filter(item=>item.value.toLowerCase()===raw.toLowerCase() || item.label.toLowerCase()===raw.toLowerCase());
    const item = exact || (matches.length===1 ? matches[0] : null);
    if (!item) { itemStatus.textContent = 'Choose a matching SKU or an exact, unique item name.'; return; }
    if (!/^[1-9]\d{0,4}$/.test(qty.value)) { itemStatus.textContent = 'Enter a whole quantity between 1 and 99,999.'; return; }
    const list = billItems();
    if (!list) { itemStatus.textContent = 'Correct the bill items below before adding another item.'; return; }
    const next = (list.get(item.value) || 0) + Number(qty.value);
    if (next > 99999) { itemStatus.textContent = 'This quantity is too large.'; return; }
    list.set(item.value,next);
    sale.elements.items.value = Array.from(list, ([code,number])=>code+','+number).join('\n');
    sale.elements.items.dispatchEvent(new Event('input',{bubbles:true}));
    itemStatus.textContent = 'Added ' + item.label + '. Total quantity: ' + next + '.';
    sku.value=''; qty.value='1'; sku.focus();
  }
  sale.querySelectorAll('[data-js]').forEach(element=>element.hidden=false);
  sale.querySelector('[data-bill-number]')?.addEventListener('click',()=>{
    const bill=sale.elements.bill;
    if (!bill.value.trim()) {
      bill.value=sale.dataset.businessDay.replaceAll('-','')+'-'+sale.elements.request.value.slice(0,16).toUpperCase();
      bill.dispatchEvent(new Event('input',{bubbles:true}));
    }
    bill.focus();
  });
  if (sku) {
    sale.querySelector('[data-add-item]').addEventListener('click',addItem);
    for (const field of [sku,qty]) field.addEventListener('keydown',event=>{
      if (event.key==='Enter') { event.preventDefault(); addItem(); }
    });
    for (const button of sale.querySelectorAll('[data-pay]')) button.addEventListener('click',()=>{
      const mode=button.dataset.pay;
      const due=amountDue();
      if (due===null || due > 9999999999) { itemStatus.textContent='Add valid items and check the discount first.'; return; }
      if (payments.some(key=>key!==mode && priceOf(sale.elements[key].value.trim())!==0)) {
        itemStatus.textContent='Another payment method has an amount. Keep your split payment or clear that field first.';
        return;
      }
      sale.elements[mode].value=(due/100).toFixed(2);
      sale.elements[mode].dispatchEvent(new Event('input',{bubbles:true}));
      itemStatus.textContent='Payment amount filled. Verify payment before confirming the sale.';
    });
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
  sale.addEventListener('input', event => {
    if (!event.target.name) return;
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
    const values = new URLSearchParams(new FormData(sale));
    const locked = Array.from(sale.elements).filter(field => !field.disabled);
    for (const field of locked) field.disabled = true;
    status.textContent = 'Confirming sale…';
    await active;
    values.set('revision', sale.elements.revision.value);
    try {
      const response = await fetch('/sale', {method:'POST',headers:{'X-Sai-JSON':'1'},body:values});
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
    for (const field of locked) field.disabled = false;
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
