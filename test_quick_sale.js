'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function page() {
  const field = (value = '', name = '') => ({
    name, value, disabled: false, hidden: true, handlers: {}, focus() {},
    addEventListener(name, action) { this.handlers[name] = action; },
    dispatchEvent(event) { form.handlers[event.type]?.({target:this}); },
    textContent: ''
  });
  const sku = field();
  const qty = field('1');
  const payment = field();
  payment.dataset = {pay:'cash'};
  const add = field();
  const bill = field('', 'bill');
  const suggest = field();
  const status = field();
  const due = field();
  const product = {value:'TEA',label:'Demo Tea',dataset:{price:'6000'}};
  const chips = {'#quick-sku':sku,'#quick-qty':qty,'#bill-due':due,'#quick-status':status,
                 '[data-add-item]':add,'[data-bill-number]':suggest};
  const form = {
    handlers:{}, dataset:{businessDay:'2026-12-04'},
    elements:{request:field('0123456789abcdef0123456789abcdef','request'),bill,
              shift:field('2','shift'),revision:field('4','revision'),
              ...Object.fromEntries(['items','discount','cash','upi','card','other','credit'].map(k=>[k,field('',k)]))},
    addEventListener(name, action) { this.handlers[name]=action; },
    querySelector(key) { return chips[key]; },
    querySelectorAll(key) {
      return key==='[data-pay]' ? [payment] : key==='#quick-catalogue option' ? [product] : [];
    }
  };
  form.elements[Symbol.iterator]=function*(){yield* Object.values(this);};
  const elements = {'#sale-form':form,'#sale-total':field(),'#save-status':field()};
  const requests=[];
  const redirects=[];
  let reply;
  const FormDataMock=function(frm) {return Array.from(frm.elements).filter(el=>el.name && !el.disabled).map(el=>[el.name,el.value]);};
  vm.runInNewContext(fs.readFileSync('app.js','utf8'),{
    document:{querySelector:key=>elements[key]}, navigator:{},
    window:{addEventListener(){},location:{assign:url=>redirects.push(url)}}, Intl, Event, URLSearchParams,
    FormData:FormDataMock,
    fetch:(url,options)=>new Promise(resolve=>{requests.push([url,options]);reply=resolve;}),
    clearTimeout(){}, setTimeout(){return 1;}
  });
  return {form, sku, qty, add, payment, status, due, suggest, bill, requests, redirects,
          respond: (ok,message) => reply({ok,json:async()=>({message})})};
}

test('search by item name, merge quantities, fill cash and preserve split payment',()=>{
  const p = page();
  p.sku.value='Demo Tea'; p.qty.value='2'; p.add.handlers.click();
  p.sku.value='tea'; p.qty.value='1'; p.sku.handlers.keydown({key:'Enter',preventDefault(){}});
  assert.equal(p.form.elements.items.value,'TEA,3');
  assert.match(p.due.textContent,/180\.00/);
  p.payment.handlers.click();
  assert.equal(p.form.elements.cash.value,'180.00');
  p.form.elements.upi.value='70';
  p.form.elements.cash.value='110';
  p.payment.handlers.click();
  assert.equal(p.form.elements.cash.value,'110');
  assert.match(p.status.textContent,/Another payment/);
});

test('a suggestion never overwrites a supplied bill number',()=>{
  const p=page();
  p.suggest.handlers.click();
  assert.equal(p.bill.value,'20261204-0123456789ABCDEF');
  p.bill.value='MANUAL-1001';
  p.suggest.handlers.click();
  assert.equal(p.bill.value,'MANUAL-1001');
});

test('sale confirmation freezes the submitted bill and restores controls if the server rejects',async()=>{
  const p=page();
  p.bill.value='00009';
  p.form.elements.cash.value='60';
  const pending=p.form.handlers.submit({preventDefault(){}});
  assert.equal(p.form.elements.cash.disabled,true);
  assert.equal(p.form.elements.bill.disabled,true);
  await Promise.resolve();
  assert.equal(p.requests.length,1);
  assert.equal(p.requests[0][0],'/sale');
  assert.equal(p.requests[0][1].body.get('bill'),'00009');
  assert.equal(p.requests[0][1].body.get('cash'),'60');
  assert.equal(p.requests[0][1].body.get('revision'),'4');
  p.respond(false,'Check payment amount');
  await pending;
  assert.equal(p.form.elements.cash.disabled,false);
  assert.equal(p.form.elements.bill.disabled,false);
  assert.equal(p.redirects.length,0);
});
