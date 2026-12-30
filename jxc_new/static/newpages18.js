/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次3: 销售报价单/销售退货单 易特式开单页 ================= */

async function quotePage(bar, grid) { return beQuotePage(bar, grid); }

async function beQuotePage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  const products = await apiGet('/api/products');
  const customers = await apiGet('/api/customers?for_bill=1');
  QO_STATE = { items: [] };
  window.QO_ITEMS = QO_STATE.items;

  const tools = entryForms.toolbar(bar,grid,{prefix:'qo',title:'销售报价单',query:'q_xs_quote',path:'/api/quote/'});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">销售报价单</b>' +
    '<label style="font-size:13px">日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="qo_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">客户</label><select id="qo_cust"><option value="">(未选择)</option>' +
    customers.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('') + '</select>' +
    '<label style="text-align:right;color:#555">出库仓库</label><select id="be_wid">' + whOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="qo_memo">' +
    '</div>' +
    entryForms.detail('qo');

  const hints = bindBillProductHints(products);
  const customer = $('qo_cust');
  let selected = '', pricing = 0;
  customer.onchange = function() {
    if (QO_STATE.items.length && !confirm('更换客户会清空当前报价明细，确认更换？')) {
      customer.value = selected;
      return;
    }
    selected = customer.value;
    QO_STATE.items = [];
    qoRender();
  };
  async function add(p) {
    const cust = customer.value;
    if (!cust) { customer.focus(); return alert('请先选择报价客户'); }
    const qty = pageDecimal('be_qty', 1);
    let price = p.price_sale;
    pricing++;
    try {
      if (navGuard('custprice', true)) {
        const agreement = await api('/api/custprice/get?customer=' + encodeURIComponent(cust) + '&pid=' + p.id);
        price = agreement.price ?? price;
      }
      if (!tools.active() || customer.value !== cust) return;
      QO_STATE.items.push({pid:p.id,pcode:p.code,pname:p.name,unit:p.unit || '',spec:p.spec || '',qty,price});
      qoRender();
      $('be_quick').value = '';
      $('be_quick').focus();
    } catch (e) {
      if (tools.active()) alert('未能取得客户报价：' + e.message);
    } finally { pricing--; }
  }
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    if (hits.length === 1) add(hits[0]);
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + esc(hints.quantity(p.id)) + '</td></tr>'; }).join('') +
        '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
      $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
        b.onclick = function() {
          const p = hints.byId.get(Number(b.dataset.pid));
          dlgClose();
          if (p) add(p);
        };
      });
    } else alert('未找到产品: ' + kw);
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  // 简化: be_pick 直接展示全部
  $('be_pick').onclick = function() {
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>售价</th></tr>' +
      products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + jxcUI.num(p.price_sale) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        dlgClose();
        if (p) add(p);
      };
    });
  };

  qoRender();

  window.qoRender = qoRender;
  function qoRender() {
    window.QO_ITEMS = QO_STATE.items;
    entryForms.lines('qo', QO_STATE.items, qoRender, {priceLabel:'报价'});
  }

  $('qo_save').onclick = function() {
    if (!customer.value) return alert('请选择客户');
    if (pricing) return alert('正在核对报价，请稍后保存');
    const items = pageDocumentLines(QO_STATE.items).map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price }; });
    if (!items.length) { alert('没有有效明细行'); return; }
    tools.run(async () => {
      const r = await api('/api/quote', 'POST', { mdate: $('be_mdate').value, customer: customer.value,
        wid: parseInt($('be_wid').value), keyman: $('be_keyman').value, memo: $('qo_memo').value, items });
      if (!tools.active()) return;
      $('qo_num').value = r.num;
      await tools.saved(r.num);
      entryForms.success('已保存 ' + r.num);
    });
  };
  status('销售报价单 — 保存后在 报价查询 里可【转销售订单】');
}

/* ---- 销售退货单 易特式开单页 ---- */
let XT_STATE = null;
async function saleReturnPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  const products = await apiGet('/api/products');
  const customers = await apiGet('/api/customers?for_bill=1');
  XT_STATE = { items: [] };
  window.XT_ITEMS = XT_STATE.items;

  const tools = entryForms.toolbar(bar,grid,{prefix:'xt',title:'销售退货单',query:'q_xs_ret',path:'/api/purchase/'});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">销售退货单</b>' +
    '<label style="font-size:13px">退货日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="xt_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">退货客户</label><select id="xt_partner"><option value="">(未选择)</option>' +
    customers.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('') + '</select>' +
    '<label style="text-align:right;color:#555">退回仓库</label><select id="be_wid">' + whOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo">' +
    '</div>' +
    entryForms.detail('xt');

  const hints = bindBillProductHints(products);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    const add = function(p) {
      const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_sale, memo: '' };
      XT_STATE.items.push(data);
      xtRender();
      $('be_quick').value = ''; $('be_quick').focus();
    };
    if (hits.length === 1) add(hits[0]);
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th></tr>' +
        hits.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td></tr>'; }).join('') +
        '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
      $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
        b.onclick = function() {
          const p = hints.byId.get(Number(b.dataset.pid));
          dlgClose();
          if (p) add(p);
        };
      });
    } else alert('未找到产品: ' + kw);
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function() {
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>售价</th></tr>' +
      products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + jxcUI.num(p.price_sale) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        dlgClose();
        if (p) {
          const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: pageDecimal('be_qty', 1), price: p.price_sale, memo: '' };
          XT_STATE.items.push(data);
          xtRender();
        }
      };
    });
  };

  xtRender();

  window.xtRender = xtRender;
  function xtRender() {
    window.XT_ITEMS = XT_STATE.items;
    entryForms.lines('xt', XT_STATE.items, xtRender, {memo:true});
  }

  $('xt_save').onclick = function() {
    if (!$('xt_partner').value) return alert('请选择退货客户');
    if (!$('be_keyman').value.trim()) return alert('请填写经手人');
    const items = pageDocumentLines(XT_STATE.items).map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price, memo: x.memo }; });
    if (!items.length) { alert('没有有效明细行'); return; }
    tools.run(async () => {
      const r = await tools.postReturn({mdate: $('be_mdate').value, partner: $('xt_partner').value,
        wid: parseInt($('be_wid').value), keyman: $('be_keyman').value.trim(), memo: $('be_memo').value, items});
      if (!tools.active()) return;
      $('xt_num').value = r.num;
      await tools.saved(r.num);
      entryForms.success((r.replayed ? '已核实原单 ' : '已保存 ') + r.num);
    });
  };
  status('销售退货单 — 库存自动增加, 客户应收自动减少');
}
