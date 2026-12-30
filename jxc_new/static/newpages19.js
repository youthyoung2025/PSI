/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 出入库明细 易特化(覆盖旧movesPage) ================= */

async function movesPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">出入库明细</b>' +
    ' <button class="btn" id="mv_log">查询日志</button>' +
    ' <button class="btn" onclick="nav(\'stock_query\')">历史库存</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" onclick="nav(\'stock\')">关闭</button>';

  grid.innerHTML =
    '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>单号/编号/名称</label><input id="mv_kw" placeholder="单号、产品编号或产品名称" style="width:240px">' +
    '<label>仓库</label><select id="mv_wid">' + whOpts + '</select>' +
    '<select id="mv_days" aria-label="日期范围"></select>' +
    '<label>日期</label><input id="mv_d1" type="date" style="width:134px">' +
    ' 至 <input id="mv_d2" type="date" style="width:134px">' +
    '<button class="btn" id="mv_go">查询</button></div>' +
    '<div id="mv_body"></div>';

  const body = $('mv_body'), log = $('mv_log');
  let revision = 0, applied = null, visible = [], truncated = false;
  const syncExport = financeExport(bar,'moves',()=>applied,'出入库明细',()=>!!applied);
  jxcUI.inventoryDates('mv',loadMV);
  grid.refreshQuery = loadMV;
  $('mv_go').onclick = loadMV;
  $('mv_wid').onchange = $('mv_kw').onchange = loadMV;
  $('mv_kw').oninput = () => clearResults('筛选条件已变更');
  log.onclick = function() {
    const byType = Object.create(null);
    visible.forEach(function(r){ byType[r.btype] = (byType[r.btype]||0) + 1; });
    let h = '<h3>查询日志</h3><div style="padding:6px">' + (truncated?'仅统计前 ':'当前查询共 ') + '<b>' + visible.length + '</b> 条记录</div><table><tr><th>单据类型</th><th>笔数</th></tr>';
    Object.keys(byType).forEach(function(k2){ h += '<tr><td>' + esc(k2) + '</td><td style="text-align:right">' + byType[k2] + '</td></tr>'; });
    h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
    dlgOpen(h);
  };

  await loadMV();

  function clearResults(message) {
    ++revision;
    visible = [];
    applied = null;
    log.disabled = true;
    syncExport();
    body.textContent = message;
    status('出入库明细: ' + message);
  }

  async function loadMV() {
    clearResults('正在查询');
    const id = revision;
    const filters = {d1:$('mv_d1').value, d2:$('mv_d2').value, kw:$('mv_kw').value.trim(), wid:$('mv_wid').value};
    let result;
    try {
      result = await api('/api/moves?' + new URLSearchParams({...filters,preview:1}));
      if (!Array.isArray(result?.rows)) throw new Error('请核对服务器版本并刷新页面');
    } catch (e) {
      if (id === revision && body.isConnected) clearResults(e.message);
      return;
    }
    if (id !== revision || !body.isConnected) return;
    const rows = result.rows;
    truncated = result.has_more;
    const cols = [['btype','类型'],['billnum','单据编号'],['custom_num','自定义单号'],['warehouse','仓库'],
      ['partner','客户/供应商'],['mdate','单据日期'],['auditor','审核人'],['code','产品编号'],
      ['barcode','条码'],['name','产品名称'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],
      ['qty','数量'],['price','单价'],['amount','金额'],['memo1','备注1'],['memo2','备注2']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tq = jxcAmount.sumText(rows.map(r => r.direction > 0 ? r.qty : -r.qty));
    const ta = jxcAmount.sumText(rows.map(r => r.amount));
    rows.forEach(function(r, i) {
      h += '<tr data-i="' + i + '">';
      cols.forEach(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'amount') v = jxcUI.money(v);
        const right = ['qty','price','amount'].indexOf(c2[0]) >= 0;
        const style = right ? 'text-align:right' : '';
        if (c2[0] === 'partner') {
          // 客户/供应商: 根据类型着色
          const isCust = (r.btype||'').indexOf('销售') >= 0;
          h += '<td style="color:' + (isCust ? '#2b6cb0' : '#8a5a00') + '">' + esc(jxcUI.cell(v)) + '</td>';
        } else if (c2[0] === 'qty') {
          h += '<td style="text-align:right;color:' + (r.direction > 0 ? '#27863f' : '#c0392b') + '">' + (r.direction > 0 ? '+' : '-') + jxcUI.num(v) + '</td>';
        } else {
          h += '<td' + (style ? ' style="' + style + '"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
        }
      });
      h += '</tr>';
    });
    // 合计行(易特式: 数量/金额)
    const label = truncated ? '本页小计' : '合计';
    h += '<tr style="background:#f4f6f9;font-weight:bold"><td colspan="14" style="text-align:right">' + label + ':</td>' +
      '<td style="text-align:right">' + jxcUI.num(tq) + '</td><td></td>' +
      '<td style="text-align:right;color:#c0392b">' + jxcUI.money(ta) + '</td><td></td><td></td></tr>';
    const note = truncated ? '<p role="status">仅显示前 ' + rows.length + ' 条，数量和金额为本页小计。请缩小查询范围。</p>' : '';
    body.innerHTML = note + h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    visible = rows;
    applied = rows.length ? filters : null;
    log.disabled = false;
    syncExport();
    status('出入库明细: ' + (truncated?'前 ':'') + rows.length + ' 条 | 数量净额 ' + jxcUI.num(tq) + ' | 金额' + label + ' ' + jxcUI.money(ta));
  }
}

/* ---- 库存调拨单 多行易特式 ---- */
let TRS = null;
async function transferPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  TRS = { items: [] };
  window.TR_ITEMS = TRS.items;
  const tools = entryForms.toolbar(bar,grid,{prefix:'tr',title:'库存调拨单',query:'r2_diaobo',
    path:'/api/miscq/',audit:true,createOnly:true,hint:'保存时调拨库存，审核和反审只变更状态'});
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
    const qty = pageDecimal('be_qty', 1);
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
          const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', qty: pageDecimal('be_qty', 1), memo: '' };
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
    const items = pageDocumentLines(TRS.items).map(({pid, qty, memo}) => ({pid, qty, memo}));
    if (!items.length) { alert('没有有效明细行'); return; }
    tools.run(async () => {
      const r = await api('/api/transfer', 'POST', { mdate: $('tr_date').value, wid_from: parseInt($('tr_from').value),
        wid_to: parseInt($('tr_to').value), keyman: $('tr_keyman').value, memo: $('tr_memo').value, items });
      if (!tools.active()) return;
      $('tr_num').value = r.num;
      await tools.saved(r.num);
      entryForms.success('调拨完成 ' + r.num);
    });
  };
  status('库存调拨 — 保存后可在 库存调拨查询 里查看');
}
