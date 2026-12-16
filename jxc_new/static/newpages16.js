/* ================= 批次2: 杂项单据 易特式开单引擎(覆盖旧miscPage) + 订单开单页 ================= */

const BE_MISC_CFG = {
  misc_in:   ['其它入库单', '其它入库', 1],
  misc_out:  ['其它出库单', '其它出库', -1],
  baoyi:     ['库存报溢单', '报溢', 1],
  baosun:    ['库存报损单', '报损', -1],
  scrt:      ['生产退料单', '生产退料', 1],
  wailiao:   ['委外加工领料单', '委外加工领料', -1],
  watui:     ['委外加工退料单', '委外加工退料', 1],
  wairu:     ['委外加工入库单', '委外加工入库', 1]
};

window.editMisc = function(btype, num){ window.__MISC_EDIT__ = { btype: btype, num: num }; nav(btype); };

let MISC_STATE = null;

async function miscPage(btype, bar, grid) {
  const info = BE_MISC_CFG[btype] || MISC_TYPES[btype];
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  MISC_STATE = { btype: btype, items: [], num: '', editMode: false };
  const planField = btype === 'scrt' ? await materialPlanField('ms_plan') : '';
  window.MISC_ITEMS = MISC_STATE.items;

  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>' +
    ' <button class="btn green" id="ms_save">保存</button>' +
    ' <button class="btn gray" id="ms_print">打印</button>' +
    ' <button class="btn" onclick="nav(\'' + btype + '\')">重置</button>' +
    ' <button class="btn" onclick="nav(\'' + btype + '_q\')">单据查询</button>' +
    ' <span id="ms_mode" style="font-size:12px;color:#888"></span>' +
    ((btype === 'misc_in' || btype === 'misc_out') ? ' <button class="btn" id="ms_audit">审核</button><button class="btn gray" id="ms_unaudit">反审</button>' : '');

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + info[0] + '</b>' +
    '<label style="font-size:13px">日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="be_num" readonly placeholder="保存时生成" style="width:140px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + (info[2] < 0 ? '出库仓库' : '入库仓库') + '</label><select id="be_wid">' + whOpts + '</select>' +
    planField +
    '<label style="text-align:right;color:#555">' + (info[2] < 0 ? '发往单位' : '来源单位') + '</label><input id="be_reason" placeholder="' + (info[2] < 0 ? '如: 破损/丢失/委外厂' : '如: 盘盈/赠品') + '" style="width:180px">' +
    '<label style="text-align:right;color:#555">经手人</label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">制单</label><input readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '</div>' +
    entryForms.detail('ms');

  const products = await apiGet('/api/products');
  const st = await apiGet('/api/stock');
  var oldDl = document.getElementById('ms_prod_dl'); if (oldDl) oldDl.remove();
  var prodDl = document.createElement('datalist'); prodDl.id = 'ms_prod_dl';
  function refreshMsDl() {
    var dwid = parseInt($('be_wid').value || 0);
    prodDl.innerHTML = products.map(function(p){
      var v = p.pym || p.code;
      var sr = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === dwid; });
      return '<option value="' + esc(v) + '">' + esc(p.code) + ' ' + esc(p.name) + ' ' + esc(p.pym || '') + ' 库存:' + (sr ? sr.qty : 0) + '</option>';
    }).join('');
  }
  document.body.appendChild(prodDl);
  $('be_quick').setAttribute('list', 'ms_prod_dl');
  refreshMsDl();
  $('be_wid').addEventListener('change', refreshMsDl);

  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = parseFloat($('be_qty').value || 1);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    if (hits.length === 1) { msAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) { msPick(hits, qty); $('be_quick').value = ''; }
    else { alert('未找到产品: ' + kw); }
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function(){ msPick(products, 1); };
  $('ms_save').onclick = function() { msSave(); };
  $('ms_print').onclick = function() {
    const num = $('be_num').value;
    if (!num || num.indexOf('保存') === 0) { alert('请先保存单据'); return; }
    printBill('misc_' + btype, num);
  };

  msRender();
  $('be_wid').addEventListener('change', msRender);

  const editInfo = window.__MISC_EDIT__ || null;
  window.__MISC_EDIT__ = null;
  if (editInfo && editInfo.btype === btype) {
    MISC_STATE.editMode = true; MISC_STATE.num = editInfo.num;
    apiGet('/api/misc/' + btype + '/' + encodeURIComponent(editInfo.num)).then(function(d) {
      const h = d.head || d;
      $('be_num').value = editInfo.num;
      if (h.mdate) $('be_mdate').value = String(h.mdate).slice(0, 10);
      if (h.wid) $('be_wid').value = h.wid;
      if (btype === 'scrt') $('ms_plan').value = h.plan_num || '';
      if (h.reason) $('be_reason').value = h.reason;
      if (h.keyman) $('be_keyman').value = h.keyman;
      MISC_STATE.items = (d.items || []).map(function(it){ return {pid:it.pid,pcode:it.pcode||'',pname:it.pname||'',unit:it.unit||'',spec:it.spec||'',qty:it.qty,price:it.price||0,memo:it.memo||''}; });
      msRender();
    }).catch(function(e){ alert('加载单据失败: ' + e.message); });
  }

  function msAddItem(p, qty) {
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
    MISC_STATE.items.push(data);
    msRender();
  }
  function msPick(list, qty) {
    dlgOpen('<h3>选择产品 (' + list.length + ' 个匹配)</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选择</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th><th>进价</th></tr>' +
      list.map(function(p) {
        var sr = (window.__JXC_STOCK_CACHE || (typeof st !== 'undefined' ? st : [])).find(function(x){ return x.pid === p.id && x.wid === parseInt($('be_wid').value); });
        return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td>' +
          '<td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + (sr ? sr.qty : 0) + '</td><td>' + p.price_in + '</td></tr>';
      }).join('') + '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = products.find ? products.find(function(x){ return x.id === parseInt(b.dataset.pid); }) : null;
        if (!p) return;
        dlgClose();
        msAddItem(p, parseFloat($('be_qty') ? $('be_qty').value || 1 : 1));
      };
    });
  }
  window.msRender = msRender;
  function msRender() {
    window.MS_ITEMS = MISC_STATE.items;
    entryForms.lines('ms', MISC_STATE.items, msRender, {memo:true, stock:new Map((window.__JXC_STOCK_CACHE || st).filter(x=>x.wid===Number($('be_wid').value)).map(x=>[x.pid,x.qty])), outgoing:info[2]<0});
  }
  function msSave() {
    const items = MISC_STATE.items.filter(function(x){ return x.pid && x.qty > 0; });
    if (!items.length) { alert('没有有效明细行'); return; }
    const wasEdit = MISC_STATE.editMode;
    const saveApi = wasEdit ? ('/api/misc/' + btype + '/' + encodeURIComponent(MISC_STATE.num)) : ('/api/misc/' + btype);
    const saveMethod = wasEdit ? 'PUT' : 'POST';
    const save = $('ms_save');
    if (save.disabled) return;
    save.disabled = true;
    api(saveApi, saveMethod, { mdate: $('be_mdate').value, wid: parseInt($('be_wid').value),
      plan_num: btype === 'scrt' ? $('ms_plan').value : undefined,
      reason: $('be_reason').value, keyman: $('be_keyman').value,
      partner: $('be_reason').value, items: items })
    .then(function(r) {
      $('be_num').value = r.num || MISC_STATE.num;
      MISC_STATE.num = r.num || MISC_STATE.num;
      MISC_STATE.editMode = wasEdit || btype === 'scrt';
      alert(wasEdit ? (info[0] + '已修改!\n单号: ' + MISC_STATE.num) : (info[0] + '已保存!\n单号: ' + r.num + '\n金额: ' + r.total));
    })
    .catch(function(e) { alert(e.message); }).finally(function(){ save.disabled = false; });
  }
  if (btype === 'misc_in' || btype === 'misc_out') {
    $('ms_audit').onclick = function() {
      if (!MISC_STATE.num) { alert('请先保存单据'); return; }
      api('/api/misc/' + btype + '/' + encodeURIComponent(MISC_STATE.num) + '/audit', 'POST', { status: '已审核' }).then(function(){ alert('已审核，库存已' + (btype === 'misc_out' ? '扣减' : '入库')); nav(btype); }).catch(function(e){ alert(e.message); });
    };
    $('ms_unaudit').onclick = function() {
      if (!MISC_STATE.num) { alert('请先保存单据'); return; }
      api('/api/misc/' + btype + '/' + encodeURIComponent(MISC_STATE.num) + '/audit', 'POST', { status: '待审核' }).then(function(){ alert('已反审，库存已回冲'); nav(btype); }).catch(function(e){ alert(e.message); });
    };
  }
  status(info[0] + ' — 录入完成后点【保存】');
}
