/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 出入库明细 易特化(覆盖旧movesPage) ================= */

async function movesPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const monthStart = new Date().toISOString().slice(0, 8) + '01';
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">出入库明细</b>' +
    ' <button class="btn" id="mv_log">查询日志</button>' +
    ' <button class="btn" onclick="nav(\'stock_query\')">历史库存</button>' +
    ' <button class="btn gray" onclick="doExport(\'moves\',\'出入库明细.xlsx\')">导出</button>' +
    ' <button class="btn gray" onclick="nav(\'stock\')">关闭</button>';

  grid.innerHTML =
    '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>单号/编号/名称</label><input id="mv_kw" placeholder="单号、产品编号或产品名称" style="width:240px">' +
    '<label>仓库</label><select id="mv_wid">' + whOpts + '</select>' +
    '<select id="mv_days"><option value="30">最近30天</option><option value="7">最近7天</option><option value="0">今天</option><option value="month">本月</option><option value="all">全部</option></select>' +
    '<label>日期</label><input id="mv_d1" type="date" value="' + monthStart + '" style="width:118px">' +
    ' 至 <input id="mv_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="mv_go">查询(Q)</button>' +
    '<label><input type="checkbox" id="mv_filter"> 筛选</label></div>' +
    '<div id="mv_body"></div>';

  $('mv_go').onclick = loadMV;
  $('mv_days').onchange = function() {
    const v = $('mv_days').value;
    const d = new Date();
    const iso = function(x){ return x.toISOString().slice(0,10); };
    if (v === 'all') { $('mv_d1').value = ''; $('mv_d2').value = ''; }
    else if (v === 'month') { $('mv_d1').value = monthStart; $('mv_d2').value = iso(d); }
    else if (v === '0') { $('mv_d1').value = iso(d); $('mv_d2').value = iso(d); }
    else { const f = new Date(d.getTime() - parseInt(v)*86400000); $('mv_d1').value = iso(f); $('mv_d2').value = iso(d); }
    loadMV();
  };
  ['mv_kw','mv_wid','mv_d1','mv_d2'].forEach(function(id2){ $(id2).onchange = loadMV; });
  $('mv_log').onclick = function() {
    const rows = window._MV_ROWS || [];
    const byType = {};
    rows.forEach(function(r){ byType[r.btype] = (byType[r.btype]||0) + 1; });
    let h = '<h3>查询日志</h3><div style="padding:6px">当前查询共 <b>' + rows.length + '</b> 条记录</div><table><tr><th>单据类型</th><th>笔数</th></tr>';
    Object.keys(byType).forEach(function(k2){ h += '<tr><td>' + esc(k2) + '</td><td style="text-align:right">' + byType[k2] + '</td></tr>'; });
    h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
    dlgOpen(h);
  };

  await loadMV();

  async function loadMV() {
    const qs = '?d1=' + ($('mv_d1').value||'') + '&d2=' + ($('mv_d2').value||'') +
      '&kw=' + encodeURIComponent($('mv_kw').value.trim()) +
      '&wid=' + $('mv_wid').value;
    const rows = await api('/api/moves' + qs);
    window._MV_ROWS = rows;
    const cols = [['btype','类型'],['billnum','单据编号'],['custom_num','自定义单号'],['warehouse','仓库'],
      ['partner','客户/供应商'],['mdate','单据日期'],['auditor','单据审核时间'],['code','产品编号'],
      ['barcode','条码'],['name','产品名称'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],
      ['qty','数量'],['price','单价'],['amount','金额'],['memo1','备注1'],['memo2','备注2']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    let tq = 0, ta = 0;
    rows.forEach(function(r, i) {
      h += '<tr data-i="' + i + '">';
      cols.forEach(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'amount') v = Number(v).toFixed(2);
        const right = ['qty','price','amount'].indexOf(c2[0]) >= 0;
        const style = right ? 'text-align:right' : '';
        if (c2[0] === 'partner') {
          // 客户/供应商: 根据类型着色
          const isCust = (r.btype||'').indexOf('销售') >= 0;
          h += '<td style="color:' + (isCust ? '#2b6cb0' : '#8a5a00') + '">' + esc(v) + '</td>';
        } else if (c2[0] === 'qty') {
          h += '<td style="text-align:right;color:' + (r.direction > 0 ? '#27863f' : '#c0392b') + '">' + (r.direction > 0 ? '+' : '-') + v + '</td>';
        } else {
          h += '<td' + (style ? ' style="' + style + '"' : '') + '>' + esc(v) + '</td>';
        }
      });
      h += '</tr>';
      tq += r.direction > 0 ? r.qty : -r.qty;
      ta += Number(r.amount);
    });
    // 合计行(易特式: 数量/金额)
    h += '<tr style="background:#f4f6f9;font-weight:bold"><td colspan="14" style="text-align:right">合计:</td>' +
      '<td style="text-align:right">' + tq.toFixed(0) + '</td><td></td>' +
      '<td style="text-align:right;color:#c0392b">' + ta.toFixed(2) + '</td><td></td><td></td></tr>';
    $('mv_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    status('出入库明细: ' + rows.length + ' 条 | 数量净额 ' + tq.toFixed(0) + ' | 金额合计 ' + ta.toFixed(2));
  }
}

/* ---- 库存调拨单 多行易特式 ---- */
let TRS = null;
async function transferPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  TRS = { items: [] };
  window.TR_ITEMS = TRS.items;
  bar.innerHTML = '<b style="color:#2b528c">库存调拨单</b>' +
    ' <button class="btn green" id="tr_save">保存</button>' +
    ' <button class="btn" onclick="nav(\'r2_diaobo\')">调拨查询</button>' +
    ' <button class="btn gray" onclick="nav(\'transfer\')">重置</button>';
  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">库存调拨单</b>' +
    '<label style="font-size:13px">调拨日期</label><input id="tr_date" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="tr_num" readonly placeholder="保存时生成" style="width:140px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">调出仓库</label><select id="tr_from">' + whOpts + '</select>' +
    '<label style="text-align:right;color:#555">调入仓库</label><select id="tr_to">' + whOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人</label><input id="tr_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="tr_memo">' +
    '</div>' +
    entryForms.detail('tr');
  const products = await apiGet('/api/products');
  const hints = bindBillProductHints(products, 'tr_from');
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim().toLowerCase();
    if (!kw) return;
    const qty = parseFloat($('be_qty').value || 1);
    const hits = products.filter(function(p) {
      return (p.code || '').toLowerCase() === kw || (p.barcode || '') === kw ||
             (p.pym || '').toLowerCase() === kw || (p.name || '').toLowerCase().indexOf(kw) !== -1;
    });
    const add = function(p) {
      const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', qty: qty, memo: '' };
      TRS.items.push(data);
      trRender();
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
    dlgOpen('<h3>选择产品</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th></tr>' +
      products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        dlgClose();
        if (p) {
          const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', qty: Number($('be_qty').value), memo: '' };
          TRS.items.push(data);
          trRender();
        }
      };
    });
  };

  trRender();

  window.trRender = trRender;
  function trRender() {
    window.TR_ITEMS = TRS.items;
    entryForms.lines('tr', TRS.items, trRender, {memo:true});
  }

  $('tr_save').onclick = function() {
    if ($('tr_from').value === $('tr_to').value) { alert('调出/调入仓库相同'); return; }
    const items = TRS.items.filter(function(x){ return x.pid && x.qty > 0; }).map(function(x){ return { pid: x.pid, qty: x.qty, memo: x.memo }; });
    if (!items.length) { alert('没有有效明细行'); return; }
    api('/api/transfer', 'POST', { mdate: $('tr_date').value, wid_from: parseInt($('tr_from').value),
      wid_to: parseInt($('tr_to').value), keyman: $('tr_keyman') ? $('tr_keyman').value : '', memo: $('tr_memo').value, items: items })
    .then(function(r) { $('tr_num').value = r.num; alert('调拨完成!\n单号: ' + r.num); TRS.items = []; trRender(); })
    .catch(function(e) { alert(e.message); });
  };
  status('库存调拨 — 保存后可在 库存调拨查询 里查看');
}
