/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次2续: 采购订单/生产入库单 易特式开单页 ================= */

let PO_STATE = null;

async function porderPage(kind, a, b, c) {
  let bar, grid;
  if (c !== undefined) { bar = b; grid = c; } else { bar = a; grid = b; }
  const isSale = kind === 'sale';
  const cfg = BE_CFG[kind];
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  PO_STATE = { kind: kind, items: [], num: '', partner: '' };
  window.PO_ITEMS = PO_STATE.items;

  const partners = await apiGet('/api/' + (isSale ? 'customers' : 'suppliers'));
  const partOpts = partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  const partnerLbl = isSale ? '客户' : '供应商';

  bar.innerHTML = '<b style="color:#2b528c">' + (isSale ? '销售订单' : '采购订单') + '开单</b>' +
    ' <button class="btn green" id="po_save">保存</button>' +
    ' <button class="btn" onclick="nav(\'' + kind + '_q\')">订单查询</button>' +
    ' <button class="btn gray" onclick="nav(\'' + kind + '_order\')">重置</button>' +
    ' <span id="po_hint" style="font-size:12px;color:#888">保存后可在订单查询里【转单】生成' + (isSale ? '销售出库单' : '采购入库单') + '</span>';

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + (isSale ? '销售订单' : '采购订单') + '</b>' +
    '<label style="font-size:13px">订货日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="po_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + partnerLbl + '</label><select id="be_partner"><option value="">(未选择)</option>' + partOpts + '</select>' +
    '<label style="text-align:right;color:#555">' + (isSale ? '出库仓库' : '入库仓库') + '</label><select id="be_wid">' + whOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo">' +
    '</div>' +
    entryForms.detail('po');

  const products = await apiGet('/api/products');

  var oldDl = document.getElementById('be_prod_dl'); if (oldDl) oldDl.remove();
  var prodDl = document.createElement('datalist'); prodDl.id = 'be_prod_dl';
  function refreshProdDl() {
    var dwid = parseInt($('be_wid').value || 0);
    prodDl.innerHTML = products.map(function(p){
      var v = p.pym || p.code;
      var sr = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === dwid; });
      var stock = sr ? sr.qty : 0;
      return '<option value="' + esc(v) + '">' + esc(p.code) + ' ' + esc(p.name) + ' ' + esc(p.pym || '') + ' 库存:' + jxcUI.num(stock) + '</option>';
    }).join('');
  }
  document.body.appendChild(prodDl);
  $('be_quick').setAttribute('list', 'be_prod_dl');
  refreshProdDl();
  $('be_wid').addEventListener('change', refreshProdDl);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    if (hits.length === 1) { poAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(function(p) { var sr=(window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){return x.pid===p.id && x.wid===parseInt($('be_wid').value);}); return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + jxcUI.num(sr?.qty) + '</td></tr>'; }).join('') +
        '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
      $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
        b.onclick = function() {
          const p = hits.find(function(x){ return x.id === parseInt(b.dataset.pid); });
          dlgClose();
          if (p) poAddItem(p, qty);
        };
      });
    } else alert('未找到产品: ' + kw);
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function() {
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>单价</th></tr>' +
      products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + jxcUI.num(isSale ? p.price_sale : p.price_in) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = products.find(function(x){ return x.id === parseInt(b.dataset.pid); });
        dlgClose();
        if (p) poAddItem(p, pageDecimal('be_qty', 1));
      };
    });
  };

  poRender();

  function poAddItem(p, qty) {
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: (isSale ? p.price_sale : p.price_in) || 0 };
    PO_STATE.items.push(data);
    poRender();
  }
  window.poRender = poRender;
  function poRender() {
    window.PO_ITEMS = PO_STATE.items;
    entryForms.lines('po', PO_STATE.items, poRender, {});
  }

  $('po_save').onclick = function() {
    const items = pageDocumentLines(PO_STATE.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    api('/api/porder/' + kind, 'POST', { mdate: $('be_mdate').value, partner: $('be_partner').value || '未选择',
      wid: parseInt($('be_wid').value), keyman: $('be_keyman').value, memo: $('be_memo').value,
      items: items.map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price }; }) })
    .then(function(r) {
      $('po_num').value = r.num;
      alert('订单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total) + '\n可在订单查询里【转单】');
    })
    .catch(function(e) { alert(e.message); });
  };
  status((isSale ? '销售订单' : '采购订单') + ' — 保存后到订单查询里【转单】生成出入库单');
}

function productionButtons(prefix, actions) {
  for (const [button, action] of [['save','edit'], ['audit','audit'], ['unaudit','reverse']]) {
    const el = $(prefix + '_' + button);
    if (el) el.style.setProperty('display', actions?.includes(action) ? '' : 'none', 'important');
  }
}
async function refreshProductionButtons(prefix, num, rule) {
  productionButtons(prefix, []);
  if (!rule.read) return;
  try {
    const doc = await apiGet('/api/production/' + encodeURIComponent(num));
    if ($(prefix + '_num')?.value === num) productionButtons(prefix, doc.head.actions);
  } catch (e) { status(e.message); }
}
window.editProdIn = function(num){ window.__PROD_IN_EDIT__ = num; nav('prod_in'); };
/* ---- 生产入库单 易特式多行明细开单页 ---- */
let PIN = null;
async function prodInPage(bar, grid) {
  const rule = (await apiGet('/api/production_permissions')).prod_in;
  if (!window.__PROD_IN_EDIT__ && !rule.create) return status('没有生产入库新建权限');
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  PIN = { items: [], num: '', editMode: false };
  window.PIN_ITEMS = PIN.items;
  const products = await apiGet('/api/products');
  const piDepts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
  const piStaff = await apiGet('/api/staff');
  const planField = await materialPlanField('pi_plan', true);
  const piDeptOpts = piDepts.map(function(d){ return '<option value="' + esc(d.name) + '">' + esc(d.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">生产入库单</b>' +
    ' <button class="btn green" id="pi_save">保存</button>' +
    ' <button class="btn" id="pi_audit">审核</button>' +
    ' <button class="btn" id="pi_unaudit">反审</button>' +
    ' <button class="btn gray" onclick="nav(\'prod_in\')">重置</button>' +
    ' <span id="pi_hint" style="font-size:12px;color:#888">审核只增加成品库存，原料由生产领料单扣减</span>';

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">生产入库单</b>' +
    '<span id="pi_badge" style="background:#e67e22;color:#fff;padding:2px 10px;border-radius:3px;font-size:13px">待保存</span>' +
    '<label style="font-size:13px">入库日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="pi_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">入库仓库</label><select id="be_wid">' + whOpts + '</select>' +
    planField +
    '<label style="text-align:right;color:#555">入库部门 <span style="color:#c0392b">*</span></label><select id="pi_dept"><option value="">请选择部门</option>' + piDeptOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><select id="be_keyman"><option value="">请选择经手人</option></select>' +
    '<label style="text-align:right;color:#555">制单</label><input readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo" style="grid-column:2/7">' +
    '</div>' +
    entryForms.detail('pi');

  var oldDl = document.getElementById('be_prod_dl'); if (oldDl) oldDl.remove();
  var prodDl = document.createElement('datalist'); prodDl.id = 'be_prod_dl';
  function refreshProdDl() {
    var dwid = parseInt($('be_wid').value || 0);
    prodDl.innerHTML = products.map(function(p){
      var v = p.pym || p.code;
      var sr = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === dwid; });
      var stock = sr ? sr.qty : 0;
      return '<option value="' + esc(v) + '">' + esc(p.code) + ' ' + esc(p.name) + ' ' + esc(p.pym || '') + ' 库存:' + jxcUI.num(stock) + '</option>';
    }).join('');
  }
  document.body.appendChild(prodDl);
  $('be_quick').setAttribute('list', 'be_prod_dl');
  refreshProdDl();
  $('be_wid').addEventListener('change', refreshProdDl);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    if (hits.length === 1) piAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus();
    if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>BOM</th></tr>' +
        hits.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + (p.has_bom ? '有' : '无') + '</td></tr>'; }).join('') +
        '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
      $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
        b.onclick = function() {
          const p = hits.find(function(x){ return x.id === parseInt(b.dataset.pid); });
          dlgClose();
          if (p) piAddItem(p, qty);
        };
      });
    }
    if (hits.length === 0) alert('未找到产品: ' + kw);
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function() {
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>单位</th><th>规格</th><th>库存</th></tr>' +
      products.map(function(p) { var sr=(window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){return x.pid===p.id && x.wid===parseInt($('be_wid').value);}); return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.unit || '') + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + jxcUI.num(sr?.qty) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = products.find(function(x){ return x.id === parseInt(b.dataset.pid); });
        dlgClose();
        if (p) piAddItem(p, pageDecimal('be_qty', 1));
      };
    });
  };

  piRender();

  function piFillStaff() {
    const dept = $('pi_dept').value;
    const opts = piStaff.filter(function(s){ return !dept || s.dept === dept; }).map(function(s){ return '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>'; }).join('');
    $('be_keyman').innerHTML = '<option value="">请选择经手人</option>' + opts;
  }
  $('pi_dept').onchange = piFillStaff;
  piFillStaff();

  const editNum = window.__PROD_IN_EDIT__ || '';
  window.__PROD_IN_EDIT__ = '';
  productionButtons('pi', editNum ? [] : ['edit']);
  if (editNum) {
    PIN.editMode = true; PIN.num = editNum;
    apiGet('/api/production/' + encodeURIComponent(editNum)).then(function(d) {
      const h = d.head || d;
      productionButtons('pi', h.actions);
      $('pi_num').value = editNum;
      $('pi_plan').value = h.plan_num || '';
      if (h.mdate) $('be_mdate').value = h.mdate;
      if (h.wid) $('be_wid').value = h.wid;
      if (h.dept) { const dd = piDepts.find(function(d){ return d.name === h.dept || String(d.id) === String(h.dept); }); if (dd) $('pi_dept').value = dd.name; }
      piFillStaff();
      if (h.keyman) $('be_keyman').value = h.keyman;
      if (h.memo) $('be_memo').value = h.memo;
      $('pi_badge').textContent = h.audit || '待审核';
      PIN.items = (d.items || []).map(function(it){ return {pid:it.pid,pcode:it.pcode||'',pname:it.pname||'',unit:it.unit||'',spec:it.spec||'',qty:it.qty,price:it.price||0,memo:it.memo||''}; });
      piRender();
    }).catch(function(e){ alert('加载生产入库单失败: ' + e.message); });
  }

  function piAddItem(p, qty) {
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
    PIN.items.push(data);
    piRender();
  }
  window.piRender = piRender;
  function piRender() {
    window.PIN_ITEMS = PIN.items;
    entryForms.lines('pi', PIN.items, piRender, {memo:true, priceLabel:'入库成本'});
  }

  $('pi_save').onclick = function() {
    const items = pageDocumentLines(PIN.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    const dept = $('pi_dept').value.trim();
    const keyman = $('be_keyman').value.trim();
    if (!dept) { alert('入库部门必填'); $('pi_dept').focus(); return; }
    if (!keyman) { alert('经手人必填'); $('be_keyman').focus(); return; }
    const wasEdit = PIN.editMode;
    const saveButton = $('pi_save');
    saveButton.disabled = true;
    const saveApi = wasEdit ? ('/api/production/' + encodeURIComponent(PIN.num)) : '/api/production/in_batch';
    const saveMethod = wasEdit ? 'PUT' : 'POST';
    api(saveApi, saveMethod, { mdate: $('be_mdate').value, wid: parseInt($('be_wid').value),
      plan_num: $('pi_plan').value, dept: dept, keyman: keyman, memo: $('be_memo').value,
      items: items.map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price, memo: x.memo }; }) })
    .then(function(r) {
      $('pi_num').value = r.num || PIN.num;
      $('pi_badge').textContent = '待审核';
      PIN.num = r.num || PIN.num;
      PIN.editMode = true;
      refreshProductionButtons('pi', PIN.num, rule);
      alert(wasEdit ? ('生产入库单已修改!\n单号: ' + PIN.num) : ('生产入库单已保存!\n单号: ' + r.num + '\n审核后只增加成品库存\n金额: ' + jxcUI.money(r.total)));
    })
    .catch(function(e) { alert(e.message); })
    .finally(function() { saveButton.disabled = false; });
  };
  $('pi_audit').onclick = function() {
    if (!PIN.num) { alert('请先保存单据'); return; }
    api('/api/production/' + PIN.num + '/audit', 'POST', { status: '已审核' }).then(function() {
      $('pi_badge').textContent = '已审核';
      refreshProductionButtons('pi', PIN.num, rule);
      status('生产入库单 ' + PIN.num + ' 已审核');
    }).catch(function(e) { alert(e.message); });
  };
  $('pi_unaudit').onclick = function() {
    if (!PIN.num) { alert('请先保存单据'); return; }
    api('/api/production/' + PIN.num + '/audit', 'POST', { status: '待审核' }).then(function() {
      $('pi_badge').textContent = '待审核';
      refreshProductionButtons('pi', PIN.num, rule);
      status('生产入库单 ' + PIN.num + ' 已反审');
    }).catch(function(e) { alert(e.message); });
  };
  status('生产入库单 · 有 BOM 的成品须关联计划，审核前须完成领料');
}

window.editProdIssue = function(num){ window.__PROD_OUT_EDIT__ = num; nav('prod_out'); };
async function showProductionDetail(num) {
  const d = await api('/api/production/' + encodeURIComponent(num));
  const h = d.head || d;
  let h2 = '<h3>生产领料单 ' + esc(num) + '</h3><div class="billhead">' +
    '<label>材料领用计划</label><span>' + esc(h.plan_num || '') + '</span>' +
    '<label>日期</label><span>' + esc(h.mdate || '') + '</span>' +
    '<label>部门</label><span>' + esc(h.dept || '') + '</span>' +
    '<label>领料人</label><span>' + esc(h.receiver || '') + '</span>' +
    '<label>状态</label><span>' + esc(h.audit || '待审核') + '</span>' +
    '<label>备注</label><span>' + esc(h.memo || '') + '</span></div>';
  h2 += '<table><tr><th>产品编号</th><th>品名</th><th>数量</th><th>单价</th><th>备注</th></tr>';
  (d.items || []).forEach(function(it) {
    h2 += '<tr><td>' + esc(it.pcode || '') + '</td><td>' + esc(it.pname || '') + '</td><td>' + jxcUI.num(it.qty) + '</td><td>' + jxcUI.num(it.price) + '</td><td>' + esc(it.memo || '') + '</td></tr>';
  });
  h2 += '</table><div class="dlgbtns">';
  if (h.actions?.includes('edit')) h2 += '<button class="btn green" onclick="dlgClose();editProdIssue(' + esc(JSON.stringify(num)) + ')">修改</button>';
  h2 += '<button class="btn gray" onclick="dlgClose()">关闭</button></div>';
  dlgOpen(h2);
}
/* 生产领料单 易特式多行明细开单页 */
async function prodOutPage(bar, grid) {
  const rule = (await apiGet('/api/production_permissions')).prod_out;
  if (!window.__PROD_OUT_EDIT__ && !rule.create) return status('没有生产领料新建权限');
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  const POUT = { items: [], num: '', editMode: false };
  window.POUT_ITEMS = POUT.items;
  const products = await apiGet('/api/products');
  const st = await apiGet('/api/stock');
  const depts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
  const staffRows = await apiGet('/api/staff');
  const planField = await materialPlanField('po2_plan');
  const deptOpts = depts.map(function(d){ return '<option value="' + d.id + '">' + esc(d.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">生产领料单</b>' +
    ' <button class="btn green" id="po2_save">保存</button>' +
    ' <button class="btn" id="po2_audit">审核</button>' +
    ' <button class="btn" id="po2_unaudit">反审</button>' +
    ' <button class="btn gray" onclick="nav(\'prod_out\')">重置</button>' +
    ' <span id="po2_hint" style="font-size:12px;color:#888">保存时校验库存, 审核后才扣减库存</span>';

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">生产领料单</b>' +
    '<span id="po2_badge" style="background:#e67e22;color:#fff;padding:2px 10px;border-radius:3px;font-size:13px">待保存</span>' +
    '<label style="font-size:13px">领料日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="po2_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">领料仓库</label><select id="be_wid">' + whOpts + '</select>' +
    planField +
    '<label style="text-align:right;color:#555">领料部门 <span style="color:#c0392b">*</span></label><select id="po2_dept"><option value="">请选择部门</option>' + deptOpts + '</select>' +
    '<label style="text-align:right;color:#555">领料人 <span style="color:#c0392b">*</span></label><select id="po2_receiver"><option value="">请选择领料人</option></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">制单</label><input readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo" placeholder="可选填">' +
    '</div>' +
    entryForms.detail('po2');

  var oldDl = document.getElementById('be_prod_dl'); if (oldDl) oldDl.remove();
  var prodDl = document.createElement('datalist'); prodDl.id = 'be_prod_dl';
  function refreshProdDl() {
    var dwid = parseInt($('be_wid').value || 0);
    prodDl.innerHTML = products.map(function(p){
      var v = p.pym || p.code;
      var sr = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === dwid; });
      var stock = sr ? sr.qty : 0;
      return '<option value="' + esc(v) + '">' + esc(p.code) + ' ' + esc(p.name) + ' ' + esc(p.pym || '') + ' 库存:' + jxcUI.num(stock) + '</option>';
    }).join('');
  }
  document.body.appendChild(prodDl);
  $('be_quick').setAttribute('list', 'be_prod_dl');
  refreshProdDl();
  $('be_wid').addEventListener('change', refreshProdDl);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const wid = parseInt($('be_wid').value);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    const add = function(p) {
      const srow = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === wid; });
      p._stock = srow ? srow.qty : 0;
      const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
      POUT.items.push(data);
      po2Render();
      $('be_quick').value = ''; $('be_quick').focus();
    };
    if (hits.length === 1) add(hits[0]);
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(function(p) { var sr=(window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){return x.pid===p.id && x.wid===parseInt($('be_wid').value);}); return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + jxcUI.num(sr?.qty) + '</td></tr>'; }).join('') +
        '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
      $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
        b.onclick = function() {
          const p = hits.find(function(x){ return x.id === parseInt(b.dataset.pid); });
          dlgClose();
          if (p) add(p);
        };
      });
    } else alert('未找到产品: ' + kw);
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function() {
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>单位</th><th>规格</th><th>库存</th></tr>' +
      products.map(function(p) { var sr=(window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){return x.pid===p.id && x.wid===parseInt($('be_wid').value);}); return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.unit || '') + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + jxcUI.num(sr?.qty) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = products.find(function(x){ return x.id === parseInt(b.dataset.pid); });
        dlgClose();
        if (p) {
          const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: pageDecimal('be_qty', 1), price: p.price_in || 0, memo: '' };
          POUT.items.push(data);
          po2Render();
        }
      };
    });
  };

  po2Render();

  const editNum = window.__PROD_OUT_EDIT__ || '';
  window.__PROD_OUT_EDIT__ = '';
  productionButtons('po2', editNum ? [] : ['edit']);
  if (editNum) {
    POUT.editMode = true; POUT.num = editNum;
    apiGet('/api/production/' + encodeURIComponent(editNum)).then(function(d) {
      const h = d.head || d;
      productionButtons('po2', h.actions);
      $('po2_num').value = editNum;
      $('po2_plan').value = h.plan_num || '';
      if (h.mdate) $('be_mdate').value = h.mdate;
      if (h.wid) $('be_wid').value = h.wid;
      const dept = depts.find(d => d.name === h.dept) || depts.find(d => String(d.id) === String(h.dept));
      if (dept) $('po2_dept').value = dept.id;
      fillReceivers();
      if (h.receiver) $('po2_receiver').value = h.receiver;
      if (h.keyman || h.operator) $('be_keyman').value = h.keyman || h.operator;
      if (h.memo) $('be_memo').value = h.memo;
      $('po2_badge').textContent = h.audit || '待审核';
      POUT.items = (d.items || []).map(function(it){ return {pid:it.pid,pcode:it.pcode||'',pname:it.pname||'',unit:it.unit||'',spec:it.spec||'',qty:it.qty,price:it.price||0,memo:it.memo||''}; });
      po2Render();
    }).catch(function(e){ alert('加载领料单失败: ' + e.message); });
  }

  window.po2Render = po2Render;
  function po2Render() {
    window.POUT_ITEMS = POUT.items;
    const wid = parseInt($('be_wid').value);
    entryForms.lines('po2', POUT.items, po2Render, {memo:true, fixedPrice:true, stock:new Map((window.__JXC_STOCK_CACHE || st).filter(x=>x.wid===Number($('be_wid').value)).map(x=>[x.pid,x.qty])), outgoing:true});
  }
  $('be_wid').onchange = po2Render;

  function fillReceivers() {
    const did = parseInt($('po2_dept').value || 0);
    const opts = staffRows.filter(s => did && s.dept_id === did && !s.stop).map(s => '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>').join('');
    $('po2_receiver').outerHTML = opts
      ? '<select id="po2_receiver"><option value="">请选择领料人</option>' + opts + '</select>'
      : '<input id="po2_receiver" ' + (did ? 'placeholder="请输入姓名"' : 'disabled placeholder="请先选择部门"') + '>';
  }
  $('po2_dept').onchange = fillReceivers;
  fillReceivers();

  $('po2_save').onclick = async function() {
    if (this.disabled) return;
    const items = pageDocumentLines(POUT.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    const dept = $('po2_dept').value.trim();
    const receiver = $('po2_receiver').value.trim();
    if (!dept) { alert('领料部门必填'); $('po2_dept').focus(); return; }
    if (!receiver) { alert('领料人必填'); $('po2_receiver').focus(); return; }
    const wasEdit = POUT.editMode;
    const saveApi = wasEdit ? ('/api/production/' + encodeURIComponent(POUT.num)) : '/api/production/out_batch';
    const body = { mdate: $('be_mdate').value, wid: parseInt($('be_wid').value),
      plan_num: $('po2_plan').value, dept: dept, receiver: receiver, keyman: $('be_keyman').value, memo: $('be_memo').value,
      items: items.map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price || 0, memo: x.memo }; }) };
    const buttons = [this, $('po2_audit'), $('po2_unaudit')];
    buttons.forEach(b => b.disabled = true);
    try {
      const r = wasEdit ? await api(saveApi, 'PUT', body) : await submitIssue(saveApi, body, this);
      if (!r || !this.isConnected) return;
      $('po2_num').value = r.num || POUT.num;
      $('po2_badge').textContent = r.audit || '待审核';
      POUT.num = r.num || POUT.num;
      POUT.editMode = true;
      refreshProductionButtons('po2', POUT.num, rule);
      apiGet('/api/stock').then(s2 => { if (this.isConnected) { st.splice(0, st.length, ...s2); po2Render(); } });
      if (r.replayed) return alert('已保存过本次领料，沿用原单 ' + r.num);
      alert(wasEdit ? ('生产领料单已修改!\n单号: ' + POUT.num) : ('生产领料单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)));
    } catch (e) { alert(e.message); }
    finally { buttons.forEach(b => b.disabled = false); }
  };
  $('po2_audit').onclick = function() {
    if (!POUT.num) { alert('请先保存单据'); return; }
    api('/api/production/' + POUT.num + '/audit', 'POST', { status: '已审核' }).then(function() {
      $('po2_badge').textContent = '已审核';
      refreshProductionButtons('po2', POUT.num, rule);
      status('生产领料单 ' + POUT.num + ' 已审核');
      apiGet('/api/stock').then(function(s2) { st.length = 0; s2.forEach(function(x){ st.push(x); }); po2Render(); });
    }).catch(function(e) { alert(e.message); });
  };
  $('po2_unaudit').onclick = function() {
    if (!POUT.num) { alert('请先保存单据'); return; }
    api('/api/production/' + POUT.num + '/audit', 'POST', { status: '待审核' }).then(function() {
      $('po2_badge').textContent = '待审核';
      refreshProductionButtons('po2', POUT.num, rule);
      status('生产领料单 ' + POUT.num + ' 已反审');
      apiGet('/api/stock').then(function(s2) { st.length = 0; s2.forEach(function(x){ st.push(x); }); po2Render(); });
    }).catch(function(e) { alert(e.message); });
  };
  status('生产领料单 — 多行明细, 保存时校验库存');
}
