/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 产品库存 易特化(覆盖旧stockPage) ================= */

let STK_ROWS = [];
let STK_SEL = null;
let STK_HIDE0 = 1;
let STK_CAT = '';

async function reviewStockAdjustment(selected) {
  const row = await api(`/api/stock/adjust?pid=${selected.pid}&wid=${selected.wid}`);
  if (!/^[a-f0-9]{64}$/.test(row?.expected || '')) throw new Error('未取得调整依据，请核对服务端版本');
  if (['wid','pid','warehouse','name','code','qty','cost','amount','price_in'].some(k=>selected[k]!==row[k]) ||
      (selected.pos || '') !== row.pos) {
    throw Object.assign(new Error('库存列表已变化，请刷新后重新选择'), {stale:true});
  }
  return row;
}

async function saveStockAdjustment(row,kind,value,mode) {
  const route = {qty:'adjust',cost:'adjcost',pos:'adjpos'}[kind];
  const body = {pid:row.pid,wid:row.wid};
  if (kind !== 'pos' && !String(value ?? '').trim()) throw new Error('请输入调整值');
  if (kind === 'qty') Object.assign(body,{value:jxcAmount.check(value),mode});
  else if (kind === 'cost') body.cost = jxcAmount.check(value);
  else body.pos = value;
  const quantity = kind === 'qty' && (mode === 'set' ? body.value : jxcAmount.moneySum(row.qty,body.value));
  const unknown = '调整结果未确认，请核对库存和流水，不要重复提交';
  let saved;
  try {
    saved = await api('/api/stock/'+route,'POST',body,row.expected);
  } catch(e) {
    if (e.uncertain) e.message = unknown;
    throw e;
  }
  if (saved?.ok !== 1 || (kind === 'qty' && saved.qty !== quantity)) {
    throw Object.assign(new Error(unknown), {uncertain:true});
  }
  return saved;
}

async function stockPage(bar, grid) {
  let request = 0, reviewing = false;
  if (!WAREHOUSES.length) await loadWarehouses();
  const cats = await api('/api/categories');
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');

  bar.innerHTML = '<b style="color:#2b528c">产品库存</b>' +
    ' <button class="btn" id="stk_adj">调整库存</button>' +
    ' <button class="btn" id="stk_adjcost">调整成本价</button>' +
    ' <button class="btn" id="stk_adjpos">调整库位</button>' +
    ' <button class="btn" id="stk_warn">预警设置</button>' +
    ' <label style="font-size:13px;margin-left:4px"><input type="checkbox" id="stk_hide0" checked> 隐藏0库存</label>' +
    ' <button class="btn gray" id="stk_reload">刷新</button>' +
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
  $('stk_reload').onclick = loadStk;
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
    low.forEach(function(r){ h += '<tr><td>' + esc(r.warehouse) + '</td><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td style="text-align:right;color:#c0392b">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.lowqty) + '</td><td style="text-align:right">' + jxcUI.num(jxcAmount.moneySum(r.lowqty, -r.qty)) + '</td></tr>'; });
    h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
    dlgOpen(h);
  };

  await loadStk();

  async function loadStk() {
    const id = ++request;
    STK_SEL = null;
    const wid = parseInt($('stk_wid').value || 0);
    const kw = $('stk_kw').value.trim();
    const body = $('stk_body');
    body.innerHTML = '';
    STK_ROWS = [];
    const rows = await api('/api/stock2?wid=' + wid + '&kw=' + encodeURIComponent(kw) + '&hide0=' + STK_HIDE0);
    if (id !== request || !body.isConnected) return;
    STK_ROWS = rows;
    if (STK_CAT) STK_ROWS = STK_ROWS.filter(function(r){ return r.sort === STK_CAT; });
    const cols = [['warehouse','仓库'],['code','商品编号'],['name','商品名称'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['qty','库存数量'],['cost','成本价'],['amount','库存金额'],['lowqty','库存下限'],['maxqty','库存上限'],['last_check','上次盘点时间'],['last_sale','最后销售时间']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tq = jxcAmount.sumText(STK_ROWS.map(r => r.qty));
    const ta = jxcAmount.sumText(STK_ROWS.map(r => r.amount));
    STK_ROWS.forEach(function(r, i) {
      const low = r.lowqty > 0 && r.qty < r.lowqty;
      const sel = (STK_SEL && STK_SEL.pid === r.pid && STK_SEL.wid === r.wid) ? ' style="background:#dceafa"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>';
      cols.forEach(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'amount') v = jxcUI.money(v);
        const right = ['qty','cost','amount','price_in','price_maxin','price_min','lowqty','maxqty'].indexOf(c2[0]) >= 0;
        const style = (right ? 'text-align:right' : '') + (c2[0] === 'qty' && low ? ';color:#c0392b;font-weight:bold' : '');
        h += '<td' + (style ? ' style="' + style + '"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    h += '</table>';
    $('stk_body').innerHTML = h;
    $('stk_hint').textContent = '共 ' + STK_ROWS.length + ' 条 | 数量合计 ' + jxcUI.num(tq) + ' | 金额合计 ' + jxcUI.money(ta);
    $('stk_body').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        STK_SEL = STK_ROWS[parseInt(tr.dataset.i)];
        $('stk_body').querySelectorAll('tr[data-i]').forEach(function(x){ x.style.background = ''; });
        tr.style.background = '#dceafa';
      };
      tr.ondblclick = function() { stkAdj('qty'); };
    });
  }

  async function stkAdj(kind) {
    if (reviewing) return;
    if (!STK_SEL) { alert('请先在表格中点击选择一行'); return; }
    const selected = STK_SEL, grid = $('stk_body');
    reviewing = true;
    let r;
    try {
      r = await reviewStockAdjustment(selected);
    } catch(e) {
      if (selected === STK_SEL && grid.isConnected) alert(e.message);
      return;
    } finally { reviewing = false; }
    if (selected !== STK_SEL || !grid.isConnected) return;
    if (kind === 'qty') {
      dlgOpen('<h3>调整库存</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前库存</label><input readonly value="' + jxcUI.num(r.qty) + '">' +
        '<label>调整方式</label><select id="aj_mode"><option value="add">增减(输入正负)</option><option value="set">设为指定值</option></select>' +
        '<label>数量</label><input id="aj_val" type="number" step="any"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="aj_ok">确定</button></div>');
    } else if (kind === 'cost') {
      dlgOpen('<h3>调整成本价</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前成本价</label><input readonly value="' + jxcUI.num(jxcAmount.check(r.cost)) + '">' +
        '<label>新成本价</label><input id="ac_val" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(r.cost)) + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="ac_ok">确定</button></div>');
    } else {
      dlgOpen('<h3>调整库位</h3><div class="frm">' +
        '<label>商品</label><input readonly value="' + esc(r.code + ' ' + r.name) + '">' +
        '<label>仓库</label><input readonly value="' + esc(r.warehouse) + '">' +
        '<label>当前库位</label><input readonly value="' + esc(r.pos || '') + '">' +
        '<label>新库位</label><input id="ap_val" value="' + esc(r.pos || '') + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="ap_ok">确定</button></div>');
    }
    const prefix = {qty:'aj',cost:'ac',pos:'ap'}[kind];
    const save = $(prefix+'_ok'), field = $(prefix+'_val'), cancel = save.previousElementSibling;
    const mode = $('aj_mode');
    save.onclick = async function() {
      if (save.disabled) return;
      save.disabled = cancel.disabled = field.disabled = true;
      if (mode) mode.disabled = true;
      try {
        await saveStockAdjustment(r,kind,field.value,mode?.value);
      } catch(e) {
        cancel.disabled = false;
        save.disabled = field.disabled = !!(e.stale || e.uncertain);
        if (mode) mode.disabled = save.disabled;
        if (save.disabled) save.textContent = e.uncertain ? '待核对' : '需刷新';
        alert(e.message);
        return;
      }
      if (save.isConnected) dlgClose();
      if (grid.isConnected) {
        status('调整已保存');
        loadStk().catch(()=>alert('已保存，刷新库存失败，请重新查询'));
      }
    };
  }
}


async function stockHistoryPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = '<option value="0">全部仓库</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">历史库存</b>' +
    ' <label style="font-size:13px">日期</label><input id="sh_date" type="date" value="' + today + '" style="width:130px">' +
    ' <select id="sh_wid" style="width:150px">' + whOpts + '</select>' +
    ' <button class="btn" id="sh_go">查询</button>' +
    ' <button class="btn gray" onclick="nav(\'moves\')">返回出入库明细</button>';
  const day = $('sh_date'), warehouse = $('sh_wid');
  let request = 0;
  $('sh_go').onclick = load;
  warehouse.onchange = load;
  day.oninput = () => {
    ++request;
    grid.replaceChildren();
    status('历史库存');
  };
  day.onchange = load;
  await load();
  async function load() {
    const id = ++request, date = day.value, wid = warehouse.value;
    const current = () => id === request && grid.isConnected && day.isConnected &&
      day.value === date && warehouse.value === wid;
    grid.replaceChildren();
    if (!date || !day.validity.valid) {
      grid.textContent = '请填写有效的库存日期';
      return;
    }
    status('正在查询历史库存');
    let rows;
    try {
      rows = await api('/api/stock_history?' + new URLSearchParams({date,wid}));
      if (!Array.isArray(rows)) throw new Error('未取得历史库存');
    } catch (e) {
      if (current()) {
        grid.textContent = e.message || '历史库存查询失败';
        status('历史库存查询失败');
      }
      return;
    }
    if (!current()) return;
    let h = '<table><tr><th>仓库</th><th>商品编号</th><th>商品名称</th><th>单位</th><th>规格</th><th>历史库存</th></tr>';
    rows.forEach(function(r){ h += '<tr><td>' + esc(r.warehouse) + '</td><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.unit) + '</td><td>' + esc(r.spec) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td></tr>'; });
    grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无库存记录</div>');
    status('历史库存: ' + rows.length + ' 条');
  }
}


