/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Keep decimal text intact through editing; validate before converting it for the API. */
const jxcUI = (() => {
  const num = jxcAmount.fmt;
  function money(value) {
    return padMoney(num(value));
  }
  function padMoney(text) {
    const digits = text.split('.')[1];
    return digits === undefined ? text + '.00' : text + (digits.length === 1 ? '0' : '');
  }
  function preview(calculate) {
    try { return calculate(); }
    catch (e) {
      if (e.name !== 'AmountError') throw e;
      return '请核对数值';
    }
  }
  function sum(rows, read) { return jxcAmount.moneySumArray(rows.map(read)); }
  function sumText(rows, read, currency = false) {
    const text = jxcAmount.sumText(rows.map(read));
    return currency ? padMoney(text) : text;
  }
  function cell(value) { return typeof value === 'number' ? num(value) : value; }
  function column(row, col, value) { return cell(value); }
  function atLeast(value, minimum) {
    const number = jxcAmount.check(value);
    if (number < minimum) throw new jxcAmount.AmountError('数值不能低于 ' + num(minimum));
    return number;
  }
  function checkedFields(source, fields) {
    return Object.fromEntries(fields.map(k => [k, jxcAmount.check(source[k])]));
  }
  function notify(event) {
    const err = event.reason || event.error;
    if (err?.name !== 'AmountError') return;
    event.preventDefault();
    ElementPlus.ElMessage.error(err.message);
  }
  window.addEventListener('error',notify);
  window.addEventListener('unhandledrejection',notify);
  return Object.freeze({num, money, preview, sum, sumText, cell, column, atLeast, checkedFields});
})();

/* Shared line editor for the non-Vue document pages. */
const entryForms = (() => {
  const { money, num, preview, sumText } = jxcUI;
  const lineTotal = it => jxcAmount.line(jxcAmount.check(it.qty), jxcAmount.check(it.price), it.discont ?? 100);
  const icons = new Map();
  function icon(name) {
    if (!icons.has(name)) {
      const holder = document.createElement('i');
      Vue.render(Vue.h(ElementPlusIconsVue[name]), holder);
      icons.set(name, `<i class="el-icon" aria-hidden="true">${holder.innerHTML}</i>`);
      Vue.render(null, holder);
    }
    return icons.get(name);
  }

  function detail(prefix) {
    return `<div class="entry-quick">
      <strong class="entry-subtitle">商品明细 <small id="entry-count">0 项</small></strong>
      <div class="entry-search">${icon('Search')}<input id="be_quick" aria-label="搜索商品" placeholder="名称、编号、条码或拼音码"></div>
      <label for="be_qty">数量</label><input id="be_qty" type="number" step="any" value="1">
      <button class="btn green" id="be_addq">${icon('Plus')}添加</button>
      <button class="btn" id="be_pick">${icon('Goods')}选择商品</button>
    </div>
    <div id="be_items"></div>
    <div class="entry-total"><span>合计数量 <b id="${prefix}_tqty">0</b></span>
      ${prefix==='tr' ? '' : `<span>合计金额 <b class="entry-money">¥ <span id="${prefix}_tamt">0.00</span></b></span>`}
    </div>`;
  }

  function lines(prefix, items, render, options = {}) {
    const box = $('be_items');
    const priced = prefix !== 'tr';
    const stock = options.stock;
    const memo = options.memo;
    const cols = ['序号','商品编号','商品名称','单位'];
    if (priced) cols.push('规格');
    cols.push('数量');
    if (priced) cols.push(options.priceLabel || '单价', '金额');
    if (stock) cols.push('库存');
    if (memo) cols.push('备注');
    cols.push('操作');
    const numeric = ['数量','单价','报价','入库成本','金额','库存'];
    const headers = cols.map(c=>`<th class="${numeric.includes(c)?'num':''}">${c}</th>`).join('');
    const rows = items.map((it,i) => {
      function field(key, label) {
        const number = key !== 'memo';
        return `<td><input data-field="${key}" aria-label="第${i+1}行${label}" ${
          number ? 'type="number" required step="any" inputmode="decimal"' : 'placeholder="选填"'
        } value="${esc(String(number ? jxcUI.cell(it[key]) ?? '' : it[key] ?? ''))}"></td>`;
      }
      return `<tr data-line="${i}"><td>${i+1}</td><td>${esc(it.pcode)}</td>
        <td class="line-name">${esc(it.pname)}</td><td>${esc(it.unit || '')}</td>
        ${priced ? `<td>${esc(it.spec || '')}</td>` : ''}
        ${field('qty','数量')}
        ${priced ? (options.fixedPrice ? `<td class="num">${esc(num(it.price))}</td>` : field('price',options.priceLabel || '单价'))+'<td class="num line-amount"></td>' : ''}
        ${stock ? '<td class="num line-stock"></td>' : ''}${memo ? field('memo','备注') : ''}
        <td><button type="button" class="entry-delete" title="删除明细" aria-label="删除第${i+1}行">${icon('Delete')}</button></td></tr>`;
    });
    box.innerHTML = `<table><thead><tr>${headers}</tr></thead><tbody>${rows.join('')}</tbody></table>` +
      (items.length ? '' : `<div class="entry-empty">${icon('Box')}暂无商品明细</div>`);

    function updateLine(row, it) {
      if (priced) row.querySelector('.line-amount').textContent = preview(() => money(lineTotal(it)));
      for (const input of row.querySelectorAll('input[type=number]')) {
        try {
          const value = jxcAmount.check(input.value);
          input.setCustomValidity(input.dataset.field==='qty' && value<=0 ? '数量必须大于零' : '');
        } catch (e) { input.setCustomValidity(e.message); }
      }
      if (stock) {
        const available = stock.get(it.pid) || 0;
        const short = options.outgoing && it.qty > available;
        row.classList.toggle('short', !!short);
        row.querySelector('.line-stock').textContent = (short ? '不足 · ' : '') + num(available);
      }
    }
    function totals() {
      $('entry-count').textContent = items.length + ' 项';
      $(prefix+'_tqty').textContent = preview(() => sumText(items, it => jxcAmount.check(it.qty)));
      if (priced) $(prefix+'_tamt').textContent = preview(() => sumText(items, lineTotal, true));
    }
    const body = box.querySelector('tbody');
    items.forEach((it,i)=>updateLine(body.rows[i],it));
    totals();
    // Keep the active input in place while recalculating, including during Tab navigation.
    body.oninput = e => {
      const input = e.target;
      const row = input.closest('tr');
      const it = items[row.dataset.line];
      const key = input.dataset.field;
      if (key === 'memo') { it.memo = input.value; return; }
      if (key !== 'price' && key !== 'qty') return;
      try { it[key] = jxcAmount.check(input.value); }
      catch (e) { it[key] = input.value; }
      updateLine(row,it);
      totals();
    };
    body.onclick = e => {
      const remove = e.target.closest('.entry-delete');
      if (!remove) return;
      items.splice(Number(remove.closest('tr').dataset.line),1);
      render();
    };
  }

  function setup(bar, grid) {
    const simple = grid.querySelector('.frm:has(#b_amount,#ie_amount),.billhead:has(#load_check)');
    if (simple) {
      simple.classList.add('paired-fields');
      for (const label of simple.querySelectorAll(':scope > label')) {
        const input=label.nextElementSibling;
        if (!input?.matches('input,select')) continue;
        label.htmlFor=input.id;
        const field=document.createElement('div');
        label.before(field);
        field.append(label,input);
      }
    }
    if (!grid.querySelector('.entry-quick')) return;
    const head = grid.firstElementChild;
    const fields = head.nextElementSibling;
    const title = head.querySelector('b');
    const badge = head.querySelector('[id$="_badge"]');
    const heading = bar.querySelector('b');
    heading.textContent = title.textContent;
    if (badge) {
      heading.after(badge);
      const syncStatus=()=>{
        const saved=badge.textContent!=='待保存';
        const approved=badge.textContent==='已审核';
        badge.classList.toggle('approved',approved);
        bar.querySelector('[id$="_audit"]').disabled=!saved || approved;
        bar.querySelector('[id$="_unaudit"]').disabled=!approved;
        bar.querySelector('[id$="_save"]').disabled=approved;
      };
      syncStatus();
      new MutationObserver(syncStatus).observe(badge,{childList:true});
    }
    const actions = {'保存':'Check','单据查询':'Search','订单查询':'Search','调拨查询':'Search',
      '审核':'CircleCheck','反审':'RefreshLeft','重置':'Refresh','打印':'Printer'};
    for (const button of bar.querySelectorAll('button')) {
      const name = actions[button.textContent.trim()];
      if (name) button.insertAdjacentHTML('afterbegin',icon(name));
      if (button.id.endsWith('_save')) button.addEventListener('click', e => {
        const invalid = grid.querySelector('#be_items input:invalid');
        if (invalid) { e.stopImmediatePropagation(); invalid.reportValidity(); }
      },true);
    }
    const form = document.createElement('div');
    form.className = 'entry-fields';
    const labels = [...head.querySelectorAll('label'), ...fields.querySelectorAll('label')];
    labels.forEach((label,i) => {
      const input = label.nextElementSibling;
      const group = document.createElement('div');
      input.id ||= 'entry-field-'+i;
      label.htmlFor = input.id;
      if (label.textContent.includes('*')) input.setAttribute('aria-required','true');
      if (input.id.endsWith('_memo')) group.className = 'wide';
      group.append(label,input);
      form.append(group);
    });
    head.replaceWith(form);
    fields.remove();
    const qty = $('be_qty');
    function validateQuantity(e) {
      if (e.type==='keydown' && e.key!=='Enter') return;
      try { qty.setCustomValidity(jxcAmount.check(qty.value)>0 ? '' : '数量必须大于零'); }
      catch (err) { qty.setCustomValidity(err.message); }
      if (!qty.reportValidity()) e.stopImmediatePropagation();
    }
    $('be_quick').addEventListener('keydown',validateQuantity,true);
    $('be_pick').addEventListener('click',validateQuantity,true);
    $('be_qty').addEventListener('keydown',e=>{ if (e.key==='Enter') $('be_addq').click(); });
  }
  for (const id of ['app-logo','login-logo']) {
    const logo=document.getElementById(id);
    if (logo) logo.innerHTML=icon('Box');
  }
  return {detail, lines, setup, icon};
})();
