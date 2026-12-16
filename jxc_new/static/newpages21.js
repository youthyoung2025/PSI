/* ================= 产品库存 易特化(覆盖旧stockPage) ================= */

let STK_ROWS = [];
let STK_SEL = null;
let STK_HIDE0 = 1;
let STK_CAT = '';

async function stockPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const cats = await api('/api/categories');
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">产品库存</b>' +
    ' <button class="btn" id="stk_adj">调整库存</button>' +
    ' <button class="btn" id="stk_adjcost">调整成本价</button>' +
    ' <button class="btn" id="stk_adjpos">调整库位</button>' +
    ' <button class="btn" id="stk_warn">预警设置</button>' +
    ' <label style="font-size:13px;margin-left:4px"><input type="checkbox" id="stk_hide0" checked> 隐藏0库存</label>' +
    ' <button class="btn gray" onclick="nav(\'stock_query\')">刷新</button>' +
    ' <button class="btn gray" id="stk_exp">导出Excel</button>' +
    ' <span style="font-size:12px;color:#888" id="stk_hint"></span>';

  grid.innerHTML = '<div style="display:flex;height:100%">' +
    '<div style="width:150px;border-right:1px solid #dde3ea;overflow:auto;padding:6px;flex-shrink:0">' +
    '<div class="stk-cat" data-c="" style="padding:4px 6px;cursor:pointer;font-size:13px;background:#eaf1fb;border-radius:3px">所有类别</div>' +
    cats.map(function(c2){ return '<div class="stk-cat" data-c="' + esc(c2.name) + '" style="padding:4px 6px 4px 16px;cursor:pointer;font-size:13px">' + esc(c2.name) + '</div>'; }).join('') +
    '</div>' +
    '<div style="flex:1;overflow:auto;min-width:0">' +
    '<div style="display:flex;gap:6px;align-items:center;padding:6px;background:#f4f6f9;font-size:13px;flex-wrap:wrap">' +
    '<label>仓库</label><select id="stk_wid">' + whOpts + '</select>' +
    '<input id="stk_kw" placeholder="请输入编号 名称 拼音码 条形码 规格查找" style="width:260px">' +
    '<button class="btn" id="stk_go">查询</button></div>' +
    '<div id="stk_body"></div></div></div>';

  $('stk_wid').onchange = loadStk;
  $('stk_kw').oninput = function(){ clearTimeout(window._stk_t); window._stk_t = setTimeout(loadStk, 350); };
  $('stk_go').onclick = loadStk;
  $('stk_hide0').onchange = function(){ STK_HIDE0 = $('stk_hide0').checked ? 1 : 0; loadStk(); };
  $('stk_exp').onclick = function(){ doExport('stock', '产品库存.xlsx'); };
  grid.querySelectorAll('.stk-cat').forEach(function(el) {
    el.onclick = function() {
      grid.querySelectorAll('.stk-cat').forEach(function(x){ x.style.background = ''; });
      el.style.background = '#eaf1fb';
      STK_CAT = el.dataset.c;
      loadStk();
    };
  });
  $('stk_adj').onclick = function(){ stkAdj('qty'); };
  $('stk_adjcost').onclick = function(){ stkAdj('cost'); };
  $('stk_adjpos').onclick = function(){ stkAdj('pos'); };
  $('stk_warn').onclick = function() {
    const low = STK_ROWS.filter(function(r){ return r.lowqty > 0 && r.qty < r.lowqty; });
    let h = '<h3>库存预警 (' + low.length + ' 项低于库存下限)</h3><table><tr><th>仓库</th><th>编号</th><th>名称</th><th>库存</th><th>下限</th><th>缺口</th></tr>';
    low.forEach(function(r){ h += '<tr><td>' + esc(r.warehouse) + '</td><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td style="text-align:right;color:#c0392b">' + r.qty + '</td><td style="text-align:right">' + r.lowqty + '</td><td style="text-align:right">' + (r.lowqty - r.qty) + '</td></tr>'; });
    h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
    dlgOpen(h);
  };

  await loadStk();

  async function loadStk() {
    const wid = parseInt($('stk_wid').value || 0);
    const kw = $('stk_kw').value.trim();
    STK_ROWS = await api('/api/stock2?wid=' + wid + '&kw=' + encodeURIComponent(kw) + '&hide0=' + STK_HIDE0);
    if (STK_CAT) STK_ROWS = STK_ROWS.filter(function(r){ return r.sort === STK_CAT; });
    const cols = [['warehouse','仓库'],['code','商品编号'],['name','商品名称'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['qty','库存数量'],['cost','成本价'],['amount','库存金额'],['lowqty','库存下限'],['maxqty','库存上限'],['last_check','上次盘点时间'],['last_sale','最后销售时间']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    let tq = 0, ta = 0;
    STK_ROWS.forEach(function(r, i) {
      const low = r.lowqty > 0 && r.qty < r.lowqty;
      const sel = (STK_SEL && STK_SEL.pid === r.pid && STK_SEL.wid === r.wid) ? ' style="background:#dceafa"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>';
      cols.forEach(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'cost' || c2[0] === 'amount') v = Number(v).toFixed(2);
        if (c2[0] === 'qty' && low) return;
        h += '<td' + (['qty','cost','amount','price_in','price_maxin','price_min','lowqty','maxqty'].indexOf(c2[0]) >= 0 ? ' style="text-align:right"' : '') + '>' + esc(v) + '</td>';
      });
      h += '</tr>';
      // qty 单元格特殊(低库存标红) — 重新构造该列
      tq += r.qty; ta += Number(r.amount);
    });
    // 用更直接方式重渲染(含qty红色)
    h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    tq = 0; ta = 0;
    STK_ROWS.forEach(function(r, i) {
      const low = r.lowqty > 0 && r.qty < r.lowqty;
      const sel = (STK_SEL && STK_SEL.pid === r.pid && STK_SEL.wid === r.wid) ? ' style="background:#dceafa"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>';
      cols.forEach(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'cost' || c2[0] === 'amount') v = Number(v).toFixed(2);
        const right = ['qty','cost','amount','price_in','price_maxin','price_min','lowqty','maxqty'].indexOf(c2[0]) >= 0;
        const style = (right ? 'text-align:right' : '') + (c2[0] === 'qty' && low ? ';color:#c0392b;font-weight:bold' : '');
        h += '<td' + (style ? ' style="' + style + '"' : '') + '>' + esc(v) + '</td>';
      });
      h += '</tr>';
      tq += r.qty; ta += Number(r.amount);
    });
    h += '</table>';
    $('stk_body').innerHTML = h;
    $('stk_hint').textContent = '共 ' + STK_ROWS.length + ' 条 | 数量合计 ' + tq.toFixed(0) + ' | 金额合计 ' + ta.toFixed(2);
    $('stk_body').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        STK_SEL = STK_ROWS[parseInt(tr.dataset.i)];
        $('stk_body').querySelectorAll('tr[data-i]').forEach(function(x){ x.style.background = ''; });
        tr.style.background = '#dceafa';
      };
      tr.ondblclick = function() { stkAdj('qty'); };
    });
  }

  function stkAdj(kind) {
    if (!STK_SEL) { alert('请先在表格中点击选择一行'); return; }
    const r = STK_SEL;
    if (kind === 'qty') {
      dlgOpen('<h3>调整库存</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前库存</label><input readonly value="' + r.qty + '">' +
        '<label>调整方式</label><select id="aj_mode"><option value="add">增减(输入正负)</option><option value="set">设为指定值</option></select>' +
        '<label>数量</label><input id="aj_val" type="number" step="any" value="0"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="aj_ok">确定</button></div>');
      $('aj_ok').onclick = function() {
        api('/api/stock/adjust', 'POST', { wid: r.wid, pid: r.pid, value: parseFloat($('aj_val').value || 0), mode: $('aj_mode').value })
          .then(function(res){ dlgClose(); loadStk(); status('库存已调整, 现库存 ' + res.qty); })
          .catch(function(e){ alert(e.message); });
      };
    } else if (kind === 'cost') {
      dlgOpen('<h3>调整成本价</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前成本价</label><input readonly value="' + Number(r.cost).toFixed(2) + '">' +
        '<label>新成本价</label><input id="ac_val" type="number" step="any" value="' + Number(r.cost).toFixed(2) + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="ac_ok">确定</button></div>');
      $('ac_ok').onclick = function() {
        api('/api/stock/adjcost', 'POST', { wid: r.wid, pid: r.pid, cost: parseFloat($('ac_val').value || 0) })
          .then(function(){ dlgClose(); loadStk(); }).catch(function(e){ alert(e.message); });
      };
    } else {
      dlgOpen('<h3>调整库位</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前库位</label><input readonly value="' + esc(r.pos || '') + '">' +
        '<label>新库位</label><input id="ap_val" value="' + esc(r.pos || '') + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="ap_ok">确定</button></div>');
      $('ap_ok').onclick = function() {
        api('/api/stock/adjpos', 'POST', { wid: r.wid, pid: r.pid, pos: $('ap_val').value })
          .then(function(){ dlgClose(); loadStk(); }).catch(function(e){ alert(e.message); });
      };
    }
  }
}


async function stockHistoryPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">历史库存</b>' +
    ' <label style="font-size:13px">日期</label><input id="sh_date" type="date" value="' + today + '" style="width:130px">' +
    ' <select id="sh_wid" style="width:150px">' + whOpts + '</select>' +
    ' <button class="btn" id="sh_go">查询</button>' +
    ' <button class="btn gray" onclick="nav(\'moves\')">返回出入库明细</button>' +
    ' <span style="font-size:12px;color:#888">按库存流水汇总指定日期库存</span>';
  $('sh_go').onclick = load;
  $('sh_wid').onchange = load;
  await load();
  async function load() {
    const rows = await api('/api/stock_history?date=' + encodeURIComponent($('sh_date').value || today) + '&wid=' + parseInt($('sh_wid').value || 0));
    let h = '<table><tr><th>仓库</th><th>商品编号</th><th>商品名称</th><th>单位</th><th>规格</th><th>历史库存</th></tr>';
    rows.forEach(function(r){ h += '<tr><td>' + esc(r.warehouse) + '</td><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.unit) + '</td><td>' + esc(r.spec) + '</td><td style="text-align:right">' + r.qty + '</td></tr>'; });
    grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">该日期没有库存流水</div>');
    status('历史库存: ' + rows.length + ' 条');
  }
}


