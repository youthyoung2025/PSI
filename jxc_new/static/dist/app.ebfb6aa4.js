/* ==== /static/designer.js ==== */
/* 打印模板设计器 + 单据打印 — 独立模块 */
const PLACEHOLDERS = ['num','mdate','customer','supplier','keyman','paytype','total','paid','memo','operator'];
const TPL_TYPES = [['sale','销售出库单'],['purchase','采购入库单']];

let TPL = null;            // 当前编辑的模板 {id?, btype, name, layout}
let TPL_SEL = -1;          // 选中字段索引
let TPL_DRAG = null;

async function tplPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">打印模板设计</b>' +
    ' <label style="font-size:13px">单据类型</label>' +
    '<select id="tpl_btype">' + TPL_TYPES.map(function(t){ return '<option value="' + t[0] + '">' + t[1] + '</option>'; }).join('') + '</select>' +
    ' <select id="tpl_list" style="width:180px"></select>' +
    ' <button class="btn green" onclick="tplNew()">新建</button>' +
    ' <button class="btn" onclick="tplLoadSel()">载入</button>' +
    ' <button class="btn" onclick="tplSave()">保存</button>' +
    ' <button class="btn" onclick="tplSaveAs()">另存</button>' +
    ' <button class="btn red" onclick="tplDel()">删除模板</button>' +
    ' <button class="btn gray" onclick="tplTestPrint()">打印测试</button>';
  document.getElementById('tpl_btype').onchange = tplTypeChange;
  document.getElementById('tpl_list').onchange = tplLoadSel;
  tplTypeChange();
}

async function tplTypeChange() {
  const btype = document.getElementById('tpl_btype').value;
  const rows = await api('/api/templates?btype=' + btype);
  const sel = document.getElementById('tpl_list');
  sel.innerHTML = rows.map(function(r){ return '<option value="' + r.id + '">' + esc(r.name) + (r.is_default ? ' ★' : '') + '</option>'; }).join('');
  // 载入默认(第一个)
  if (rows.length) {
    TPL = { id: rows[0].id, btype: btype, name: rows[0].name, layout: JSON.parse(rows[0].layout), is_default: rows[0].is_default };
    sel.value = rows[0].id;
  } else {
    TPL = { id: 0, btype: btype, name: '新建模板', layout: { page: { w: 760, h: 1040 }, fields: [ { type: 'text', text: btype === 'sale' ? '销售出库单' : '采购入库单', x: 300, y: 20, size: 22, bold: 1, w: 160 } ] } };
  }
  TPL_SEL = -1;
  tplRender();
}

function tplLoadSel() {
  const id = parseInt(document.getElementById('tpl_list').value);
  api('/api/templates?btype=' + TPL.btype).then(function(rows) {
    const r = rows.find(function(x){ return x.id === id; });
    if (!r) return;
    TPL = { id: r.id, btype: r.btype, name: r.name, layout: JSON.parse(r.layout), is_default: r.is_default };
    TPL_SEL = -1;
    tplRender();
  });
}
function tplNew() {
  TPL = { id: 0, btype: document.getElementById('tpl_btype').value, name: '新建模板',
    layout: { page: { w: 760, h: 1040 }, fields: [ { type: 'text', text: '打印单据', x: 300, y: 20, size: 22, bold: 1, w: 160 } ] } };
  TPL_SEL = -1; tplRender();
}
async function tplSave() {
  if (!TPL) return;
  TPL.name = prompt('模板名称', TPL.name) || TPL.name;
  const body = { btype: TPL.btype, name: TPL.name, layout: JSON.stringify(TPL.layout), is_default: TPL.is_default || 0 };
  try {
    if (TPL.id) await api('/api/templates/' + TPL.id, 'PUT', body);
    else { const r = await api('/api/templates', 'POST', body); TPL.id = r.id || 0; }
    alert('模板已保存: ' + TPL.name);
    tplTypeChange();
  } catch(e) { alert(e.message); }
}
async function tplSaveAs() {
  if (!TPL) return;
  TPL.name = prompt('另存为模板名称', TPL.name + ' 副本') || TPL.name + ' 副本';
  TPL.id = 0; TPL.is_default = 0;
  const body = { btype: TPL.btype, name: TPL.name, layout: JSON.stringify(TPL.layout), is_default: 0 };
  try { const r = await api('/api/templates', 'POST', body); TPL.id = 1; tplTypeChange(); }
  catch(e) { alert(e.message); }
}
async function tplDel() {
  if (!TPL || !TPL.id) { alert('请先载入一个已保存的模板'); return; }
  if (!confirm('删除模板 ' + TPL.name + ' ?')) return;
  try { await api('/api/templates/' + TPL.id, 'DELETE'); TPL = null; tplTypeChange(); }
  catch(e) { alert(e.message); }
}

/* 设计器画布 */
function tplRender() {
  const grid = document.getElementById('grid');
  if (!TPL) { grid.innerHTML = ''; return; }
  const L = TPL.layout;
  let h = '<div style="display:flex;gap:12px;align-items:flex-start;padding:10px">';
  // 画布
  h += '<div style="width:' + L.page.w + 'px;min-height:' + L.page.h + 'px;background:#fff;border:1px solid #999;position:relative;box-shadow:2px 2px 8px rgba(0,0,0,.15);overflow:hidden" id="tpl_canvas">';
  L.fields.forEach(function(f, i) {
    const sel = i === TPL_SEL ? 'border:2px dashed #e67e22;' : 'border:1px solid transparent;';
    if (f.type === 'text') {
      h += '<div class="tpl-field" data-i="' + i + '" style="position:absolute;left:' + f.x + 'px;top:' + f.y + 'px;width:' + (f.w || 300) + 'px;font-size:' + (f.size || 12) + 'pt;font-weight:' + (f.bold ? 'bold' : 'normal') + ';' + sel + 'cursor:move;padding:2px;user-select:none">' + esc(f.text) + '</div>';
    } else if (f.type === 'table') {
      let t = '<table style="width:100%;border-collapse:collapse"><tr>';
      f.columns.forEach(function(c2){ t += '<th style="border:1px solid #888;padding:4px;font-size:' + (f.size || 11) + 'pt;background:#eee">' + esc(c2.title) + '</th>'; });
      t += '</tr>';
      for (let r2 = 0; r2 < 3; r2++) {
        t += '<tr>';
        f.columns.forEach(function(c2){ t += '<td style="border:1px solid #888;padding:6px;font-size:' + (f.size || 11) + 'pt;height:18px">&nbsp;</td>'; });
        t += '</tr>';
      }
      h += '<div class="tpl-field" data-i="' + i + '" style="position:absolute;left:' + f.x + 'px;top:' + f.y + 'px;width:' + f.w + 'px;' + sel + 'cursor:move;user-select:none">' + t + '</div>';
    }
  });
  h += '</div>';
  // 属性面板
  h += '<div style="width:230px;background:#f4f6f9;border:1px solid #d5dbe3;border-radius:4px;padding:10px;font-size:13px">';
  h += '<b style="color:#2b528c">插入字段</b><div style="margin:6px 0">';
  PLACEHOLDERS.forEach(function(p) {
    h += '<button class="btn" style="padding:2px 7px;font-size:11px;margin:2px" onclick="tplAddText(\'{' + p + '}\')">' + p + '</button>';
  });
  h += '</div>';
  h += '<button class="btn green" style="margin:2px" onclick="tplAddText(\'自定义文字\')">自定义文字</button>';
  h += '<button class="btn green" style="margin:2px" onclick="tplAddTable()">明细表格</button><hr>';
  if (TPL_SEL >= 0) {
    const f = L.fields[TPL_SEL];
    h += '<b>选中字段 (' + (f.type === 'text' ? '文字' : '表格') + ')</b>';
    if (f.type === 'text') {
      h += '<div style="margin-top:6px"><label>内容</label><textarea id="pf_text" style="width:100%;height:52px;font-size:12px">' + esc(f.text) + '</textarea></div>';
    }
    h += '<div style="margin-top:6px">X <input type="number" id="pf_x" value="' + f.x + '" style="width:56px"> Y <input type="number" id="pf_y" value="' + f.y + '" style="width:56px"></div>';
    h += '<div style="margin-top:6px">宽 <input type="number" id="pf_w" value="' + (f.w || 300) + '" style="width:56px"> 字号 <input type="number" id="pf_size" value="' + (f.size || 12) + '" style="width:46px">';
    if (f.type === 'text') h += ' <label><input type="checkbox" id="pf_bold"' + (f.bold ? ' checked' : '') + '> 粗体</label>';
    h += '</div>';
    if (f.type === 'table') {
      h += '<div style="margin-top:6px"><b>明细列</b></div>';
      f.columns.forEach(function(c2, ci) {
        h += '<div style="margin:3px 0">' + esc(c2.title) + ' 宽<input type="number" value="' + c2.w + '" style="width:50px" onchange="TPL.layout.fields[' + TPL_SEL + '].columns[' + ci + '].title&&0;TPL.layout.fields[' + TPL_SEL + '].columns[' + ci + '].w=parseFloat(this.value||60);tplRender()">' +
          ' <button class="btn red" style="padding:1px 6px;font-size:11px" onclick="TPL.layout.fields[' + TPL_SEL + '].columns.splice(' + ci + ',1);tplRender()">删</button></div>';
      });
      h += '<div style="margin-top:4px"><label style="font-size:12px"><input type="checkbox" id="col_add_discont"> 加折扣列</label> ' +
        '<label style="font-size:12px"><input type="checkbox" id="col_add_memo"> 加备注列</label> ' +
        '<button class="btn" style="padding:2px 8px;font-size:11px" onclick="tplAddCol()">应用</button></div>';
    }
    h += '<div class="dlgbtns"><button class="btn red" onclick="tplDelField()">删除此字段</button></div>';
  } else {
    h += '<div style="color:#888;margin-top:8px">点击画布上的字段进行编辑/拖动</div>';
  }
  h += '</div></div>';
  grid.innerHTML = h;
  bindDrag();
  bindProps();
}

function tplAddText(text) {
  TPL.layout.fields.push({ type: 'text', text: text, x: 60, y: 60, w: 400, size: 12, bold: 0 });
  TPL_SEL = TPL.layout.fields.length - 1;
  tplRender();
}
function tplAddTable() {
  TPL.layout.fields.push({ type: 'table', x: 40, y: 130, w: 680, size: 11,
    columns: [ { key: 'pcode', title: '编码', w: 90 }, { key: 'pname', title: '商品名称', w: 200 },
      { key: 'unit', title: '单位', w: 50 }, { key: 'qty', title: '数量', w: 70 },
      { key: 'price', title: '单价', w: 80 }, { key: 'total', title: '金额', w: 90 } ] });
  TPL_SEL = TPL.layout.fields.length - 1;
  tplRender();
}
function tplAddCol() {
  const f = TPL.layout.fields[TPL_SEL];
  if (col_add_discont.checked) f.columns.push({ key: 'discont', title: '折扣%', w: 60 });
  if (col_add_memo.checked) f.columns.push({ key: 'memo', title: '备注', w: 90 });
  tplRender();
}
function tplDelField() {
  if (TPL_SEL < 0) return;
  TPL.layout.fields.splice(TPL_SEL, 1);
  TPL_SEL = -1;
  tplRender();
}

function bindDrag() {
  document.querySelectorAll('.tpl-field').forEach(function(el) {
    el.onmousedown = function(ev) {
      const i = parseInt(el.dataset.i);
      TPL_SEL = i; tplRender();
      const f = TPL.layout.fields[i];
      const nx = ev.clientX, ny = ev.clientY, ox = f.x, oy = f.y;
      TPL_DRAG = { nx: nx, ny: ny, ox: ox, oy: oy, i: i, el: el };
      el.setCapture && el.setCapture();
      ev.preventDefault();
    };
    el.onclick = function(ev) {
      ev.stopPropagation();
      const i = parseInt(el.dataset.i);
      TPL_SEL = i; tplRender();
    };
  });
}
document.addEventListener('mousemove', function(ev) {
  if (!TPL_DRAG) return;
  const f = TPL.layout.fields[TPL_DRAG.i];
  f.x = Math.round(TPL_DRAG.ox + ev.clientX - TPL_DRAG.nx);
  f.y = Math.round(TPL_DRAG.oy + ev.clientY - TPL_DRAG.ny);
  const el = document.querySelector('.tpl-field[data-i="' + TPL_DRAG.i + '"]');
  if (el) { el.style.left = f.x + 'px'; el.style.top = f.y + 'px'; }
});
document.addEventListener('mouseup', function() {
  if (TPL_DRAG) {
    TPL_DRAG = null;
    const el = document.releaseCapture; // noop
    tplRender();
  }
});

function bindProps() {
  const f = TPL_SEL >= 0 ? TPL.layout.fields[TPL_SEL] : null;
  if (!f) return;
  const refresh = function() {
    if (pf_x) f.x = parseInt(pf_x.value || 0);
    if (pf_y) f.y = parseInt(pf_y.value || 0);
    if (pf_w) f.w = parseInt(pf_w.value || 300);
    if (pf_size) f.size = parseInt(pf_size.value || 12);
    if (pf_bold) f.bold = pf_bold.checked ? 1 : 0;
    if (pf_text && f.type === 'text') f.text = pf_text.value;
    tplRender();
  };
  ['pf_x','pf_y','pf_w','pf_size'].forEach(function(id) { const e = document.getElementById(id); if (e) e.onchange = refresh; });
  const b = document.getElementById('pf_bold'); if (b) b.onchange = refresh;
  const t = document.getElementById('pf_text'); if (t) t.onchange = refresh;
}

/* ---------- 打印 ---------- */
function fillPlaceholders(text, head) {
  return String(text).replace(/\{(\w+)\}/g, function(m, k) {
    return head[k] != null ? head[k] : m;
  });
}
function renderTplHtml(layout, head, items) {
  let h = '<div style="position:relative;width:' + layout.page.w + 'px;height:' + layout.page.h + 'px">';
  layout.fields.forEach(function(f) {
    if (f.type === 'text') {
      h += '<div style="position:absolute;left:' + f.x + 'px;top:' + f.y + 'px;width:' + (f.w || 300) + 'px;font-size:' + (f.size || 12) + 'pt;font-weight:' + (f.bold ? 'bold' : 'normal') + '">' + esc(fillPlaceholders(f.text, head)) + '</div>';
    } else if (f.type === 'table') {
      let t = '<table style="width:100%;border-collapse:collapse">';
      t += '<tr>' + f.columns.map(function(c2){ return '<th style="border:1px solid #000;padding:4px 6px;font-size:' + (f.size || 11) + 'pt;background:#f0f0f0">' + esc(c2.title) + '</th>'; }).join('') + '</tr>';
      items.forEach(function(it) {
        t += '<tr>' + f.columns.map(function(c2){ return '<td style="border:1px solid #000;padding:4px 6px;font-size:' + (f.size || 11) + 'pt">' + esc(it[c2.key]) + '</td>'; }).join('') + '</tr>';
      });
      h += '<div style="position:absolute;left:' + f.x + 'px;top:' + f.y + 'px;width:' + f.w + 'px">' + t + '</table></div>';
    }
  });
  return h + '</div>';
}
async function printBill(kind, num, templateKind) {
  // 取默认模板 + 单据数据
  const tpl = await api('/api/templates/default/' + (templateKind || kind));
  const bill = await api('/api/' + kind + '/' + num);
  const head = Object.assign({}, bill.head);
  head.paid = head.paid != null ? head.paid : '';
  const html = renderTplHtml(tpl.layout, head, bill.items);
  const w = window.open('', '_blank');
  if (!w) { alert('浏览器拦截了打印窗口, 请允许弹出窗口'); return; }
  w.document.write('<html><head><title>打印 ' + num + '</title><style>' +
    '@page { margin: 10mm; }' +
    'body { font-family: SimSun, "Microsoft YaHei"; margin: 0; }' +
    'table { border-collapse: collapse; }' +
    '</style></head><body>' + html +
    '<script>window.onload=function(){ setTimeout(function(){ window.print(); },300); }<\/script></body></html>');
  w.document.close();
}
async function tplTestPrint() {
  if (!TPL) return;
  // 用最近一张单据测试
  const rows = await api('/api/' + TPL.btype);
  if (!rows.length) { alert('先保存一张单据再打印测试'); return; }
  printBill(TPL.btype, rows[0].num);
}

/* ==== /static/newpages.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 第四阶段: 订单/生产/MRP/改密码 ================= */

// Early order screens use inline controls. Keep edited text until it passes
// the same precision check used by the newer line editor and the API.
function pageDecimal(id, fallback = 0) {
  const field = $(id);
  if (field?.validity?.badInput) throw new jxcAmount.AmountError('请填写有效的十进制数');
  return jxcAmount.check(field?.value || fallback);
}
function pageLineTotal(row) {
  return jxcAmount.line(jxcAmount.check(row.qty), jxcAmount.check(row.price), row.discont ?? 100);
}
function pageDocumentLines(rows) {
  const items = rows.filter(x => x.pid).map(x => {
    const qty = jxcAmount.check(x.qty), price = jxcAmount.check(x.price);
    if (qty <= 0) throw new jxcAmount.AmountError('数量必须大于零');
    return {...x, qty, price};
  });
  jxcUI.sum(items, pageLineTotal);
  return items;
}
function pageLineEdit(input, row, recalc) {
  row[input.dataset.field] = input.value;
  input.closest('tr').querySelector('.line-amount').textContent =
    jxcUI.preview(() => jxcUI.money(pageLineTotal(row)));
  recalc();
}

let PO_ITEMS = [];
async function porderPage(kind, title, bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  const partnerLbl = kind === 'sale' ? '客户' : '供应商';
  const listId = kind + '_plist';
  bar.innerHTML = '<b style="color:#2b528c">' + title + '开单</b> <button class="btn gray" onclick="nav(\'' + kind + '_order\')">重置</button>';
  grid.innerHTML = '<div class="billhead"><label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>' + partnerLbl + '</label><input id="b_partner" list="' + listId + '"><datalist id="' + listId + '"></datalist>' +
    '<label>仓库</label><select id="b_wid">' + whOpts + '</select>' +
    '<label>经手人</label><input id="b_keyman" value="' + esc(ME ? ME.realname : '') + '" style="width:90px"></div>' +
    '<div style="margin-top:8px"><button class="btn green" id="add_row">添加商品行</button><button class="btn" id="pick_row">从商品列表选择</button>' +
    '<div id="bill_items"></div>' +
    '<div class="totline"><span>金额合计: <b id="b_total">0.00</b></span><label style="font-size:13px">备注</label><input id="b_memo" style="width:180px"></div>' +
    '<div style="margin-top:10px;text-align:right"><button class="btn green" style="padding:9px 26px" id="save_bill">保存订单</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">' + title + '列表</b></div><div id="polist"></div>';
  apiGet('/api/' + (kind === 'sale' ? 'customers' : 'suppliers')).then(function(rows){ const el = $(listId); if (el) el.innerHTML = rows.map(function(s){ return '<option value="' + esc(s.name) + '">'; }).join(''); });
  PO_ITEMS = []; addPoRow();
  $('add_row').onclick = function(){ addPoRow(); };
  $('pick_row').onclick = function(){ pickProduct(function(p) {
    const row = PO_ITEMS.find(function(x){ return !x.pid; });
    if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = p.price_sale; }
    else PO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: p.price_sale });
    renderPo();
  }); };
  $('save_bill').onclick = function() {
    const items = pageDocumentLines(PO_ITEMS);
    if (!items.length) { alert('无有效明细'); return; }
    api('/api/porder/' + kind, 'POST', { mdate: $('b_date').value, partner: $('b_partner').value.trim() || '未指定',
      wid: parseInt($('b_wid').value), keyman: $('b_keyman').value, memo: $('b_memo').value, items: items })
    .then(function(r) { alert('订单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)); nav(kind + '_order'); })
    .catch(function(e) { alert(e.message); });
  };
  loadPoList(kind);
}
function addPoRow() { PO_ITEMS.push({ pid: 0, pcode: '', pname: '', qty: 1, price: 0 }); renderPo(); }
function renderPo() {
  const box = $('bill_items');
  let h = '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>单价</th><th>金额</th><th>删除</th></tr>';
  PO_ITEMS.forEach(function(it, i) {
    h += '<tr><td><input value="' + esc(it.pcode) + '" onchange="PO_ITEMS[' + i + '].pcode=this.value"></td>' +
      '<td><input value="' + esc(it.pname) + '" style="width:160px" onchange="PO_ITEMS[' + i + '].pname=this.value"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,PO_ITEMS[' + i + '],calcPo)"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,PO_ITEMS[' + i + '],calcPo)"></td>' +
      '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px" onclick="PO_ITEMS.splice(' + i + ',1);renderPo()">删</button></td></tr>';
  });
  box.innerHTML = h + '</table>'; calcPo();
}
function calcPo() {
  $('b_total').textContent = jxcUI.preview(() => jxcUI.money(jxcUI.sum(PO_ITEMS, pageLineTotal)));
}
function bindOrderConversions(el, rows, flow, refresh) {
  el.querySelectorAll('button[data-to]').forEach(b=>{
    b.onclick = async () => {
      const buttons = b.closest('tr').querySelectorAll('button');
      buttons.forEach(button=>button.disabled=true);
      try {
        if (await entryForms.convertOrder(flow,rows.find(r=>r.num===b.dataset.to))) return refresh();
      } catch (e) {
        alert(e.message);
        if (e.uncertain) return;
      }
      buttons.forEach(button=>button.disabled=false);
    };
  });
}
async function loadPoList(kind) {
  const flow = entryForms.orderFlow(kind==='sale'?'q_xs_order':'q_cg_order');
  const rows = await api('/api/porder/' + kind);
  const el = $('polist');
  if (!el) return;
  const pl = kind === 'sale' ? '客户' : '供应商';
  const waitStatus = kind === 'sale' ? '待出库' : '待入库';
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>' + pl + '</th><th>金额</th><th>状态</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' +
      (flow.convert && r.status === waitStatus ? '<button class="btn green" data-to="' + esc(r.num) + '">' + flow.label + '</button> ' : '') +
      (flow.edit && r.status === waitStatus ? '<button class="btn red" data-del="' + esc(r.num) + '">删</button>' : '') + '</td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(kind === 'sale' ? r.customer : r.supplier) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.total) + '</td><td>' + esc(r.status) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  bindOrderConversions(el,rows,flow,()=>loadPoList(kind));
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除订单 ' + b.dataset.del + ' ?')) return;
      api('/api/porder/' + kind + '/' + b.dataset.del, 'DELETE').then(function(){ loadPoList(kind); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ================= BOM ================= */
async function reviewBom(pid) {
  const data = await api('/api/bom/'+pid+'?review=1');
  if (data?.pid!==pid || !data.expected || !Array.isArray(data.rows)) throw new Error('材料清单未确认，请刷新');
  return data;
}

function bomChangeNote(review, row, qty) {
  const title = review.code+' '+review.name+'，材料 '+row.mcode+' '+row.mname;
  if (qty!==undefined) return title+'，单件用量从 '+jxcUI.num(row.qty)+' 改为 '+jxcUI.num(qty)+'？';
  return title+'，单件用量 '+jxcUI.num(row.qty)+'，确认删除？'+(review.rows.length===1 ?
    '这是最后一项材料，删除后成品将按无 BOM 产品处理，新建生产入库将不再强制关联领料计划。' : '');
}

async function writeBom(review, row, body) {
  if (!review?.expected || (row ? !review.rows.includes(row) : body.pid!==review.pid)) throw new Error('请刷新核对 BOM');
  const result = row ? await api('/api/bom/'+row.id,'DELETE',null,review.expected) :
    await api('/api/bom','POST',body,review.expected);
  if (result?.ok!==1) throw Object.assign(new Error('未收到有效回执'),{uncertain:true});
}

// 新版和备用页都保留未提交用量，但不能把草稿自动绑定到其他配方或材料。
function bomEditor() {
  return {
    products:[], pid:null, mid:null, qty:'1', review:null, stamp:'', request:0, loading:false,
    saving:false, confirming:false, masked:false, notice:'',
    get rows() { return this.review?.rows || []; },
    get existing() { return this.rows.find(r=>r.mid===this.mid); },
    get ready() { return !!this.review?.expected && this.review.pid===this.pid && !this.loading && !this.saving; },
    async load(mode='refresh') {
      const resume=mode==='resume';
      if (resume) {
        this.masked=true;
        this.review=null;
        if (this.confirming) this.confirming=this.saving=false;
        if (this.saving || this.notice) {
          this.notice ||= '请刷新后核对材料清单。';
          return;
        }
      }
      if (this.saving) return;
      const id=++this.request;
      this.loading=true;
      this.review=null;
      this.notice='';
      if (mode==='select') {
        this.mid=null;
        this.qty='1';
        this.stamp='';
      }
      try {
        if (resume || mode==='refresh') {
          const products=await apiGet('/api/products?for_bill=1');
          if (id!==this.request) return;
          const options=products.map(p=>({value:p.id,label:p.code+' '+p.name}));
          if (this.mid) {
            const before=this.products.find(p=>p.value===this.mid);
            if (!options.some(p=>p.value===this.mid && p.label===before?.label)) {
              if (resume) throw new Error('所选材料已变化，请刷新核对');
              this.mid=null;
            }
          }
          this.products=Object.freeze(options);
          if (!this.pid && !resume && options.length) this.pid=options[0].value;
          if (this.pid && !options.some(p=>p.value===this.pid)) {
            this.pid=this.mid=null;
            this.masked=false;
            throw new Error('成品已变化，请重新选择');
          }
        }
        if (this.pid) {
          const data=await reviewBom(this.pid);
          if (id!==this.request) return;
          if (!this.products.some(p=>p.value===data.pid && p.label===data.code+' '+data.name))
            throw new Error('成品已变化，请刷新核对');
          if (resume && (this.mid || this.qty!=='1') && this.stamp && this.stamp!==data.expected)
            throw new Error('材料清单已变化，请刷新核对');
          // 表格和删除校验必须引用同一条原始记录，避免响应式包装改变行身份。
          Object.freeze(data.rows);
          this.review=Object.freeze(data);
          this.stamp=data.expected;
        }
        this.masked=false;
      } catch(e) {
        if (id===this.request) {
          if (this.pid) this.masked=true;
          this.notice='材料清单未确认：'+e.message;
        }
      } finally {
        if (id===this.request) this.loading=false;
      }
    },
    async change(row, ask) {
      if (!this.ready || (row && !this.rows.includes(row))) return;
      if (!row && (!this.mid || this.mid===this.pid || !this.qty.trim())) return;
      const review=this.review, body=row ? null : {pid:this.pid,mid:this.mid,qty:jxcUI.atLeast(this.qty,0.0000000001)};
      const existing=row || this.existing;
      if (existing) {
        this.confirming=this.saving=true;
        const accepted=await ask(bomChangeNote(review,existing,body?.qty));
        if (review!==this.review) return;
        this.confirming=this.saving=false;
        if (!accepted) return;
      }
      this.saving=true;
      try {
        await writeBom(review,row,body);
        if (!row && review===this.review) { this.mid=null; this.qty='1'; }
      } catch(e) {
        this.review=null;
        if (e.stale) this.masked=true;
        this.notice=e.uncertain ? '处理结果未确认，请刷新并核对材料清单。' : e.message;
        return;
      } finally { this.saving=false; }
      if (review!==this.review) return;
      await this.load('saved');
      return true;
    }
  };
}

async function bomPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM管理</b> <button class="btn" id="bom_refresh">刷新</button>';
  grid.innerHTML = '<div style="padding:10px">' +
    '<div class="frm" style="max-width:600px;grid-template-columns:90px 1fr 90px 1fr 60px auto">' +
    '<label>成品</label><select id="bom_pid"></select>' +
    '<label>材料</label><select id="bom_mid"></select>' +
    '<label>用量</label><input id="bom_qty" type="number" step="any" value="1">' +
    '<label></label><button class="btn green" id="bom_add">添加材料</button></div>' +
    '<div id="bom_list" style="margin-top:14px"></div></div>';
  const pid=$('bom_pid'), mid=$('bom_mid'), qty=$('bom_qty'), add=$('bom_add'), refresh=$('bom_refresh'), el=$('bom_list');
  const editor=bomEditor();
  let options;
  function render() {
    const data=editor.review;
    if (options!==editor.products || editor.masked) {
      options=editor.masked ? null : editor.products;
      const html=(options || []).map(p=>'<option value="'+p.value+'">'+esc(p.label)+'</option>').join('');
      pid.innerHTML=html;
      mid.innerHTML='<option value="">选择材料</option>'+html;
    }
    pid.value=editor.pid || '';
    mid.value=editor.mid || '';
    qty.value=editor.masked ? '' : editor.qty;
    pid.disabled=editor.masked || editor.saving || editor.loading;
    refresh.disabled=editor.saving || editor.loading;
    mid.disabled=qty.disabled=add.disabled=!editor.ready;
    el.textContent=editor.notice;
    if (!data) return;
    const stock=data.warehouse ? '<th>'+esc(data.warehouse)+'库存</th>' : '';
    el.innerHTML='<table><tr><th>材料编码</th><th>材料名称</th><th>单位</th><th>单件用量</th>'+stock+'<th>操作</th></tr>'+
      data.rows.map(r=>'<tr><td>'+esc(r.mcode)+'</td><td>'+esc(r.mname)+'</td><td>'+esc(r.unit)+'</td><td>'+jxcUI.num(r.qty)+'</td>'+
        (stock ? '<td>'+jxcUI.num(r.stock_qty)+'</td>' : '')+'<td><button class="btn red">删除</button></td></tr>').join('')+'</table>'+
      (data.rows.length ? '' : '该成品暂无 BOM');
    el.querySelectorAll('button').forEach((b,i)=>{
      b.disabled=!editor.ready;
      b.onclick=()=>update(editor.change(data.rows[i],text=>confirm(text)));
    });
  }
  async function update(pending) {
    render();
    try { await pending; }
    catch(e) { alert(e.message); }
    finally { render(); }
  }
  mid.onchange=()=>{ editor.mid=Number(mid.value) || null; };
  qty.oninput=()=>{ editor.qty=qty.value; };
  add.onclick=()=>!editor.mid || editor.mid===editor.pid ? alert('请选择不同于成品的材料') : update(editor.change(null,text=>confirm(text)));
  refresh.onclick=()=>update(editor.load());
  pid.onchange=()=>{ editor.pid=Number(pid.value); update(editor.load('select')); };
  document.addEventListener('jxc-pane-show',()=>{ if (refresh.isConnected) update(editor.load('resume')); });
  await update(editor.load());
}

/* ================= 生产入库/领料 ================= */
async function _legacy_prodPage_unused(kind, title, bar, grid) {
  return kind === 'prod_in' ? prodInPage(bar, grid) : prodOutPage(bar, grid);
}
async function loadProdList() {
  const rows = await api('/api/productions');
  const el = $('prod_list');
  if (!el) return;
  let h = '<table><tr><th>单号</th><th>日期</th><th>类型</th><th>商品ID</th><th>仓库</th><th>数量</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.ptype) + '</td><td>' + r.pid + '</td><td>' + r.wid + '</td><td>' + jxcUI.num(r.qty) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
}

/* ================= MRP ================= */
function mrpTable(rows, history=false) {
  // 历史结果没有在用仓快照，不能用当前仓库状态补算。
  const legacy=history && rows.every(r=>!('active_stock' in r));
  if (!legacy && rows.some(r=>!Number.isFinite(r.active_stock))) throw new Error('在用仓库存不完整，请核对服务版本并重新查询');
  const stock=history?'运算时全仓库存':'全仓库存';
  const gap=legacy?'<th>缺口（全仓）</th>':'<th>在用仓库存</th><th>缺口</th>';
  return '<table><tr><th>编码</th><th>材料/商品</th><th>需求量</th><th>'+stock+'</th>'+gap+'<th>需求来源</th></tr>' +
    rows.map(r=>'<tr><td>'+esc(r.code)+'</td><td>'+esc(r.name)+'</td><td style="text-align:right">'+jxcUI.num(r.need)+'</td>' +
      '<td style="text-align:right">'+jxcUI.num(r.stock)+'</td>' +
      (legacy?'':'<td style="text-align:right">'+jxcUI.num(r.active_stock)+'</td>') +
      '<td style="text-align:right;color:'+(r.short>0?'#c0392b;font-weight:bold':'#27863f')+'">'+jxcUI.num(r.short)+'</td>' +
      '<td style="font-size:12px">'+esc(r.src)+'</td></tr>').join('')+'</table>';
}

async function mrpPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">MRP运算</b><span>待出库销售订单 · 一级 BOM · 不含损耗 · 仅抵扣在用仓库存</span>' +
    '<button class="btn" id="mrp_run">'+entryForms.icon('DataAnalysis')+' 运算</button>' +
    '<button class="btn green" id="mrp_save" disabled>'+entryForms.icon('FolderChecked')+' 保存运算结果</button>' +
    (navGuard('mrp_log',true)?'<button class="btn gray" id="mrp_history">'+entryForms.icon('Clock')+' 运算记录</button>':'') +
    '<span id="mrp_state" role="status"></span>';
  const run=$('mrp_run'), save=$('mrp_save'), state=$('mrp_state'), history=$('mrp_history');
  if (history) history.onclick=()=>entryForms.openQuery('mrp_log');
  let expected='', request=0, saving=false, unconfirmed=false;
  grid.innerHTML=mrpTable([]);
  function message(text, failed=false) {
    state.style.color=failed?'#b63426':'#265d4a';
    state.textContent=text;
    status(text);
  }
  document.addEventListener('jxc-pane-show',()=>{
    if (!run.isConnected) return;
    ++request;
    expected='';
    save.disabled=true;
    run.disabled=saving;
    grid.innerHTML=mrpTable([]);
    if (!unconfirmed) message(saving?'正在保存…':'请重新运算');
  });
  run.onclick=async ()=>{
    if (run.disabled) return;
    const id=++request;
    unconfirmed=false;
    run.disabled=save.disabled=true;
    expected='';
    grid.innerHTML=mrpTable([]);
    message('正在运算…');
    try {
      const data=await api('/api/mrp?review=1');
      if (id!==request || !run.isConnected) return;
      if (!data?.expected || !Array.isArray(data.rows)) throw new Error('未能核对运算结果，请刷新页面');
      const rows=data.rows;
      grid.innerHTML=mrpTable(rows);
      message(rows.length?`${rows.length} 项需求，${rows.filter(r=>r.short>0).length} 项缺料`:'暂无待出库订单');
      if (rows.length) expected=data.expected;
      save.disabled=!expected;
    } catch (e) {
      if (id===request && run.isConnected) message(e.message,true);
    } finally { if (id===request) run.disabled=false; }
  };
  save.onclick=async ()=>{
    if (save.disabled || !expected) return;
    const original=expected, id=++request;
    expected='';
    saving=run.disabled=save.disabled=true;
    message('正在保存…');
    try {
      const result=await api('/api/mrp/run','POST',{pid:0,qty:0,note:'汇总待出库订单'},original);
      if (!result?.num) throw Object.assign(new Error(),{uncertain:true});
      if (save.isConnected) message(id===request ? '已保存 '+result.num : '已保存，请核对运算记录');
    } catch (e) {
      if (!save.isConnected) return;
      grid.innerHTML=mrpTable([]);
      unconfirmed=!!e.uncertain;
      message(unconfirmed?'保存结果未确认，请先核对运算记录，避免重复保存。':id===request?e.message:'保存失败，请重新运算',true);
    } finally { saving=run.disabled=false; }
  };
}

/* ================= 修改密码 ================= */
async function changepwPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">修改密码</b>';
  grid.innerHTML = '<div style="padding:20px;max-width:440px"><div class="frm">' +
    '<label>原密码</label><input id="pw_old" type="password">' +
    '<label>新密码</label><input id="pw_new" type="password" autocomplete="new-password" placeholder="6 至 256 个字符">' +
    '<label>确认新密码</label><input id="pw_new2" type="password"></div>' +
    '<div class="dlgbtns"><button class="btn green" id="pw_save">保存</button></div></div>';
  $('pw_save').onclick = function() {
    if (pw_new.value !== pw_new2.value) { alert('两次新密码不一致'); return; }
    api('/api/changepassword', 'POST', { old: pw_old.value, new: pw_new.value })
      .then(function() { passwordChanged(); })
      .catch(function(e) { alert(e.message); });
  };
}

/* ==== /static/newpages2.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次1: 其它出入库/报损溢/银行 ================= */
const MISC_TYPES = {
  misc_in: ['其它入库单', '其它入库', 1],
  misc_out: ['其它出库单', '其它出库', -1],
  baoyi: ['库存报溢单', '报溢', 1],
  baosun: ['库存报损单', '报损', -1]
};
let MISC_ITEMS = [];
async function _legacy_miscPage_unused(btype, bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const info = MISC_TYPES[btype];
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '开单</b> <button class="btn gray" onclick="nav(\'' + btype + '\')">重置</button>';
  grid.innerHTML = '<div class="billhead"><label>单号</label><input id="b_num" readonly placeholder="保存时生成">' +
    '<label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>仓库</label><select id="b_wid">' + whOpts + '</select>' +
    '<label>原因/事由</label><input id="b_reason" style="width:160px" placeholder="' + (info[2] < 0 ? '如: 破损/丢失/过期' : '如: 盘盈/赠品') + '">' +
    '<label>经手人</label><input id="b_keyman" value="' + esc(ME ? ME.realname : '') + '" style="width:90px"></div>' +
    '<div style="margin-top:8px"><button class="btn green" id="add_row">添加商品行</button><button class="btn" id="pick_row">从商品列表选择</button>' +
    '<div id="bill_items"></div>' +
    '<div class="totline"><span>金额合计: <b id="b_total">0.00</b></span></div>' +
    '<div style="margin-top:10px;text-align:right"><button class="btn green" style="padding:9px 26px" id="save_bill">保存' + info[0] + '</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">' + info[0] + '列表</b>' +
    ' <button class="btn gray" onclick="doExport(\'' + btype + '\',\'' + info[0] + '.xlsx\')">导出Excel</button></div><div id="misclist"></div>';
  MISC_ITEMS = []; addMiRow();
  $('add_row').onclick = function(){ addMiRow(); };
  $('pick_row').onclick = function(){ pickProduct(function(p) {
    const row = MISC_ITEMS.find(function(x){ return !x.pid; });
    if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = p.price_in; }
    else MISC_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: p.price_in, memo: '' });
    renderMi();
  }); };
  $('save_bill').onclick = function() {
    const items = pageDocumentLines(MISC_ITEMS);
    if (!items.length) { alert('无有效明细'); return; }
    api('/api/misc/' + btype, 'POST', { mdate: $('b_date').value, wid: parseInt($('b_wid').value),
      reason: $('b_reason').value, keyman: $('b_keyman').value, items: items })
    .then(function(r) { alert(info[0] + '已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)); nav(btype); })
    .catch(function(e) { alert(e.message); });
  };
  loadMiscList(btype);
}
function addMiRow() { MISC_ITEMS.push({ pid: 0, pcode: '', pname: '', qty: 1, price: 0, memo: '' }); renderMi(); }
function renderMi() {
  const box = $('bill_items');
  let h = '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th><th>删除</th></tr>';
  MISC_ITEMS.forEach(function(it, i) {
    h += '<tr><td><input value="' + esc(it.pcode) + '" onchange="MISC_ITEMS[' + i + '].pcode=this.value"></td>' +
      '<td><input value="' + esc(it.pname) + '" style="width:160px" onchange="MISC_ITEMS[' + i + '].pname=this.value"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,MISC_ITEMS[' + i + '],calcMi)"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,MISC_ITEMS[' + i + '],calcMi)"></td>' +
      '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
      '<td><input value="' + esc(it.memo || '') + '" onchange="MISC_ITEMS[' + i + '].memo=this.value"></td>' +
      '<td><button class="btn red" style="padding:2px 8px" onclick="MISC_ITEMS.splice(' + i + ',1);renderMi()">删</button></td></tr>';
  });
  box.innerHTML = h + '</table>'; calcMi();
}
function calcMi() {
  $('b_total').textContent = jxcUI.preview(() => jxcUI.money(jxcUI.sum(MISC_ITEMS, pageLineTotal)));
}
async function loadMiscList(btype) {
  const rows = await api('/api/misc/' + btype);
  const el = $('misclist');
  if (!el) return;
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>仓库</th><th>事由</th><th>金额</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + r.wid + '</td><td>' + esc(r.reason) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.total) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除单据 ' + b.dataset.del + ' ?\n库存将自动回冲!')) return;
      api('/api/misc/' + btype + '/' + b.dataset.del, 'DELETE').then(function(){ loadMiscList(btype); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 银行账户 ---- */
async function bankAccountsPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">银行账户设置</b> <input id="ba_name" placeholder="账户名称">' +
    ' <input id="ba_balance" type="number" step="any" value="0" style="width:100px" placeholder="期初余额">' +
    ' <input id="ba_person" placeholder="经手人" style="width:90px">' +
    ' <input id="ba_bankname" placeholder="银行名称" style="width:110px">' +
    ' <input id="ba_accountno" placeholder="银行账号" style="width:130px">' +
    ' <button class="btn green" id="ba_add">新增账户</button>' +
    ' <button class="btn" onclick="nav(\'bank_accounts\')">刷新</button>';
  $('ba_add').onclick = function() {
    if (!$('ba_name').value.trim()) { alert('请输入账户名称'); return; }
    api('/api/bank/accounts', 'POST', { name: $('ba_name').value.trim(), balance: pageDecimal('ba_balance'),
      person: $('ba_person').value, bankname: $('ba_bankname').value, accountno: $('ba_accountno').value, isdefault: 0 })
      .then(function(){ nav('bank_accounts'); }).catch(function(e){ alert(e.message); });
  };
  const rows = await api('/api/bank/accounts');
  let h = '<table><tr><th>ID</th><th>账户名称</th><th>经手人</th><th>银行名称</th><th>银行账号</th><th>当前余额</th><th>状态</th></tr>';
  const tt = jxcAmount.sumText(rows.map(r => r.balance));
  rows.forEach(function(r) {
    h += '<tr><td>' + r.id + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.person || '') + '</td><td>' + esc(r.bankname || '') + '</td><td>' + esc(r.accountno || '') + '</td><td style="text-align:right">' + jxcUI.money(r.balance) + '</td><td>' + (r.stop ? '停用' : '正常') + '</td></tr>';
  });
  grid.innerHTML = h + '</table>';
  status('账户合计余额: ' + jxcUI.money(tt));
}

/* ---- 银行单据 ---- */
const BANK_BILL_TYPES = {
  shoukuan: ['收款单', '客户'],
  fukuan: ['付款单', '供应商'],
  cunru: ['银行存款', null],
  qukuan: ['银行取款', null],
  zhuanzhang: ['银行转账', null]
};
function bankAccountOptions(accounts, showBalance = true) {
  return accounts.map(a=>'<option value="'+esc(a.name)+'">'+esc(a.name)+
    (!showBalance || a.balance==null?'':' (余额'+jxcUI.money(a.balance)+')')+'</option>').join('');
}
async function refreshBankEntry(load, saved) {
  const source = $('b_account'), target = $('b_ato');
  if (!source) return;
  if (saved) {
    $('b_amount').value = '0';
    $('b_memo').value = '';
    if ($('b_partner')) $('b_partner').value = '';
    entryForms.success((saved.replayed?'已核实原单 ':'已保存 ') + saved.num);
  }
  // 变更已经提交。先隐藏旧余额，刷新失败或账户停用时不得自动改用第一个账户。
  for (const option of source.options) option.textContent = option.value;
  try {
    const accounts = (await api('/api/bank/accounts')).filter(a=>!a.stop);
    if (!source.isConnected) return;
    for (const select of [source,target].filter(Boolean)) {
      const value = select.value;
      select.innerHTML = bankAccountOptions(accounts,select===source);
      select.value = value;
    }
    await load();
  } catch (e) {
    if (source.isConnected) alert('操作已完成，余额或列表刷新失败，请重新查询。' + e.message);
  }
}
async function bankBillPage(kind, bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const info = BANK_BILL_TYPES[kind];
  const today = jxcUI.today();
  const accounts = (await api('/api/bank/accounts')).filter(a=>!a.stop);
  const acctOpts = bankAccountOptions(accounts);
  const query = {shoukuan:'q_c_rec',fukuan:'q_s_pay'}[kind] || 'bank_flow';
  const tools = entryForms.toolbar(bar,grid,{prefix:'bb',title:info[0],query,funds:true});
  const canRead = !['shoukuan','fukuan'].includes(kind) || navGuard(query,true);
  let partnerHtml = '';
  if (info[1]) {
    const src = info[1] === '客户' ? 'customers' : 'suppliers';
    const rows = await api('/api/' + src + '?for_bill=1');
    partnerHtml = '<label>' + info[1] + '</label><select id="b_partner"><option value="">请选择'+info[1]+'</option>' +
      rows.map(function(r){ return '<option value="' + esc(r.name) + '">' + esc(r.name) + '</option>'; }).join('') + '</select>';
  }
  let toHtml = '';
  if (kind === 'zhuanzhang') {
    toHtml = '<label>转入账户</label><select id="b_ato">' + bankAccountOptions(accounts,false) + '</select>';
  }
  grid.innerHTML = '<div style="padding:10px;max-width:600px"><div class="frm">' +
    '<label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>本方账户</label><select id="b_account">' + acctOpts + '</select>' +
    toHtml + partnerHtml +
    '<label>金额</label><input id="b_amount" type="number" step="any" value="0">' +
    '<label>方式</label><select id="b_way"><option>现金</option><option>银行转账</option><option>微信</option><option>支付宝</option><option>支票</option></select>' +
    '<label>备注</label><input id="b_memo"></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">' + info[0] + '列表</b>' +
    ' <button id="bb_export" class="btn gray">全部流水导出</button></div><div id="bblist"></div></div>';
  financeExport($('bb_export'),'bankflow',()=>({}),'银行流水账');
  const load = () => canRead && loadBBList(info[0],tools);
  $('bb_save').onclick = function() {
    tools.run(async () => {
      if (info[1] && !$('b_partner').value) throw new Error('请选择'+info[1]);
      const r = await entryForms.postFunds('/api/bank/bill', { mdate: $('b_date').value, btype: info[0],
      account: $('b_account').value, account_to: $('b_ato') ? $('b_ato').value : '',
      partner: $('b_partner') ? $('b_partner').value : '', amount: pageDecimal('b_amount'),
      way: $('b_way').value, memo: $('b_memo').value },canRead);
      if (!tools.active()) return;
      await refreshBankEntry(load,r);
    });
  };
  if (kind==='zhuanzhang' && accounts.length>1) $('b_ato').selectedIndex=1;
  if (!canRead) $('bblist').previousElementSibling.hidden=true;
  else await tools.run(load);
}
async function loadBBList(btype, tools) {
  const rows = await api('/api/bank/bills?btype=' + encodeURIComponent(btype));
  const el = $('bblist');
  if (!el || !tools.active()) return;
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>账户</th><th>对方</th><th>金额</th><th>方式</th><th>备注</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.account) + '</td>' +
      '<td>' + esc(r.account_to || r.partner || '') + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td>' +
      '<td>' + esc(r.way) + '</td><td>' + esc(r.memo) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除单据 ' + b.dataset.del + ' ?\n账户余额将自动回冲!')) return;
      tools.run(async ()=>{
        await api('/api/bank/bill/' + encodeURIComponent(b.dataset.del), 'DELETE');
        if (tools.active()) await refreshBankEntry(()=>loadBBList(btype,tools));
      });
    };
  });
}

/* ---- 银行流水总览 ---- */
async function _legacy_bankFlowPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">银行流水账</b>' +
    ' <button class="btn" onclick="nav(\'bank_flow\')">刷新</button>' +
    ' <button class="btn gray" onclick="doExport(\'bank_bills\',\'银行流水账.xlsx\')">导出Excel</button>';
  const both = await Promise.all([api('/api/bank/bills'), api('/api/bank/accounts')]);
  const bills = both[0], accounts = both[1];
  let h = '<div class="billhead">';
  accounts.forEach(function(a){ h += '<label>' + esc(a.name) + '</label><span style="font-weight:bold;color:#2b528c">' + jxcUI.money(a.balance) + '</span>'; });
  h += '</div><table><tr><th>单号</th><th>日期</th><th>类型</th><th>账户</th><th>对方</th><th>金额</th><th>方式</th><th>操作员</th></tr>';
  bills.forEach(function(r) {
    h += '<tr><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.btype) + '</td><td>' + esc(r.account) + '</td>' +
      '<td>' + esc(r.account_to || r.partner || '') + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td>' + esc(r.way) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  grid.innerHTML = h + '</table>';
  status('共 ' + bills.length + ' 笔流水');
}

/* ==== /static/newpages3.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次2: 报价单/客户协议价/材料领用计划/委外加工 ================= */

/* 委外类型并入 misc 体系 */
if (typeof MISC_TYPES !== 'undefined') {
  MISC_TYPES.wailiao = ['委外加工领料单', '委外加工领料', -1];
  MISC_TYPES.watui = ['委外加工退料单', '委外加工退料', 1];
  MISC_TYPES.wairu = ['委外加工入库单', '委外加工入库', 1];
}

/* ---- 销售报价单 ---- */
let QO_ITEMS = [];
async function quotePage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">销售报价单开单</b> <button class="btn gray" onclick="nav(\'quote\')">重置</button>';
  grid.innerHTML = '<div class="billhead"><label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>客户</label><input id="b_customer" list="qlist"><datalist id="qlist"></datalist>' +
    '<label>仓库</label><select id="b_wid">' + whOpts + '</select>' +
    '<label>经手人</label><input id="b_keyman" value="' + esc(ME ? ME.realname : '') + '" style="width:90px"></div>' +
    '<div style="margin-top:8px"><button class="btn green" id="add_row">添加商品行</button><button class="btn" id="pick_row">从商品列表选择</button>' +
    '<div id="bill_items"></div>' +
    '<div class="totline"><span>金额合计: <b id="b_total">0.00</b></span><label style="font-size:13px">备注</label><input id="b_memo" style="width:180px"></div>' +
    '<div style="margin-top:10px;text-align:right"><button class="btn green" style="padding:9px 26px" id="save_bill">保存报价单</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">报价单列表</b></div><div id="qolist"></div>';
  apiGet('/api/customers').then(function(rows){ const el = $('qlist'); if (el) el.innerHTML = rows.map(function(s){ return '<option value="' + esc(s.name) + '">'; }).join(''); });
  QO_ITEMS = []; addQoRow();
  $('add_row').onclick = function(){ addQoRow(); };
  $('pick_row').onclick = function(){ pickProduct(function(p) {
    const cust = $('b_customer').value.trim();
    if (cust) {
      api('/api/custprice/get?customer=' + encodeURIComponent(cust) + '&pid=' + p.id).then(function(r2) {
        const price = (r2 && r2.price != null) ? r2.price : p.price_sale;
        const row = QO_ITEMS.find(function(x){ return !x.pid; });
        if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = price; }
        else QO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: price });
        renderQo();
      });
    } else {
      const row = QO_ITEMS.find(function(x){ return !x.pid; });
      if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = p.price_sale; }
      else QO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: p.price_sale });
      renderQo();
    }
  }); };
  $('save_bill').onclick = function() {
    const items = pageDocumentLines(QO_ITEMS);
    if (!items.length) { alert('无有效明细'); return; }
    api('/api/quote', 'POST', { mdate: $('b_date').value, customer: $('b_customer').value.trim() || '未指定',
      wid: parseInt($('b_wid').value), keyman: $('b_keyman').value, memo: $('b_memo').value, items: items })
    .then(function(r) { alert('报价单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)); nav('quote'); })
    .catch(function(e) { alert(e.message); });
  };
  loadQoList();
}
function addQoRow() { QO_ITEMS.push({ pid: 0, pcode: '', pname: '', qty: 1, price: 0 }); renderQo(); }
function renderQo() {
  const box = $('bill_items');
  let h = '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>报价</th><th>金额</th><th>删除</th></tr>';
  QO_ITEMS.forEach(function(it, i) {
    h += '<tr><td><input value="' + esc(it.pcode) + '" onchange="QO_ITEMS[' + i + '].pcode=this.value"></td>' +
      '<td><input value="' + esc(it.pname) + '" style="width:160px" onchange="QO_ITEMS[' + i + '].pname=this.value"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,QO_ITEMS[' + i + '],calcQo)"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,QO_ITEMS[' + i + '],calcQo)"></td>' +
      '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px" onclick="QO_ITEMS.splice(' + i + ',1);renderQo()">删</button></td></tr>';
  });
  box.innerHTML = h + '</table>'; calcQo();
}
function calcQo() {
  $('b_total').textContent = jxcUI.preview(() => jxcUI.money(jxcUI.sum(QO_ITEMS, pageLineTotal)));
}
async function loadQoList() {
  const flow = entryForms.orderFlow('q_xs_quote');
  const rows = await api('/api/quote');
  const el = $('qolist');
  if (!el) return;
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>客户</th><th>金额</th><th>状态</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' +
      (flow.convert && r.status === '待下单' ? '<button class="btn green" data-to="' + esc(r.num) + '">' + flow.label + '</button> ' : '') +
      (flow.edit && r.status === '待下单' ? '<button class="btn red" data-del="' + esc(r.num) + '">删</button>' : '') + '</td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.customer) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.total) + '</td><td>' + esc(r.status) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  bindOrderConversions(el,rows,flow,loadQoList);
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除报价单 ' + b.dataset.del + ' ?')) return;
      api('/api/quote/' + b.dataset.del, 'DELETE').then(function(){ loadQoList(); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 客户协议价与客户料号共用同一套核对和提交规则 ---- */
function customerItemEditor(key) {
  const price = key === 'custprice', field = price ? 'price' : 'partno';
  const base = '/api/' + key, review = base + '?review=1';
  const label = price ? '协议价' : '客户料号';
  const display = value => value == null || value === '' ? '空白' : price ? jxcUI.money(value) : value;
  return {
    price, field, label, display, title: price ? '客户协议价' : '客户料号维护',
    customer:'', pid:null, draft:'', viewCust:'', customers:[], products:[], rows:[], pair:null,
    request:0, loading:false, selecting:false, saving:false, masked:false, notice:'',
    get locked() { return this.masked || this.saving || this.loading || !!this.notice; },
    get ready() {
      return !this.locked && !this.selecting && !!this.draft.trim() && !!this.pair?.expected &&
        this.pair.customer === this.customer && this.pair.pid === this.pid;
    },
    get current() {
      if (this.masked || !this.pair) return '';
      return this.pair.id == null ? '尚未设置' : '当前' + label + '：' + display(this.pair[field]);
    },
    resume() {
      this.masked = true;
      this.rows = [];
      // 切回页面不能替代操作员核对冲突或丢失的保存回执。
      if (this.saving || this.notice) {
        this.notice ||= '请刷新后核对'+label+'。';
        return;
      }
      return this.load('resume');
    },
    async load(mode='refresh') {
      const refresh = mode==='refresh' || mode==='resume';
      if (this.saving || (!refresh && this.locked)) return;
      const expected = mode==='resume' && this.draft && this.pair?.expected;
      const request = ++this.request;
      this.notice = '';
      this.selecting = mode==='select';
      this.loading = !this.selecting;
      if (this.selecting) this.draft = '';
      if (mode!=='filter' && mode!=='resume') this.pair = null;
      if (!this.selecting) this.rows = [];
      try {
        if (refresh) {
          const [customers, products] = await Promise.all([apiGet('/api/customers?for_bill=1'), apiGet('/api/products?for_bill=1')]);
          if (request!==this.request) return;
          this.customers = Object.freeze(customers.map(c=>({value:c.name,label:c.name})));
          this.products = Object.freeze(products.map(p=>({value:p.id,code:p.code,name:p.name,
            label:p.code+' '+p.name+(price ? ' (售价'+jxcUI.num(p.price_sale)+')' : '')})));
          if (!this.customers.some(c=>c.value===this.customer)) this.customer = '';
          if (!this.customers.some(c=>c.value===this.viewCust)) this.viewCust = '';
          if (!this.products.some(p=>p.value===this.pid)) this.pid = null;
          if (!this.customer || !this.pid) this.draft = '';
        }
        const {customer, pid, viewCust} = this;
        const [rows, pair] = await Promise.all([
          this.selecting ? this.rows : apiGet(review + (viewCust ? '&customer='+encodeURIComponent(viewCust) : '')),
          mode==='filter' ? this.pair : customer && pid ? apiGet(review+'&customer='+encodeURIComponent(customer)+'&pid='+pid) : null
        ]);
        if (request!==this.request) return;
        if (!Array.isArray(rows) || rows.some(r=>!r.expected || !r.id || (viewCust && r.customer!==viewCust))) {
          throw new Error('列表未确认，请刷新后核对');
        }
        if (customer && pid) {
          if (expected && expected!==pair?.expected) throw new Error(label+'已变化，请刷新后核对');
          const product = this.products.find(p=>p.value===pid);
          if (!pair?.expected || pair.customer!==customer || pair.pid!==pid || !product ||
              product.code!==pair.code || product.name!==pair.name) throw new Error('客户或商品已变化，请刷新后核对');
          if (!viewCust || viewCust===customer) {
            const listed = rows.find(r=>r.pid===pid && r.customer===customer);
            if (listed?.expected !== (pair.id == null ? undefined : pair.expected)) throw new Error(label+'已变化，请刷新后核对');
          }
        }
        this.rows = Object.freeze(rows);
        this.pair = pair && Object.freeze(pair);
        if (refresh) this.masked = false;
      } catch (e) {
        if (request!==this.request) return;
        this.pair = null;
        this.rows = [];
        this.notice = '加载失败：'+e.message;
      } finally {
        if (request===this.request) this.loading = this.selecting = false;
      }
    },
    async change(row, ask) {
      if (this.locked || this.selecting || (row ? !this.rows.includes(row) : !this.ready)) return;
      const original = row || this.pair;
      const title = original.customer+'，'+original.code+' '+original.name+'，';
      const value = row ? null : price ? jxcUI.atLeast(this.draft,0) : this.draft;
      const before = original.id == null ? '未设置' : display(original[field]);
      this.saving = true;
      try {
        if (row || original.id != null || value===0) {
          const note = row ? '确认删除'+label+' '+before+'？' : label+'从 '+before+' 改为 '+display(value)+'？';
          if (!await ask(title+note, row ? '确认删除' : '确认保存')) return;
        }
        if (this.masked) return;
        const body = row ? null : {customer:original.customer,pid:original.pid,[field]:value};
        const result = await api(row ? base+'/'+row.id : base, row ? 'DELETE' : 'POST',body,original.expected);
        if (result?.ok!==1) throw Object.assign(new Error(),{uncertain:true});
        if (!row || row.id===this.pair?.id) this.draft = '';
      } catch (e) {
        this.pair = null;
        this.rows = [];
        this.notice = e.uncertain ? '处理结果未确认，请刷新核对'+label+'。' : e.message;
        return;
      } finally { this.saving = false; }
      await this.load(row && row.id!==this.pair?.id ? 'filter' : 'saved');
      return true;
    }
  };
}

function custPricePage(bar, grid) {
  return customerItemPage(bar, grid, 'custprice');
}

/* ---- 材料领用计划 ---- */
async function materialPlanField(id, receipt) {
  const rows = await api('/api/matplan/options');
  const opts = rows.map(p => `<option value="${esc(p.num)}">${esc([p.num,p.pname,p.warehouse,p.status].filter(Boolean).join(' · '))}</option>`);
  return `<label>材料领用计划</label><select id="${id}"><option value="">${receipt ? '有 BOM 的成品必选' : '未关联计划'}</option>${opts.join('')}</select>`;
}

async function matplanPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const products = await apiGet('/api/products?for_bill=1');
  const prodOpts = products.map(function(r){ return '<option value="' + r.id + '">' + esc(r.code) + ' ' + esc(r.name) + '</option>'; }).join('');
  grid.innerHTML = `<div style="padding:16px;max-width:1200px">
    <div id="mp_fields" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;align-items:end">
      <label>日期<input style="display:block;width:100%;margin-top:6px" id="b_date" type="date" value="${today}"></label>
      <label>成品<select style="display:block;width:100%;margin-top:6px" id="mp_pid">${prodOpts}</select></label>
      <label>生产数量<input style="display:block;width:100%;margin-top:6px" id="mp_qty" type="number" step="any" value="1"></label>
      <label>领料仓库<select style="display:block;width:100%;margin-top:6px" id="b_wid"></select></label>
      <label>备注<input style="display:block;width:100%;margin-top:6px" id="mp_memo"></label></div>
    <section id="mp_history"><div style="display:flex;align-items:center;gap:12px;margin:18px 0 12px">
      <h3>领料计划列表</h3>${entryForms.button('mp_refresh','刷新','Refresh')}</div>
      <div id="mp_rows" style="overflow:auto"></div></section></div>`;
  // 锁定已提交的输入区，计划列表仍可查单和转领料。
  const tools = entryForms.toolbar(bar,$('mp_fields'),{prefix:'mp',title:'材料领用计划',query:'q_plan',
    saveLabel:'生成领料计划',showNumber:true});
  tools.bindWarehouses('b_wid');
  const loadMplList=materialPlanList(grid,$('mp_refresh'),null,tools);
  let problem;
  $('mp_save').onclick = () => tools.run(async () => {
    problem?.close();
    try {
      const body={mdate:$('b_date').value, wid:Number($('b_wid').value), pid:Number($('mp_pid').value),
        qty:pageDecimal('mp_qty'), memo:$('mp_memo').value};
      if (!body.mdate || !body.wid || !body.pid || body.qty<=0) throw new Error('请核对日期、仓库、成品和生产数量');
      const result=await tools.postPlan(body);
      entryForms.documentChanged('/api/matplan/',result.num,'create');
      if (!tools.active()) return;
      tools.setDocument(result.num,'已保存',[]);
      entryForms.success((result.replayed?'已核实原计划 ':'已生成 ') + result.num + '，材料 ' + result.materials + ' 种');
      await loadMplList();
    } catch (e) {
      if (e.uncertain) {
        entryForms.documentChanged('/api/matplan/','','refresh');
        if (tools.active()) loadMplList();
        throw e;
      }
      if (tools.active()) problem=ElementPlus.ElMessage.error(e.message);
    }
  });
  await loadMplList();
}

// 开单和查询共用同一套列表、权限、弹窗与在途操作。刷新列表不能重置开单回执。
function materialPlanList(grid,refresh,search,tools) {
  const cfg=BQ_CFG.q_plan, area=tools ? $('mp_rows') : grid;
  const history=tools && $('mp_history'), fields=tools && $('mp_fields');
  let request, dialog, confirming=false, writing=false, loading=false, unconfirmed='';
  function clearDialog() {
    if (dialog) {
      dialog=null;
      dlgClose();
      $('dlg').replaceChildren();
    }
    if (confirming) {
      confirming=false;
      ElementPlus.ElMessageBox.close();
    }
  }
  async function load() {
    if (!refresh.isConnected) return;
    const current=request={};
    clearDialog();
    if (tools) {
      tools.setEntryAccess(false,false);
      history.hidden=false;
      area.innerHTML='<div id="mpl_list"></div>';
    } else {
      status('');
      $('bq_export')?.remove();
    }
    const list=tools ? $('mpl_list') : area;
    list.textContent=unconfirmed || (writing?'正在提交…':'正在查询…');
    if (writing || unconfirmed) return;
    const kw=search?.value.trim() || '';
    const params=tools?'workspace=entry':'workspace=query&kw='+encodeURIComponent(kw);
    loading=true;
    try {
      const data=await api(cfg.api+'?review=1&'+params);
      if (!refresh.isConnected || request!==current) return;
      if (!Array.isArray(data?.rows) || typeof data.can_read!=='boolean' || (!tools && !data.can_read)) {
        throw new Error('计划权限未确认，请刷新后核对。');
      }
      if (tools) {
        fields.style.display=data.can_create===true?'grid':'none';
        tools.setEntryAccess(data.can_create===true,data.can_read);
        if (!data.can_read) {
          area.replaceChildren();
          history.hidden=true;
          return;
        }
      } else if (data.can_export===true) {
        refresh.insertAdjacentHTML('afterend',entryForms.button('bq_export','导出全部计划报表','Download'));
        financeExport($('bq_export'),'matplan',()=>({}),'材料领用计划报表');
      }
      const rows=kw ? data.rows.filter(r=>cfg.cols.some(([key])=>String(r[key]??'').includes(kw))) : data.rows;
      render(list,rows,tools && data.can_convert===true);
      if (search) status(cfg.title+': '+rows.length+' 张');
    } catch(e) {
      if (refresh.isConnected && request===current) {
        if (fields) fields.style.display='none';
        list.textContent=e.message;
      }
    } finally { if (current===request) loading=false; }
  }
  function render(list,rows,convert) {
    const columns=cfg.cols.map(([,label])=>`<th>${esc(label)}</th>`).join('');
    const byNumber=new Map(rows.map(row=>[row.num,row]));
    const lines=rows.map(row=>{
      const num=esc(row.num);
      const cells=cfg.cols.map(([key])=>{
        if (key==='plan_qty') return `<td style="text-align:right">${jxcUI.num(row[key])}</td>`;
        return `<td>${esc(jxcUI.cell(key==='pname' ? row.pname || row.pid : row[key]))}</td>`;
      }).join('');
      return `<tr><td style="white-space:nowrap">
        <button class="btn" data-view="${num}">${tools?'明细':'查看'}</button>
        ${convert && row.status==='待领料'?`<button class="btn green" data-to="${num}">转领料</button>`:''}
        ${row.expected?`<button class="btn red" data-del="${num}">${entryForms.icon('Delete')} 删除</button>`:''}
        </td>${cells}</tr>`;
    });
    list.innerHTML=`<table><tr><th>操作</th>${columns}</tr>${lines.join('')}</table>`+
      (rows.length?'':'<div style="padding:10px;color:#888">无单据</div>');
    for (const button of list.querySelectorAll('button')) {
      button.onclick=()=>{
        if (writing || confirming || !button.isConnected) return;
        clearDialog();
        const current=dialog={};
        const active=()=>button.isConnected && dialog===current;
        if (button.dataset.view) return showMaterialPlan(button,active,change);
        if (button.dataset.to) return convertMaterialPlan(button,active,change,load);
        return remove(byNumber.get(button.dataset.del),active);
      };
    }
  }
  async function remove(row,active) {
    const message=`删除计划 ${row.num}？${row.pname || row.pid} × ${jxcUI.num(row.plan_qty)}，${row.warehouse}。不影响库存和账款。`;
    confirming=true;
    try {
      await ElementPlus.ElMessageBox.confirm(message,'删除计划',{type:'warning',confirmButtonText:'确认删除',cancelButtonText:'取消'});
    } catch { return; }
    finally { if (active()) confirming=false; }
    await change(row.num,'删除',active,()=>api(cfg.detail+encodeURIComponent(row.num),'DELETE',null,row.expected));
  }
  async function change(num,action,active,send,issueButton) {
    if (writing || !active()) return;
    writing=refresh.disabled=true;
    try {
      const result=await send();
      if (issueButton && result===undefined) {
        if (active()) return; // 取消相似领料确认，保留本次填写。
      } else {
        const valid=issueButton ? result?.plan_num===num && result.request_id===issueButton.issueId &&
          /^SCL\d{11,}$/.test(result.num) && ['待审核','已审核'].includes(result.audit) &&
          Number.isSafeInteger(result.materials) && result.materials>0 : result?.ok===1;
        if (!valid) throw Object.assign(new Error(),{uncertain:true});
        if (active() && window.frameElement?.style.display!=='none') {
          if (issueButton) alert(`领料单 ${result.num} `+(result.audit==='已审核'?'已审核':'待审核，审核后扣减原料库存'));
          else entryForms.success('已'+action+' '+num);
        }
      }
    } catch(e) {
      if (e.uncertain) unconfirmed=action+'结果未确认，请刷新后核对原计划。';
      else if (active()) ElementPlus.ElMessage.error(e.message);
    } finally { writing=refresh.disabled=false; }
    entryForms.documentChanged(cfg.detail,num,'refresh');
    await load();
  }
  refresh.onclick=()=>{ unconfirmed=''; return load(); };
  if (search) {
    search.oninput=load;
    grid.refreshQuery=()=>{ if (!loading && !writing && !unconfirmed) return load(); };
  }
  grid.onDocumentChange=path=>{ if (path===cfg.detail) load(); };
  document.addEventListener('jxc-pane-show',load);
  window.addEventListener('jxc-nav',()=>{
    document.removeEventListener('jxc-pane-show',load);
    clearDialog();
  },{once:true});
  return load;
}
async function showMaterialPlan(button,active,change) {
  const num=button.dataset.view;
  const url = '/api/matplan/' + encodeURIComponent(num);
  try {
    const d = await api(url);
    if (!active()) return;
    if (d?.head?.num!==num) throw new Error('计划单号不符，请重新查询。');
    const fmt = jxcUI.num;
    const stock=d.items.some(it=>it.stock_qty!=null);
    const snapshot=it=>!stock?[]:it.stock_qty==null?[null,null]:[it.stock_qty,Math.max(0,jxcAmount.moneySum(it.qty,-it.stock_qty))];
    const lines = d.items.map(it => `<tr><td>${esc(it.pname)} ${esc(it.unit || '')}</td>
      ${[it.qty,...snapshot(it),it.issued,it.returned,it.net,it.expected,it.variance].map(n=>`<td style="text-align:right">${n==null?'-':fmt(n)}</td>`).join('')}
      <td style="text-align:right">${jxcUI.money(it.amount)}</td></tr>`).join('');
    const docs = d.documents.map(doc=>`<tr><td>${esc(doc.kind)}</td><td>${esc(doc.num)}</td><td>${esc(doc.audit)}</td></tr>`).join('');
    dlgOpen(`<div style="max-width:85vw;overflow:auto">
      <h3>领料计划 ${esc(d.head.num)}</h3>
      <p style="margin:12px 0">${esc(d.head.status)} · 成品入库 ${fmt(d.received)} / ${fmt(d.head.plan_qty)} · 净领料估算金额 ¥${jxcUI.money(jxcAmount.sumText(d.items.map(it => it.amount)))}</p>
      <table style="white-space:nowrap"><tr><th>材料</th><th>计划用量</th>${stock?'<th>建单库存</th><th>建单缺口</th>':''}<th>已领</th><th>已退</th><th>净领</th><th>理论用量</th><th>差异</th><th>估算金额</th></tr>${lines}</table>
      <p style="margin:12px 0 16px;color:#526275">理论用量按已入库数量折算。差异为净领减理论用量，金额按领料均价估算。</p>
      ${docs ? `<table><tr><th>关联业务</th><th>单号</th><th>状态</th></tr>${docs}</table>` : '<p>暂无可见的关联单据</p>'}
      <div class="dlgbtns">${d.can_link===true ? '<input id="mp_issue" placeholder="已审核的生产领料单号"><button class="btn" id="mp_link">关联已有领料</button>' : ''}
      <button class="btn gray" id="mp_close">关闭</button></div></div>`);
    $('mp_close').onclick=()=>{ dlgClose(); $('dlg').replaceChildren(); };
    if ($('mp_link')) $('mp_link').onclick = async function() {
      if (this.disabled || !active() || !this.isConnected) return;
      const issue = $('mp_issue').value.trim();
      if (!issue) return $('mp_issue').focus();
      if (!confirm(`将领料单 ${issue} 关联到计划 ${d.head.num}？仅补关联，不再扣减库存。`)) return;
      this.disabled=$('mp_issue').disabled=$('mp_close').disabled=true;
      await change(num,'关联',active,()=>api(url+'/link','POST',{issue_num:issue}));
    };
  } catch(e) { if (active()) ElementPlus.ElMessage.error(e.message); }
}
async function submitIssue(path, body, button, active=()=>button.isConnected) {
  const payload = JSON.stringify(body);
  if (button.issuePayload !== payload) {
    button.issuePayload = payload;
    button.issueId = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8,'0')).join('');
  }
  body.request_id = button.issueId;
  try {
    return await api(path, 'POST', body);
  } catch (e) {
    if (!e.duplicate) throw e;
    if (!active() || !confirm(e.message + '\n\n确定另开一张领料单吗？')) return;
    return api(path, 'POST', {...body, duplicate_confirmation:e.duplicate});
  }
}
async function convertMaterialPlan(b,active,change,reload) {
  try {
    const rule = (await apiGet('/api/production_permissions')).prod_out;
    if (!active()) return;
    if (!rule.create) return reload();
    const depts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
    if (!active()) return;
    dlgOpen(`<h3>转生产领料 · ${esc(b.dataset.to)}</h3><div class="frm">
      <label>领料日期</label><input type="date" id="mp_day" value="${esc($('b_date').value)}">
      <label>领料部门</label><select id="mp_dept"><option value="">请选择部门</option>${depts.map(d=>`<option value="${d.id}">${esc(d.name)}</option>`).join('')}</select>
      <label>领料人</label><input id="mp_receiver"></div>
      <div class="dlgbtns"><button class="btn gray" id="mp_cancel">取消</button><button class="btn green" id="mp_convert">生成待审核领料单</button></div>`);
    $('mp_cancel').onclick=()=>{ dlgClose(); $('dlg').replaceChildren(); };
    $('mp_convert').onclick = async function() {
      if (this.disabled || !active() || !this.isConnected) return;
      const dept = $('mp_dept').value, receiver = $('mp_receiver').value.trim(), mdate = $('mp_day').value;
      if (!dept || !receiver || !mdate) return alert('请填写日期、领料部门和领料人');
      const current=()=>active() && this.isConnected;
      const fields=$('dlg').querySelectorAll('input,select,button');
      fields.forEach(field=>{field.disabled=true;});
      try {
        const send=()=>submitIssue('/api/matplan/toling',{num:b.dataset.to,mdate,dept,receiver},this,
          ()=>current() && window.frameElement?.style.display!=='none');
        await change(b.dataset.to,'转领料',current,send,this);
      } finally { if (current()) fields.forEach(field=>{field.disabled=false;}); }
    };
  } catch(e) { if (active()) ElementPlus.ElMessage.error(e.message); }
}

/* ==== /static/newpages4.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次3: 财务管理补全 ================= */

/* ---- 往来账务(供应商/客户) ---- */
const FLOW_CFG = {
  supplier: ['供应商往来账务', '供应商'],
  customer: ['客户往来账务', '客户']
};
async function financeFlowPage(kind, bar, grid) {
  const info = FLOW_CFG[kind];
  const src = kind === 'supplier' ? 'suppliers' : 'customers';
  const rows0 = await api('/api/' + src);
  const opts = rows0.map(function(s){ return '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>' +
    ' <select id="fw_partner"><option value="">全部' + info[1] + '</option>' + opts + '</select>' +
    ' <button class="btn" id="fw_q">查询</button>' +
    ' <button class="btn" onclick="nav(\'' + kind + '_flow\')">刷新</button>';
  $('fw_q').onclick = loadFW;
  $('fw_partner').onchange = loadFW;
  grid.innerHTML = '<div style="padding:10px;color:#888">选择' + info[1] + '后查询(全部则显示所有)</div>';
  function loadFW() {
    const partner = $('fw_partner').value;
    api('/api/finance/flow?kind=' + kind + '&partner=' + encodeURIComponent(partner)).then(function(r) {
      let h = '<table><tr><th>日期</th><th>单号</th><th>类型</th><th>' + info[1] + '</th><th>借方(增加)</th><th>贷方(减少)</th><th>余额</th><th>操作员</th></tr>';
      r.rows.forEach(function(x) {
        h += '<tr><td>' + esc(x.mdate) + '</td><td>' + esc(x.num) + '</td><td>' + esc(x.billtype) + '</td><td>' + esc(x.partner) + '</td>' +
          '<td style="text-align:right">' + (x.debit ? jxcUI.money(x.debit) : '') + '</td>' +
          '<td style="text-align:right">' + (x.credit ? jxcUI.money(x.credit) : '') + '</td>' +
          '<td style="text-align:right;font-weight:bold">' + jxcUI.money(x.balance) + '</td><td>' + esc(x.operator) + '</td></tr>';
      });
      grid.innerHTML = h + '</table>' + (r.rows.length ? '' : '<div style="padding:10px;color:#888">无往来记录</div>');
      status('最终余额: ' + jxcUI.money(r.final_balance));
    }).catch(function(e) { alert(e.message); });
  }
}

/* ---- 汇总/余额表(供应商应付/客户应收) ---- */
async function financeSummaryPage(kind, title, bar, grid) {
  const info = kind === 'supplier' ? ['供应商', '应付'] : ['客户', '应收'];
  bar.innerHTML = '<b style="color:#2b528c">' + title + '</b>' +
    ' <button class="btn" onclick="nav(\'' + kind + (title.indexOf('汇总') >= 0 ? '_sum' : '_bal') + '\')">刷新</button>';
  const rows = await api('/api/finance/summary?kind=' + kind);
  let h = '<table><tr><th>' + info[0] + '</th><th>' + info[1] + '发生额</th><th>已收/付款</th><th>余额(' + info[1] + '欠款为正)</th></tr>';
  const tb = jxcAmount.sumText(rows.map(r => r.balance));
  rows.forEach(function(r) {
    h += '<tr><td>' + esc(r.partner) + '</td><td style="text-align:right">' + jxcUI.money(r.total_bills) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.paid) + '</td>' +
      '<td style="text-align:right;font-weight:bold;color:' + (r.balance > 0 ? '#c0392b' : '#27863f') + '">' + jxcUI.money(r.balance) + '</td></tr>';
  });
  grid.innerHTML = h + '</table>';
  status(info[0] + '余额合计: ' + jxcUI.money(tb));
  grid.querySelector('table');
}

/* ---- 发票管理 ---- */
async function invoicePage(itype, title, bar, grid) {
  const today = jxcUI.today();
  const partnerLbl = itype === '客户发票' ? '客户' : '供应商';
  const src = itype === '客户发票' ? 'customers' : 'suppliers';
  const query = itype === '客户发票' ? 'q_c_inv' : 'q_s_inv';
  const canRead = navGuard(query,true);
  const tools = entryForms.toolbar(bar,grid,{prefix:'iv',title,query,funds:true});
  const rows0 = await api('/api/' + src + '?for_bill=1');
  if (!tools.active()) return;
  grid.innerHTML = '<div style="padding:10px;max-width:640px"><div class="frm">' +
    '<label>日期</label><input id="iv_date" type="date" value="' + today + '">' +
    '<label>' + partnerLbl + '</label><select id="iv_partner"><option value="">请选择</option>' + rows0.map(function(s){ return '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>'; }).join('') + '</select>' +
    '<label>发票金额</label><input id="iv_amount" type="number" step="any">' +
    '<label>关联单号</label><input id="iv_billnum" placeholder="可空">' +
    '<label>发票号码</label><input id="iv_invoicenum" placeholder="可空">' +
    '<label>备注</label><input id="iv_memo"></div>' +
    (canRead ? '<div style="margin-top:16px"><b style="color:#2b528c">' + title + '列表</b></div><div id="iv_list"></div>' : '') + '</div>';
  $('iv_save').onclick = () => tools.run(async () => {
    const r = await entryForms.postInvoice({mdate:$('iv_date').value,itype,partner:$('iv_partner').value,
      amount: pageDecimal('iv_amount'), billnum: $('iv_billnum').value,
      invoicenum: $('iv_invoicenum').value, memo: $('iv_memo').value },canRead);
    if (!tools.active()) return;
    for (const key of ['amount','billnum','invoicenum','memo']) $('iv_'+key).value='';
    entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
    await loadInvList();
  });
  let sequence=0;
  loadInvList();
  function loadInvList() {
    if (!canRead) return;
    const ticket=++sequence;
    return api('/api/invoices?itype=' + encodeURIComponent(itype)).then(function(rows) {
      const el = $('iv_list');
      if (!tools.active() || ticket!==sequence || !el) return;
      let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>' + partnerLbl + '</th><th>金额</th><th>关联单号</th><th>发票号码</th><th>备注</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
          '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.partner) + '</td>' +
          '<td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td>' + esc(r.billnum) + '</td><td>' + esc(r.invoicenum) + '</td><td>' + esc(r.memo) + '</td></tr>';
      });
      el.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无发票记录</div>');
      el.querySelectorAll('button[data-del]').forEach(function(b) {
        b.onclick = () => tools.run(async () => {
          if (!confirm('删除发票 ' + b.dataset.del + ' ?')) return;
          await api('/api/invoices/' + encodeURIComponent(b.dataset.del), 'DELETE');
          await loadInvList();
        });
      });
    }).catch(e=>{
      if (tools.active() && ticket===sequence) $('iv_list').textContent='加载发票失败：'+e.message;
    });
  }
}

/* ---- 收入/支出管理 ---- */
const IE_CFG = {
  income: ['收入管理', '收入'],
  expense: ['支出管理', '支出']
};
async function _legacy_iePage(kind, bar, grid) {
  const info = IE_CFG[kind];
  const today = jxcUI.today();
  const accounts = await api('/api/bank/accounts');
  const acctOpts = accounts.filter(a=>!a.stop).map(function(a){ return '<option value="' + esc(a.name) + '">' + esc(a.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b> <button class="btn" onclick="nav(\'' + kind + '\')">刷新</button>';
  grid.innerHTML = '<div style="padding:10px;max-width:640px"><div class="frm">' +
    '<label>日期</label><input id="ie_date" type="date" value="' + today + '">' +
    '<label>类别</label><input id="ie_cat" placeholder="' + (kind === 'income' ? '如: 运费收入/利息' : '如: 房租/水电/工资') + '">' +
    '<label>金额</label><input id="ie_amount" type="number" step="any" value="0">' +
    '<label>账户</label><select id="ie_account">' + acctOpts + '</select>' +
    '<label>方式</label><select id="ie_way"><option>现金</option><option>银行转账</option><option>微信</option><option>支付宝</option></select>' +
    '<label>备注</label><input id="ie_memo"></div>' +
    '<div style="font-size:12px;color:#888;margin:6px 0">选了账户会自动记一笔银行流水并更新账户余额</div>' +
    '<div class="dlgbtns"><button class="btn green" id="ie_save">登记' + info[1] + '</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">' + info[1] + '记录</b></div><div id="ie_list"></div></div>';
  $('ie_save').onclick = async function() {
    if (this.disabled) return;
    this.disabled = true;
    try {
      const r = await entryForms.postFunds('/api/income_expense', { mdate: $('ie_date').value, ietype: info[1],
        category: $('ie_cat').value, account: $('ie_account').value,
        amount: pageDecimal('ie_amount'), way: $('ie_way').value, memo: $('ie_memo').value });
      if (!this.isConnected) return;
      entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
      nav(kind);
    } catch (e) {
      this.disabled = !!e.uncertain;
      alert(e.message);
    }
  };
  loadIeList();
  function loadIeList() {
    api('/api/income_expense?ietype=' + encodeURIComponent(info[1])).then(function(rows) {
      const el = $('ie_list');
      if (!el) return;
      let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>类别</th><th>金额</th><th>账户</th><th>方式</th><th>备注</th></tr>';
      const t = jxcAmount.sumText(rows.map(r => r.amount));
      rows.forEach(function(r) {
        h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
          '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.category) + '</td>' +
          '<td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td>' + esc(r.account) + '</td><td>' + esc(r.way) + '</td><td>' + esc(r.memo) + '</td></tr>';
      });
      el.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无记录</div>');
      status(info[1] + '合计: ' + jxcUI.money(t));
      el.querySelectorAll('button[data-del]').forEach(function(b) {
        b.onclick = function() {
          if (!confirm('删除记录 ' + b.dataset.del + ' ?\n账户余额将自动回冲!')) return;
          api('/api/income_expense/' + b.dataset.del, 'DELETE').then(function(){ loadIeList(); }).catch(function(e){ alert(e.message); });
        };
      });
    });
  }
}

/* ---- 预付/预收查询 ---- */
async function prepaidPage(kind, bar, grid) {
  const info = kind === 'supplier' ? ['供应商预付款', '应付'] : ['客户预收款', '应收'];
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '查询</b>' +
    ' <span style="font-size:12px;color:#888">余额为负数 = 我方已多付/多收(预付/预收)</span>' +
    ' <button class="btn" onclick="nav(\'' + kind + '_prepaid\')">刷新</button>';
  const rows = await api('/api/finance/summary?kind=' + kind);
  const pre = rows.filter(function(r){ return r.balance < 0; });
  let h = '<table><tr><th>' + (kind === 'supplier' ? '供应商' : '客户') + '</th><th>发生额</th><th>已收/付</th><th>余额</th><th>预付/预收金额</th></tr>';
  pre.forEach(function(r) {
    h += '<tr><td>' + esc(r.partner) + '</td><td style="text-align:right">' + jxcUI.money(r.total_bills) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.paid) + '</td><td style="text-align:right">' + jxcUI.money(r.balance) + '</td>' +
      '<td style="text-align:right;font-weight:bold;color:#27863f">' + jxcUI.money(-r.balance) + '</td></tr>';
  });
  grid.innerHTML = h + '</table>' + (pre.length ? '' : '<div style="padding:10px;color:#888">当前无预付/预收</div>');
  status('预付/预收 ' + info[0] + '数: ' + pre.length);
}

/* ==== /static/newpages5.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次4: 统计报表补全 + 老板看板 ================= */
const REP2_LIST = {
  r2_purchase_order: ['purchase_order', '采购订单报表'],
  r2_purchase_in: ['purchase_in', '采购入库报表'],
  r2_sale_quote: ['sale_quote', '销售报价报表'],
  r2_sale_order: ['sale_order', '销售订单报表'],
  r2_production_in: ['production_in', '生产入库报表'],
  r2_production_out: ['production_out', '生产领料报表'],
  r2_misc_in: ['misc_in', '其它入库报表'],
  r2_misc_out: ['misc_out', '其它出库报表'],
  r2_baoyi: ['baoyi', '报溢报表'],
  r2_baosun: ['baosun', '报损报表'],
  r2_wailiao: ['wailiao', '委外加工领料报表'],
  r2_watui: ['watui', '委外加工退料报表'],
  r2_wairu: ['wairu', '委外加工入库报表'],
  r2_diaobo: ['diaobo', '调拨报表'],
  r2_pandian: ['pandian', '盘点报表'],
  r2_sale_out: ['sale_out', '销售出库分析'],
  r2_inout_summary: ['inout_summary', '出入库汇总'],
  r2_shoufacun: ['shoufacun', '收发存报表'],
  r2_jingying: ['jingying', '经营分析'],
  r2_matplan: ['matplan', '材料领用计划报表']
};
function reportSourceAllowed(page, perms) {
  const name = page.slice(3);
  const query = {
    sale_quote:'q_xs_quote', sale_order:'q_xs_order', sale_out:'q_xs_out',
    purchase_order:'q_cg_order', purchase_in:'q_cg_in', production_in:'q_prod_in', production_out:'q_prod_out',
    misc_in:'q_qt_in', misc_out:'q_qt_out', wailiao:'q_ww_ling', watui:'q_ww_tui', wairu:'q_ww_in', matplan:'q_plan'
  }[name];
  const module = name.startsWith('sale_') ? 'sale' : name.startsWith('purchase_') ? 'purchase' : 'stock';
  return name==='jingying' || (perms[module]!==false && (!query || perms['menu:'+query]!==false));
}
async function rep2Page(kind, bar, grid) {
  const info = REP2_LIST[kind];
  const apiKind = info[0];
  const today = jxcUI.today();
  const monthStart = today.slice(0, 8) + '01';
  bar.innerHTML = '<b style="color:#2b528c">' + info[1] + '</b>' +
    ' <button class="btn" id="r2_p">打印</button>' +
    ' <button class="btn gray" id="r2_e">导出</button>' +
    ' <button class="btn gray" id="r2_c">关闭</button>' +
    ' <label style="font-size:13px;margin-left:6px">从</label><input id="r_d1" type="date" value="' + monthStart + '">' +
    ' <label style="font-size:13px">至</label><input id="r_d2" type="date" value="' + today + '">' +
    ' <button class="btn" id="r2_q">查询(Q)</button>' +
    ' <label style="font-size:13px"><input type="checkbox" id="r2_filter"> 筛选</label>';
  $('r2_q').onclick = loadR2;
  $('r2_p').onclick = function(){ window.print(); };
  $('r2_c').onclick = function(){ nav('reports'); };
  $('r2_e').onclick = function() {
    window.open('/api/export/' + apiKind + '?token=' + encodeURIComponent(TOKEN) +
      '&d1=' + $('r_d1').value + '&d2=' + $('r_d2').value, '_blank');
  };
  await loadR2();
  async function loadR2() {
    const r = await api('/api/report2/' + apiKind + '?d1=' + $('r_d1').value + '&d2=' + $('r_d2').value);
    let h = '<table><tr>' + r.cols.map(function(c2){ return '<th>' + c2 + '</th>'; }).join('') + '</tr>';
    r.rows.forEach(function(row) {
      h += '<tr>' + r.cols.map(function(c2) {
        return '<td>' + esc(jxcUI.cell(row[c2] ?? '')) + '</td>';
      }).join('') + '</tr>';
    });
    const numCols = r.cols.filter(c => /金额|已付|已收|优惠|数量/.test(c));
    if (numCols.length) {
      const totals = numCols.map(c => {
        const sum = jxcAmount.sumText(r.rows.map(row => row[c]));
        return esc(c) + ' ' + (/数量/.test(c) ? jxcUI.num(sum) : jxcUI.money(sum));
      });
      grid.innerHTML = h + '</table><div style="text-align:right;padding:6px;font-weight:bold;color:#c0392b">' +
        '合计: ' + totals.join(' | ') + '</div>';
      status(r.title + ': ' + r.rows.length + ' 行');
      return;
    }
    grid.innerHTML = h + '</table>';
    status(r.title + ': ' + r.rows.length + ' 行');
  }
}

/* ---- 老板看板 ---- */
async function dashboardPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">老板看板</b> <button class="btn" onclick="nav(\'dashboard\')">刷新</button>';
  const d = await api('/api/dashboard');
  const cards = [
    ['今日销售额', d.today_sale, '#27863f'], ['今日单据数', d.today_bills, '#3a6ea5'],
    ['本月销售额', d.month_sale, '#2b528c'], ['本月毛利', d.month_profit, '#27863f'],
    ['应收账款合计', d.receivable, '#c0392b'], ['应付账款合计', d.payable, '#e67e22'],
    ['库存金额', d.stock_value, '#8e44ad'], ['现金/银行合计', d.cash_total, '#16a085']
  ];
  let h = '<div style="padding:14px;display:grid;grid-template-columns:repeat(4,1fr);gap:12px">';
  cards.forEach(function(cd) {
    h += '<div style="background:' + cd[2] + ';color:#fff;border-radius:6px;padding:16px;text-align:center">' +
      '<div style="font-size:12px;opacity:.85">' + cd[0] + '</div>' +
      '<div style="font-size:22px;font-weight:bold;margin-top:6px">' + (typeof cd[1] === 'number' ? jxcUI.money(cd[1]) : cd[1]) + '</div></div>';
  });
  h += '</div>';
  h += '<div style="display:flex;gap:14px;padding:0 14px 14px">';
  h += '<div style="flex:1"><b style="color:#2b528c">低库存预警(<=5)</b><table><tr><th>编码</th><th>商品</th><th>库存</th></tr>';
  d.low_stock.forEach(function(r) {
    h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td style="text-align:right;color:' + (r.qty <= 0 ? '#c0392b;font-weight:bold' : '#e67e22') + '">' + jxcUI.num(r.qty) + '</td></tr>';
  });
  h += '</table>' + (d.low_stock.length ? '' : '<div style="padding:8px;color:#27863f">库存充足</div>') + '</div>';
  h += '<div style="flex:1"><b style="color:#2b528c">最近销售单据</b><table><tr><th>单号</th><th>日期</th><th>客户</th><th>金额</th></tr>';
  d.recent_bills.forEach(function(r) {
    h += '<tr><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.customer) + '</td><td style="text-align:right">' + jxcUI.money(r.total) + '</td></tr>';
  });
  h += '</table></div></div>';
  grid.innerHTML = h;
  status('数据更新于 ' + new Date().toLocaleString());
}

/* ==== /static/newpages6.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次5: 系统管理补全 ================= */

/* ---- 部门人员设置 ---- */
async function deptPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">部门人员设置</b> <button class="btn" onclick="nav(\'dept\')">刷新</button>';
  const depts = await api('/api/departments');
  const staff = await api('/api/staff');
  const deptOpts = depts.map(function(d){ return '<option value="' + d.id + '">' + esc(d.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="display:flex;gap:16px;padding:12px;align-items:flex-start">' +
    '<div style="width:220px"><b style="color:#2b528c">部门</b>' +
    '<div style="display:flex;gap:6px;margin:8px 0"><input id="dept_name" placeholder="部门名" style="flex:1"><button class="btn green" id="dept_add">加</button></div>' +
    '<table><tr><th>部门</th><th>操作</th></tr>' +
    depts.map(function(d){ return '<tr><td>' + esc(d.name) + '</td><td><button class="btn" style="padding:1px 6px;font-size:11px" data-dedit="' + d.id + '" data-dname="' + esc(d.name) + '">改</button> <button class="btn red" style="padding:1px 6px;font-size:11px" data-did="' + d.id + '">删</button></td></tr>'; }).join('') +
    '</table></div>' +
    '<div style="flex:1"><b style="color:#2b528c">人员</b>' +
    '<div class="frm" style="grid-template-columns:auto 1fr auto 1fr auto 1fr auto;max-width:760px;margin:8px 0">' +
    '<input id="st_name" placeholder="姓名">' +
    '<select id="st_dept"><option value="0">未分配</option>' + deptOpts + '</select>' +
    '<input id="st_pos" placeholder="职务">' +
    '<input id="st_phone" placeholder="电话">' +
    '<input id="st_sex" placeholder="性别" style="width:60px">' +
    '<input id="st_qq" placeholder="QQ" style="width:80px">' +
    '<input id="st_idcard" placeholder="身份证" style="width:130px">' +
    '<button class="btn green" id="st_add">添加</button></div>' +
    '<table><tr><th>姓名</th><th>部门</th><th>职务</th><th>电话</th><th>性别</th><th>QQ</th><th>身份证</th><th>操作</th></tr>' +
    staff.map(function(s){ return '<tr><td>' + esc(s.name) + '</td><td>' + esc(s.dept || '') + '</td><td>' + esc(s.position) + '</td><td>' + esc(s.phone) + '</td><td>' + esc(s.sex || '') + '</td><td>' + esc(s.qq || '') + '</td><td>' + esc(s.idcard || '') + '</td>' +
      '<td><button class="btn" style="padding:1px 6px;font-size:11px" data-sedit="' + s.id + '">改</button> <button class="btn red" style="padding:1px 6px;font-size:11px" data-sid="' + s.id + '">删</button></td></tr>'; }).join('') +
    '</table></div></div>';
  $('dept_add').onclick = function() {
    if (!$('dept_name').value.trim()) { alert('请输入部门名称'); return; }
    api('/api/departments', 'POST', { name: $('dept_name').value.trim() }).then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
  };
  $('st_add').onclick = function() {
    if (!$('st_name').value.trim()) { alert('请输入人员姓名'); return; }
    api('/api/staff', 'POST', { name: $('st_name').value.trim(), dept_id: parseInt($('st_dept').value || 0),
      position: $('st_pos').value, phone: $('st_phone').value, sex: $('st_sex').value,
      qq: $('st_qq').value, idcard: $('st_idcard').value, inservice: 1 }).then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
  };
  grid.querySelectorAll('button[data-dedit]').forEach(function(b) {
    b.onclick = function() {
      const did = parseInt(b.dataset.dedit);
      const d = depts.find(function(x){ return x.id === did; });
      if (!d) return;
      dlgOpen('<h3>修改部门</h3><div class="frm">' +
        '<label>部门名称</label><input id="de_name" value="' + esc(d.name) + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="de_save">保存</button></div>');
      $('de_save').onclick = function() {
        const name = $('de_name').value.trim();
        if (!name) { alert('请输入部门名称'); return; }
        api('/api/departments/' + did, 'PUT', { name: name }).then(function(){ dlgClose(); nav('dept'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
  grid.querySelectorAll('button[data-sedit]').forEach(function(b) {
    b.onclick = function() {
      const sid = parseInt(b.dataset.sedit);
      const s = staff.find(function(x){ return x.id === sid; });
      if (!s) return;
      const opts = '<option value="0">未分配</option>' + depts.map(function(d){ return '<option value="' + d.id + '"' + (d.id === s.dept_id ? ' selected' : '') + '>' + esc(d.name) + '</option>'; }).join('');
      dlgOpen('<h3>修改人员</h3><div class="frm">' +
        '<label>姓名</label><input id="se_name" value="' + esc(s.name) + '">' +
        '<label>部门</label><select id="se_dept">' + opts + '</select>' +
        '<label>职务</label><input id="se_pos" value="' + esc(s.position || '') + '">' +
        '<label>电话</label><input id="se_phone" value="' + esc(s.phone || '') + '">' +
        '<label>性别</label><input id="se_sex" value="' + esc(s.sex || '') + '">' +
        '<label>QQ</label><input id="se_qq" value="' + esc(s.qq || '') + '">' +
        '<label>身份证</label><input id="se_idcard" value="' + esc(s.idcard || '') + '">' +
        '<label>状态</label><select id="se_stop"><option value="0"' + (s.stop ? '' : ' selected') + '>正常</option><option value="1"' + (s.stop ? ' selected' : '') + '>停用</option></select></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="se_save">保存</button></div>');
      $('se_save').onclick = function() {
        const name = $('se_name').value.trim();
        if (!name) { alert('请输入人员姓名'); return; }
        const body = { name: name, dept_id: parseInt($('se_dept').value || 0), position: $('se_pos').value, phone: $('se_phone').value,
          sex: $('se_sex').value, qq: $('se_qq').value, idcard: $('se_idcard').value, stop: parseInt($('se_stop').value),
          born: s.born || '', email: s.email || '', addr: s.addr || '', ticheng: s.ticheng || 0, inservice: s.inservice ? 1 : 0 };
        api('/api/staff/' + sid, 'PUT', body).then(function(){ dlgClose(); nav('dept'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
  grid.querySelectorAll('button[data-did]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该部门?')) return;
      api('/api/departments/' + b.dataset.did, 'DELETE').then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
    };
  });
  grid.querySelectorAll('button[data-sid]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该人员?')) return;
      api('/api/staff/' + b.dataset.sid, 'DELETE').then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 综合信息设置 / 个性化设置 / 快递设置 (键值设置) ---- */
const SYS_CFG_PAGES = {
  general: ['综合信息设置', [
    ['sys_bill_prefix_sale', '销售单号前缀'], ['sys_bill_prefix_purchase', '采购单号前缀'],
    ['sys_print_copies', '打印份数'], ['sys_bill_rows', '单据默认行数'],
    ['sys_auto_pym', '自动拼音码(1开/0关)'], ['sys_warn_days', '库存预警天数']
  ]],
  personal: ['个性化设置', [
    ['ui_theme', '主题色(蓝/绿/紫)'], ['ui_default_wid', '默认仓库ID']
  ]],
  express: ['快递设置', [
    ['express_list', '快递公司(逗号分隔)']
  ]]
};

async function personalCfgPage(bar, grid) {
  const cur = await api('/api/sysconfig');
  var tabs = [];
  try { tabs = JSON.parse(cur.ui_home_tabs || '[]'); } catch (e) { tabs = []; }
  if (!Array.isArray(tabs)) tabs = [];
  const seen = {};
  const pages = [];
  document.querySelectorAll('#menu .item[data-pg], #menubar .item[data-pg]').forEach(function(el) {
    const pg = el.dataset.pg;
    if (pg && !seen[pg]) { seen[pg] = 1; pages.push([pg, el.textContent.trim()]); }
  });
  bar.innerHTML = '<b style="color:#2b528c">个性化设置</b>';
  var h = '<div style="padding:16px;max-width:850px">' +
    '<div class="frm" style="grid-template-columns:130px 220px;gap:8px 12px;margin-bottom:14px">' +
    '<label>主题色(蓝/绿/紫)</label><input id="pc_theme" value="' + esc(cur.ui_theme || '') + '">' +
    '<label>默认仓库ID</label><input id="pc_wid" value="' + esc(cur.ui_default_wid || '') + '">' +
    '</div>' +
    '<div style="font-size:14px;font-weight:bold;margin-bottom:6px">登录后默认打开的标签页</div>' +
    '<div style="font-size:12px;color:#888;margin-bottom:10px">勾选多个页面，登录后自动打开这些标签；不勾选则默认打开产品资料。</div>' +
    '<div id="pc_tabs" style="max-height:360px;overflow:auto;border:1px solid #dce3ec;border-radius:6px;padding:8px;display:grid;grid-template-columns:repeat(3,1fr);gap:6px 12px">';
  pages.forEach(function(p) {
    h += '<label style="font-size:13px;white-space:nowrap"><input type="checkbox" class="pc-tab" value="' + esc(p[0]) + '"' + (tabs.indexOf(p[0]) >= 0 ? ' checked' : '') + '> ' + esc(p[1]) + '</label>';
  });
  h += '</div><div class="dlgbtns" style="margin-top:14px"><button class="btn" id="pc_all">全选</button><button class="btn gray" id="pc_none">清空</button><button class="btn green" id="pc_save">保存设置</button></div></div>';
  grid.innerHTML = h;
  $('pc_all').onclick = function(){ document.querySelectorAll('.pc-tab').forEach(function(x){ x.checked = true; }); };
  $('pc_none').onclick = function(){ document.querySelectorAll('.pc-tab').forEach(function(x){ x.checked = false; }); };
  $('pc_save').onclick = function() {
    const selected = [];
    document.querySelectorAll('.pc-tab:checked').forEach(function(x){ selected.push(x.value); });
    api('/api/sysconfig', 'POST', { kv: { ui_theme: $('pc_theme').value, ui_default_wid: $('pc_wid').value, ui_home_tabs: JSON.stringify(selected) } })
      .then(function(){ alert('已保存，下次登录将按设置打开标签页'); })
      .catch(function(e){ alert(e.message); });
  };
  status('个性化设置 — 可配置登录默认标签页');
}

async function syscfgPage(kind, bar, grid) {
  if (kind === 'personal') return personalCfgPage(bar, grid);
  const info = SYS_CFG_PAGES[kind];
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>';
  const cur = await api('/api/sysconfig');
  let h = '<div style="padding:16px;max-width:520px"><div class="frm">';
  info[1].forEach(function(f) {
    h += '<label>' + f[1] + '</label><input id="cfg_' + f[0] + '" value="' + esc(cur[f[0]] || '') + '" placeholder="未设置">';
  });
  h += '</div><div class="dlgbtns"><button class="btn green" id="cfg_save">保存</button></div>';
  if (kind === 'express') {
    h += '<div style="margin-top:14px;font-size:13px;color:#888">示例: 顺丰,中通,圆通,申通,韵达,京东</div>';
  }
  h += '</div>';
  grid.innerHTML = h;
  $('cfg_save').onclick = function() {
    const kv = {};
    info[1].forEach(function(f) { kv[f[0]] = $('cfg_' + f[0]).value; });
    api('/api/sysconfig', 'POST', { kv: kv }).then(function(){ alert('已保存'); }).catch(function(e){ alert(e.message); });
  };
}

/* ---- 数据备份 ---- */
async function backupPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">数据备份</b>' +
    ' <button class="btn green" id="bk_now">立即全库备份</button>' +
    ' <button class="btn" onclick="nav(\'backup\')">刷新</button>' +
    ' <span style="font-size:12px;color:#888">请另存异机备份。网页恢复仅支持可信的 PostgreSQL 全库备份。</span>';
  $('bk_now').onclick = function() {
    if (!confirm('确认立即生成全库备份?')) return;
    api('/api/backup', 'POST').then(function(r) {
      if (r.warning) alert(r.warning);
      alert('全库备份完成!\n文件: ' + r.file + '\n大小: ' + (r.size / 1024).toFixed(0) + ' KB');
      nav('backup');
    }).catch(function(e) { alert(e.message); });
  };
  const cfg = await api('/api/backup/config');
  const rows = await api('/api/backups');
  let h = '<div style="padding:12px;max-width:1100px">' +
    '<div class="frm" style="grid-template-columns:auto 90px auto 90px auto 90px auto;align-items:center;margin-bottom:12px">' +
    '<label>每日备份时间(小时)</label><input id="bk_hour" type="number" min="0" max="23" value="' + cfg.hour + '">' +
    '<label>保留天数</label><input id="bk_days" type="number" min="0" value="' + cfg.keep_days + '">' +
    '<label>最大文件数</label><input id="bk_max" type="number" min="0" value="' + cfg.max_files + '">' +
    '<button class="btn green" id="bk_cfg">保存设置</button></div>' +
    '<div style="margin:8px 0;color:#666;font-size:12px">保留天数=3/7/X，0 表示不按天数清理；最大文件数=3/7/X，0 表示不按数量清理。</div>' +
    '<div style="margin:10px 0;padding:8px;background:#f5f8fc;border:1px solid #dbe6f3;border-radius:4px">' +
    '<input type="file" id="bk_file" accept=".sql.gz"> <button class="btn" id="bk_restore">导入恢复</button>' +
    ' <span style="font-size:12px;color:#888">恢复前暂停业务并备份现库。仅支持相同数据库结构版本。文件须与服务器备份目录中同名的 jxc_full_*.sql.gz 完全一致，异机恢复请先由管理员核验并放入。</span></div>' +
    '<table><tr><th>备份文件</th><th>大小</th><th>时间</th><th>格式</th><th>操作</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + esc(r.name) + '</td><td style="text-align:right">' + (r.size / 1024).toFixed(0) + ' KB</td>' +
      '<td>' + (r.mtime ? new Date(r.mtime * 1000).toLocaleString() : '-') + '</td><td>' + esc(r.format || '') + '</td>' +
      '<td><a class="btn" style="padding:2px 8px;font-size:12px;text-decoration:none" href="/api/backup/' + encodeURIComponent(r.name) + '/download?token=' + encodeURIComponent(TOKEN) + '">下载</a> ' +
      '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.name) + '">删</button></td></tr>';
  });
  h += '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无备份</div>') + '</div>';
  grid.innerHTML = h;
  status('共 ' + rows.length + ' 个备份');
  $('bk_cfg').onclick = function() {
    const hour = parseInt($('bk_hour').value || 0);
    const days = parseInt($('bk_days').value || 0);
    const max = parseInt($('bk_max').value || 0);
    if (hour < 0 || hour > 23) { alert('备份小时必须在 0-23'); return; }
    if (days < 0 || max < 0) { alert('保留天数/文件数不能为负数'); return; }
    api('/api/backup/config', 'POST', { hour: hour, keep_days: days, max_files: max }).then(function() {
      alert('备份设置已保存'); nav('backup');
    }).catch(function(e) { alert(e.message); });
  };
  $('bk_restore').onclick = function() {
    const f = $('bk_file').files[0];
    if (!f) { alert('请选择备份文件'); return; }
    if (!confirm('将用备份文件覆盖当前数据库，确认继续?')) return;
    const fd = new FormData(); fd.append('file', f); fd.append('confirm', 'RESTORE');
    fetch('/api/backup/restore', { method: 'POST', headers: {Authorization: 'Bearer ' + TOKEN}, body: fd })
      .then(function(r) { return r.json().then(function(d) { if (!r.ok) throw new Error(d.detail || '恢复失败'); return d; }); })
      .then(function(d) { alert('恢复完成，请重新登录。\n' + d.file); location.reload(); })
      .catch(function(e) { alert('恢复失败: ' + e.message); });
  };
  grid.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除备份 ' + b.dataset.del + ' ?')) return;
      api('/api/backup/' + encodeURIComponent(b.dataset.del), 'DELETE').then(function(){ nav('backup'); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 系统日志 ---- */
async function syslogPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">系统日志</b>' +
    ' <input id="sl_user" placeholder="操作员(可空)" style="width:140px">' +
    ' <input id="sl_action" placeholder="操作类型(可空)" style="width:140px">' +
    ' <button class="btn" id="sl_q">查询</button>' +
    ' <button class="btn" onclick="nav(\'syslog\')">刷新</button>';
  $('sl_q').onclick = loadSL;
  await loadSL();
  function loadSL() {
    api('/api/syslog?username=' + encodeURIComponent($('sl_user').value.trim()) +
        '&action=' + encodeURIComponent($('sl_action').value.trim())).then(function(rows) {
      let h = '<table><tr><th>时间</th><th>操作员</th><th>操作</th><th>详情</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td>' + esc(r.mdate) + '</td><td>' + esc(r.username) + '</td><td>' + esc(r.action) + '</td><td>' + esc(r.detail) + '</td></tr>';
      });
      grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无日志</div>');
      status('共 ' + rows.length + ' 条(最多显示500)');
    });
  }
}

/* ---- 系统初始化 ---- */
async function initPage(bar, grid) {
  bar.innerHTML = '<b style="color:#c0392b">系统初始化</b> <span style="font-size:12px;color:#c0392b">危险操作! 清空数据前请先备份!</span>';
  grid.innerHTML = '<div style="padding:16px;max-width:560px">' +
    '<div style="padding:12px;background:#fdeaea;border:1px solid #c0392b;border-radius:4px;color:#c0392b;font-size:13px;margin-bottom:12px">' +
    '此操作不可恢复! 执行前强烈建议先到【数据备份】备份一次。</div>' +
    '<div style="font-size:13px;line-height:2">' +
    '<label><input type="checkbox" id="in_bills"> 清空业务单据（购销、订单、报价、生产、库存单据、发票）</label><br>' +
    '<label><input type="checkbox" id="in_stock"> 清空库存及流水</label><br>' +
    '<label><input type="checkbox" id="in_products"> 清空商品资料(含BOM/协议价)</label><br>' +
    '<label><input type="checkbox" id="in_partners"> 清空客户/供应商资料</label></div>' +
    '<div style="margin-top:12px;font-size:13px"><label>输入 <b>RESET</b> 确认: <input id="in_confirm" autocomplete="off" style="width:120px"></label></div>' +
    '<div class="dlgbtns"><button class="btn red" id="in_go" disabled>执行初始化</button></div></div>';
  const fields = ['bills','stock','products','partners'].map(key => [key, $('in_' + key)]);
  const input = $('in_confirm'), button = $('in_go');
  function update() {
    button.disabled = input.disabled || input.value !== 'RESET' || !fields.some(([,box]) => box.checked);
  }
  for (const [,box] of fields) {
    box.checked = false;
    box.onchange = () => { input.value = ''; update(); };
  }
  input.value = '';
  input.oninput = update;
  button.onclick = async function() {
    update();
    if (button.disabled) return;
    const body = {confirm: input.value};
    for (const [key,box] of fields) {
      body['clear_' + key] = Number(box.checked);
      box.disabled = true;
    }
    input.disabled = button.disabled = true;
    try {
      const result = await api('/api/init_data', 'POST', body);
      for (const [,box] of fields) box.checked = false;
      alert('初始化完成, 已清空: ' + result.cleared.join(', '));
    } catch (error) {
      alert(error.message);
    } finally {
      for (const [,box] of fields) box.disabled = false;
      input.disabled = false;
      input.value = '';
      update();
    }
  };
}

/* ---- 数据导入(CSV) ---- */
async function importCatalogFile(kind, file, owner) {
  const bytes = await file.arrayBuffer();
  if (!owner.isConnected) throw new Error('页面已关闭，未导入');
  let text;
  try { text = new TextDecoder('utf-8',{fatal:true}).decode(bytes); }
  catch { throw new Error('文件编码有误，请选择 UTF-8 格式的 CSV 文件'); }
  return api('/api/import/csv', 'POST', {kind,text});
}

async function importPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">数据导入</b> <span style="font-size:12px;color:#888">支持CSV文件(用Excel另存为CSV即可), 首行为表头, 已存在自动跳过</span>';
  grid.innerHTML = '<div style="padding:16px;max-width:640px">' +
    '<div class="frm">' +
    '<label>导入类型</label><select id="im_kind">' +
    (navGuard('products',true) ? '<option value="products">商品资料</option>' : '<option value="" disabled selected>请选择</option>') +
    (navGuard('customers',true) ? '<option value="customers">客户资料</option>' : '') +
    (navGuard('suppliers',true) ? '<option value="suppliers">供应商资料</option>' : '') + '</select>' +
    '<label>CSV文件</label><input type="file" id="im_file" accept=".csv,.txt"></div>' +
    '<div style="margin-top:10px;font-size:13px;color:#2b528c">商品CSV列: 编码,名称,拼音码,分类,规格,单位,进价,售价<br>' +
    '客户/供应商CSV列: 名称,全称,联系人,电话,手机,地址</div>' +
    '<div class="dlgbtns"><button class="btn green" id="im_go">开始导入</button></div>' +
    '<div id="im_result" role="status" style="margin-top:12px"></div></div>';
  const kinds = $('im_kind'), file = $('im_file'), go = $('im_go'), result = $('im_result');
  file.onchange = () => { result.textContent = ''; };
  kinds.onchange = function() {
    file.value = '';
    result.textContent = '';
    go.disabled = !kinds.value;
  };
  kinds.onchange();
  go.onclick = async function() {
    const kind = kinds.value;
    if (!kind || go.disabled) return;
    const f = file.files[0];
    if (!f) { alert('请选择CSV文件'); return; }
    go.disabled = kinds.disabled = file.disabled = true;
    result.style.color = '';
    result.textContent = '正在导入…';
    try {
      const r = await importCatalogFile(kind, f, go);
      result.style.color = 'var(--c-success,#18713b)';
      result.textContent = '导入完成: 新增 ' + r.added + ' 条, 跳过(重复/无效) ' + r.skipped + ' 条';
    } catch (e) {
      result.style.color = 'var(--c-danger,#b42318)';
      result.textContent = '失败: ' + e.message;
    }
    finally { go.disabled = kinds.disabled = file.disabled = false; }
  };
}


/* ---- 客户类别/供应商类别管理 ---- */
const CS_CFG = { customers: ['客户类别设置', '客户'], suppliers: ['供应商类别设置', '供应商'] };
async function csPage(kind, bar, grid) {
  const info = CS_CFG[kind];
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>' +
    ' <input id="cs_name" placeholder="新类别名称">' +
    ' <button class="btn green" id="cs_add">新增类别</button>' +
    ' <button class="btn" onclick="nav(\'' + kind + '_sort\')">刷新</button>';
  $('cs_add').onclick = function() {
    if (!$('cs_name').value.trim()) { alert('请输入类别名称'); return; }
    api('/api/csort/' + kind, 'POST', { name: $('cs_name').value.trim() })
      .then(function(){ nav(kind + '_sort'); }).catch(function(e){ alert(e.message); });
  };
  const rows = await api('/api/csort/' + kind);
  let h = '<table><tr><th>ID</th><th>类别名称</th><th>操作</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + r.id + '</td><td>' + esc(r.name) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px;font-size:12px" data-cid="' + r.id + '">删</button></td></tr>';
  });
  grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无类别</div>');
  status('共 ' + rows.length + ' 个类别');
  grid.querySelectorAll('button[data-cid]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该类别?')) return;
      api('/api/csort/' + kind + '/' + b.dataset.cid, 'DELETE').then(function(){ nav(kind + '_sort'); }).catch(function(e){ alert(e.message); });
    };
  });
}


/* ---- MRP运算查询(历史) ---- */
async function mrpLogPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">MRP运算查询</b>' +
    '<button class="btn" id="mrp_refresh">'+entryForms.icon('Refresh')+' 刷新</button>' +
    '<span id="mrp_scope"></span><span role="status" id="mrp_notice"></span>';
  const refresh=$('mrp_refresh'), scope=$('mrp_scope'), notice=$('mrp_notice');
  let loading=false, deleting=false, confirming=false, unconfirmed=false, detailId=0;
  const path=row=>'/api/mrp/runs/'+encodeURIComponent(row.num);
  function message(text, failed=false) {
    notice.textContent=text;
    notice.style.color=failed?'#b63426':'#265d4a';
  }
  function clear() {
    if ($('mrp_detail')) {
      dlgClose();
      $('dlg').replaceChildren();
    }
    grid.innerHTML='';
    scope.textContent='';
    status('');
  }
  async function load() {
    if (deleting || !refresh.isConnected) return;
    const requestId=++detailId;
    unconfirmed=false;
    loading=refresh.disabled=true;
    clear();
    message('正在查询…');
    try {
      const data=await api('/api/mrp/runs?review=1');
      if (!refresh.isConnected || requestId!==detailId) return;
      if (!Array.isArray(data?.rows)) throw new Error('未能核对运算记录，请刷新页面');
      const rows=data.rows;
      let html='<table><tr><th>操作</th><th>单号</th><th>运算时间</th><th>来源</th><th>成品ID</th><th>计划数量</th><th>说明</th><th>操作员</th></tr>';
      rows.forEach(r=>{
        const manual=r.pid>0 && r.plan_qty>0;
        html+='<tr><td><button class="btn" data-view="'+esc(r.num)+'">'+entryForms.icon('View')+' 查看</button>' +
          (r.expected?' <button class="btn red" data-del="'+esc(r.num)+'">'+entryForms.icon('Delete')+' 删除</button>':'') +
          '</td><td>'+esc(r.num)+'</td><td>'+esc(r.makedate || r.mdate)+'</td><td>'+(manual?'手动计划':'订单汇总') +
          '</td><td>'+(manual?esc(r.pid):'-')+'</td><td style="text-align:right">'+(manual?jxcUI.num(r.plan_qty):'-') +
          '</td><td>'+esc(r.note)+'</td><td>'+esc(r.operator)+'</td></tr>';
      });
      grid.innerHTML=html+'</table>';
      grid.querySelectorAll('tr:not(:first-child)').forEach((tr,i)=>{
        const row=rows[i];
        tr.querySelector('[data-view]').onclick=()=>view(row);
        const del=tr.querySelector('[data-del]');
        if (del) del.onclick=()=>remove(row);
      });
      scope.textContent=data.manual_only?'仅手动计划':'';
      message(rows.length?'共 '+rows.length+' 条记录':'暂无保存的运算结果');
      status(notice.textContent);
    } catch (e) {
      if (refresh.isConnected && requestId===detailId) message(e.message,true);
    } finally {
      if (requestId===detailId) loading=refresh.disabled=false;
    }
  }
  async function view(row) {
    if (loading || deleting) return;
    const id=++detailId;
    try {
      const d=await api(path(row));
      if (id!==detailId || !refresh.isConnected) return;
      if (d.num!==row.num || !Array.isArray(d.result)) throw new Error('记录已变化，请刷新后核对');
      dlgOpen('<h3 id="mrp_detail">MRP运算 '+esc(d.num)+'</h3>' +
        '<div class="billhead"><label>运算时间</label><span>'+esc(d.makedate || d.mdate)+'</span>' +
        '<label>说明</label><span>'+esc(d.note)+'</span><label>操作员</label><span>'+esc(d.operator)+'</span></div>' +
        mrpTable(d.result,true)+'<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>');
    } catch (e) {
      if (id===detailId && refresh.isConnected) {
        clear();
        message(e.message,true);
      }
    }
  }
  async function remove(row) {
    if (!row.expected || loading || deleting) return;
    const id=++detailId;
    confirming=deleting=refresh.disabled=true;
    try {
      await ElementPlus.ElMessageBox.confirm('删除运算记录 '+row.num+'？该操作不可撤销。','确认删除',
        {type:'warning',confirmButtonText:'确认删除',cancelButtonText:'取消'});
    } catch {
      if (id===detailId) confirming=deleting=refresh.disabled=false;
      return;
    }
    if (id!==detailId || !refresh.isConnected) return;
    confirming=false;
    grid.querySelectorAll('button').forEach(b=>{ b.disabled=true; });
    message('正在删除…');
    try {
      const result=await api(path(row),'DELETE',null,row.expected);
      if (result?.ok!==1) throw Object.assign(new Error(),{uncertain:true});
    } catch (e) {
      if (refresh.isConnected) {
        clear();
        unconfirmed=true;
        message(e.uncertain?'删除结果未确认，请刷新后核对运算记录。':e.message,true);
      }
      return;
    } finally { deleting=refresh.disabled=false; }
    await load();
  }
  document.addEventListener('jxc-pane-show',()=>{
    if (!refresh.isConnected) return;
    clear();
    if (confirming) {
      ++detailId;
      confirming=deleting=false;
      ElementPlus.ElMessageBox.close();
    }
    if (!deleting && !unconfirmed) load();
  });
  grid.refreshQuery=()=>{ if (!loading && !unconfirmed) return load(); };
  refresh.onclick=load;
  await load();
}

/* ==== /static/newpages7.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次7: 单据查询页(易特 开单+查询 配对模式) ================= */

const BQ_CFG = {
  q_cg_order:  { title: '采购订单查询', api: '/api/porder/purchase', detail: '/api/porder/purchase/', del: true,
    cols: [['num','单号'],['mdate','日期'],['supplier','供应商'],['total','金额'],['status','状态'],['operator','操作员']],
    headMap: { num: 'num', mdate: 'mdate', partner: 'supplier', total: 'total' , mod: 'purchase'},
    delApi: '/api/porder/purchase/' },
  q_cg_in:     { title: '采购入库查询', api: '/api/purchase?numfilter=main', detail: '/api/purchase/', del: true,
    cols: [['num','单号'],['mdate','日期'],['supplier','供应商'],['total','金额'],['paid','已付'],['paytype','方式'],['operator','操作员']],
    delApi: '/api/purchase/' , mod: 'purchase'},
  q_cg_ret:    { title: '采购退货查询', api: '/api/purchase?numfilter=CT', detail: '/api/purchase/', del: true,
    cols: [['num','单号'],['mdate','日期'],['supplier','供应商'],['total','金额'],['memo','备注'],['operator','操作员']],
    delApi: '/api/purchase/' , mod: 'purchase'},
  q_xs_quote:  { title: '销售报价查询', api: '/api/quote', detail: null, del: true,
    cols: [['num','单号'],['mdate','日期'],['customer','客户'],['total','金额'],['status','状态'],['operator','操作员']],
    delApi: '/api/quote/' , mod: 'sale'},
  q_xs_order:  { title: '销售订单查询', api: '/api/porder/sale', detail: '/api/porder/sale/', del: true,
    cols: [['num','单号'],['mdate','日期'],['customer','客户'],['total','金额'],['status','状态'],['operator','操作员']],
    delApi: '/api/porder/sale/' , mod: 'sale'},
  q_xs_out:    { title: '销售出库查询', api: '/api/sale', detail: '/api/sale/', del: true,
    cols: [['num','单号'],['mdate','日期'],['customer','客户'],['total','金额'],['paid','已收'],['paytype','方式'],['operator','操作员']],
    delApi: '/api/sale/' , mod: 'sale'},
  q_xs_ret:    { title: '销售退货查询', api: '/api/purchase?numfilter=XT', detail: '/api/purchase/', del: true,
    cols: [['num','单号'],['mdate','日期'],['supplier','客户(退货来源)'],['total','金额'],['memo','备注'],['operator','操作员']],
    delApi: '/api/purchase/' , mod: 'sale'},
  q_plan:      { title: '材料领用计划查询', api: '/api/matplan', detail: '/api/matplan/', del: true,
    cols: [['num','单号'],['mdate','日期'],['pname','成品'],['warehouse','领料仓库'],['plan_qty','计划数量'],['status','状态'],['operator','操作员']],
    delApi: '/api/matplan/' , mod: 'stock'},
  q_prod_in:   { title: '生产入库查询', api: '/api/productions?ptype=生产入库', ptype: '生产入库',
    cols: [['num','单号'],['mdate','日期'],['pid','成品ID'],['warehouse','仓库'],['qty','数量'],['operator','操作员']] , mod: 'stock'},
  q_prod_out:  { title: '生产领料查询', api: '/api/productions?ptype=生产领料', ptype: '生产领料',
    cols: [['num','单号'],['mdate','日期'],['dept','部门'],['pid','商品ID'],['warehouse','仓库'],['qty','数量'],['operator','操作员']] , mod: 'stock'},
  q_sc_ret:    { title: '生产退料查询', api: '/api/misc/scrt', detail: '/api/misc/scrt/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/scrt/' , mod: 'stock'},
  q_ww_in:     { title: '委外加工入库查询', api: '/api/misc/wairu', detail: '/api/misc/wairu/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','加工厂/事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/wairu/' , mod: 'stock'},
  q_ww_tui:    { title: '委外加工退料查询', api: '/api/misc/watui', detail: '/api/misc/watui/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/watui/' , mod: 'stock'},
  q_ww_ling:   { title: '委外加工领料查询', api: '/api/misc/wailiao', detail: '/api/misc/wailiao/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','加工厂/事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/wailiao/' , mod: 'stock'},
  q_misc_in:   { title: '其它入库查询', api: '/api/misc/misc_in', detail: '/api/misc/misc_in/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    mod: 'stock', delApi: '/api/misc/misc_in/' },
  q_misc_out:  { title: '其它出库查询', api: '/api/misc/misc_out', detail: '/api/misc/misc_out/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    mod: 'stock', delApi: '/api/misc/misc_out/' },
  q_qt_in:     { title: '其它入库查询', api: '/api/misc/misc_in', detail: '/api/misc/misc_in/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/misc_in/' , mod: 'stock'},
  q_qt_out:    { title: '其它出库查询', api: '/api/misc/misc_out', detail: '/api/misc/misc_out/', del: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','操作员']],
    delApi: '/api/misc/misc_out/' , mod: 'stock'}
};

async function bqPage(key, bar, grid) {
  const cfg = BQ_CFG[key];
  const trade = key==='q_cg_in' || key==='q_xs_out';
  if (key==='q_plan') {
    bar.innerHTML = `<b>${cfg.title}</b>
      <input id="bq_kw" placeholder="计划号、成品、仓库、制单人" style="width:220px">
      ${entryForms.button('bq_refresh','刷新','Refresh')}`;
    return materialPlanList(grid, $('bq_refresh'), $('bq_kw'))();
  }
  bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
    ' <input id="bq_kw" placeholder="搜索单号/单位/事由" style="width:200px">' +
    ' <button class="btn" onclick="nav(\'' + key + '\')">刷新</button>' +
    ' <button class="btn gray" onclick="doExport(\'' + cfg.api.replace('/api/', '') + '\',\'' + cfg.title + '.xlsx\')">导出Excel</button>';
  const search = $('bq_kw');
  search.oninput = loadBQ;
  grid.refreshQuery = loadBQ;
  await loadBQ();
  async function loadBQ() {
    if (!search.isConnected) return;
    const kw = search.value.trim();
    const url = cfg.api + (cfg.api.indexOf('?') >= 0 ? '&' : '?') + 'kw=' + encodeURIComponent(kw);
    let rows = await api(url);
    if (kw) rows = rows.filter(r=>JSON.stringify(r).includes(kw));
    if (cfg.ptype) rows = rows.filter(function(r){ return r.ptype === cfg.ptype; });
    let h = '<table><tr><th>操作</th>' + cfg.cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    rows.forEach(function(r) {
      const num = r.num || '';
      h += '<tr><td>' +
        (cfg.detail ? '<button class="btn" style="padding:2px 8px;font-size:12px" data-view="' + esc(num) + '">查看</button> ' : '') +
        (cfg.del && !trade ? '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(num) + '">删</button>' : '') +
        '</td>';
      cfg.cols.forEach(function(c2) { h += '<td>' + esc(jxcUI.cell(r[c2[0]])) + '</td>'; });
      h += '</tr>';
    });
    grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">无单据</div>');
    status(cfg.title + ': ' + rows.length + ' 张');
    grid.querySelectorAll('button[data-view]').forEach(function(b) {
      b.onclick = async function() {
        if (trade) return viewBill(cfg.mod,b.dataset.view,loadBQ).catch(e=>alert(e.message));
        const d = await api(cfg.detail + b.dataset.view);
        const head = d.head || d;
        let h2 = '<h3>' + cfg.title.replace('查询', '') + ' ' + esc(b.dataset.view) + '</h3>';
        h2 += '<div class="billhead">' + Object.keys(head).map(function(k2) {
          if (k2 in { id: 1, operator: 1, makedate: 1 }) return '';
          return '<label>' + k2 + '</label><span>' + esc(jxcUI.cell(head[k2])) + '</span>';
        }).join('') + '</div>';
        if (d.items) {
          h2 += '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>单价</th><th>金额</th></tr>';
          d.items.forEach(function(it) {
            h2 += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + jxcUI.num(it.qty) + '</td><td>' + jxcUI.num(it.price) + '</td><td style="text-align:right">' + (it.total == null ? '' : jxcUI.money(it.total)) + '</td></tr>';
          });
          h2 += '</table>';
        }
        h2 += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
        dlgOpen(h2);
      };
    });
    grid.querySelectorAll('button[data-del]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除单据 ' + b.dataset.del + ' ?\n相关库存/账务将自动回冲!')) return;
        api(cfg.delApi + b.dataset.del, 'DELETE').then(function(){ loadBQ(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}

/* ==== /static/newpages8.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次8: 查询分析器/锁定系统/帮助手册 + 银行查询BQ ================= */

/* 银行收付款查询页(复用BQ引擎) */
if (typeof BQ_CFG !== 'undefined') {
  BQ_CFG.q_s_pay = { title: '供应商付款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('付款单'), del: true,
    cols: [['num','单号'],['mdate','日期'],['account','账户'],['partner','供应商'],['amount','金额'],['way','方式'],['memo','备注'],['operator','操作员']],
    mod: 'bank', delApi: '/api/bank/bill/' };
  BQ_CFG.q_c_rec = { title: '客户收款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('收款单'), del: true,
    cols: [['num','单号'],['mdate','日期'],['account','账户'],['partner','客户'],['amount','金额'],['way','方式'],['memo','备注'],['operator','操作员']],
    mod: 'bank', delApi: '/api/bank/bill/' };
}

/* ---- 查询分析器(管理员) ---- */
async function sqlPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">查询分析器</b>' +
    ' <span style="font-size:12px;color:#c0392b">仅管理员 · 只读 SELECT/PRAGMA · 最多返回500行</span>';
  grid.innerHTML = '<div style="padding:10px">' +
    '<textarea id="sql_text" style="width:100%;height:110px;font-family:Consolas,monospace;font-size:13px;border:1px solid #c0c8d4;border-radius:4px;padding:8px">SELECT * FROM products LIMIT 20</textarea>' +
    '<div class="dlgbtns"><button class="btn green" id="sql_run">执行 (Ctrl+Enter)</button></div>' +
    '<div id="sql_result" style="margin-top:12px"></div></div>';
  $('sql_run').onclick = runSql;
  $('sql_text').addEventListener('keydown', function(e) {
    if (e.ctrlKey && e.key === 'Enter') runSql();
  });
  function runSql() {
    api('/api/query', 'POST', { sql: $('sql_text').value }).then(function(r) {
      let h = '<table><tr>' + r.cols.map(function(c2){ return '<th>' + esc(c2) + '</th>'; }).join('') + '</tr>';
      r.rows.forEach(function(row) {
        h += '<tr>' + r.cols.map(function(c2) { return '<td>' + esc(row[c2]) + '</td>'; }).join('') + '</tr>';
      });
      $('sql_result').innerHTML = h + '</table>';
      status('返回 ' + r.count + ' 行');
    }).catch(function(e) { $('sql_result').innerHTML = '<div style="color:#c0392b;padding:8px">' + esc(e.message) + '</div>'; });
  }
}

/* ---- 锁定系统 ---- */
function lockSystem() {
  const old = document.getElementById('lock_overlay');
  if (old) return;
  const ov = document.createElement('div');
  ov.id = 'lock_overlay';
  ov.style.cssText = 'position:fixed;inset:0;background:linear-gradient(135deg,#1a3350,#2b528c);z-index:9999;display:flex;align-items:center;justify-content:center';
  ov.innerHTML = '<div style="background:#fff;border-radius:10px;padding:34px 40px;width:320px;text-align:center">' +
    '<div style="font-size:40px">🔒</div>' +
    '<h3 style="color:#2b528c;margin:10px 0">系统已锁定</h3>' +
    '<div style="font-size:13px;color:#666;margin-bottom:14px">操作员: ' + esc(ME ? ME.realname : '') + '</div>' +
    '<input id="lock_pass" type="password" placeholder="输入密码解锁" style="width:100%;padding:9px;border:1px solid #c0c8d4;border-radius:4px;box-sizing:border-box">' +
    '<button class="btn green" style="width:100%;margin-top:12px;padding:9px" id="lock_unlock">解锁</button>' +
    '<div id="lock_err" style="color:#c0392b;font-size:12px;margin-top:8px"></div></div>';
  document.body.appendChild(ov);
  $('lock_pass').focus();
  function tryUnlock() {
    api('/api/login', 'POST', { username: ME.username, password: $('lock_pass').value }).then(async function(session) {
      await fetch('/api/logout', { method: 'POST', headers: {Authorization: 'Bearer ' + session.token} });
      ov.remove();
    }).catch(function() {
      $('lock_err').textContent = '密码错误';
    });
  }
  $('lock_unlock').onclick = tryUnlock;
  $('lock_pass').addEventListener('keydown', function(e) { if (e.key === 'Enter') tryUnlock(); });
}

/* ---- 帮助手册 ---- */
function helpPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">帮助手册</b>';
  grid.innerHTML = '<div style="padding:20px;max-width:760px;font-size:14px;line-height:2">' +
    '<h3 style="color:#2b528c">快速上手</h3>' +
    '<b>1. 基础资料</b>: 先录 入产品资料(建议填拼音码方便检索)、客户、供应商、仓库。<br>' +
    '<b>2. 采购流程</b>: 采购订单 → 转采购入库单(库存自动增加、应付账款自动累计) → 付款单(银行账户扣款、应付减少)。<br>' +
    '<b>3. 销售流程</b>: 销售报价单或销售订单 → 转销售出库单(库存自动扣减、应收账款自动累计) → 收款单。<br>' +
    '<b>4. 生产流程</b> 设置产品 BOM → 生成材料领用计划 → 审核生产领料扣减原料 → 关联同一计划审核入库，只增加成品。余料按原计划退回。<br>' +
    '<b>5. 库存</b>: 库存盘点(账面vs实盘)、调拨、报损报溢、其它出入库。<br>' +
    '<b>6. 打印</b>: 打印模板设计里拖拽字段设计单据样式 → 单据查询里点打印。<br>' +
    '<b>7. 数据安全</b>: 系统管理 → 数据备份, 定期备份; 数据导入支持CSV批量导入资料。<br>' +
    '<b>8. 权限</b>: 操作员管理里按模块勾选权限, 保存即时生效。<br>' +
    '<h3 style="color:#2b528c">常见问题</h3>' +
    '· 单据删除会自动回冲库存和应收应付, 不需手工调整。<br>' +
    '· 应收=销售累计-收款累计; 应付=采购累计-付款累计。<br>' +
    '· 库存不足时出库/领料会被拦截, 请先入库。<br>' +
    '· 局域网其它电脑访问 http://服务器IP:8899<br>' +
    '<h3 style="color:#2b528c">快捷键</h3>' +
    '· 登录页/锁屏: 回车提交<br>· 查询分析器: Ctrl+Enter 执行<br>' +
    '</div>';
}


/* 供应商/客户发票查询(BQ) */
BQ_CFG.q_s_inv = { title: '供应商发票查询', api: '/api/invoices?itype=' + encodeURIComponent('供应商发票'), del: true,
  cols: [['num','单号'],['mdate','日期'],['partner','供应商'],['amount','金额'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']],
  mod: 'bank', delApi: '/api/invoices/' };
BQ_CFG.q_c_inv = { title: '客户发票查询', api: '/api/invoices?itype=' + encodeURIComponent('客户发票'), del: true,
  cols: [['num','单号'],['mdate','日期'],['partner','客户'],['amount','金额'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']],
  mod: 'bank', delApi: '/api/invoices/' };

/* ---- 银行存取款(合并页) ---- */
async function bankAccessPage(bar, grid) {
  const tools = entryForms.toolbar(bar,grid,{prefix:'ba',title:'银行存取款',query:'bank_flow',saveId:'ba_go',funds:true,
    extra:entryForms.button('ba_export','全部流水导出','Download')});
  financeExport($('ba_export'),'bankflow',()=>({}),'银行流水账');
  const accounts = (await api('/api/bank/accounts')).filter(a=>!a.stop);
  const acctOpts = bankAccountOptions(accounts);
  grid.innerHTML = '<div style="padding:10px;max-width:600px"><div class="frm">' +
    '<label>类型</label><select id="ba_type"><option>银行存款</option><option>银行取款</option></select>' +
    '<label>日期</label><input id="b_date" type="date" value="' + jxcUI.today() + '">' +
    '<label>账户</label><select id="b_account">' + acctOpts + '</select>' +
    '<label>金额</label><input id="b_amount" type="number" step="any" value="0">' +
    '<label>方式</label><select id="b_way"><option>现金</option><option>银行转账</option><option>微信</option><option>支付宝</option></select>' +
    '<label>备注</label><input id="b_memo"></div>' +
    '<div style="margin-top:14px"><b style="color:#2b528c">存取款记录</b></div><div id="ba_list"></div></div>';
  $('ba_go').onclick = function() {
    tools.run(async () => {
      const r = await entryForms.postFunds('/api/bank/bill', { mdate: $('b_date').value, btype: $('ba_type').value,
      account: $('b_account').value, amount: pageDecimal('b_amount'),
      way: $('b_way').value, memo: $('b_memo').value });
      if (!tools.active()) return;
      await refreshBankEntry(loadBA,r);
    });
  };
  await tools.run(loadBA);
  async function loadBA() {
    const rows = await Promise.all(['银行存款','银行取款'].map(type=>api('/api/bank/bills?btype='+encodeURIComponent(type))));
    const list = rows.flat().sort((a,b)=>(b.makedate||'').localeCompare(a.makedate||''));
    const el = $('ba_list');
    if (!el || !tools.active()) return;
    let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>类型</th><th>账户</th><th>金额</th><th>方式</th><th>操作员</th></tr>';
    list.forEach(function(r) {
      h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
        '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.btype) + '</td>' +
        '<td>' + esc(r.account) + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td>' + esc(r.way) + '</td><td>' + esc(r.operator) + '</td></tr>';
    });
    el.innerHTML = h + '</table>' + (list.length ? '' : '<div style="padding:10px;color:#888">暂无存取款记录</div>');
    el.querySelectorAll('button[data-del]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除 ' + b.dataset.del + ' ?\n账户余额将自动回冲!')) return;
        tools.run(async ()=>{
          await api('/api/bank/bill/' + encodeURIComponent(b.dataset.del), 'DELETE');
          if (tools.active()) await refreshBankEntry(loadBA);
        });
      };
    });
  }
}

/* ---- 短信发送(配置页, 发送需接入短信服务商) ---- */
async function smsPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">短信发送</b>';
  const admin = !!ME?.is_admin;
  const cur = admin ? await api('/api/sysconfig?section=sms') : {};
  grid.innerHTML = '<div style="padding:16px;max-width:560px">' +
    '<div style="padding:10px;background:#fff3cd;border:1px solid #d4a017;border-radius:4px;font-size:13px;color:#8a6d00;margin-bottom:12px">' +
    '发送短信需要接入短信服务商(阿里云/腾讯云/梦网等)。当前版本提供服务商参数配置与发送记录保存, 接入服务商API后即可启用真实发送。</div>' +
    '<div class="frm">' +
    (admin ? '<label>服务商</label><select id="sms_provider"><option>阿里云</option><option>腾讯云</option><option>梦网</option></select>' +
    '<label>AccessKey</label><input id="sms_key" value="' + esc(cur.sms_key || '') + '">' +
    '<label>密钥</label><input id="sms_secret" type="password" value="' + esc(cur.sms_secret || '') + '">' +
    '<label>签名</label><input id="sms_sign" value="' + esc(cur.sms_sign || '') + '">' : '') +
    '<label>手机号</label><input id="sms_mobile" placeholder="接收手机号">' +
    '<label>内容</label><textarea id="sms_content" style="height:60px">您的订单已发货</textarea></div>' +
    '<div class="dlgbtns">' + (admin ? '<button class="btn green" id="sms_save">保存配置</button>' : '') +
    '<button class="btn" id="sms_send">发送(记录模式)</button></div>' +
    '<div id="sms_result" style="margin-top:10px;color:#27863f;font-size:13px"></div></div>';
  if (admin && cur.sms_provider) $('sms_provider').value = cur.sms_provider;
  if (admin) $('sms_save').onclick = function() {
    api('/api/sysconfig', 'POST', { kv: { sms_provider: $('sms_provider').value, sms_key: $('sms_key').value,
      sms_secret: $('sms_secret').value, sms_sign: $('sms_sign').value } })
      .then(function(){ $('sms_result').textContent = '服务商配置已保存'; }).catch(function(e){ alert(e.message); });
  };
  $('sms_send').onclick = function() {
    if (!$('sms_mobile').value) { alert('请输入手机号'); return; }
    api('/api/sysconfig', 'POST', { kv: { sms_last_to: $('sms_mobile').value, sms_last_content: $('sms_content').value } })
      .then(function() {
        $('sms_result').textContent = '已记录发送请求(未接入服务商, 实际发送需配置API密钥并开通服务): ' + $('sms_mobile').value;
      }).catch(function(e) { alert(e.message); });
  };
}

/* ==== /static/newpages9.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 产品资料 易特化界面 v2(排序设置+表格设置) ================= */

let PROD_SELECTED = null;
let PROD_TREE_FILTER = '';
let PROD_SORT_MODE = false;
let PROD_COLS_CFG = null;   // [{field,label,width,align,show}]

const PROD_DEFAULT_COLS = [
  ['code', '产品编号', '116', 'left'], ['name', '产品名称', '172', 'left'], ['sort', '类别', '110', 'left'],
  ['spec', '规格', '106', 'left'], ['unit', '单位', '62', 'center'], ['price_in', '预设进价', '94', 'right'],
  ['price_sale', '预设售价1', '102', 'right'], ['stop', '状态', '82', 'center'], ['barcode', '条形码', '138', 'left'],
  ['pym', '拼音码', '86', 'left'], ['cas', 'CAS号', '120', 'left'], ['color', '颜色', '60', 'left'], ['brand', '品牌', '80', 'left'],
  ['supplier', '默认供应商', '120', 'left'], ['lowqty', '库存下限', '90', 'right'], ['maxqty', '库存上限', '90', 'right'],
  ['price_maxin', '最高进价', '90', 'right'], ['price_min', '最低售价', '90', 'right'],
  ['price_sale2', '预设售价2', '95', 'right'], ['price_sale3', '预设售价3', '95', 'right'],
  ['price_sale4', '预设售价4', '95', 'right'], ['memo', '备注1', '80', 'left'], ['memo2', '备注2', '80', 'left'],
  ['memo3', '备注3', '80', 'left'], ['memo4', '备注4', '80', 'left'], ['memo5', '备注5', '80', 'left'],
  ['memo6', '备注6', '80', 'left']
];

function prodCols() {
  if (!PROD_COLS_CFG || !PROD_COLS_CFG.length) {
    return PROD_DEFAULT_COLS.map(function(c2, i) {
      return { field: c2[0], label: c2[1], width: c2[2], align: c2[3], show: 1, order: i + 1 };
    });
  }
  return PROD_COLS_CFG;
}

async function changeProduct(row, data) {
  if (!row?.id || !row.expected) {
    throw Object.assign(new Error('产品资料版本缺失，请刷新后核对'), {stale:true});
  }
  try {
    const result = await api('/api/products/'+row.id, data===null ? 'DELETE' : 'PUT', data, row.expected);
    if (result?.ok!==1) throw Object.assign(new Error(), {uncertain:true});
  } catch (e) {
    if (e.uncertain) e.message = '产品'+(data===null ? '删除' : '保存')+'结果未确认，请重新查询并核对';
    throw e;
  }
}

async function productsPage(bar, grid) { return classicProductsPage(bar, grid); }

async function classicProductsPage(bar, grid) {
  let request = 0, busy = false, printing = false, loading = false;
  PROD_SELECTED = null;
  const cats = await api('/api/categories');
  const catOpts = cats.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  const cfgResp = await api('/api/tblcfg?page=products');
  PROD_COLS_CFG = cfgResp.cfg;

  bar.innerHTML = '<b style="color:#2b528c">产品资料</b>' +
    ' <button class="btn green" id="pp_add">新增</button>' +
    ' <button class="btn" id="pp_edit">修改</button>' +
    ' <button class="btn red" id="pp_del">删除</button>' +
    ' <button class="btn gray" id="pp_imp">导入</button>' +
    ' <button class="btn gray" id="pp_exp">导出Excel</button>' +
    ' <button class="btn gray" id="pp_barcode">条码打印</button>' +
    ' <button class="btn" id="pp_sortset">排序设置</button>' +
    ' <button class="btn" id="pp_tblset">表格设置</button>' +
    ' <span style="border-left:1px solid #ccc;margin:0 4px"></span>' +
    ' <input id="pp_kw" placeholder="输入编号/名称/拼音码/条形码查询" style="width:220px">' +
    ' <label style="font-size:13px">类型:</label><select id="pp_sort"><option value="">显示全部产品</option>' + catOpts + '</select>' +
    ' <button class="btn" onclick="nav(\'products\')">刷新</button>' +
    (PROD_SORT_MODE ? ' <button class="btn green" id="pp_savesort">保存排序</button>' : '');

  grid.innerHTML = '<div style="display:flex;gap:0;height:100%">' +
    '<div style="width:190px;border-right:1px solid #dde3ea;background:#f8fafc;overflow:auto">' +
    '<div style="padding:8px;background:#3a6ea5;color:#fff;font-size:13px">📁 所有类别</div>' +
    '<div id="pp_tree">' + cats.map(function(x) {
      return '<div class="pp-treeitem" data-sort="' + esc(x.name) + '" style="padding:7px 14px;cursor:pointer;font-size:13px;border-bottom:1px solid #eef1f5">📁 ' + esc(x.name) + '</div>';
    }).join('') + '</div>' +
    '<div style="padding:10px;border-top:1px solid #dde3ea"><button class="btn" style="width:100%;padding:6px" onclick="nav(\'categories\')">产品类别设置</button></div></div>' +
    '<div id="pp_grid" style="flex:1;overflow:auto"></div></div>';
  grid.style.height = '100%';
  grid.parentElement.style.overflow = 'hidden';
  const g2 = $('pp_grid');

  $('pp_add').onclick = function(){ prodDialog(0, loadProd); };
  $('pp_edit').onclick = function() {
    if (!PROD_SELECTED) { alert('请先在表格中点击选择一行'); return; }
    prodDialog(PROD_SELECTED.id);
  };
  $('pp_del').onclick = async function() {
    if (busy) return;
    const row = PROD_SELECTED;
    if (!row) { alert('请先在表格中点击选择一行'); return; }
    if (!confirm('删除产品 ' + row.code + ' ' + row.name + ' ?')) return;
    busy = true;
    try { await changeProduct(row, null); }
    catch (e) { alert(e.message); }
    finally { await loadProd(); busy = false; }
  };
  $('pp_imp').hidden = !navGuard('dataimport',true);
  $('pp_imp').onclick = function(){ nav('dataimport'); };
  $('pp_exp').onclick = function(){ doExport('products', '产品资料.xlsx'); };
  const barcode = $('pp_barcode');
  function updateBarcode() { barcode.disabled = !PROD_SELECTED || loading || printing; }
  barcode.onclick = async function() {
    const row = PROD_SELECTED, id = request;
    if (!row || busy || loading || printing) return;
    printing = true;
    updateBarcode();
    try {
      await printProductBarcode(row, () => $('pp_grid')===g2 && id===request && PROD_SELECTED===row && !busy,
        async message => { PROD_SELECTED = null; alert(message); await loadProd(); },
        error => { PROD_SELECTED = null; g2.textContent = '核对失败：'+error.message; });
    } finally { printing = false; updateBarcode(); }
  };
  $('pp_sortset').onclick = function() {
    PROD_SORT_MODE = !PROD_SORT_MODE;
    nav('products');
  };
  const ss = $('pp_savesort');
  if (ss) ss.onclick = function() {
    // 排序码已在上移/下移时实时保存, 这里仅刷新
    PROD_SORT_MODE = false;
    nav('products');
    status('排序已保存');
  };
  $('pp_tblset').onclick = tblSettingsDialog;
  $('pp_kw').oninput = loadProd;
  $('pp_sort').onchange = loadProd;

  grid.querySelectorAll('.pp-treeitem').forEach(function(el) {
    el.onclick = function() {
      grid.querySelectorAll('.pp-treeitem').forEach(function(x){ x.style.background = ''; });
      el.style.background = '#dceafa';
      PROD_TREE_FILTER = el.dataset.sort;
      loadProd();
    };
  });

  loadProd();

  async function loadProd() {
    if ($('pp_grid')!==g2) return;
    const id = ++request;
    const kw = ($('pp_kw') ? $('pp_kw').value : '').trim().toLowerCase();
    const sort = $('pp_sort') ? $('pp_sort').value : '';
    let rows;
    loading = true;
    updateBarcode();
    try {
      rows = await api('/api/products?review=1');
    } catch (e) {
      if (id!==request || $('pp_grid')!==g2) return;
      PROD_SELECTED = null;
      g2.textContent = '加载失败：'+e.message;
      return;
    } finally {
      if (id===request) { loading = false; updateBarcode(); }
    }
    if (id!==request || $('pp_grid')!==g2) return;
    if (PROD_TREE_FILTER) rows = rows.filter(function(r){ return r.sort === PROD_TREE_FILTER; });
    if (sort) rows = rows.filter(function(r){ return r.sort === sort; });
    if (kw) rows = rows.filter(function(r) {
      return (r.code || '').toLowerCase().indexOf(kw) !== -1 || (r.name || '').toLowerCase().indexOf(kw) !== -1 ||
             (r.pym || '').toLowerCase().indexOf(kw) !== -1 || (r.barcode || '').toLowerCase().indexOf(kw) !== -1;
    });
    PROD_SELECTED = rows.find(row=>row.id===PROD_SELECTED?.id) || null;
    updateBarcode();
    const cols = prodCols().filter(function(c2){ return c2.show; }).sort(function(a, b){ return a.order - b.order; });
    let h = '<table data-managed-selection><tr><th style="width:50px">操作</th>' + cols.map(function(c2) {
      return '<th' + (c2.align === 'right' ? ' style="text-align:right"' : '') + '>' + esc(c2.label) + '</th>';
    }).join('') + '</tr>';
    rows.forEach(function(r, ri) {
      const sel = (PROD_SELECTED && PROD_SELECTED.id === r.id) ? ' aria-current="true"' : '';
      let ops = '';
      if (PROD_SORT_MODE) {
        ops = '<button class="btn" style="padding:1px 5px;font-size:11px" data-up="' + ri + '" ' + (ri === 0 ? 'disabled' : '') + '>↑</button>' +
              '<button class="btn" style="padding:1px 5px;font-size:11px" data-dn="' + ri + '" ' + (ri === rows.length - 1 ? 'disabled' : '') + '>↓</button>';
      } else {
        ops = (PROD_SELECTED && PROD_SELECTED.id === r.id) ? '▶' : '';
      }
      h += '<tr data-pid="' + r.id + '"' + sel + '><td style="text-align:center;white-space:nowrap">' + ops + '</td>';
      cols.forEach(function(c2) {
        const v = r[c2.field];
        h += '<td' + (c2.align === 'right' ? ' style="text-align:right"' : '') + (c2.width ? ' style="width:' + c2.width + 'px"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    $('pp_grid').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:14px;color:#888">无产品</div>');
    status((PROD_SORT_MODE ? '[排序模式] ' : '') + '共 ' + rows.length + ' 个产品');
    $('pp_grid').querySelectorAll('tr[data-pid]').forEach(function(tr) {
      tr.onclick = function(ev) {
        if (ev.target.tagName === 'BUTTON') return;
        PROD_SELECTED = rows.find(function(x){ return x.id === parseInt(tr.dataset.pid); });
        entryForms.selectRow(tr);
        loadProd();
      };
      tr.ondblclick = function(ev) {
        if (ev.target.tagName === 'BUTTON') return;
        PROD_SELECTED = rows.find(function(x){ return x.id === parseInt(tr.dataset.pid); });
        prodDialog(PROD_SELECTED.id);
      };
    });
    $('pp_grid').querySelectorAll('button[data-up]').forEach(function(b) {
      b.onclick = function(){ moveProd(rows, parseInt(b.dataset.up), -1); };
    });
    $('pp_grid').querySelectorAll('button[data-dn]').forEach(function(b) {
      b.onclick = function(){ moveProd(rows, parseInt(b.dataset.dn), +1); };
    });
  }

  async function moveProd(rows, idx, dir) {
    const a = rows[idx], b = rows[idx + dir];
    if (busy || !a || !b) return;
    busy = true;
    try {
      const pair = [a,b].map(({id,expected})=>({id,expected}));
      const result = await api('/api/products/swap','POST',pair);
      if (result?.ok!==1) throw Object.assign(new Error(), {uncertain:true});
    } catch(e) { alert(e.uncertain ? '排序结果未确认，请刷新后核对' : e.message); }
    finally { await loadProd(); busy = false; }
  }
}

/* ---- 表格设置对话框 ---- */
async function tblSettingsDialog() {
  const cfgResp = await api('/api/tblcfg?page=products');
  const cfg = Array.isArray(cfgResp.cfg) && cfgResp.cfg.length ? cfgResp.cfg : prodCols();
  // 按当前排序列出
  const rows = cfg.filter(c=>c && PROD_DEFAULT_COLS.some(d=>d[0]===c.field)).sort((a,b)=>a.order-b.order);
  for (const [field,label,width,align] of PROD_DEFAULT_COLS) {
    if (!rows.some(c=>c.field===field)) rows.push({field,label,width,align,show:0,order:rows.length+1});
  }
  let h = '<h3>自定义表格 (针对当前操作员保存)</h3>' +
    '<div style="max-height:380px;overflow:auto"><table><tr><th>序</th><th>是否显示</th><th>字段名</th><th>显示名称</th><th>排序码</th><th>列宽度</th><th>对齐</th></tr>';
  rows.forEach(function(r, i) {
    h += '<tr><td style="text-align:center">' + (i + 1) + '</td>' +
      '<td style="text-align:center"><input type="checkbox" class="tshow" data-f="' + r.field + '"' + (r.show ? ' checked' : '') + '></td>' +
      '<td>' + esc(r.field) + '</td>' +
      '<td><input class="tlabel" data-f="' + r.field + '" value="' + esc(r.label) + '" style="width:100px"></td>' +
      '<td><input class="torder" data-f="' + r.field + '" type="number" value="' + r.order + '" style="width:50px"></td>' +
      '<td><input class="twidth" data-f="' + r.field + '" type="number" value="' + r.width + '" style="width:55px"></td>' +
      '<td><select class="talign" data-f="' + r.field + '"><option value="left"' + (r.align === 'left' ? ' selected' : '') + '>居左</option>' +
      '<option value="center"' + (r.align === 'center' ? ' selected' : '') + '>居中</option>' +
      '<option value="right"' + (r.align === 'right' ? ' selected' : '') + '>居右</option></select></td></tr>';
  });
  h += '</table></div><div class="dlgbtns" style="justify-content:center;gap:8px;flex-wrap:wrap">' +
    '<button class="btn green" id="ts_save">保存</button>' +
    '<button class="btn red" id="ts_del">删除自定义</button>' +
    '<button class="btn" id="ts_copy" '+(ME && ME.is_admin?'':'hidden')+'>将管理员配置应用到所有账号</button>' +
    '<button class="btn gray" onclick="dlgClose()">取消</button></div>';
  h += '<datalist id="dl_unit"></datalist><datalist id="dl_spec"></datalist><datalist id="dl_color"></datalist><datalist id="dl_brand"></datalist>';
    dlgOpen(h);
  $('ts_save').onclick = function() {
    const out = [];
    if (!$('dlg').querySelector('.tshow:checked')) { alert('请至少保留一列'); return; }
    document.querySelectorAll('#dlg .tshow').forEach(function(chk) {
      const f = chk.dataset.f;
      const label = document.querySelector('#dlg .tlabel[data-f="' + f + '"]').value;
      const order = parseInt(document.querySelector('#dlg .torder[data-f="' + f + '"]').value || 99);
      const width = parseInt(document.querySelector('#dlg .twidth[data-f="' + f + '"]').value || 80);
      const align = document.querySelector('#dlg .talign[data-f="' + f + '"]').value;
      out.push({ field: f, label: label, width: width, align: align, show: chk.checked ? 1 : 0, order: order });
    });
    api('/api/tblcfg', 'POST', { page: 'products', cfg: JSON.stringify(out) }).then(function() {
      PROD_COLS_CFG = out;
      dlgClose();
      nav('products');
      status('表格设置已保存');
    }).catch(function(e) { alert(e.message); });
  };
  $('ts_del').onclick = function() {
    api('/api/tblcfg?page=products', 'DELETE').then(function() {
      PROD_COLS_CFG = null;
      dlgClose();
      nav('products');
      status('已恢复默认表格');
    }).catch(function(e) { alert(e.message); });
  };
  $('ts_copy').onclick = function() {
    if (!confirm('将使用 admin 已保存的表格配置覆盖所有操作员的产品列设置，确定继续？')) return;
    api('/api/tblcfg/copy', 'POST', { page: 'products' }).then(function() {
      alert('已将当前配置复制给所有操作员');
    }).catch(function(e) { alert(e.message); });
  };
}


/* ---- 新增/修改产品 对话框 (易特式两列) ---- */
function prodDialog(pid, refresh) {
  const isNew = !pid;
  const pid0 = pid || 0;
  // 加载字典 datalist
  const DICTS = {};
  Promise.all(DICT_TABS.map(function(t) {
    return api('/api/dict/' + t[0]).then(function(rows) { DICTS[t[0]] = rows.map(function(r2){ return r2.name; }); });
  })).then(function() {
    ['unit', 'spec', 'color', 'brand'].forEach(function(k) {
      const dl = document.getElementById('dl_' + k);
      if (dl) dl.innerHTML = (DICTS[k] || []).map(function(n) { return '<option value="' + n + '">'; }).join('');
    });
  });
  const loadAndShow = async function(r, img) {
    const cats = await api('/api/categories');
    const suppliers = await api('/api/suppliers?for_bill=1');
    if (r.supplier && !suppliers.some(s=>s.name===r.supplier)) suppliers.push({name:r.supplier});
    if (r.sort && !cats.some(c=>c.name===r.sort)) cats.push({name:r.sort});
    const opening = isNew && navGuard('stock',true);
    const whs = opening ? (WAREHOUSES.length ? WAREHOUSES : await loadWarehouses()).filter(w=>!w.stop) : [];
    const catOpts = cats.map(function(x){ return '<option value="' + esc(x.name) + '"' + (r.sort === x.name ? ' selected' : '') + '>' + esc(x.name) + '</option>'; }).join('');
    const supOpts = suppliers.map(function(x){ return '<option value="' + esc(x.name) + '"' + (r.supplier === x.name ? ' selected' : '') + '>' + esc(x.name) + '</option>'; }).join('');
    const whOpts = whs.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
    const FN = function(label, id, v) {
      return '<label>' + label + '</label><input id="' + id + '" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(v)) + '">';
    };
    const FT = function(label, id, v) {
      return '<label>' + label + '</label><input id="' + id + '" value="' + esc(v || '') + '">';
    };
    let h = '<h3>' + (isNew ? '新增产品' : '修改产品') + '</h3><div style="display:flex;gap:14px"><div style="flex:1">';
    h += '<div class="frm" style="grid-template-columns:90px 1fr 90px 1fr;gap:7px 8px">' +
      '<label style="color:#c0392b">产品编号</label><input id="pf_code" value="' + esc(r.code || '') + '" style="border:1px solid #c0392b">' +
      '<label style="color:#8a6d00">产品名称</label><input id="pf_name" value="' + esc(r.name || '') + '" style="background:#fffde7;border:1px solid #d4a017">' +
      '<label>规格</label><input id="pf_spec" list="dl_spec" value="' + esc(r.spec || '') + '">' +
      '<label>计量单位</label><input id="pf_unit" list="dl_unit" value="' + esc(r.unit || '') + '">' +
      '<label>拼音码</label><input id="pf_pym" value="' + esc(r.pym || '') + '">' +
      '<label>条形码</label><input id="pf_barcode" value="' + esc(r.barcode || '') + '">' +
      '<label>颜色</label><input id="pf_color" list="dl_color" value="' + esc(r.color || '') + '">' +
      '<label>品牌</label><input id="pf_brand" list="dl_brand" value="' + esc(r.brand || '') + '">' +
      '<label>产品类别</label><select id="pf_sort">' + catOpts + '</select>' +
      '<label>仓位</label><input id="pf_position" value="' + esc(r.position || '') + '">' +
      '</div><div class="frm" style="grid-template-columns:100px 1fr;gap:7px 8px;margin-top:6px">' +
      '<label>默认供应商</label><select id="pf_supplier"><option value="">(无)</option>' + supOpts + '</select></div>';
    h += '<div class="frm" style="grid-template-columns:90px 1fr 90px 1fr 90px 1fr;gap:7px 8px;margin-top:8px;background:#fffde7;padding:8px;border-radius:4px">' +
      FN('预设进价', 'pf_price_in', r.price_in) + FN('最高进价', 'pf_price_maxin', r.price_maxin) + FN('预设售价1', 'pf_price_sale', r.price_sale) +
      FN('库存下限', 'pf_lowqty', r.lowqty) + FN('库存上限', 'pf_maxqty', r.maxqty) + FN('预设售价2', 'pf_price_sale2', r.price_sale2) +
      FT('备注1', 'pf_memo', r.memo) + FT('备注2', 'pf_memo2', r.memo2) + FN('预设售价3', 'pf_price_sale3', r.price_sale3) +
      FT('备注3', 'pf_memo3', r.memo3) + FT('备注4', 'pf_memo4', r.memo4) + FN('预设售价4', 'pf_price_sale4', r.price_sale4) +
      FT('备注5', 'pf_memo5', r.memo5) + FT('备注6', 'pf_memo6', r.memo6) + FN('最低售价', 'pf_price_min', r.price_min) + '</div>';
    h += '<div class="frm" style="grid-template-columns:90px 1fr 90px 1fr 90px 1fr;gap:7px 8px;margin-top:6px">' +
      '<label>参与折扣</label><select id="pf_discont_yn"><option value="0">否</option><option value="1"' + (r.discont_yn ? ' selected' : '') + '>是</option></select>' +
      '<label>停用</label><select id="pf_stop"><option value="0">否</option><option value="1"' + (r.stop ? ' selected' : '') + '>是</option></select>' +
      '<label>排序码</label><input id="pf_sortcode" value="' + esc(r.sortcode || '') + '"></div>';
    if (opening) {
      h += '<div class="frm" style="grid-template-columns:70px 1fr 90px 1fr 90px 1fr;gap:7px 8px;margin-top:8px;background:#f0f7ff;padding:8px;border-radius:4px">' +
        '<label>仓库</label><select id="pf_init_wid">' + whOpts + '</select>' +
        '<label>期初库存</label><input id="pf_init_qty" type="number" step="any" value="0">' +
        '<label>成本价</label><input id="pf_init_price" type="number" step="any" value="0"></div>';
    }
    h += '</div><div style="width:190px">' +
      '<div id="pf_imgbox" style="width:190px;height:190px;border:1px solid #c0c8d4;background:#f4f6f9;display:flex;align-items:center;justify-content:center;overflow:hidden">' +
      (img ? '<img src="' + img + '" style="max-width:100%;max-height:100%">' : '<span style="color:#bbb">商品图片</span>') + '</div>' +
      '<div style="display:flex;gap:4px;margin-top:6px">' +
      '<button class="btn" style="flex:1;padding:5px" id="pf_img_up">上传</button>' +
      '<button class="btn red" style="flex:1;padding:5px" id="pf_img_del">删除</button></div>' +
      '<input type="file" id="pf_img_file" accept="image/*" style="display:none"></div></div>';
    h += '<div id="pf_notice" role="alert"></div><div class="dlgbtns" style="justify-content:center;gap:10px">' +
      (isNew ? '<button class="btn green" id="pf_save_new">保存新增(S)</button>' : '') +
      '<button class="btn green" id="pf_save_close">保存关闭(O)</button>' +
      '<button class="btn gray" onclick="dlgClose()">关闭(E)</button></div>';
    dlgOpen(h);

    $('pf_img_up').onclick = function() { $('pf_img_file').click(); };
    $('pf_img_file').onchange = function() {
      const f = this.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = function() {
        const curImg = reader.result;
        if (curImg.length > 400000) { alert('图片太大, 请压缩后上传'); return; }
        $('pf_imgbox').innerHTML = '<img src="' + curImg + '" style="max-width:100%;max-height:100%">';
        window._prodTempImg = curImg;
        if (!isNew) api('/api/product_img/' + pid0, 'POST', { img: curImg });
      };
      reader.readAsDataURL(f);
    };
    $('pf_img_del').onclick = function() {
      $('pf_imgbox').innerHTML = '<span style="color:#bbb">商品图片</span>';
      window._prodTempImg = '';
      if (!isNew) api('/api/product_img/' + pid0, 'POST', { img: '' });
    };

    function collect() {
      return {
        code: $('pf_code').value.trim(), name: $('pf_name').value.trim(),
        pym: $('pf_pym').value.trim(), barcode: $('pf_barcode').value.trim(),
        spec: $('pf_spec').value.trim(), unit: $('pf_unit').value.trim(),
        color: $('pf_color').value.trim(), brand: $('pf_brand').value.trim(),
        sort: $('pf_sort').value, position: $('pf_position').value.trim(),
        supplier: $('pf_supplier').value,
        price_in: pageDecimal('pf_price_in'), price_maxin: pageDecimal('pf_price_maxin'),
        price_sale: pageDecimal('pf_price_sale'), price_sale2: pageDecimal('pf_price_sale2'),
        price_sale3: pageDecimal('pf_price_sale3'), price_sale4: pageDecimal('pf_price_sale4'),
        price_min: pageDecimal('pf_price_min'),
        lowqty: pageDecimal('pf_lowqty'), maxqty: pageDecimal('pf_maxqty'),
        discont_yn: parseInt($('pf_discont_yn').value || 0), stop: parseInt($('pf_stop').value || 0),
        sortcode: $('pf_sortcode').value.trim(),
        memo: $('pf_memo').value, memo2: $('pf_memo2').value, memo3: $('pf_memo3').value,
        memo4: $('pf_memo4').value, memo5: $('pf_memo5').value, memo6: $('pf_memo6').value
      };
    }
    function validate(d) {
      if (!d.code) { alert('产品编号必填'); return false; }
    if (!d.name) { alert('产品名称必填'); return false; }
    if (!d.pym) { alert('拼音码必填'); return false; }
    if (!d.unit) { alert('计量单位必填'); return false; }
    if (!d.sort) { alert('产品类别必填'); return false; }
      if (!d.name) { alert('产品名称必填'); return false; }
      return true;
    }
    const notice = $('pf_notice'), buttons = Array.from($('dlg').querySelectorAll('.dlgbtns button'));
    let saving = false;
    async function save(keepOpen) {
      if (saving || notice.textContent) return;
      saving = true;
      buttons.forEach(b=>b.disabled=true);
      try {
        const d = collect();
        if (!validate(d)) return;
        let newId = pid0;
        if (isNew) {
          if (opening) Object.assign(d, {
            init_wid: Number($('pf_init_wid').value),
            init_qty: pageDecimal('pf_init_qty'),
            init_price: pageDecimal('pf_init_price')
          });
          const r = await api('/api/products', 'POST', d);
          newId = r.id;
        } else {
          await changeProduct(r, d);
        }
        if (window._prodTempImg) {
          await api('/api/product_img/' + newId, 'POST', { img: window._prodTempImg });
          window._prodTempImg = '';
        }
        PROD_SELECTED = null;
        if (keepOpen) {
          ['pf_code','pf_name','pf_spec','pf_unit','pf_pym','pf_barcode','pf_color','pf_brand','pf_position','pf_sortcode'].forEach(function(id2) { if ($(id2)) $(id2).value = ''; });
          ['pf_price_in','pf_price_maxin','pf_price_sale','pf_price_sale2','pf_price_sale3','pf_price_sale4','pf_price_min','pf_lowqty','pf_maxqty','pf_init_qty','pf_init_price'].forEach(function(id2) { if ($(id2)) $(id2).value = '0'; });
          ['pf_memo','pf_memo2','pf_memo3','pf_memo4','pf_memo5','pf_memo6'].forEach(function(id2) { if ($(id2)) $(id2).value = ''; });
          $('pf_code').focus();
          if (refresh) await refresh();
          status('已保存 ' + d.code);
        } else {
          dlgClose();
          nav('products');
        }
      } catch(e) {
        if (!isNew && (e.stale || e.uncertain)) notice.textContent = e.message;
        else alert(e.message);
      } finally {
        saving = false;
        buttons.forEach(b=>b.disabled=!!notice.textContent && b.id==='pf_save_close');
      }
    }
    if ($('pf_save_new')) $('pf_save_new').onclick = function(){ save(true); };
    $('pf_save_close').onclick = function(){ save(false); };
  };

  window._prodTempImg = '';
  if (pid) {
    Promise.all([api('/api/products?review=1'),api('/api/product_img/' + pid)]).then(([rows, image])=>{
      const row = rows.find(x=>x.id===pid);
      if (!row?.expected) throw new Error('产品资料已变化，请刷新后核对');
      return loadAndShow(row, image.img);
    }).catch(e=>alert(e.message));
  } else {
    loadAndShow({}, '').catch(e=>alert(e.message));
  }
}

/* ---- 条码打印 ---- */
async function printProductBarcode(row, isCurrent, changed, failed) {
  let p;
  try {
    const rows = await api('/api/products?review=1&kw='+encodeURIComponent(row.code));
    p = rows.find(item=>item.id===row.id);
  } catch (e) {
    if (isCurrent()) failed(e);
    return;
  }
  if (!isCurrent()) return;
  if (!row.expected || p?.expected!==row.expected) {
    return changed('产品资料已变化，请重新选择后打印');
  }
  const w = window.open('', '_blank');
  if (!w) { alert('浏览器拦截了打印窗口'); return; }
  const doc = w.document;
  doc.write('<!doctype html><html><head><meta charset="utf-8"><title>条码打印</title></head><body>' +
    '<div style="text-align:center;font-family:SimSun;margin:10px">' +
    '<div style="font-size:15px;font-weight:bold">' + esc(p.name) + '</div>' +
    '<div>规格: ' + esc(p.spec || '-') + ' | 单位: ' + esc(p.unit || '-') + ' | 预设售价1: ' + jxcUI.num(p.price_sale) + '</div>' +
    '<svg id="bc"></svg><div style="font-size:12px">' + esc(p.code) + '</div></div></body></html>');
  doc.close();
  const library = doc.createElement('script');
  library.src = 'https://cdn.jsdelivr.net/npm/jsbarcode@3.11.6/dist/JsBarcode.all.min.js';
  library.onerror = () => doc.body.append('条码库加载失败，请检查网络后重试');
  library.onload = () => {
    if (w.closed) return;
    try {
      w.JsBarcode('#bc',p.barcode || p.code,{format:'CODE128',width:2,height:60,fontSize:14,displayValue:true});
    } catch (e) { doc.body.append('条码生成失败：'+e.message); return; }
    w.print();
  };
  doc.head.append(library);
}

/* ==== /static/newpages10.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次9: BOM查询/客户资料授权/客户料号维护 ================= */

/* ---- 产品BOM查询(只读) ---- */
async function _legacy_bomQueryPage_unused(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <span style="font-size:12px;color:#888">查询成品的材料组成(只读), 编辑请到 产品BOM</span>' +
    ' <select id="bq_pid"></select>' +
    ' <button class="btn" onclick="nav(\'bom_query\')">刷新</button>';
  const products = await apiGet('/api/products');
  $('bq_pid').innerHTML = products.map(function(r){ return '<option value="' + r.id + '">' + esc(r.code) + ' ' + esc(r.name) + '</option>'; }).join('');
  $('bq_pid').onchange = loadBQ;
  grid.innerHTML = '<div style="padding:10px;color:#888">选择成品查看BOM</div>';
  if (products.length) loadBQ();
  async function loadBQ() {
    const pid = parseInt($('bq_pid').value);
    const rows = await api('/api/bom/' + pid);
    const el = $('grid').querySelector('#bq_list') || grid;
    let h = '<table><tr><th>材料编码</th><th>材料名称</th><th>单位</th><th>单件用量</th><th>当前库存</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.mcode) + '</td><td>' + esc(r.mname) + '</td><td>' + esc(r.unit) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.stock_qty) + '</td></tr>';
    });
    el.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">该成品暂无BOM</div>');
    status('BOM材料: ' + rows.length + ' 种');
  }
}

/* ---- 客户资料授权(接洽权) ---- */
async function custAuthPage(bar, grid) {
  const users = await api('/api/users');
  const customers = await api('/api/customers');
  const userOpts = users.map(function(u2){ return '<option value="' + esc(u2.username) + '">' + esc(u2.username) + '(' + esc(u2.realname || '') + ')</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">客户资料授权</b>' +
    ' <span style="font-size:12px;color:#888">未勾选客户表示不限范围，管理员不受限制</span>';
  grid.innerHTML = '<div style="display:flex;gap:14px;padding:12px;align-items:flex-start">' +
    '<div style="width:220px"><b style="color:#2b528c">操作员</b>' +
    '<select id="ca_user" style="width:100%;padding:6px;margin:8px 0"><option value="">选择操作员...</option>' + userOpts + '</select>' +
    '<div id="ca_current"></div></div>' +
    '<div style="flex:1"><b style="color:#2b528c">客户名单(勾选=授权)</b>' +
    '<div id="ca_list" style="max-height:400px;overflow:auto;border:1px solid #dde3ea;border-radius:4px;padding:8px;margin-top:8px"></div>' +
    '<div class="dlgbtns"><button class="btn green" id="ca_save" disabled>保存授权</button></div></div></div>';
  const user = $('ca_user'), save = $('ca_save'), list = $('ca_list'), current = $('ca_current');
  let generation = 0, expected = null;
  user.onchange = loadAuth;
  save.onclick = async function() {
    const username = user.value;
    if (!username || !expected || save.disabled) return;
    const selected = Array.from(list.querySelectorAll('.ca_chk:checked'), chk => chk.dataset.cust);
    if (!selected.length && !confirm('不勾选客户将允许「' + username + '」接洽全部客户。确认保存？')) return;
    save.disabled = user.disabled = true;
    try {
      await api('/api/custauth', 'POST', {username, customers:selected, expected});
      alert('授权已保存：' + username + ' / ' + (selected.length ? selected.length + ' 个客户' : '不限客户'));
    } catch(e) { alert(e.message); }
    finally { user.disabled = false; await loadAuth(); }
  };
  async function loadAuth() {
    const request = ++generation, username = user.value;
    save.disabled = true;
    expected = null;
    list.innerHTML = '';
    current.textContent = '';
    if (!username) return;
    try {
      const authRows = await api('/api/custauth?username=' + encodeURIComponent(username));
      if (request !== generation) return;
      expected = authRows.map(r => r.customer);
      const allowed = new Set(expected);
      list.innerHTML = customers.map(function(c2) {
        return '<label style="display:block;padding:4px;font-size:13px"><input type="checkbox" class="ca_chk" data-cust="' + esc(c2.name) + '"' +
          (allowed.has(c2.name) ? ' checked' : '') + '> ' + esc(c2.name) + (c2.money ? ' <span style="color:#888">(应收' + jxcUI.money(c2.money) + ')</span>' : '') + '</label>';
      }).join('');
      current.textContent = allowed.size ? '已授权：' + allowed.size + ' 个客户' : '不限客户';
      save.disabled = false;
    } catch(e) { if (request === generation) current.textContent = e.message; }
  }
}

/* ---- 客户料号维护 ---- */
function partnoPage(bar, grid) {
  return customerItemPage(bar, grid, 'partno');
}

function customerItemPage(bar, grid, key) {
  const editor = customerItemEditor(key);
  bar.innerHTML = '<b>'+editor.title+'</b> <button class="btn">刷新</button>';
  const refresh = bar.querySelector('button');
  grid.innerHTML = `<div style="padding:12px">
    <div class="vcfg-form">
      <label>客户 <select aria-label="客户"></select></label>
      <label>商品 <select aria-label="商品"></select></label>
      <label>${editor.label} <input aria-label="${editor.label}" ${editor.price?'inputmode="decimal"':''}></label>
      <button class="btn green">保存</button>
      <label>查看客户 <select aria-label="查看客户"></select></label>
    </div><p role="status"></p><div class="item-list"></div></div>`;
  const [customer,product,filter] = grid.querySelectorAll('select');
  const input = grid.querySelector('input'), save = grid.querySelector('button');
  const notice = grid.querySelector('[role=status]'), list = grid.querySelector('.item-list');
  const options = items => items.map(r=>`<option value="${esc(r.value)}">${esc(r.label)}</option>`).join('');
  function render() {
    if (!list.isConnected) return;
    grid.querySelector('.vcfg-form').style.display = editor.masked ? 'none' : '';
    customer.innerHTML = '<option value="">选择客户</option>'+options(editor.customers);
    product.innerHTML = '<option value="">选择商品</option>'+options(editor.products);
    filter.innerHTML = '<option value="">全部</option>'+options(editor.customers);
    customer.value = editor.customer;
    product.value = editor.pid || '';
    filter.value = editor.viewCust;
    input.value = editor.draft;
    notice.textContent = editor.notice || editor.current;
    notice.style.color = editor.notice ? '#b42318' : '';
    refresh.disabled = editor.saving || editor.loading;
    customer.disabled = product.disabled = editor.locked;
    filter.disabled = editor.locked || editor.selecting;
    input.disabled = editor.locked || !editor.pair;
    save.disabled = !editor.ready;
    list.innerHTML = `<table><tr><th>客户</th><th>商品编码</th><th>商品名称</th><th>${editor.label}</th><th>操作</th></tr>`+
      editor.rows.map(r=>`<tr><td>${esc(r.customer)}</td><td>${esc(r.code)}</td><td>${esc(r.name)}</td>
        <td>${esc(editor.display(r[editor.field]))}</td><td><button class="btn red">删除</button></td></tr>`).join('')+'</table>';
    list.querySelectorAll('button').forEach((button,i)=>{
      const row = editor.rows[i];
      button.disabled = editor.locked || editor.selecting;
      button.onclick = ()=>run(editor.change(row, text=>confirm(text)));
    });
  }
  async function run(action) {
    render();
    try { await action; } catch (e) { alert(e.message); }
    render();
  }
  customer.onchange = product.onchange = ()=>{
    editor.customer = customer.value;
    editor.pid = Number(product.value) || null;
    run(editor.load('select'));
  };
  filter.onchange = ()=>{ editor.viewCust = filter.value; run(editor.load('filter')); };
  input.oninput = ()=>{ editor.draft = input.value; save.disabled = !editor.ready; };
  save.onclick = ()=>run(editor.change(null, text=>confirm(text)));
  refresh.onclick = ()=>run(editor.load());
  document.addEventListener('jxc-pane-show',()=>{
    if (list.isConnected) run(editor.resume());
  });
  return run(editor.load());
}

/* ==== /static/newpages11.js ==== */
/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* ================= 老板看板 图表化(覆盖旧版) ================= */

function _dashCard(label, value, color, sub) {
  return '<div style="background:' + color + ';color:#fff;border-radius:8px;padding:16px 8px;text-align:center;overflow-wrap:anywhere">' +
    '<div style="font-size:12px;opacity:.85">' + label + '</div>' +
    '<div style="font-size:' + (String(value).length > 9 ? 18 : 23) + 'px;font-weight:bold;margin-top:6px;font-variant-numeric:tabular-nums">' + value + '</div>' +
    (sub ? '<div style="font-size:11px;opacity:.8;margin-top:2px">' + sub + '</div>' : '') + '</div>';
}
function _dashDonut(pct, label, color) {
  const pctText = jxcUI.num(pct) + '%';
  // 只限制圆弧的绘制范围，完整百分数在圆下显示，避免长小数被压缩成极小字号。
  const fill = Math.min(100, Math.max(0, pct));
  return '<div style="text-align:center;min-width:0">' +
    '<svg role="img" aria-label="' + label + '" width="110" height="110" viewBox="0 0 110 110">' +
    '<circle cx="55" cy="55" r="42" fill="none" stroke="#e3e8ee" stroke-width="12"/>' +
    '<circle cx="55" cy="55" r="42" pathLength="100" fill="none" stroke="' + color + '" stroke-width="12" ' +
    'stroke-dasharray="' + fill + ' 100" transform="rotate(-90 55 55)"/>' +
    '<text x="55" y="59" text-anchor="middle" font-size="12" fill="#475569">' + label + '</text></svg>' +
    '<div style="font-size:17px;font-weight:bold;font-variant-numeric:tabular-nums;overflow-wrap:anywhere">' + pctText + '</div></div>';
}
function _dashBars(items, color, fmt) {
  const max = Math.max.apply(null, items.map(function(x){ return x.v; }).concat([1]));
  return items.map(function(x) {
    const w = Math.max(0, x.v / max * 100);
    return '<div style="display:flex;align-items:center;margin:5px 0">' +
      '<div style="width:90px;font-size:12px;color:#555;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="' + esc(x.name) + '">' + esc(x.name) + '</div>' +
      '<div style="flex:1;background:#eef1f5;border-radius:3px;height:18px;margin:0 6px">' +
      '<div style="width:' + w + '%;background:' + color + ';height:18px;border-radius:3px"></div></div>' +
      '<div style="min-width:0;max-width:58%;overflow-wrap:anywhere;text-align:right;font-size:12px;font-weight:bold;font-variant-numeric:tabular-nums">' + (fmt || (function(v){ return v; }))(x.v) + '</div></div>';
  }).join('');
}
function _dashTrendSVG(trend) {
  const W = 680, H = 220, P = 36;
  const max = Math.max.apply(null, trend.map(function(t){ return Math.max(t.sale, t.purchase, t.expense); }).concat([1]));
  const n = trend.length;
  const step = (W - P * 2) / (n - 1 || 1);
  function pts(key) {
    return trend.map(function(t, i) {
      const x = P + i * step;
      const y = H - P - (t[key] / max) * (H - P * 2);
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
  }
  let grid = '';
  for (let g = 0; g <= 4; g++) {
    const gy = P + (H - P * 2) * g / 4;
    grid += '<line x1="' + P + '" y1="' + gy + '" x2="' + (W - P) + '" y2="' + gy + '" stroke="#eef1f5"/>';
  }
  let labels = '';
  trend.forEach(function(t, i) {
    if (i % 2 === 0 || i === n - 1) labels += '<text x="' + (P + i * step) + '" y="' + (H - 12) + '" text-anchor="middle" font-size="10" fill="#888">' + esc(t.month) + '</text>';
  });
  return '<svg width="100%" viewBox="0 0 ' + W + ' ' + H + '">' + grid +
    '<polyline points="' + pts('sale') + '" fill="none" stroke="#3a6ea5" stroke-width="2.5"/>' +
    '<polyline points="' + pts('purchase') + '" fill="none" stroke="#27863f" stroke-width="2"/>' +
    '<polyline points="' + pts('expense') + '" fill="none" stroke="#c0392b" stroke-width="2"/>' +
    labels + '</svg>' +
    '<div style="text-align:center;font-size:12px"><span style="color:#3a6ea5">■ 销售</span> ' +
    '<span style="color:#27863f">■ 采购</span> <span style="color:#c0392b">■ 费用</span> <span style="color:#888">(纵轴上限 ' + jxcUI.num(max) + ')</span></div>';
}

async function dashboardPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">老板看板</b>' +
    ' <button class="btn" onclick="nav(\'dashboard\')">刷新</button>' +
    ' <button class="btn gray" id="dash_goal_btn">目标设置</button>' +
    ' <span style="font-size:12px;color:#888">数据实时统计</span>';
  const d = await api('/api/dashboard2');
  const fmt = function(v) { return (typeof v === 'number' ? jxcUI.money(v) : v); };

  // 目标设置对话框
  $('dash_goal_btn').onclick = function() {
    dlgOpen('<h3>本月目标设置</h3><div class="frm">' +
      '<label>销售目标</label><input id="g_sale" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_sale)) + '">' +
      '<label>利润目标</label><input id="g_profit" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_profit)) + '">' +
      '<label>采购目标</label><input id="g_purchase" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_purchase)) + '">' +
      '</div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button>' +
      '<button class="btn green" id="g_save">保存</button></div>');
    $('g_save').onclick = function() {
      api('/api/sysconfig', 'POST', { kv: { dash_goal_sale: jxcUI.num(pageDecimal('g_sale')),
        dash_goal_profit: jxcUI.num(pageDecimal('g_profit')), dash_goal_purchase: jxcUI.num(pageDecimal('g_purchase')) } })
        .then(function(){ dlgClose(); nav('dashboard'); }).catch(function(e){ alert(e.message); });
    };
  };

  // 卡片区
  const longTotal = [d.month_sale, d.today_sale, d.huikuan, d.purchase_total, d.gross, d.receivable, d.payable]
    .some(v => String(fmt(v)).length > 9);
  // 各组保持成行，窄屏按 6→3→2、4→2→1 列切换，避免末尾留下单张卡片。
  let h = `<style>
    #grid .dash-totals {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));padding:12px;gap:10px}
    #grid .dash-totals.long {grid-template-columns:repeat(3,minmax(0,1fr))}
    #grid .dash-overview {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;padding:0 12px 12px;overflow-wrap:anywhere}
    @media (max-width:820px) {
      #grid .dash-totals {grid-template-columns:repeat(3,minmax(0,1fr))}
      #grid .dash-overview {grid-template-columns:repeat(2,minmax(0,1fr))}
    }
    @media (max-width:625px) {
      #grid .dash-totals,#grid .dash-totals.long {grid-template-columns:repeat(2,minmax(0,1fr))}
    }
    @media (max-width:440px) {
      #grid .dash-overview {grid-template-columns:1fr}
    }
  </style><div class="dash-totals${longTotal ? ' long' : ''}">` +
    _dashCard('销售总额(本月)', fmt(d.month_sale), '#3a6ea5', '今日 ' + fmt(d.today_sale)) +
    _dashCard('回款总额', fmt(d.huikuan), '#16a085') +
    _dashCard('采购总额', fmt(d.purchase_total), '#27863f') +
    _dashCard('毛利总额', fmt(d.gross), '#8e44ad') +
    _dashCard('应收款', fmt(d.receivable), '#c0392b') +
    _dashCard('应付款', fmt(d.payable), '#e67e22') + '</div>';

  // 目标达成 + 毛利率/回款率 + 库存健康
  function goalBar(label, actual, goal, color) {
    const p = goal <= 0 ? 0 : actual >= goal ? 100 : jxcAmount.ratio(jxcUI.num(actual) + 'e2', goal);
    return '<div style="margin:8px 0"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px;font-size:12px">' +
      '<span>' + label + '</span><span>' + fmt(actual) + ' / 目标 ' + fmt(goal) + '</span></div>' +
      '<div style="background:#eef1f5;border-radius:4px;height:16px;margin-top:3px">' +
      '<div style="width:' + Math.max(0, p) + '%;background:' + color + ';height:16px;border-radius:4px"></div></div>' +
      '<div style="text-align:right;font-size:11px;color:#888">' + jxcUI.num(p) + '% / 目标 100%</div></div>';
  }
  h += '<div class="dash-overview">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">📊 目标达成</b>' +
    goalBar('销售目标', d.month_sale, d.goal_sale || 0, '#3a6ea5') +
    goalBar('利润目标', d.month_profit, d.goal_profit || 0, '#27863f') +
    goalBar('采购目标', d.purchase_total, d.goal_purchase || 0, '#e67e22') + '</div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px;text-align:center"><b style="color:#2b528c">毛利率</b>' +
    '<div style="display:flex;justify-content:center;margin-top:8px">' + _dashDonut(d.margin_rate, '毛利/销售额', '#8e44ad') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px;text-align:center"><b style="color:#2b528c">回款率</b>' +
    '<div style="display:flex;justify-content:center;margin-top:8px">' + _dashDonut(d.huikuan_rate, '回款/销售额', '#16a085') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">库存健康</b>' +
    '<div style="font-size:13px;line-height:2.1;margin-top:6px">库存资金占用<br><b style="color:#3a6ea5;font-size:18px">¥' + fmt(d.stock_value) + '</b><br>' +
    '周转天数 <span style="display:inline-block;max-width:100%"><b>' + jxcUI.num(d.turnover_days) + '</b> 天</span><br>库存 SKU 数 <b>' + d.sku_count + '</b> 种<br>' +
    '缺货 SKU 数 <b style="color:#c0392b">' + (d.out_sku || 0) + '</b> 种<br>' +
    '呆滞金额 <b style="color:' + (d.stale_value > d.stock_value * 0.3 ? '#c0392b' : '#333') + '">¥' + fmt(d.stale_value) + '</b></div></div></div>';

  // 销售闭环 + 客户/供应商排行
  const loopMax = Math.max(d.loop_order, d.loop_out, d.loop_pay, 0) || 1;
  function loopBar(label, v, color) {
    // 标签与金额独立于进度条。零值不画色块，极小值也不会压缩文字。
    const w = Math.max(0, v / loopMax * 100);
    return '<div style="margin:12px 0"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px;font-size:13px;margin-bottom:5px">' +
      '<span>' + label + '</span><b style="font-variant-numeric:tabular-nums">¥' + fmt(v) + '</b></div>' +
      '<div aria-hidden="true" style="background:#eef1f5;border-radius:4px;height:10px">' +
      '<div style="background:' + color + ';border-radius:4px;height:100%;width:' + w + '%"></div></div></div>';
  }
  h += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));overflow-wrap:anywhere;gap:12px;padding:0 12px 12px">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">销售闭环 (订单→出库→收款)</b><div style="margin-top:8px">' +
    loopBar('销售订单', d.loop_order, '#3a6ea5') + loopBar('销售出库', d.loop_out, '#27863f') + loopBar('销售收款', d.loop_pay, '#16a085') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">客户排行</b><div style="margin-top:8px">' +
    _dashBars(d.cust_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#3a6ea5', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">供应商排行</b><div style="margin-top:8px">' +
    _dashBars(d.supp_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#27863f', fmt) + '</div></div></div>';

  // 业务员 + 热销 + 月度趋势
  h += '<div style="display:grid;grid-template-columns:1fr 1fr 1.4fr;gap:12px;padding:0 12px 12px">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">业务员销售排行</b><div style="margin-top:8px">' +
    _dashBars(d.staff_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#8e44ad', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">热销商品 TOP</b><div style="margin-top:8px">' +
    _dashBars(d.hot_prod.map(function(x){ return { name: x.name, v: x.amount }; }), '#e67e22', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">月度趋势 (近12月 销售/采购/费用)</b><div style="margin-top:8px">' +
    _dashTrendSVG(d.trend) + '</div></div></div>';

  // 低库存
  h += '<div style="padding:0 12px 12px"><div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px">' +
    '<b style="color:#2b528c">⚠ 库存预警 (≤5)</b><table style="margin-top:6px"><tr><th>编码</th><th>商品</th><th>库存</th></tr>';
  d.low_stock.forEach(function(r) {
    h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td style="text-align:right;color:' + (r.qty <= 0 ? '#c0392b;font-weight:bold' : '#e67e22') + '">' + jxcUI.num(r.qty) + '</td></tr>';
  });
  h += '</table>' + (d.low_stock.length ? '' : '<div style="color:#27863f;padding:6px">库存充足</div>') + '</div></div>';

  grid.innerHTML = h;
  grid.style.height = '';
  grid.parentElement.style.overflow = '';
  status('数据更新于 ' + new Date().toLocaleString());
}

/* ==== /static/newpages12.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 开单页 易特化 (采购入库单/销售出库单) ================= */

async function billStockRows() {
  if (!ME || !navGuard('stock', true)) return null;
  return apiGet('/api/stock?for_bill=1').catch(() => null);
}

function billProductMatches(products, input, {includeSpec=false}={}) {
  // 条码须保留大小写和前导零。其它匹配仍然参与选品，避免重名时直接选错行。
  const kw = input.toLowerCase();
  return products.filter(p => p.barcode === input ||
    (p.code || '').toLowerCase() === kw || (p.pym || '').toLowerCase() === kw ||
    (p.name || '').toLowerCase().includes(kw) || (includeSpec && (p.spec || '').toLowerCase().includes(kw)));
}

async function countChoices(wid) {
  const rows = await apiGet('/api/check/options?wid=' + wid);
  if (!Array.isArray(rows) || rows.some(r => !Number.isSafeInteger(r?.id) || r.id <= 0 ||
      !/^[a-f0-9]{64}$/.test(r.count_version) ||
      (rows[0].available === null ? r.available !== null : !Number.isFinite(r.available)))) {
    throw new Error('盘点数据不完整，请重新载入或升级服务');
  }
  return rows;
}

function renderBlindCount(box, rows) {
  box.innerHTML = '<table><tr><th>编码</th><th>名称</th><th>规格</th><th>单位</th><th>实盘数量</th></tr>' +
    rows.map(p => '<tr><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') +
      '</td><td>' + esc(p.unit || '') + '</td><td><input type="number" step="any" min="0" data-pid="' +
      p.id + '" data-version="' + p.count_version + '" placeholder="未盘点" aria-label="实盘数量" style="width:156px"></td></tr>').join('') + '</table>';
}

// null 是无权查看或读取失败，只有成功返回的空列表才意味着零库存。
function bindBillProductHints(products, warehouseId = 'be_wid', initialRows) {
  const input = $('be_quick');
  const warehouse = $(warehouseId);
  const byId = new Map(products.map(p => [p.id, p]));
  const byWarehouse = new Map();
  const empty = new Map();
  const list = document.createElement('datalist');
  list.id = 'be_prod_dl';
  document.getElementById(list.id)?.remove();
  input.insertAdjacentElement('afterend', list);
  input.setAttribute('list', list.id);
  let loaded = false;
  let request = 0;

  function stock() { return loaded && billWarehouses.valid(warehouse) ? byWarehouse.get(Number(warehouse.value)) || empty : null; }
  function quantity(pid) {
    const quantities = stock();
    return quantities ? jxcUI.num(quantities.get(pid) ?? 0) : '—';
  }
  function refresh() {
    if (!input.isConnected) return;
    const quantities = stock();
    list.innerHTML = products.map(p => {
      const hint = quantities ? ' 库存 ' + jxcUI.num(quantities.get(p.id) ?? 0) : '';
      return '<option value="' + esc(p.pym || p.code) + '">' + esc(p.code) + ' ' +
        esc(p.name) + ' ' + esc(p.pym || '') + hint + '</option>';
    }).join('');
  }
  function index(rows) {
    if (!input.isConnected) return;
    byWarehouse.clear();
    loaded = Array.isArray(rows);
    for (const row of loaded ? rows : []) {
      if (!byWarehouse.has(row.wid)) byWarehouse.set(row.wid, new Map());
      byWarehouse.get(row.wid).set(row.pid, row.qty);
    }
    refresh();
  }
  async function reload() {
    const id = ++request;
    const token = TOKEN;
    index(null);
    const rows = await billStockRows();
    if (id === request && token === TOKEN) index(rows);
  }
  function setProducts(rows) {
    products = rows;
    byId.clear();
    for (const p of rows) byId.set(p.id,p);
    return reload();
  }
  warehouse.addEventListener('change', refresh);
  if (initialRows === undefined) reload();
  else index(initialRows);
  return {byId, stock, quantity, refresh, reload, setProducts, get products() { return products; }};
}

const BE_CFG = {
  purchase: { title: '采购入库单', api: '/api/purchase', partner: '供应商', partnerSrc: 'suppliers',
              priceLabel: '进价', dateLabel: '入库日期', queryDate: 'q_cg_in', billPrefix: 'CG' },
  sale:     { title: '销售出库单', api: '/api/sale', partner: '客户', partnerSrc: 'customers',
              priceLabel: '售价', dateLabel: '出库日期', queryDate: 'q_xs_out', billPrefix: 'XS' }
};

let BE = null;

function beState(kind) {
  BE = { kind: kind, mode: 'new', num: '', items: [], bills: [], idx: -1 };
  window.BE = BE;
}

async function billEntryPage(kind, bar, grid) {
  const cfg = BE_CFG[kind];
  beState(kind);
  if (!WAREHOUSES.length) await loadWarehouses();
  const [products, partners, accounts] = await Promise.all([
    apiGet('/api/products'), apiGet('/api/' + cfg.partnerSrc + '?for_bill=1'),
    navGuard(kind==='sale'?'shoukuan':'fukuan',true) ? apiGet('/api/bank/accounts') : []]);
  const today = jxcUI.today();
  const partOpts = partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  const acctOpts = '<option value="">未指定账户</option>'+accounts.map(a=>'<option '+(a.stop?'disabled ':'')+'value="'+esc(a.name)+'">'+esc(a.name)+'</option>').join('');

  bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
    ' <button class="btn green" id="be_save">保存</button>' +
    ' <button class="btn" id="be_audit">审核</button>' +
    ' <button class="btn" id="be_unaudit">反审</button>' +
    ' <button class="btn gray" id="be_print">' + (kind === "sale" ? "打印销售单" : "打印") + '</button>' +
    (kind === "sale" ? ' <button class="btn gray" id="be_print_ship">打印发货单</button>' : '') +
    ' <button class="btn" id="be_prev">上一单</button>' +
    ' <button class="btn" id="be_next">下一单</button>' +
    ' <button class="btn" id="be_query">单据查询</button>' +
    ' <button class="btn gray" onclick="nav(\'' + kind + '\')">重置</button>' +
    ' <span id="be_mode" style="font-size:12px;color:#888"></span>';

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + cfg.title + '</b>' +
    '<span id="be_audit_badge" style="background:#e67e22;color:#fff;padding:2px 10px;border-radius:3px;font-size:13px">待审核</span>' +
    '<label style="font-size:13px">' + cfg.dateLabel + '</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">付款日期</label><input id="be_paydate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">自定义单号</label><input id="be_custom" style="width:120px" placeholder="可空">' +
    '<label style="font-size:13px">单据编号</label><input id="be_num" readonly placeholder="保存时生成" style="width:140px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + cfg.partner + '</label><select id="be_partner"><option value="">(未选择)</option>' + partOpts + '</select>' +
    '<label style="text-align:right;color:#555">联系人</label><input id="be_contact">' +
    '<label style="text-align:right;color:#555">手机</label><input id="be_mobile">' +
    '<label style="text-align:right;color:#555">开票类型</label><select id="be_invtype"><option>未开票</option><option>已开票</option></select>' +
    '<label style="text-align:right;color:#555">仓库</label><select id="be_wid"></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">' + (kind==='sale'?'收款':'付款') + '账户</label><select id="be_account">' + acctOpts + '</select>' +
    '<label style="text-align:right;color:#555">交易类型</label><select id="be_dealtype"><option>现结</option><option>赊账</option></select>' +
    '</div>' +
    '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:8px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<span style="color:#555">可输入产品编号、条码、名称、规格或拼音码查询</span>' +
    '<input id="be_quick" placeholder="编号/条码/名称/拼音码" style="width:200px">' +
    '<label style="color:#555">数量:</label><input id="be_qty" type="number" step="any" value="1" style="width:105px">' +
    '<button class="btn green" id="be_addq">回车添加</button>' +
    '<button class="btn green" id="be_addrow">添加空白行</button>' +
    '<button class="btn" id="be_pick">选择产品明细</button></div>' +
    '<div id="be_items" style="min-height:180px;max-height:380px;overflow:auto"></div>' +
    '<div style="background:#e8f0fb;border:1px solid #c8d8ec;border-radius:4px;padding:8px 12px;margin-top:6px;font-size:14px">' +
    '<b>合计:</b> 数量 <b id="be_tqty">0</b>　金额 <b id="be_tamt" style="color:#c0392b">0.00</b></div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-top:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">应付</label><input id="be_payable" readonly value="0.00" style="background:#fdf6e3">' +
    '<label style="text-align:right;color:#555">已付/预付</label><input id="be_paid" type="number" step="any" value="0">' +
    '<label style="text-align:right;color:#555">运费</label><input id="be_freight" type="number" step="any" value="0">' +
    '<label style="text-align:right;color:#555">杂费</label><input id="be_misc" type="number" step="any" value="0">' +
    '<label style="text-align:right;color:#555">优惠</label><input id="be_disc" type="number" step="any" value="0">' +
    '<label style="text-align:right;color:#555">制单</label><input id="be_maker" readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo" style="grid-column:2/7">' +
    '</div>';

  // 供应商选择 → 自动带联系人/手机
  const partnerByName = new Map(partners.map(p => [p.name, p]));
  $('be_partner').onchange = function() {
    const p = partnerByName.get($('be_partner').value);
    if (p) { $('be_contact').value = p.person || ''; $('be_mobile').value = p.mobile || ''; }
  };

  // 快速录入: 回车搜索
  billWarehouses.fill($('be_wid'));
  $('be_wid').addEventListener('change',updateMode);
  const hints = bindBillProductHints(products);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw,{includeSpec:true});
    if (hits.length === 1) { beAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) { bePickFrom(hits, qty); $('be_quick').value = ''; }
    else { alert('未找到产品: ' + kw); }
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_addrow').onclick = function(){ beAddBlank(); };
  $('be_pick').onclick = function(){ bePickFrom(products, 1); };

  // 工具条
  $('be_save').onclick = beSave;
  $('be_audit').onclick = function(){ beAudit('audit'); };
  $('be_unaudit').onclick = function(){ beAudit(BE.audit==='审批中'?'recall':'reverse'); };
  $('be_print').onclick = bePrint;
  if (kind === 'sale') $('be_print_ship').onclick = bePrintShip;
  $('be_query').onclick = function(){ nav(cfg.queryDate); };

  // 上一单/下一单
  const bills = await api(cfg.api);
  BE.bills = bills.map(function(x){ return x.num; });
  $('be_prev').onclick = function() { beNav(-1); };
  $('be_next').onclick = function() { beNav(1); };

  beAddBlank();
  updateMode();

  function updateMode() {
    $('be_mode').textContent = BE.mode === 'edit' ? ('编辑单据: ' + BE.num) : '';
    $('be_audit_badge').textContent = BE.stale ? '待核对' : BE.mode === 'edit' ? BE.audit || '已保存' : '待保存';
    $('be_save').disabled = !!BE.busy || !billWarehouses.valid($('be_wid')) || (BE.mode==='edit' && !BE.editExpected);
    $('be_audit').disabled = !!BE.busy || BE.review?.action!=='audit';
    $('be_unaudit').textContent = BE.audit==='审批中'?'撤回审批':'反审';
    $('be_unaudit').disabled = !!BE.busy || !['recall','reverse'].includes(BE.review?.action);
  }

  function beNav(dir) {
    if (BE.busy || (BE.stale && !confirm('放弃当前修改并重新读取单据？'))) return;
    if (!BE.bills.length) { alert('暂无已保存单据'); return; }
    if (BE.mode !== 'edit') { BE.idx = BE.bills.length - 1; }
    else { BE.idx += dir; if (BE.idx < 0) BE.idx = 0; if (BE.idx >= BE.bills.length) BE.idx = BE.bills.length - 1; }
    beLoad(BE.bills[BE.idx]).catch(e=>alert(e.message));
  }

  async function beLoad(num) {
    BE.review=null; BE.editExpected=''; BE.busy=true;
    updateMode();
    let d;
    try { d = await api(cfg.api + '/' + encodeURIComponent(num)); }
    finally { BE.busy=false; updateMode(); }
    const head = d.head, items = d.items;
    if (head?.num!==num || !Array.isArray(items)) throw new Error('原单不匹配，请重新查询');
    BE.mode = 'edit'; BE.num = num;
    BE.stale=false; BE.editExpected=d.changes?.edit;
    BE.audit=head.audit || '待审核'; BE.review=d.review;
    $('be_num').value = head.num;
    $('be_mdate').value = head.mdate;
    if ($('be_paydate')) $('be_paydate').value = head.pay_date || head.mdate;
    $('be_custom').value = head.custom_num || '';
    $('be_partner').value = (kind === 'sale') ? (head.customer || '') : (head.supplier || '');
    $('be_contact').value = head.contact || '';
    $('be_mobile').value = head.mobile || '';
    $('be_invtype').value = head.invoice_type || '未开票';
    billWarehouses.restore($('be_wid'),head.wid);
    hints.refresh();
    $('be_keyman').value = head.keyman || '';
    $('be_account').value = head.pay_account || '';
    $('be_dealtype').value = head.deal_type || '现结';
    $('be_paid').value = jxcUI.num(jxcAmount.check(head.paid));
    $('be_freight').value = jxcUI.num(jxcAmount.check(head.freight));
    $('be_misc').value = jxcUI.num(jxcAmount.check(head.misc_fee));
    $('be_disc').value = jxcUI.num(jxcAmount.check(head.discount));
    $('be_memo').value = head.memo || '';
    $('be_audit_badge').textContent = head.audit || '待审核';
    BE.items = items.map(function(it) {
      return { pid: it.pid, pcode: it.pcode, pname: it.pname, unit: it.unit || '', spec: it.spec || '',
               color: it.color || '', brand: it.brand || '', qty: it.qty,
               price: it.price, discont: it.discont ?? 100, memo: it.memo || '', batchno:it.batchno || '' };
    });
    updateMode();
    beRender();
    status('已载入单据 ' + num + ' (修改后保存即更新)');
  }

  function beAddBlank() { BE.items.push({ pid: 0, pcode: '', pname: '', unit: '', spec: '', color: '', brand: '', qty: 1, price: 0, memo: '' }); beRender(); }
  function beAddItem(p, qty) {
    const row = BE.items.find(function(x){ return !x.pid; });
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '',
                   color: p.color || '', brand: p.brand || '', qty: qty,
                   price: kind === 'purchase' ? p.price_in : p.price_sale, memo: '' };
    if (row) Object.assign(row, data); else BE.items.push(data);
    beRender();
  }
  function bePickFrom(list, qty) {
    const d2 = document.getElementById('dlg');
    d2.innerHTML = '<h3>选择产品 (' + list.length + ' 个匹配)</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选择</th><th>编号</th><th>名称</th><th>规格</th><th>' + cfg.priceLabel + '</th></tr>' +
      list.map(function(p) {
        return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td>' +
          '<td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + jxcUI.num(p.price_sale) + '</td></tr>';
      }).join('') + '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>';
    dlgOpen(d2.innerHTML);
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        dlgClose();
        if (p) { beAddItem(p, pageDecimal('be_qty', 1)); }
      };
    });
  }
  window.beRender = beRender;
  window.BE = BE;
  function beRender() {
    const box = $('be_items');
    let h = '<table><tr><th>序</th><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>颜色</th><th>品牌</th>' +
      '<th>数量</th><th>单价</th><th>金额</th><th>备注</th><th>删除</th></tr>';
    BE.items.forEach(function(it, i) {
      h += '<tr><td style="text-align:center">' + (i + 1) + '</td>' +
        '<td><input value="' + esc(it.pcode) + '" style="width:90px" onchange="BE.items[' + i + '].pcode=this.value"></td>' +
        '<td><input value="' + esc(it.pname) + '" style="width:150px" onchange="BE.items[' + i + '].pname=this.value"></td>' +
        '<td><input value="' + esc(it.unit) + '" style="width:50px" onchange="BE.items[' + i + '].unit=this.value"></td>' +
        '<td><input value="' + esc(it.spec) + '" style="width:60px" onchange="BE.items[' + i + '].spec=this.value"></td>' +
        '<td><input value="' + esc(it.color) + '" style="width:50px" onchange="BE.items[' + i + '].color=this.value"></td>' +
        '<td><input value="' + esc(it.brand) + '" style="width:60px" onchange="BE.items[' + i + '].brand=this.value"></td>' +
        '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,BE.items[' + i + '],beTotals)"></td>' +
        '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,BE.items[' + i + '],beTotals)"></td>' +
        '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
        '<td><input value="' + esc(it.memo) + '" style="width:80px" onchange="BE.items[' + i + '].memo=this.value"></td>' +
        '<td><button class="btn red" style="padding:1px 6px" onclick="BE.items.splice(' + i + ',1);beRender()">删</button></td></tr>';
    });
    window.BE = BE;
    box.innerHTML = h + '</table>';
    beTotals();
  }

  window.beTotals = beTotals;
  function beTotals() {
    const items = BE.items.filter(x => x.pid);
    $('be_tqty').textContent = jxcUI.preview(() => jxcUI.num(jxcAmount.sumText(items.map(it => jxcAmount.check(it.qty)))));
    const total = () => jxcUI.sum(items, pageLineTotal);
    $('be_tamt').textContent = jxcUI.preview(() => jxcUI.money(total()));
    $('be_payable').value = jxcUI.preview(() => jxcUI.money(jxcAmount.net(
      total(), pageDecimal('be_freight'), pageDecimal('be_misc'), pageDecimal('be_disc'))));
  }
  for (const id of ['be_freight', 'be_misc', 'be_disc']) $(id).oninput = beTotals;

  function beCollect() {
    return {
      mdate: $('be_mdate').value, [kind==='sale'?'customer':'supplier']: $('be_partner').value, wid: parseInt($('be_wid').value),
      keyman: $('be_keyman').value, paytype: $('be_dealtype').value === '赊账' ? '挂账' : $('be_way') ? '现金' : '现金',
      paid: pageDecimal('be_paid'), memo: $('be_memo').value,
      custom_num: $('be_custom').value, pay_date: $('be_paydate').value,
      invoice_type: $('be_invtype').value, deal_type: $('be_dealtype').value,
      contact: $('be_contact').value, mobile: $('be_mobile').value, pay_account: $('be_account').value,
      freight: pageDecimal('be_freight'), misc_fee: pageDecimal('be_misc'),
      discount: pageDecimal('be_disc'),
      items: pageDocumentLines(BE.items).map(function(x) {
        return { pid: x.pid, qty: x.qty, price: x.price, discont:x.discont ?? 100, memo: x.memo, batchno:x.batchno || '' };
      })
    };
  }

  function beSave() {
    if (BE.busy || !billWarehouses.valid($('be_wid')) || (BE.mode==='edit' && !BE.editExpected)) return;
    if (!$('be_partner').value) return alert('请选择' + cfg.partner);
    const body = beCollect();
    if (Math.min(body.freight,body.misc_fee,body.discount,body.paid)<0) { alert('费用、优惠及已收付金额不能为负数'); return; }
    if (jxcAmount.net(jxcUI.sum(body.items, pageLineTotal), body.freight, body.misc_fee, body.discount)<0) {
      alert('优惠不能超过本单金额'); return;
    }
    if (!body.items.length) { alert('没有有效明细行'); return; }
    if (body.paid>0 && !body.pay_account && !confirm('未指定账户，'+jxcUI.money(body.paid)+' 元将记为随单收付待核。继续保存吗？')) return;
    BE.busy=true;
    updateMode();
    const req = (BE.mode === 'edit') ? api(cfg.api + '/' + encodeURIComponent(BE.num), 'PUT', body, BE.editExpected) : api(cfg.api, 'POST', body);
    req.then(function(r) {
      alert('已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total));
      if (BE.mode !== 'edit') { BE.num = r.num; $('be_num').value = r.num; }
      BE.mode = 'edit';
      if (BE.bills.indexOf(BE.num) === -1) BE.bills.push(BE.num);
      updateMode();
      return beLoad(BE.num);
    }).catch(function(e) {
      if (BE.mode==='edit' && (e.stale || e.uncertain)) {
        BE.stale=true; BE.editExpected=''; BE.review=null;
      }
      alert(e.message);
    }).finally(()=>{ BE.busy=false; updateMode(); });
  }

  async function beAudit(action) {
    if (BE.busy || BE.mode !== 'edit' || BE.review?.action!==action) return;
    const num=BE.num, body=BE.review;
    if (action!=='audit' && !confirm($('be_unaudit').textContent+' '+num+'？库存和往来不变。')) return;
    BE.review=null; BE.editExpected=''; BE.busy=true;
    updateMode();
    try { await api(cfg.api + '/' + encodeURIComponent(num) + '/audit', 'POST', body); }
    catch(e) { alert(e.message); }
    if (BE.num===num) await beLoad(num).catch(e=>alert(e.message));
  }

  function bePrint() {
    if (BE.mode !== 'edit') { alert('请先保存单据'); return; }
    printBill(kind, BE.num);
  }
  function bePrintShip() {
    if (BE.mode !== 'edit') { alert('请先保存单据'); return; }
    printBill(kind, BE.num, 'sale_ship');
  }
}

/* 采购/销售 开单页入口覆盖 */
async function purchasePage(bar, grid) { return billEntryPage('purchase', bar, grid); }
async function salePage(bar, grid) { return billEntryPage('sale', bar, grid); }

/* ==== /static/newpages15.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= BOM查询 易特化(覆盖旧bomQueryPage) ================= */

async function bomQueryPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <input id="bq_kw" placeholder="编号、名称、拼音码或条形码" style="width:240px">' +
    ' <button class="btn" id="bq_refresh">'+entryForms.icon('Refresh')+' 刷新</button>' +
    ' <button class="btn" id="bq_qitao" disabled>'+entryForms.icon('DataAnalysis')+' 齐套计算</button>' +
    ' <button class="btn" id="bq_rev">逆向查询</button>';
  const search=$('bq_kw'), plan=$('bq_qitao'), reverse=$('bq_rev');
  let selected=null, queryId=0, wanted=null, prompting=false;
  search.oninput=()=>loadBQ(null);
  $('bq_refresh').onclick=()=>loadBQ(wanted);
  if (!ME.is_admin && (ME.perms.products===false || !navGuard('stock',true))) plan.remove();
  plan.onclick=async ()=>{
    const item=selected;
    if (!item || plan.disabled) return;
    plan.disabled=true;
    prompting=true;
    try {
      const {value}=await ElementPlus.ElMessageBox.prompt(item.code+' '+item.name,'计划生产数量',{
        inputValue:'10',confirmButtonText:'计算',cancelButtonText:'取消',
        inputValidator(v) {
          try { return jxcAmount.check(v)>0 || '计划数量必须大于零'; }
          catch (e) { return e.message; }
        }
      });
      if (item!==selected || !plan.isConnected) return;
      prompting=false;
      const qty=jxcAmount.check(value);
      const rows=await loadBQDetail(item,qty);
      if (!rows || item!==selected || !plan.isConnected) return;
      let h='<h3>齐套计算 · '+esc(item.code)+' '+esc(item.name)+' · '+jxcUI.num(qty)+'</h3>'+mrpTable(rows);
      const short_n = rows.filter(function(x){ return x.short > 0; }).length;
      h += '<div style="color:' + (short_n ? '#c0392b' : '#27863f') + ';padding:6px">一级 BOM · 不含损耗 · 仅抵扣在用仓库存 · ' + (short_n ? '缺料 ' + short_n + ' 项' : '无缺口') + '</div>';
      h += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    } catch (e) {
      if (e?.message && plan.isConnected && item===selected) ElementPlus.ElMessage.error(e.message);
    } finally {
      if (item===selected) { prompting=false; plan.disabled=false; }
    }
  };
  reverse.onclick = function() {
    const kw = prompt('逆向查询: 输入材料名称/编码', '');
    if (!kw) return;
    const id=queryId;
    reverse.disabled=true;
    api('/api/bom_reverse?kw=' + encodeURIComponent(kw)).then(function(rows) {
      if (id!==queryId || !reverse.isConnected) return;
      let h = '<h3>逆向查询: 使用 "' + esc(kw) + '" 的产品</h3><table><tr><th>产品编码</th><th>产品名称</th><th>材料编码</th><th>材料名称</th><th>单件用量</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.mcode) + '</td><td>' + esc(r.mname) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td></tr>';
      });
      h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    }).catch(e=>{
      if (id===queryId && reverse.isConnected) reset(e.message);
    }).finally(()=>{ if (id===queryId) reverse.disabled=false; });
  };

  grid.innerHTML = '<div style="display:flex;flex-direction:column;height:100%">' +
    '<div id="bq_main" style="min-height:0;overflow:auto"></div>' +
    '<div style="flex-shrink:0;max-height:48%;overflow:auto;margin-top:16px;border-top:2px solid #3a6ea5;padding-top:10px"><b style="color:#2b528c" id="bq_det_title">BOM明细</b>' +
    '<div id="bq_detail"></div></div></div>';

  document.addEventListener('jxc-pane-show',()=>{ if (search.isConnected) loadBQ(wanted); });
  await loadBQ(null);

  function reset(error='') {
    ++queryId;
    if (prompting) ElementPlus.ElMessageBox.close();
    prompting=false;
    dlgClose();
    $('dlg').replaceChildren();
    selected=null;
    wanted=null;
    plan.disabled=true;
    reverse.disabled=false;
    $('bq_main').textContent=error;
    $('bq_detail').replaceChildren();
    $('bq_det_title').textContent='BOM明细';
    status(error);
  }

  async function loadBQ(pid) {
    reset();
    wanted=pid;
    const id=queryId;
    let rows;
    try { rows=await api('/api/bom_query?kw='+encodeURIComponent(search.value.trim())); }
    catch (e) {
      if (id===queryId && search.isConnected) reset(e.message);
      return;
    }
    if (id!==queryId || !search.isConnected) return;
    const cols = [['code','产品编号'],['name','产品名称'],['pym','拼音码'],['barcode','条形码'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['supplier','供应商'],['bomcost','BOM成本'],['lowqty','库存下限'],['maxqty','库存上限'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['price_sale','预设售价1'],['price_sale2','预设售价2'],['price_sale3','预设售价3'],['price_sale4','预设售价4'],['memo','备注1']];
    const cells=r=>cols.map(([key])=>{
      const v=key!=='bomcost'?r[key]:r.bomcost==null?'待核对':jxcUI.num(r.bomcost);
      return '<td'+(typeof r[key]==='number'?' style="text-align:right"':'')+'>'+esc(jxcUI.cell(v))+'</td>';
    }).join('');
    $('bq_main').innerHTML='<table><tr><th></th>'+cols.map(c=>'<th>'+c[1]+'</th>').join('')+'</tr>'+
      rows.map(r=>'<tr data-pid="'+r.id+'"><td></td>'+cells(r)+'</tr>').join('')+'</table>';
    status('有BOM的产品: ' + rows.length + ' 个');
    wanted=null;
    $('bq_main').querySelectorAll('tr[data-pid]').forEach(function(tr,i) {
      tr.onclick = function() {
        if (selected?.tr===tr) return;
        if (selected) {
          selected.tr.cells[0].textContent='';
          selected.tr.removeAttribute('aria-current');
        }
        tr.setAttribute('aria-current','true');
        tr.cells[0].textContent='▶';
        wanted=rows[i].id;
        selected={id:wanted,tr,cells};
        plan.disabled=true;
        if (rows[i].bomcost==null) {
          $('bq_det_title').textContent='BOM明细: '+rows[i].name;
          $('bq_detail').textContent='材料缺失、与成品相同或用量无效，请核对 BOM';
          return;
        }
        loadBQDetail(selected);
      };
      if (rows[i].id===pid) {
        tr.click();
        tr.scrollIntoView({block:'nearest'});
      }
    });
  }

  async function loadBQDetail(item,qty) {
    $('bq_detail').replaceChildren();
    $('bq_det_title').textContent='BOM明细';
    const path='/api/bom_cost/'+item.id+'?review=1&kw='+encodeURIComponent(search.value.trim());
    let data;
    try {
      data=await api(path+(qty ? '&plan_qty='+encodeURIComponent(qty) : ''));
      if (data?.product?.id!==item.id || !data.rows?.length || data.product.mats!==data.rows.length ||
          (qty && !data.plan?.length)) throw new Error('材料清单未确认，请刷新核对');
    } catch (e) {
      if (item===selected && search.isConnected) reset(e.message);
      return;
    }
    if (item!==selected || !search.isConnected) return;
    const {product,rows}=data;
    item.code=product.code;
    item.name=product.name;
    item.tr.innerHTML='<td>▶</td>'+item.cells(product);
    if (data.can_plan) {
      if (!plan.isConnected) reverse.before(plan);
      plan.disabled=false;
    } else plan.remove();
    $('bq_det_title').textContent = 'BOM明细: ' + item.name + ' (材料 ' + rows.length + ' 种)';
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>颜色</th><th>品牌</th><th>数量</th><th>成本单价</th><th>金额</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.unit) + '</td><td>' + esc(r.spec) + '</td><td>' + esc(r.color) + '</td><td>' + esc(r.brand) + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.costprice) + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:6px;font-weight:bold">合计: ' + jxcUI.money(product.bomcost) + '</div>';
    $('bq_detail').innerHTML = h;
    return data.plan;
  }
}

/* ==== /static/newpages14.js ==== */
/* ================= 字典管理 + 类别树形化(覆盖旧 generalPage/catPage) ================= */

const DICT_TABS = [['unit', '产品单位'], ['spec', '产品规格'], ['color', '产品颜色'], ['brand', '产品品牌'], ['price_name', '售价名称'], ['discount_level', '折扣等级']];

async function generalPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品字典设置</b> <span style="font-size:12px;color:#888">产品单位/规格/颜色/品牌/售价名称/折扣等级 字典管理 — 产品资料的下拉选项来自这里</span>';
  grid.innerHTML = '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;margin:10px;padding:10px">' +
    '<div style="display:flex;gap:2px;border-bottom:2px solid #3a6ea5" id="dict_tabs">' +
    DICT_TABS.map(function(t, i) {
      return '<div class="dict-tab" data-t="' + t[0] + '" style="padding:8px 18px;cursor:pointer;font-size:13px;' +
        (i === 0 ? 'background:#3a6ea5;color:#fff' : 'color:#555') + '">' + t[1] + '</div>';
    }).join('') + '</div>' +
    '<div style="display:flex;gap:8px;margin:10px 0">' +
    '<input id="dict_name" placeholder="名称" style="width:220px">' +
    '<button class="btn green" id="dict_add">新增</button>' +
    '<button class="btn" onclick="nav(\'general\')">刷新</button></div>' +
    '<div id="dict_list"></div>' +
    '<div class="dlgbtns" style="justify-content:flex-start"><button class="btn gray" onclick="nav(\'general\')">关闭(E)</button></div>';
  let curType = 'unit';
  grid.querySelectorAll('.dict-tab').forEach(function(el) {
    el.onclick = function() {
      grid.querySelectorAll('.dict-tab').forEach(function(x) { x.style.background = ''; x.style.color = '#555'; });
      el.style.background = '#3a6ea5'; el.style.color = '#fff';
      curType = el.dataset.t;
      loadDict();
    };
  });
  $('dict_add').onclick = function() {
    if (!$('dict_name').value.trim()) { alert('请输入名称'); return; }
    api('/api/dict/' + curType, 'POST', { name: $('dict_name').value.trim() })
      .then(function(){ $('dict_name').value = ''; loadDict(); })
      .catch(function(e) { alert(e.message); });
  };
  loadDict();
  async function loadDict() {
    const rows = await api('/api/dict/' + curType);
    $('dict_list').innerHTML = '<table><tr><th>序</th><th>名称</th><th>排序码</th><th>删除</th></tr>' +
      rows.map(function(r, i) {
        return '<tr><td style="text-align:center;width:40px">' + (i + 1) + '</td><td>' + esc(r.name) + '</td>' +
          '<td style="text-align:center">' + r.sortcode + '</td>' +
          '<td><button class="btn red" style="padding:2px 8px;font-size:12px" data-n="' + esc(r.name) + '">删</button></td></tr>';
      }).join('') + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无(点【新增】添加)</div>');
    $('dict_list').querySelectorAll('button[data-n]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除 ' + b.dataset.n + ' ?')) return;
        api('/api/dict/' + curType + '/' + encodeURIComponent(b.dataset.n), 'DELETE').then(function(){ loadDict(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}

/* ---- 产品类别设置(树形: 上级类别+排序码) ---- */
async function catPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品类别设置</b>' +
    ' <span style="font-size:12px;color:#888">支持上级类别(树形)+排序码; 类别名不能重复</span>' +
    ' <button class="btn" onclick="nav(\'categories\')">刷新</button>';
  const rows = await api('/api/categories');
  const catOpts = '<option value="TOP">TOP(顶级)</option>' + rows.map(function(r){ return '<option value="' + esc(r.name) + '">' + esc(r.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="padding:10px"><div class="frm" style="grid-template-columns:90px 1fr 90px 1fr 70px auto;max-width:720px">' +
    '<label>类别名称</label><input id="cat_name">' +
    '<label>上级类别</label><select id="cat_parent">' + catOpts + '</select>' +
    '<label>排序码</label><input id="cat_sort" type="number" value="0">' +
    '<label></label><button class="btn green" id="cat_save">保存</button></div>' +
    '<table style="margin-top:12px"><tr><th>ID</th><th>类别名称</th><th>上级类别</th><th>排序码</th><th>操作</th></tr>' +
    rows.map(function(r) {
      return '<tr><td>' + r.id + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.parent || 'TOP') + '</td><td style="text-align:center">' + (r.sortcode || 0) + '</td>' +
        '<td><button class="btn" style="padding:2px 8px;font-size:12px" data-eid="' + r.id + '" data-en="' + esc(r.name) + '" data-ep="' + esc(r.parent || 'TOP') + '" data-es="' + (r.sortcode || 0) + '">改</button> ' +
        '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + r.id + '">删</button></td></tr>';
    }).join('') + '</table></div>';
  $('cat_save').onclick = function() {
    if (!$('cat_name').value.trim()) { alert('请输入类别名称'); return; }
    api('/api/categories', 'POST', { name: $('cat_name').value.trim(), parent: $('cat_parent').value, sortcode: parseInt($('cat_sort').value || 0) })
      .then(function(){ nav('categories'); }).catch(function(e){ alert(e.message); });
  };
  grid.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该类别?')) return;
      api('/api/categories/' + b.dataset.del, 'DELETE').then(function(){ nav('categories'); }).catch(function(e){ alert(e.message); });
    };
  });
  grid.querySelectorAll('button[data-eid]').forEach(function(b) {
    b.onclick = function() {
      dlgOpen('<h3>修改类别</h3><div class="frm">' +
        '<label>类别名称</label><input id="ce_name" value="' + b.dataset.en + '">' +
        '<label>上级类别</label><select id="ce_parent"><option value="TOP">TOP(顶级)</option>' + rows.filter(function(r){ return r.name !== b.dataset.en; }).map(function(r2){ return '<option value="' + esc(r2.name) + '"' + (r2.name === b.dataset.ep ? ' selected' : '') + '>' + esc(r2.name) + '</option>'; }).join('') + '</select>' +
        '<label>排序码</label><input id="ce_sort" type="number" value="' + b.dataset.es + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button>' +
        '<button class="btn green" id="ce_save">保存</button></div>');
      $('ce_save').onclick = function() {
        api('/api/categories/' + b.dataset.eid, 'PUT', { name: $('ce_name').value.trim(), parent: $('ce_parent').value, sortcode: parseInt($('ce_sort').value || 0) })
          .then(function(){ dlgClose(); nav('categories'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
}

/* ==== /static/newpages16.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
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

const editableDirectQueries = {scrt:'q_sc_ret', wailiao:'q_ww_ling', watui:'q_ww_tui', wairu:'q_ww_in'};

window.editMisc = function(btype, num, expected){ window.__MISC_EDIT__ = { btype, num, expected }; nav(btype); };

async function miscPage(btype, bar, grid) {
  const info = BE_MISC_CFG[btype] || MISC_TYPES[btype];
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const MISC_STATE = { btype: btype, items: [], num: '', editMode: false, partner: '' };
  const planField = btype === 'scrt' ? await materialPlanField('ms_plan') : '';
  window.MISC_ITEMS = MISC_STATE.items;

  const editable = !!editableDirectQueries[btype];
  const query = editableDirectQueries[btype] || {misc_in:'q_qt_in',misc_out:'q_qt_out',baoyi:'r2_baoyi',baosun:'r2_baosun'}[btype];
  const audit = ['misc_in','misc_out'].includes(btype);
  const postedMisc = !!miscReceiptNumbers[btype];
  const directMisc = directStockLabels[btype] ? btype : null;
  const byReason = ['scrt','baoyi','baosun'].includes(btype);
  const tools = entryForms.toolbar(bar,grid,{prefix:'ms',title:info[0],query,path:'/api/misc/'+btype+'/',audit,postedMisc,editable,
    directMisc,
    onReadback: restoreItems,
    async onStockChange() {
      await hints.reload();
      if (!tools.active()) return;
      msRender();
    }});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + info[0] + '</b>' +
    '<label style="font-size:13px">日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="be_num" readonly placeholder="保存时生成" style="width:140px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + (info[2] < 0 ? '出库仓库' : '入库仓库') + '</label><select id="be_wid"></select>' +
    planField +
    '<label style="text-align:right;color:#555">' + (byReason ? '业务原因' : info[2] < 0 ? '发往单位' : '来源单位') + '</label><input id="be_reason" placeholder="' + (byReason ? '选填' : directMisc ? '加工厂' : info[2] < 0 ? '如: 破损/丢失/委外厂' : '如: 盘盈/赠品') + '" style="width:180px">' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">制单</label><input id="ms_operator" readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '</div>' +
    entryForms.detail('ms');
  tools.bindWarehouses('be_wid');

  const [products, st] = await Promise.all([apiGet('/api/products?for_bill=1'), billStockRows()]);
  if (!tools.active()) return;
  const hints = bindBillProductHints(products, 'be_wid', st);

  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
    if (hits.length === 1) { msAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) { msPick(hits, qty); $('be_quick').value = ''; }
    else { alert('未找到产品: ' + kw); }
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function(){ msPick(products, 1); };
  $('ms_save').onclick = function() { msSave(); };

  msRender();
  $('be_wid').addEventListener('change', msRender);

  const editInfo = window.__MISC_EDIT__ || null;
  window.__MISC_EDIT__ = null;
  if (editInfo && editInfo.btype === btype) {
    MISC_STATE.editMode = true; MISC_STATE.num = editInfo.num;
    tools.setDocument(editInfo.num,'载入中',[]);
    await tools.run(async () => {
      const d = await apiGet('/api/misc/' + btype + '/' + encodeURIComponent(editInfo.num));
      if (!tools.active()) return;
      const h = d.head || d;
      if (directMisc) {
        checkMiscDetail(d,info[1],editInfo.num);
        if (!editable || !directStockActions(h).includes('edit') || h.expected!==editInfo.expected)
          throw new Error('原单已变更或不可修改，请重新查询');
      }
      if (audit && (h.num!==editInfo.num || h.btype!==info[1] || !Array.isArray(d.items) ||
          !d.items.length || !Array.isArray(h.actions))) throw new Error('原单不匹配，请重新查询或升级服务');
      $('be_num').value = editInfo.num;
      if (h.mdate) $('be_mdate').value = String(h.mdate).slice(0, 10);
      billWarehouses.restore($('be_wid'),h.wid);
      hints.refresh();
      if (btype === 'scrt') {
        $('ms_plan').value = h.plan_num || '';
        if (h.plan_num && $('ms_plan').value!==h.plan_num) throw new Error('原领用计划已不可用，请重新核对');
      }
      $('be_reason').value = h.reason || '';
      $('be_keyman').value = h.keyman || '';
      restoreItems(h,d.items || []);
      tools.setDocument(editInfo.num,audit ? h.audit || '已审核' : '已保存',audit || directMisc ? h.actions : ['edit'],false,h.period_closed,h.expected);
    });
  }

  function restoreItems(head, items) {
    $('ms_operator').value = head.operator || '';
    // 旧单可能单独填写了往来单位，不能用修改后的业务原因覆盖它。
    MISC_STATE.partner = directMisc && head.partner!==head.reason ? head.partner : '';
    MISC_STATE.items = items.map(it=>({
      pid:it.pid, pcode:it.pcode || '', pname:it.pname || '', unit:it.unit || '',
      spec:it.spec || hints.byId.get(it.pid)?.spec || '', qty:it.qty, price:it.price || 0, memo:it.memo || ''
    }));
    msRender();
  }

  function msAddItem(p, qty) {
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
    MISC_STATE.items.push(data);
    msRender();
  }
  function msPick(list, qty) {
    dlgOpen('<h3>选择产品 (' + list.length + ' 个匹配)</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选择</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th><th>进价</th></tr>' +
      list.map(function(p) {
        return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td>' +
          '<td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + esc(hints.quantity(p.id)) + '</td><td>' + jxcUI.num(p.price_in) + '</td></tr>';
      }).join('') + '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        if (!p) return;
        dlgClose();
        msAddItem(p, pageDecimal('be_qty', 1));
      };
    });
  }
  window.msRender = msRender;
  function msRender() {
    window.MS_ITEMS = MISC_STATE.items;
    entryForms.lines('ms', MISC_STATE.items, msRender, {memo:true, stock:hints.stock(), outgoing:info[2]<0});
  }
  function msSave() {
    const items = pageDocumentLines(MISC_STATE.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    const wasEdit = MISC_STATE.editMode;
    const saveApi = wasEdit ? ('/api/misc/' + btype + '/' + encodeURIComponent(MISC_STATE.num)) : ('/api/misc/' + btype);
    const saveMethod = wasEdit ? 'PUT' : 'POST';
    tools.run(async () => {
      const body = {mdate: $('be_mdate').value, wid: parseInt($('be_wid').value),
        plan_num: btype === 'scrt' ? $('ms_plan').value : undefined,
        reason: $('be_reason').value, keyman: $('be_keyman').value, partner: MISC_STATE.partner || $('be_reason').value, items};
      const r = postedMisc && !wasEdit ? await tools.postMisc(btype,body) : await api(saveApi,saveMethod,body,tools.expected);
      if (!tools.active()) return;
      const approvedReplay = !wasEdit && r?.replayed===true && r.audit==='已审核';
      if (directMisc && wasEdit && (r?.ok!==1 || r.num!==MISC_STATE.num || !matchesPostedStatus(r) ||
          'billnum' in r || !miscTotalMatches(r,body) || typeof r.expected!=='string' ||
          !/^[a-f0-9]{64}$/.test(r.expected) || r.expected===tools.expected)) {
        throw Object.assign(new Error('修改结果未确认，请核对原单及库存流水'),{uncertain:true});
      }
      if (audit && (r?.ok!==1 || !r.num || (wasEdit && r.num!==MISC_STATE.num) || (r.audit!=='待审核' && !approvedReplay))) {
        throw Object.assign(new Error('保存结果未确认，请先核对出入库单'),{uncertain:true});
      }
      $('be_num').value = r.num || MISC_STATE.num;
      MISC_STATE.num = r.num || MISC_STATE.num;
      MISC_STATE.editMode = true;
      if (!await tools.saved(MISC_STATE.num,audit ? r.audit : '已保存','edit',r.expected,body)) return;
      entryForms.success((wasEdit ? '已修改 ' : r.replayed ? '已核实原单 ' : '已保存 ') + MISC_STATE.num);
    });
  }
  status(info[0] + ' — 录入完成后点【保存】');
}

/* ==== /static/newpages17.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次2续: 采购订单/生产入库单 易特式开单页 ================= */

let PO_STATE = null;

function billStockChoice(p, hints, unit = false) {
  return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td>' +
    '<td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td>' +
    (unit ? '<td>' + esc(p.unit || '') + '</td>' : '') + '<td>' + esc(p.spec || '') + '</td>' +
    '<td style="text-align:right">' + esc(hints.quantity(p.id)) + '</td></tr>';
}

// 同一张草稿只属于原往来单位。名单暂时不可用时可重试，不把明细交给下一位客户。
function watchOrderDraft(bar, grid, tools, {supplier=false, party, memo, items, render, invalidate}) {
  const label = supplier ? '供应商' : '客户';
  const path = '/api/' + (supplier ? 'suppliers' : 'customers') + '?for_bill=1';
  const hints = bindBillProductHints([], 'be_wid', null);
  const heading = bar.querySelector('.entry-heading');
  heading.insertAdjacentHTML('beforeend','<span class="entry-hint" id="order_review" role="status"></span>' +
    entryForms.button('order_retry','重新核对','Refresh'));
  const message = $('order_review'), retry = $('order_retry');
  let selected = '', request;
  party.onchange = () => {
    if (!tools.editable || selected===party.value) return;
    if (selected && (items.length || memo.value) && !confirm(`更换${label}会清空当前明细和备注，确认更换？`)) {
      party.value = selected;
      return;
    }
    invalidate?.();
    if (selected) {
      items.length = 0;
      memo.value = '';
      $('be_quick').value = '';
      render();
    }
    selected = party.value;
  };
  async function load() {
    if (!tools.active()) return;
    const current = request = {};
    invalidate?.();
    tools.blockDraft(true);
    grid.style.display = 'none';
    party.replaceChildren();
    dlgClose();
    $('dlg').replaceChildren();
    message.textContent = `正在核对${label}和商品…`;
    retry.style.display = 'none';
    try {
      const [partners, products] = await Promise.all([apiGet(path),apiGet('/api/products?for_bill=1')]);
      if (!tools.active() || current!==request) return;
      if (!Array.isArray(partners) || !Array.isArray(products) ||
          partners.some(p=>!p?.name) || products.some(p=>!Number.isSafeInteger(p?.id))) {
        throw new Error('开单资料不完整');
      }
      if (selected && !partners.some(p=>p.name===selected)) {
        message.textContent = `原${label}已不可用，单据已隐藏。可重新核对或重置开新单。`;
        retry.style.display = '';
        return;
      }
      party.add(new Option('(未选择)',''));
      for (const p of partners) party.add(new Option(p.name,p.name));
      party.value = selected;
      hints.setProducts(products);
      message.textContent = '';
      grid.style.display = '';
      tools.blockDraft(false);
    } catch (e) {
      if (!tools.active() || current!==request) return;
      message.textContent = `未能核对${label}和商品：` + e.message;
      retry.style.display = '';
    }
  }
  function canSave() {
    if (!tools.editable) return false;
    const missing = items.find(row=>!hints.byId.has(row.pid));
    if (!missing) return true;
    alert(`商品 ${missing.pcode} 已不可用，请移除后再保存。`);
    return false;
  }
  retry.onclick = load;
  document.addEventListener('jxc-pane-show',load);
  window.addEventListener('jxc-nav',()=>{
    document.removeEventListener('jxc-pane-show',load);
    grid.style.display = '';
  },{once:true});
  return {load,hints,canSave};
}

async function porderPage(kind, a, b, c) {
  let bar, grid;
  if (c !== undefined) { bar = b; grid = c; } else { bar = a; grid = b; }
  const isSale = kind === 'sale';
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  PO_STATE = { kind: kind, items: [], num: '', partner: '' };
  window.PO_ITEMS = PO_STATE.items;

  const partnerLbl = isSale ? '客户' : '供应商';

  const tools = entryForms.toolbar(bar,grid,{prefix:'po',title:isSale ? '销售订单' : '采购订单',
    query:isSale ? 'q_xs_order' : 'q_cg_order',path:'/api/porder/'+kind+'/'});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + (isSale ? '销售订单' : '采购订单') + '</b>' +
    '<label style="font-size:13px">订货日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="po_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + partnerLbl + '</label><select id="be_partner"></select>' +
    '<label style="text-align:right;color:#555">' + (isSale ? '出库仓库' : '入库仓库') + '</label><select id="be_wid"></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo">' +
    '</div>' +
    entryForms.detail('po');
  tools.bindWarehouses('be_wid');

  const draft = watchOrderDraft(bar,grid,tools,{supplier:!isSale,party:$('be_partner'),memo:$('be_memo'),
    items:PO_STATE.items,render:poRender});
  const {hints} = draft;
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(hints.products,kw);
    if (hits.length === 1) { poAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(p => billStockChoice(p, hints)).join('') +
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
      hints.products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + jxcUI.num(isSale ? p.price_sale : p.price_in) + '</td></tr>'; }).join('') +
      '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        dlgClose();
        if (p) poAddItem(p, pageDecimal('be_qty', 1));
      };
    });
  };

  poRender();

  function poAddItem(p, qty) {
    if (!tools.editable) return;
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
    if (!draft.canSave()) return;
    if (!$('be_partner').value) return alert('请选择' + partnerLbl);
    const items = pageDocumentLines(PO_STATE.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    tools.run(async () => {
      const r = await tools.postOrder(kind+'_order', { mdate: $('be_mdate').value, partner: $('be_partner').value,
      wid: parseInt($('be_wid').value), keyman: $('be_keyman').value, memo: $('be_memo').value,
      items: items.map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price }; }) });
      if (!tools.active()) return;
      $('po_num').value = r.num;
      await tools.saved(r.num);
      entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
    });
  };
  status(isSale ? '销售订单 · 销售订单查询可转销售出库' : '采购订单 · 采购订单查询可转采购入库');
  return draft.load();
}

window.editProdIn = function(num){ window.__PROD_IN_EDIT__ = num; nav('prod_in'); };
// Mobile entry accepts names outside today's roster. Keep the original value until the department changes.
function restoreProductionName(field, name) {
  if (!name) return;
  if (field.tagName==='SELECT' && !Array.from(field.options).some(o=>o.value===name)) {
    field.add(new Option(name,name));
  }
  field.value = name;
}
/* ---- 生产入库单 易特式多行明细开单页 ---- */
async function prodInPage(bar, grid) {
  const rule = (await apiGet('/api/production_permissions')).prod_in;
  if (!window.__PROD_IN_EDIT__ && !rule.create) return status('没有生产入库新建权限');
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const PIN = { items: [], num: '', editMode: false };
  window.PIN_ITEMS = PIN.items;
  const products = await apiGet('/api/products?for_bill=1');
  const piDepts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
  const piStaff = await apiGet('/api/staff');
  const planField = await materialPlanField('pi_plan', true);
  const piDeptOpts = piDepts.map(function(d){ return '<option value="' + esc(d.name) + '">' + esc(d.name) + '</option>'; }).join('');

  const tools = entryForms.toolbar(bar,grid,{prefix:'pi',title:'生产入库单',query:'q_prod_in',
    path:'/api/production/',rule,audit:true,hint:'审核只增加成品库存，原料由生产领料单扣减',
    onReadback(head,items) {
      $('be_memo').value = head.memo || '';
      PIN.items = items;
      piRender();
    },
    onStockChange: () => hints.reload()});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">生产入库单</b>' +
    '<label style="font-size:13px">入库日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="pi_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">入库仓库</label><select id="be_wid"></select>' +
    planField +
    '<label style="text-align:right;color:#555">入库部门 <span style="color:#c0392b">*</span></label><select id="pi_dept"><option value="">请选择部门</option>' + piDeptOpts + '</select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><select id="be_keyman"><option value="">请选择经手人</option></select>' +
    '<label style="text-align:right;color:#555">制单</label><input id="pi_operator" readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo" style="grid-column:2/7">' +
    '</div>' +
    entryForms.detail('pi');
  tools.bindWarehouses('be_wid');

  const hints = bindBillProductHints(products);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
    if (hits.length === 1) piAddItem(hits[0], qty);
    $('be_quick').value = '';
    $('be_quick').focus();
    if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(p => billStockChoice(p, hints)).join('') +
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
      products.map(p => billStockChoice(p, hints, true)).join('') +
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
  if (editNum) {
    PIN.editMode = true; PIN.num = editNum;
    tools.setDocument(editNum,'载入中',[]);
    await tools.run(async () => {
      const d = await apiGet('/api/production/' + encodeURIComponent(editNum));
      if (!tools.active()) return;
      const h = d.head || d;
      $('pi_operator').value = h.operator || '';
      $('pi_num').value = editNum;
      $('pi_plan').value = h.plan_num || '';
      if (h.mdate) $('be_mdate').value = h.mdate;
      billWarehouses.restore($('be_wid'),h.wid);
      hints.refresh();
      if (h.dept) { const dd = piDepts.find(function(d){ return d.name === h.dept || String(d.id) === String(h.dept); }); if (dd) $('pi_dept').value = dd.name; }
      piFillStaff();
      restoreProductionName($('be_keyman'),h.keyman);
      if (h.memo) $('be_memo').value = h.memo;
      PIN.items = (d.items || []).map(function(it){ return {pid:it.pid,pcode:it.pcode||'',pname:it.pname||'',unit:it.unit||'',spec:it.spec||'',qty:it.qty,price:it.price||0,memo:it.memo||''}; });
      piRender();
      tools.setDocument(editNum,h.audit,h.actions,false,h.period_closed,h.expected);
    });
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
    tools.run(async () => {
      const body = {mdate:$('be_mdate').value, wid:parseInt($('be_wid').value),
        plan_num:$('pi_plan').value, dept, keyman, memo:$('be_memo').value,
        items:items.map(({pid,qty,price,memo})=>({pid,qty,price,memo}))};
      const r = wasEdit ? await api('/api/production/' + encodeURIComponent(PIN.num),'PUT',body,tools.expected)
                        : await tools.postProductionIn(body);
      if (!tools.active()) return;
      $('pi_num').value = r.num || PIN.num;
      PIN.num = r.num || PIN.num;
      PIN.editMode = true;
      if (!await tools.saved(PIN.num,r.audit,'edit',r.expected)) return;
      entryForms.success((wasEdit ? '已修改 ' : r.replayed ? '已核实原单 ' : '已保存 ') + PIN.num);
    });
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
  const today = jxcUI.today();
  const POUT = { items: [], num: '', editMode: false };
  window.POUT_ITEMS = POUT.items;
  const [products, st] = await Promise.all([apiGet('/api/products?for_bill=1'), billStockRows()]);
  const depts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
  const staffRows = await apiGet('/api/staff');
  const planField = await materialPlanField('po2_plan');
  const deptOpts = depts.map(function(d){ return '<option value="' + d.id + '">' + esc(d.name) + '</option>'; }).join('');

  const tools = entryForms.toolbar(bar,grid,{prefix:'po2',title:'生产领料单',query:'q_prod_out',
    path:'/api/production/',rule,audit:true,hint:'保存时校验库存，审核后扣减原料库存',
    onReadback(head,items) {
      $('be_memo').value = head.memo || '';
      POUT.items = items;
      po2Render();
    },
    async onStockChange() {
      await hints.reload();
      if (!tools.active()) return;
      po2Render();
    }});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">生产领料单</b>' +
    '<label style="font-size:13px">领料日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="po2_num" readonly placeholder="保存时生成" style="width:150px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">领料仓库</label><select id="be_wid"></select>' +
    planField +
    '<label style="text-align:right;color:#555">领料部门 <span style="color:#c0392b">*</span></label><select id="po2_dept"><option value="">请选择部门</option>' + deptOpts + '</select>' +
    '<label style="text-align:right;color:#555">领料人 <span style="color:#c0392b">*</span></label><select id="po2_receiver"><option value="">请选择领料人</option></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">制单</label><input id="po2_operator" readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo" placeholder="可选填">' +
    '</div>' +
    entryForms.detail('po2');
  tools.bindWarehouses('be_wid');

  const hints = bindBillProductHints(products, 'be_wid', st);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
    const add = function(p) {
      const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
      POUT.items.push(data);
      po2Render();
      $('be_quick').value = ''; $('be_quick').focus();
    };
    if (hits.length === 1) add(hits[0]);
    else if (hits.length > 1) {
      dlgOpen('<h3>选择产品 (' + hits.length + ')</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th></tr>' +
        hits.map(p => billStockChoice(p, hints)).join('') +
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
      products.map(p => billStockChoice(p, hints, true)).join('') +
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

  window.po2Render = po2Render;
  function po2Render() {
    window.POUT_ITEMS = POUT.items;
    entryForms.lines('po2', POUT.items, po2Render, {memo:true, fixedPrice:true, stock:hints.stock(), outgoing:true});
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

  const editNum = window.__PROD_OUT_EDIT__ || '';
  window.__PROD_OUT_EDIT__ = '';
  if (editNum) {
    POUT.editMode = true; POUT.num = editNum;
    tools.setDocument(editNum,'载入中',[]);
    await tools.run(async () => {
      const d = await apiGet('/api/production/' + encodeURIComponent(editNum));
      if (!tools.active()) return;
      const h = d.head;
      $('po2_operator').value = h.operator || '';
      $('po2_num').value = editNum;
      $('po2_plan').value = h.plan_num || '';
      if (h.mdate) $('be_mdate').value = h.mdate;
      billWarehouses.restore($('be_wid'),h.wid);
      hints.refresh();
      const dept = depts.find(d => d.name === h.dept) || depts.find(d => String(d.id) === String(h.dept));
      if (dept) $('po2_dept').value = dept.id;
      fillReceivers();
      restoreProductionName($('po2_receiver'),h.receiver);
      if (h.keyman || h.operator) $('be_keyman').value = h.keyman || h.operator;
      if (h.memo) $('be_memo').value = h.memo;
      POUT.items = d.items;
      po2Render();
      tools.setDocument(editNum,h.audit,h.actions,false,h.period_closed,h.expected);
    });
  }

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
    await tools.run(async () => {
      const r = wasEdit ? await api(saveApi, 'PUT', body, tools.expected) : await submitIssue(saveApi, body, this);
      if (!r || !this.isConnected) return;
      $('po2_num').value = r.num || POUT.num;
      POUT.num = r.num || POUT.num;
      POUT.editMode = true;
      if (!await tools.saved(POUT.num,r.audit,'edit',r.expected)) return;
      if (r.replayed) return alert('已保存过本次领料，沿用原单 ' + r.num);
      entryForms.success((wasEdit ? '已修改 ' : '已保存 ') + POUT.num);
    });
  };
  status('生产领料单 — 多行明细, 保存时校验库存');
}

/* ==== /static/newpages18.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次3: 销售报价单/销售退货单 易特式开单页 ================= */

async function quotePage(bar, grid) { return beQuotePage(bar, grid); }

async function beQuotePage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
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
    '<label style="text-align:right;color:#555">客户</label><select id="qo_cust"></select>' +
    '<label style="text-align:right;color:#555">出库仓库</label><select id="be_wid"></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="qo_memo">' +
    '</div>' +
    entryForms.detail('qo');
  tools.bindWarehouses('be_wid');

  const customer = $('qo_cust'), quick = $('be_quick');
  // A -> B -> A 也属于不同轮询价，旧回包不能修改新草稿或阻塞保存。
  let pricing = {pending:0}, search = 0;
  quick.addEventListener('input',()=>search++);
  const draft = watchOrderDraft(bar,grid,tools,{party:customer,memo:$('qo_memo'),items:QO_STATE.items,
    render:qoRender,invalidate:()=>{ pricing = {pending:0}; }});
  const {hints} = draft;
  async function add(p) {
    if (!tools.editable) return;
    const cust = customer.value;
    if (!cust) { customer.focus(); return alert('请先选择报价客户'); }
    const qty = pageDecimal('be_qty', 1);
    const batch = pricing, original = search;
    const current = () => tools.editable && batch===pricing && customer.value===cust &&
      window.frameElement?.style.display!=='none';
    let price = p.price_sale;
    batch.pending++;
    try {
      if (navGuard('custprice', true)) {
        const agreement = await api('/api/custprice/get?customer=' + encodeURIComponent(cust) + '&pid=' + p.id);
        price = agreement.price ?? price;
      }
      if (!current()) return;
      QO_STATE.items.push({pid:p.id,pcode:p.code,pname:p.name,unit:p.unit || '',spec:p.spec || '',qty,price});
      qoRender();
      if (original===search) {
        quick.value = '';
        quick.focus();
      }
    } catch (e) {
      if (current()) alert('未能取得客户报价：' + e.message);
    } finally { batch.pending--; }
  }
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const hits = billProductMatches(hints.products,kw);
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
      hints.products.map(function(p) { return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td><td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td>' + jxcUI.num(p.price_sale) + '</td></tr>'; }).join('') +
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
    if (!draft.canSave()) return;
    if (!customer.value) return alert('请选择客户');
    if (pricing.pending) return alert('正在核对报价，请稍后保存');
    const items = pageDocumentLines(QO_STATE.items).map(function(x){ return { pid: x.pid, qty: x.qty, price: x.price }; });
    if (!items.length) { alert('没有有效明细行'); return; }
    tools.run(async () => {
      const r = await tools.postOrder('quote', { mdate: $('be_mdate').value, customer: customer.value,
        wid: parseInt($('be_wid').value), keyman: $('be_keyman').value, memo: $('qo_memo').value, items });
      if (!tools.active()) return;
      $('qo_num').value = r.num;
      await tools.saved(r.num);
      entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
    });
  };
  status('销售报价单 · 销售报价查询可转销售出库');
  return draft.load();
}

/* ---- 销售退货单 易特式开单页 ---- */
let XT_STATE = null;
async function saleReturnPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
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
    '<label style="text-align:right;color:#555">退回仓库</label><select id="be_wid"></select>' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="be_memo">' +
    '</div>' +
    entryForms.detail('xt');
  tools.bindWarehouses('be_wid');

  const hints = bindBillProductHints(products);
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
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

/* ==== /static/newpages19.js ==== */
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
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="14" style="text-align:right">' + label + ':</td>' +
      '<td style="text-align:right">' + jxcUI.num(tq) + '</td><td></td>' +
      '<td style="text-align:right;color:#c0392b">' + jxcUI.money(ta) + '</td><td></td><td></td></tr></tfoot>';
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
    '<label style="text-align:right;color:#555">调出仓库</label><select id="tr_from"></select>' +
    '<label style="text-align:right;color:#555">调入仓库</label><select id="tr_to"></select>' +
    '<label style="text-align:right;color:#555">经手人</label><input id="tr_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">备注</label><input id="tr_memo">' +
    '</div>' +
    entryForms.detail('tr');
  tools.bindWarehouses('tr_from','tr_to');
  const products = await apiGet('/api/products');
  const hints = bindBillProductHints(products, 'tr_from');
  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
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
      const body = { mdate: $('tr_date').value, wid_from: parseInt($('tr_from').value),
        wid_to: parseInt($('tr_to').value), keyman: $('tr_keyman').value.trim(), memo: $('tr_memo').value, items };
      const r = await tools.postTransfer(body);
      if (!tools.active()) return;
      $('tr_num').value = r.num;
      if (!await tools.saved(r.num,r.audit,'edit',undefined,body)) return;
      entryForms.success((r.replayed ? '已核实原单 ' : '调拨完成 ') + r.num);
    });
  };
  status('库存调拨 — 保存后可在 库存调拨查询 里查看');
}

/* ==== /static/newpages20.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次5: 财务页易特化(日期筛选/期间参数) 覆盖旧版 ================= */

async function _legacy_financeFlowPage_unused(kind, bar, grid) {
  const info = FLOW_CFG[kind];
  const src = kind === 'supplier' ? 'suppliers' : 'customers';
  const rows0 = await api('/api/' + src);
  const opts = rows0.map(function(s){ return '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>'; }).join('');
  const today = jxcUI.today();
  const monthStart = today.slice(0, 8) + '01';
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>' +
    ' <select id="fw_partner"><option value="">全部' + info[1] + '</option>' + opts + '</select>' +
    ' <label style="font-size:13px">从</label><input id="fw_d1" type="date" value="' + monthStart + '" style="width:120px">' +
    ' <label style="font-size:13px">至</label><input id="fw_d2" type="date" value="' + today + '" style="width:120px">' +
    ' <button class="btn" onclick="nav(\'' + kind + '_flow\')">刷新</button>' +
    ' <button class="btn gray" onclick="doExport(\'' + kind + '_flow\',\'' + info[0] + '.xlsx\')">导出Excel</button>';
  $('fw_partner').onchange = loadFW;
  $('fw_d1').onchange = loadFW;
  $('fw_d2').onchange = loadFW;
  await loadFW();
  function loadFW() {
    const partner = $('fw_partner').value;
    const d1 = $('fw_d1').value, d2 = $('fw_d2').value;
    api('/api/finance/flow?kind=' + kind + '&partner=' + encodeURIComponent(partner) + '&d1=' + d1 + '&d2=' + d2).then(function(r) {
      let h = '<table><tr><th>日期</th><th>单号</th><th>类型</th><th>' + info[1] + '</th><th>借方(增加)</th><th>贷方(减少)</th><th>余额</th><th>操作员</th></tr>';
      r.rows.forEach(function(x) {
        h += '<tr><td>' + esc(x.mdate) + '</td><td>' + esc(x.num) + '</td><td>' + esc(x.billtype) + '</td><td>' + esc(x.partner) + '</td>' +
          '<td style="text-align:right">' + (x.debit ? jxcUI.money(x.debit) : '') + '</td>' +
          '<td style="text-align:right">' + (x.credit ? jxcUI.money(x.credit) : '') + '</td>' +
          '<td style="text-align:right;font-weight:bold">' + jxcUI.money(x.balance) + '</td><td>' + esc(x.operator) + '</td></tr>';
      });
      grid.innerHTML = h + '</table>' + (r.rows.length ? '' : '<div style="padding:10px;color:#888">该期间无往来记录</div>');
      status('期间余额: ' + jxcUI.money(r.final_balance) + ' (单据 ' + r.rows.length + ' 笔)');
    }).catch(function(e) { alert(e.message); });
  }
}

async function _legacy_financeSummaryPage_unused(kind, title, bar, grid) {
  const info = kind === 'supplier' ? ['供应商', '应付'] : ['客户', '应收'];
  const today = jxcUI.today();
  const monthStart = today.slice(0, 8) + '01';
  bar.innerHTML = '<b style="color:#2b528c">' + title + '</b>' +
    ' <label style="font-size:13px">期间发生额从</label><input id="fs_d1" type="date" value="' + monthStart + '" style="width:120px">' +
    ' 至<input id="fs_d2" type="date" value="' + today + '" style="width:120px">' +
    ' <button class="btn" onclick="nav(\'' + kind + (title.indexOf('汇总') >= 0 ? '_sum' : '_bal') + '\')">查询</button>' +
    ' <button class="btn gray" onclick="doExport(\'' + kind + '_summary\',\'' + title + '.xlsx\')">导出Excel</button>';
  await loadFS();
  async function loadFS() {
    const d1 = $('fs_d1').value, d2 = $('fs_d2').value;
    const rows = await api('/api/finance/summary?kind=' + kind + '&d1=' + d1 + '&d2=' + d2);
    let h = '<table><tr><th>' + info[0] + '</th><th>期间发生额</th><th>期间已收/付</th><th>余额(' + info[1] + '欠款为正)</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.partner) + '</td><td style="text-align:right">' + jxcUI.money(r.total_bills) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(r.paid) + '</td>' +
        '<td style="text-align:right;font-weight:bold;color:' + (r.balance > 0 ? '#c0392b' : '#27863f') + '">' + jxcUI.money(r.balance) + '</td></tr>';
    });
    grid.innerHTML = h + '</table>';
    status('共 ' + rows.length + ' 个' + info[0]);
  }
}

/* ==== /static/newpages21.js ==== */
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
      h += '<tr data-i="' + i + '">';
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

/* ==== /static/newpages22.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 库存单据主从查询(调拨/报损/报溢/盘点) 易特化 ================= */

const MISCQ_CFG = {
  '调拨': { title: '库存调拨查询', addPage: 'transfer',
    cols: [['num','单据编号'],['custom_num','自定义单号'],['btype','类型'],['mdate','调拨日期'],['wname_from','调出仓库'],['wname_to','调入仓库'],['operator','制单人'],['keyman','经手人'],['auditor','审核人'],['reason','备注'],['audit','状态']],
    masterFilter: 'transfer' },
  '报损': { title: '库存报损查询', addPage: 'baosun',
    cols: [['num','单据编号'],['mdate','报损日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','制单人'],['auditor','审核人'],['audit','状态']],
    masterFilter: 'wid' },
  '报溢': { title: '库存报溢查询', addPage: 'baoyi',
    cols: [['num','单据编号'],['mdate','报溢日期'],['warehouse','仓库'],['reason','事由'],['total','金额'],['operator','制单人'],['auditor','审核人'],['audit','状态']],
    masterFilter: 'wid' },
  '盘点': { title: '库存盘点查询', addPage: 'check',
    cols: [['num','单据编号'],['mdate','盘点日期'],['warehouse','仓库'],['reason','事由'],['total','差异金额'],['operator','制单人'],['auditor','审核人'],['audit','状态']],
    masterFilter: 'wid' }
};

async function miscqPage(bname, bar, grid) {
  const cfg = MISCQ_CFG[bname];
  const posted = ['调拨','盘点'].includes(bname);
  if (!WAREHOUSES.length) await loadWarehouses();
  const whOpts = '<option value="0">全部</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  let current = null, applied = null, deleting = false;

  bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" id="mq_del">删除</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  // 事件绑定(避免内联引号转义问题)
  bar.querySelector('[data-act="add"]').onclick = function(){ nav(cfg.addPage); };
  const syncExport = financeExport(bar,'miscq',()=>({btype:bname,...applied}),cfg.title,()=>!!applied);

  let filterHtml = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">';
  if (cfg.masterFilter === 'transfer') {
    filterHtml += '<label>调出仓库</label><select id="mq_wf">' + whOpts + '</select><label>调入仓库</label><select id="mq_wt">' + whOpts + '</select>';
    filterHtml += '<input type="search" id="mq_kw" aria-label="调拨关键词" placeholder="单号、经手人或备注">' +
      '<span id="mq_exact" hidden>完整单号 · 不限日期</span>';
  } else {
    filterHtml += '<label>仓库</label><select id="mq_w">' + whOpts + '</select>';
  }
  filterHtml += '<span id="mq_dates" style="display:contents"><select id="mq_days" aria-label="日期范围"></select>' +
    '<label>日期</label><input id="mq_d1" type="date" style="width:134px"> 至 <input id="mq_d2" type="date" style="width:134px"></span>' +
    '<label>审核</label><select id="mq_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="mq_go">查询(Q)</button></div>';

  grid.innerHTML = filterHtml + '<div id="mq_master"></div>' +
    '<div style="border-top:2px solid #3a6ea5;margin-top:8px;padding-top:6px"><b style="color:#2b528c" id="mq_dethead">明细 (点击上方单据行)</b><div id="mq_detail"></div></div>';

  $('mq_go').onclick = loadMQ;
  $('mq_audit').onchange = loadMQ;
  jxcUI.inventoryDates('mq',loadMQ);
  if ($('mq_wf')) {
    $('mq_wf').onchange = loadMQ;
    $('mq_wt').onchange = loadMQ;
    const keyword = $('mq_kw');
    keyword.oninput = () => {
      const exact = isTransferNumber(keyword.value.trim());
      $('mq_exact').hidden = !exact;
      $('mq_dates').style.display = exact ? 'none' : 'contents';
      if (!keyword.value) return loadMQ();
      clearResults('筛选条件已变更');
    };
    keyword.onkeydown = event => {
      if (event.key==='Enter' && !event.isComposing) {
        event.preventDefault();
        loadMQ();
      }
    };
  }
  if ($('mq_w')) $('mq_w').onchange = loadMQ;
  $('mq_del').onclick = async function() {
    if (this.disabled || deleting || !current || current.period_closed) return;
    const {num,expected} = current;
    if (!(posted ? postedStockActions(current) : directStockActions(current)).includes('delete')) return;
    if (!confirm('确定删除单据 ' + num + ' ? 库存将自动回冲')) return;
    const path = ['报损','报溢'].includes(bname) ? '/api/misc/' + cfg.addPage + '/' : '/api/miscq/';
    deleting = true;
    controls.select(null);
    try {
      const result = await api(path + encodeURIComponent(num), 'DELETE', null, expected);
      if (result?.ok!==1 || result.num!==num) throw new Error('删除结果未确认，请重新查单');
      entryForms.documentChanged(path,num,'delete');
      current = null;
      if (this.isConnected) entryForms.success('已删除 ' + num);
    } catch (e) {
      entryForms.documentChanged(path,num,'edit');
      alert(e.message);
    }
    finally {
      deleting = false;
      if (this.isConnected) await loadMQ();
    }
  };

  grid.refreshQuery = loadMQ;
  let revision = 0, detailRevision = 0;
  const canWrite = navGuard(cfg.addPage,true) && (ME?.is_admin || ME?.perms?.products!==false);
  const controls = entryForms.listActions(bar,canWrite && posted ? '/api/miscq/' : null);
  if (!canWrite) {
    bar.querySelector('[data-act="add"]').remove();
    $('mq_del').remove();
  }
  await loadMQ();

  function isTransferNumber(text) { return /^DB\d{11,}$/i.test(text); }
  function filters() {
    const fields = {d1:$('mq_d1').value, d2:$('mq_d2').value, audit:$('mq_audit').value};
    if (cfg.masterFilter === 'transfer') {
      const kw = $('mq_kw').value.trim();
      const exact = isTransferNumber(kw);
      if (exact) fields.d1 = fields.d2 = '';
      return {...fields, wfrom:$('mq_wf').value, wto:$('mq_wt').value, kw:exact ? kw.toUpperCase() : kw};
    }
    return {...fields, wid:$('mq_w').value};
  }
  function clearResults(message) {
    ++revision;
    ++detailRevision;
    current = applied = null;
    syncExport();
    controls.select(null);
    $('mq_master').replaceChildren();
    status(cfg.title + ': ' + message);
    $('mq_dethead').textContent='明细';
    $('mq_detail').replaceChildren();
  }
  async function loadMQ() {
    const body = $('mq_master'), previous = current?.num, query = filters();
    clearResults('正在查询');
    const id = revision;
    let rows;
    try {
      if (query.d1 && query.d2 && query.d1 > query.d2) throw new Error('开始日期不能晚于结束日期');
      rows = await api('/api/miscq?' + new URLSearchParams({bname,...query}));
    }
    catch (e) {
      if (id === revision && body.isConnected) {
        body.textContent = e.message;
        status(cfg.title + ': 查询失败');
      }
      return;
    }
    if (id !== revision || !body.isConnected) return;
    current = rows.find(r=>r.num===previous) || null;
    applied = rows.length ? query : null;
    syncExport();
    let h = '<table data-managed-selection><tr>' + cfg.cols.map(function(c2){
      return '<th>' + (posted && c2[0]==='auditor'?'审核/反审人':c2[1]) + '</th>';
    }).join('') + '</tr>';
    const tot = jxcAmount.sumText(rows.map(r => r.total));
    rows.forEach(function(r, i) {
      const sel = current === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cfg.cols.map(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'total') v = jxcUI.money(v);
        if (c2[0] === 'audit') { const st = v || '待审核'; return '<td style="color:' + (st === '已审核' ? '#27863f' : '#e67e22') + '">' + esc(st) + (r.period_closed?' · 已结账':'') + '</td>'; }
        const right = ['total'].indexOf(c2[0]) >= 0;
        return '<td' + (right ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    const totalIndex = cfg.cols.findIndex(col=>col[0]==='total');
    if (totalIndex > 0) h += `<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="${totalIndex}" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">${jxcUI.money(tot)}</td><td colspan="${cfg.cols.length-totalIndex-1}"></td></tr></tfoot>`;
    $('mq_master').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无单据</div>');
    $('mq_master').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        if (deleting) return;
        current = rows[parseInt(tr.dataset.i)];
        entryForms.selectRow(tr);
        loadDetail(current.num);
      };
    });
    status(cfg.title + ': ' + rows.length + ' 张单据');
    if (current) await loadDetail(current.num);
  }

  async function loadDetail(num) {
    const id = ++detailRevision, body = $('mq_detail');
    controls.select(null);
    current = {...current,actions:[],expected:undefined};
    $('mq_dethead').textContent='明细: ' + num;
    body.replaceChildren();
    let d;
    try {
      d = await api('/api/miscq/' + encodeURIComponent(num));
      if (d.head?.num !== num || d.head.btype !== bname) throw new Error('单据已变更，请重新查询');
      checkMiscDetail(d,bname,num,current);
    }
    catch (e) {
      if (id === detailRevision && body.isConnected) {
        current = null;
        $('mq_master').querySelector('tr[aria-current]')?.removeAttribute('aria-current');
        body.textContent = e.message;
      }
      return;
    }
    if (id !== detailRevision || current?.num!==num || !body.isConnected) return;
    const head = d.head, items = d.items || [];
    const fields = ['audit','period_closed','auditor',...(!posted?['mdate','total','reason','operator','keyman']:[])];
    if (fields.some(k=>current[k]!==head[k])) {
      body.textContent = '单据状态已变更，请重新查询';
      return;
    }
    Object.assign(current,{actions:head.actions,expected:head.expected,stock_applied:head.stock_applied});
    $('mq_dethead').textContent = '明细: ' + num + ' (' + items.length + ' 项)' + (head.period_closed?' · 已结账':'');
    const role = posted && miscAuditLabel(head,d.logs);
    if (role) $('mq_dethead').textContent += ' · '+role+'：'+head.auditor;
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th></tr>';
    const ta = jxcAmount.sumText(items.map(it => it.total));
    items.forEach(function(it) {
      h += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + esc(it.unit || '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(it.qty) + '</td><td style="text-align:right">' + jxcUI.num(it.price) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(it.total) + '</td><td>' + esc(it.memo || '') + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:4px;font-weight:bold">合计: ' + jxcUI.money(ta) + '</div>';
    if (bname==='盘点' && !items.length) body.textContent='无差异明细';
    else body.innerHTML = h;
    if (!deleting && (posted || directStockActions(head).includes('delete'))) controls.select(current);
  }
}

/* ==== /static/newpages23.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 财务往来账务 易特化(单据流水主从, 覆盖financeFlowPage) ================= */

function financeExport(bar, table, filters, filename, ready = () => true) {
  const button = bar.matches('button') ? bar : bar.querySelector('[data-act="exp"]');
  button.hidden = !navGuard('export_all',true) || (table==='bankflow' && !navGuard('bank_flow',true));
  let downloading = false;
  const sync = () => { button.disabled = downloading || !ready(); };
  sync();
  button.onclick = async () => {
    if (button.disabled || !ready()) return;
    downloading = true;
    sync();
    try {
      const params = new URLSearchParams(filters());
      const res = await fetch('/api/export/' + table + '?' + params, {headers:{Authorization:'Bearer '+TOKEN}});
      if (!res.ok) {
        if (res.status===401) showLogin();
        const data = await res.json().catch(()=>({}));
        throw new Error(data.detail || '导出失败');
      }
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = filename + '.xlsx';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    } catch (e) { ElementPlus.ElMessage.error(e.message); }
    finally { downloading = false; sync(); }
  };
  return sync;
}

function financeDates(prefix, load) {
  const preset = $(prefix+'_days'), start = $(prefix+'_d1'), end = $(prefix+'_d2');
  preset.onchange = () => {
    if (!preset.value) return;
    end.value = jxcUI.today();
    start.value = preset.value==='all' ? '' : preset.value==='month' ? end.value.slice(0,8)+'01' : jxcUI.today(-29);
    return load();
  };
  start.onchange = end.onchange = () => { preset.value=''; return load(); };
}

async function financeFlowPage(kind, bar, grid) {
  const isSup = kind === 'supplier';
  const src = isSup ? 'suppliers' : 'customers';
  const label = isSup ? '供应商' : '客户';
  const partners = await api('/api/' + src + '?for_query=1');
  const today = jxcUI.today();
  const opts = partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  let selected = null, revision = 0, detailRevision = 0;

  bar.innerHTML = '<b style="color:#2b528c">' + label + '往来账务</b>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  financeExport(bar,kind+'_flow',()=>({partner:$('ff_partner').value,d1:$('ff_d1').value,d2:$('ff_d2').value}),label+'往来账务');
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML =
    '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="ff_partner" style="width:160px"><option value="">全部</option>' + opts + '</select>' +
    '<select id="ff_days"><option value="30">最近30天</option><option value="all">全部</option><option value="month">本月</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="ff_d1" type="date" style="width:118px"> 至 <input id="ff_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="ff_go">查询(Q)</button>' +
    '<label><input type="checkbox" id="ff_filter"> 筛选</label></div>' +
    '<div id="ff_master"></div>' +
    '<div style="border-top:2px solid #3a6ea5;margin-top:8px;padding-top:6px"><b style="color:#2b528c" id="ff_dethead">明细 (点击上方单据行)</b><div id="ff_detail"></div></div>';

  $('ff_go').onclick = loadFF;
  $('ff_partner').onchange = loadFF;
  financeDates('ff', loadFF);
  $('ff_d1').value = jxcUI.today(-29);

  await loadFF();

  async function loadFF() {
    const id = ++revision, master = $('ff_master');
    ++detailRevision;
    master.replaceChildren();
    $('ff_detail').replaceChildren();
    $('ff_dethead').textContent = '明细 (点击上方单据行)';
    const qs = '?kind=' + kind + '&partner=' + encodeURIComponent($('ff_partner').value || '') +
      '&d1=' + ($('ff_d1').value || '') + '&d2=' + ($('ff_d2').value || '');
    let rows;
    try { rows = await api('/api/finance/bills' + qs); }
    catch (e) {
      if (id === revision && master.isConnected) {
        selected = null;
        master.textContent = e.message;
        status(label + '往来账务: 查询失败');
      }
      return;
    }
    if (id !== revision || !master.isConnected) return;
    selected = rows.find(r=>r.num===selected?.num) || null;
    const cols = [['num','单据编号'],['custom_num','自定义单号'],['partner',label],['btype','类型'],['warehouse','仓库'],
      ['mdate','日期'],['bank','银行'],['total',isSup?'应付金额':'应收金额'],['paid',isSup?'实付':'实收'],['discount','优惠'],['owe','欠款变动'],
      ['keyman','经手人'],['auditor','审核人'],['operator','制单人'],['memo','备注']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tT = jxcAmount.sumText(rows.map(r => r.total));
    const tP = jxcAmount.sumText(rows.map(r => r.paid));
    const tD = jxcAmount.sumText(rows.map(r => r.discount));
    const tO = jxcAmount.sumText(rows.map(r => r.owe));
    rows.forEach(function(r, i) {
      const sel = selected === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cols.map(function(c2) {
        let v = r[c2[0]];
        if (['total','paid','discount','owe'].indexOf(c2[0]) >= 0) v = jxcUI.money(v);
        const right = ['total','paid','discount','owe'].indexOf(c2[0]) >= 0;
        return '<td' + (right ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="7" style="text-align:right">合计:</td>' +
      '<td style="text-align:right">' + jxcUI.money(tT) + '</td><td style="text-align:right">' + jxcUI.money(tP) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(tD) + '</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(tO) + '</td>' +
      '<td colspan="4"></td></tr></tfoot>';
    master.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无单据</div>');
    master.querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        selected = rows[parseInt(tr.dataset.i)];
        loadDetail(selected.num);
      };
    });
    status(label + '往来账务 ' + rows.length + ' 张单据 | ' + (isSup?'应付 ':'应收 ') + jxcUI.money(tT) + ' | 欠款变动 ' + jxcUI.money(tO));
    if (selected) await loadDetail(selected.num);
  }

  async function loadDetail(num) {
    const id = ++detailRevision, detail = $('ff_detail');
    $('ff_dethead').textContent = '明细: ' + num;
    detail.replaceChildren();
    let d;
    try { d = await api('/api/finance/bill/' + encodeURIComponent(num)); }
    catch (e) {
      if (id === detailRevision && detail.isConnected) detail.textContent = e.message;
      return;
    }
    if (id !== detailRevision || !detail.isConnected) return;
    const items = d.items || [];
    $('ff_dethead').textContent = '明细: ' + num + ' (' + items.length + ' 项)';
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th></tr>';
    const ta = jxcAmount.sumText(items.map(it => it.total));
    items.forEach(function(it) {
      h += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + esc(it.unit||'') + '</td><td>' + esc(it.spec||'') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(it.qty) + '</td><td style="text-align:right">' + jxcUI.num(it.price) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(it.total) + '</td><td>' + esc(it.memo||'') + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:4px;font-weight:bold">合计: ' + jxcUI.money(ta) + '</div>';
    detail.innerHTML = h;
  }
}


/* ================= 应付/应收 汇总 易特化(覆盖financeSummaryPage) ================= */
async function financeSummaryPage(kind, title, bar, grid) {
  const isSup = kind === 'supplier';
  const label = isSup ? '供应商' : '客户';
  const today = jxcUI.today();
  bar.innerHTML = '<b style="color:#2b528c">' + title + '</b>' +
    ' <button class="btn" data-act="det">查看明细</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  const detailPage = isSup ? 's_flow' : 'c_flow';
  bar.querySelector('[data-act="det"]').hidden = !navGuard(detailPage,true);
  bar.querySelector('[data-act="det"]').onclick = function(){ nav(detailPage); };
  financeExport(bar,kind+'_summary',()=>({partner:$('fs_partner').value,d1:$('fs_d1').value,d2:$('fs_d2').value}),title);
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>' + label + '</label><select id="fs_partner" style="width:150px"><option value="">全部</option></select>' +
    '<label>日期</label><input id="fs_d1" type="date" style="width:118px"> 至 <input id="fs_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="fs_go">查询(Q)</button></div><div id="fs_body"></div>';

  const partners = await api('/api/' + (isSup ? 'suppliers' : 'customers') + '?for_query=1');
  $('fs_partner').innerHTML = '<option value="">全部</option>' + partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  $('fs_go').onclick = loadFS;
  $('fs_partner').onchange = loadFS;
  ['fs_d1','fs_d2'].forEach(function(id2){ $(id2).onchange = loadFS; });
  await loadFS();

  async function loadFS() {
    let rows = await api('/api/finance/summary2?kind=' + kind + '&d1=' + ($('fs_d1').value||'') + '&d2=' + ($('fs_d2').value||''));
    const pf = $('fs_partner').value;
    if (pf) rows = rows.filter(function(r){ return r.partner === pf; });
    const cols = [['partner',label],['payable',isSup?'应付金额':'应收金额'],['paid',isSup?'实付金额':'实收金额'],['discount','优惠金额'],['owed','期末欠款'],['invoiced','已开票金额'],['uninvoiced','未开票金额'],['prev_owed','期初欠款']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const s = cols.slice(1).map(([key]) => jxcAmount.sumText(rows.map(r => r[key])));
    rows.forEach(function(r) {
      h += '<tr>';
      cols.forEach(function(c2, ci) {
        let v = r[c2[0]];
        if (ci > 0) v = jxcUI.money(v);
        h += '<td' + (ci > 0 ? ' style="text-align:right"' + (c2[0]==='owed' ? ';color:#c0392b' : '') : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td style="text-align:right">合计:</td>' +
      s.map(function(x){ return '<td style="text-align:right">' + jxcUI.money(x) + '</td>'; }).join('') + '</tr></tfoot>';
    $('fs_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无数据</div>');
    status(title + ' ' + rows.length + ' 个' + label + ' | ' + (isSup?'应付':'应收') + '合计 ' + jxcUI.money(s[0]) + ' | 期末欠款 ' + jxcUI.money(s[3]));
  }
}


/* ================= 对账单(打印式报表) ================= */
async function statementPage(kind, bar, grid) {
  const isSup = kind === 'supplier';
  const label = isSup ? '供应商' : '客户';
  const partners = await api('/api/' + (isSup ? 'suppliers' : 'customers') + '?for_query=1');
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  bar.innerHTML = '<b style="color:#2b528c">' + label + '对账单</b>' +
    ' <button class="btn" data-act="print">打印</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  bar.querySelector('[data-act="print"]').onclick = function(){ window.print(); };
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>' + label + '</label><select id="st_partner" style="width:170px"><option value="">(请选择)</option>' +
    partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('') + '</select>' +
    '<label>日期</label><input id="st_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="st_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="st_go">生成对账单</button></div><div id="st_body" style="padding:6px"></div>';

  $('st_go').onclick = gen;
  $('st_partner').onchange = gen;

  async function gen() {
    const partner = $('st_partner').value;
    if (!partner) { $('st_body').innerHTML = '<div style="padding:20px;color:#888">请选择' + label + '后生成对账单</div>'; return; }
    const d = await api('/api/finance/statement?kind=' + kind + '&partner=' + encodeURIComponent(partner) + '&d1=' + $('st_d1').value + '&d2=' + $('st_d2').value);
    const s = d.summary;
    let h = '<div style="background:#fff;padding:16px;border:1px solid #dde3ea">';
    h += '<div style="text-align:center;font-size:20px;font-weight:bold">' + esc(d.company || '公司名称') + '</div>';
    h += '<div style="text-align:center;font-size:16px;margin:4px 0 10px">' + label + '对账单</div>';
    h += '<div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:6px"><span>' + label + ': ' + esc(partner) + '</span><span>对账期间: ' + esc(d.d1 || '起始') + ' 至 ' + esc(d.d2) + '</span></div>';
    h += '<table><tr><th>No.</th><th>单据编号</th><th>单据日期</th><th>产品编号</th><th>产品名称</th><th>单位</th><th>规格</th><th>数量</th><th>单价</th><th>金额</th></tr>';
    d.rows.forEach(function(r, i) {
      h += '<tr><td style="text-align:center">' + (i+1) + '</td><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.pcode) + '</td><td>' + esc(r.pname) + '</td>' +
        '<td>' + esc(r.unit || '') + '</td><td>' + esc(r.spec || '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.price) + '</td><td style="text-align:right">' + jxcUI.money(r.total) + '</td></tr>';
    });
    h += '</table>';
    h += '<div style="margin-top:10px;font-size:13px;display:grid;grid-template-columns:repeat(3,1fr);gap:6px">' +
      '<div>本期' + (isSup?'应付':'应收') + ' <b>' + jxcUI.money(s.payable) + '</b></div>' +
      '<div>优惠: <b>' + jxcUI.money(s.discount) + '</b></div>' +
      '<div>本期' + (isSup?'实付':'实收') + ' <b>' + jxcUI.money(s.paid) + '</b></div>' +
      '<div>上期欠款: <b>' + jxcUI.money(s.prev_owed) + '</b></div>' +
      '<div>本期欠款: <b>' + jxcUI.money(s.cur_owed) + '</b></div>' +
      '<div>总欠款: <b style="color:#c0392b">' + jxcUI.money(s.total_owed) + '</b></div></div>';
    h += '</div>';
    $('st_body').innerHTML = h;
    status(label + '对账单已生成: ' + d.rows.length + ' 行 | 总欠款 ' + jxcUI.money(s.total_owed));
  }
}


/* ================= 收入/支出管理 易特化(覆盖iePage) ================= */
async function iePage(ietype, bar, grid) {
  const itype = (ietype === 'income' || ietype === '收入') ? '收入' : '支出';
  const label = itype;
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  const accounts = await api('/api/bank/accounts');
  const acctOpts = accounts.filter(a=>!a.stop).map(function(a){ return '<option value="' + esc(a.name) + '">' + esc(a.name) + '</option>'; }).join('');
  const dict = await api('/api/dict/' + (itype === '收入' ? 'income_name' : 'expense_name')).catch(function(){ return []; });

  bar.innerHTML = '<b style="color:#2b528c">' + label + '管理</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" data-act="del">删除</button>' +
    ' <button class="btn" data-act="names">' + label + '名称维护</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';

  const catOpts = (dict || []).map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="ie_cat" style="width:140px"><option value="">全部</option>' + catOpts + '</select>' +
    '<select id="ie_days"><option value="month">本月</option><option value="30">最近30天</option><option value="all">全部</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="ie_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="ie_d2" type="date" value="' + today + '" style="width:118px">' +
    '<label>审核</label><select id="ie_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="ie_go">查询(Q)</button></div>' +
    '<div id="ie_body"></div>';

  let SEL = null, revision = 0;
  const controls = entryForms.listActions(bar,'/api/income_expense/');
  grid.refreshQuery = load;
  $('ie_go').onclick = load;
  $('ie_cat').onchange = $('ie_audit').onchange = load;
  financeDates('ie', load);
  bar.querySelector('[data-act="add"]').onclick = function() {
    dlgOpen('<h3>新增' + label + '</h3><div class="frm">' +
      '<label>' + label + '名称</label><input id="ie_n_cat" list="ie_dl_cat" value="' + esc((dict[0]||{}).name || '') + '"><datalist id="ie_dl_cat">' + catOpts + '</datalist>' +
      '<label>' + label + '账户</label><select id="ie_n_acct">' + acctOpts + '</select>' +
      '<label>日期</label><input id="ie_n_date" type="date" value="' + today + '">' +
      '<label>金额</label><input id="ie_n_amt" type="number" step="any" value="0">' +
      '<label>经手人</label><input id="ie_n_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
      '<label>备注</label><input id="ie_n_memo"></div>' +
      '<div class="dlgbtns entry-actions"><button class="el-button" onclick="dlgClose()">取消</button>'+entryForms.button('ie_n_ok','保存','Check',true)+'</div>');
    $('ie_n_ok').onclick = async function() {
      if (this.disabled) return;
      this.disabled = true;
      try {
        const r = await entryForms.postFunds('/api/income_expense', { ietype: itype, category: $('ie_n_cat').value, account: $('ie_n_acct').value,
          mdate: $('ie_n_date').value, amount: pageDecimal('ie_n_amt'), keyman: $('ie_n_keyman').value, memo: $('ie_n_memo').value, way: '' });
        if (!this.isConnected) return;
        dlgClose();
        SEL = r;
        entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
        await load();
      } catch(e) {
        if (!e.uncertain) this.disabled = false;
        else this.querySelector('span').textContent = '待核对';
        alert(e.message);
      }
    };
  };
  bar.querySelector('[data-act="del"]').onclick = function() {
    if (!SEL) { alert('请先点击选择一行'); return; }
    if (SEL.period_closed) return;
    if (!confirm('删除单据 ' + SEL.num + ' ? 账户余额将回冲')) return;
    api('/api/income_expense/' + SEL.num, 'DELETE').then(function(){ SEL = null; load(); }).catch(function(e){ alert(e.message); });
  };
  bar.querySelector('[data-act="names"]').onclick = function() {
    const key = itype === '收入' ? 'income_name' : 'expense_name';
    dlgOpen('<h3>' + label + '名称维护</h3><div style="display:flex;gap:6px;margin-bottom:8px"><input id="dn_name" placeholder="名称"><button class="btn green" id="dn_add">新增</button></div><div id="dn_list"></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>');
    const loadN = function() { api('/api/dict/' + key).then(function(rows){ $('dn_list').innerHTML = '<table><tr><th>名称</th><th>删除</th></tr>' + rows.map(function(x){ return '<tr><td>' + esc(x.name) + '</td><td><button class="btn red" style="padding:1px 6px" data-dn="' + esc(x.name) + '">删</button></td></tr>'; }).join('') + '</table>'; $('dn_list').querySelectorAll('button[data-dn]').forEach(function(b){ b.onclick = function(){ api('/api/dict/' + key + '/' + encodeURIComponent(b.dataset.dn), 'DELETE').then(loadN); }; }); }); };
    $('dn_add').onclick = function() { if (!$('dn_name').value.trim()) { alert('请输入名称'); return; } api('/api/dict/' + key, 'POST', { name: $('dn_name').value.trim() }).then(function(){ $('dn_name').value=''; loadN(); }).catch(function(e){ alert(e.message); }); };
    loadN();
  };
  const filters = () => ({ietype:itype,d1:$('ie_d1').value,d2:$('ie_d2').value,
    category:$('ie_cat').value,audit:$('ie_audit').value});
  financeExport(bar, itype === '收入' ? 'income' : 'expense', filters, label+'管理');

  await load();

  async function load() {
    const id = ++revision, body = $('ie_body'), qs = new URLSearchParams(filters()).toString();
    controls.select(null);
    body.replaceChildren();
    let rows;
    try { rows = await api('/api/income_expense_q?' + qs); }
    catch (e) {
      if (id === revision && body.isConnected) ElementPlus.ElMessage.error(e.message);
      return;
    }
    if (id !== revision || !body.isConnected || qs!==new URLSearchParams(filters()).toString()) return;
    SEL = rows.find(r=>r.num===SEL?.num) || null;
    controls.select(SEL);
    const cols = [['num','单据编号'],['category',label + '名称'],['account',label + '账户'],['mdate','日期'],['amount','金额'],['operator','制单人'],['keyman','经手人'],['auditor','审核人'],['memo','备注'],['audit','状态']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tot = jxcAmount.sumText(rows.map(r => r.amount));
    rows.forEach(function(r, i) {
      const sel = SEL === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cols.map(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'amount') v = jxcUI.money(v);
        if (c2[0] === 'audit') { const st = v || '待审核'; return '<td style="color:' + (st==='已审核' ? '#27863f' : '#e67e22') + '">' + esc(st) + (r.period_closed?' · 已结账':'') + '</td>'; }
        return '<td' + (c2[0]==='amount' ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="4" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(tot) + '</td><td colspan="5"></td></tr></tfoot>';
    $('ie_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    $('ie_body').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() { SEL = rows[parseInt(tr.dataset.i)]; controls.select(SEL); };
      tr.ondblclick = controls.toggle;
    });
    status(label + '管理: ' + rows.length + ' 条 | 金额合计 ' + jxcUI.money(tot));
  }
}

/* ================= 银行流水账 ================= */
async function bankFlowPage(bar, grid) {
  const accounts = await api('/api/bank/accounts');
  const today = jxcUI.today();
  bar.innerHTML = '<b style="color:#2b528c">银行流水账</b> <button class="btn gray" data-act="exp">导出</button> <button class="btn gray" data-act="close">关闭</button>';
  const filters = () => ({account:$('bf_acct').value,d1:$('bf_d1').value,d2:$('bf_d2').value});
  financeExport(bar, 'bankflow', filters, '银行流水账');
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };
  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>账户</label><select id="bf_acct" style="width:160px"><option value="">全部</option>' + accounts.map(function(a){ return '<option value="' + esc(a.name) + '">' + esc(a.name) + '</option>'; }).join('') + '</select>' +
    '<label>日期</label><input id="bf_d1" type="date" style="width:118px"> 至 <input id="bf_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="bf_go">查询(Q)</button></div><div id="bf_body"></div>';
  $('bf_go').onclick = load;
  grid.refreshQuery = load;
  $('bf_acct').onchange = $('bf_d1').onchange = $('bf_d2').onchange = load;
  await load();
  async function load() {
    const qs = new URLSearchParams(filters()).toString();
    const rows = await api('/api/bankflow?' + qs);
    if (!$('bf_body') || qs!==new URLSearchParams(filters()).toString()) return;
    let h = '<table><tr><th>日期</th><th>账户</th><th>类型</th><th>单号</th><th>对方/摘要</th><th>借贷方式</th><th>收入(借方)</th><th>支出(贷方)</th><th>余额</th><th>操作员</th></tr>';
    const ti = jxcAmount.sumText(rows.map(r => r.inflow));
    const to = jxcAmount.sumText(rows.map(r => r.outflow));
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.mdate) + '</td><td>' + esc(r.account) + '</td><td>' + esc(r.btype) + '</td><td>' + esc(r.num) + '</td>' +
        '<td>' + esc(r.partner) + '</td><td>' + esc(r.way) + '</td>' +
        '<td style="text-align:right;color:#27863f">' + (r.inflow ? jxcUI.money(r.inflow) : '') + '</td>' +
        '<td style="text-align:right;color:#c0392b">' + (r.outflow ? jxcUI.money(r.outflow) : '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(r.balance) + '</td><td>' + esc(r.operator) + '</td></tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="6" style="text-align:right">合计:</td>' +
      '<td style="text-align:right">' + jxcUI.money(ti) + '</td><td style="text-align:right">' + jxcUI.money(to) + '</td><td colspan="2"></td></tr></tfoot>';
    $('bf_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    status('银行流水账: ' + rows.length + ' 笔 | 收入 ' + jxcUI.money(ti) + ' | 支出 ' + jxcUI.money(to));
  }
}


/* ================= 预付款/预收款 资金单据列表 ================= */
async function fundBillPage(kind, bar, grid) {
  const isPre = kind === '预付';
  const btype = isPre ? '预付款' : '预收款';
  const label = isPre ? '供应商' : '客户';
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  const partnerPath = '/api/' + (isPre ? 'suppliers' : 'customers') + '?for_query=1';
  const options = rows => rows.map(p=>`<option value="${esc(p.name)}">${esc(p.name)}</option>`).join('');

  bar.innerHTML = '<b style="color:#2b528c">' + label + btype + '查询</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" data-act="del">删除</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="fb_partner" style="width:150px"><option value="">全部</option></select>' +
    '<select id="fb_days"><option value="month">本月</option><option value="30">最近30天</option><option value="all">全部</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="fb_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="fb_d2" type="date" value="' + today + '" style="width:118px">' +
    '<label>审核</label><select id="fb_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="fb_go">查询(Q)</button></div><div id="fb_body"></div>';

  let SEL = null, revision = 0;
  const body = $('fb_body'), partner = $('fb_partner');
  const controls = entryForms.listActions(bar,'/api/fundbill/');
  grid.refreshQuery = load;
  $('fb_go').onclick = load;
  $('fb_partner').onchange = $('fb_audit').onchange = load;
  financeDates('fb', load);
  bar.querySelector('[data-act="add"]').onclick = async function() {
    this.disabled = true;
    let partners, accounts;
    try {
      [partners,accounts] = await Promise.all([api(partnerPath),api('/api/bank/accounts')]);
    } catch (e) {
      return ElementPlus.ElMessage.error(e.message);
    } finally { this.disabled = false; }
    if (!this.isConnected) return;
    const activeOpts = options(partners.filter(p=>!p.stop));
    const acctOpts = options(accounts.filter(a=>!a.stop));
    dlgOpen('<h3>新增' + btype + '</h3><div class="frm">' +
      '<label>' + label + '</label><select id="fb_n_partner">' + activeOpts + '</select>' +
      '<label>' + (isPre ? '付款' : '收款') + '日期</label><input id="fb_n_date" type="date" value="' + today + '">' +
      '<label>金额</label><input id="fb_n_amt" type="number" step="any" value="0">' +
      '<label>' + (isPre ? '付款' : '收款') + '账户</label><select id="fb_n_acct">' + acctOpts + '</select>' +
      '<label>经手人</label><input id="fb_n_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
      '<label>备注</label><input id="fb_n_memo"></div>' +
      '<div class="dlgbtns entry-actions"><button class="el-button" onclick="dlgClose()">取消</button>'+entryForms.button('fb_n_ok','保存','Check',true)+'</div>');
    $('fb_n_ok').onclick = async function() {
      if (this.disabled) return;
      this.disabled = true;
      try {
        const r = await entryForms.postFunds('/api/fundbill', { btype: btype, partner: $('fb_n_partner').value, mdate: $('fb_n_date').value,
          amount: pageDecimal('fb_n_amt'), account: $('fb_n_acct').value, keyman: $('fb_n_keyman').value, memo: $('fb_n_memo').value, way: '' });
        if (!this.isConnected) return;
        dlgClose();
        SEL = r;
        entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
        await load();
      } catch (e) {
        if (!e.uncertain) this.disabled = false;
        else this.querySelector('span').textContent = '待核对';
        alert(e.message);
      }
    };
  };
  bar.querySelector('[data-act="del"]').onclick = function() {
    if (!SEL) { alert('请先选择一行'); return; }
    if (SEL.period_closed) return;
    if (!confirm('删除 ' + SEL.num + ' ? 账户余额将回冲')) return;
    api('/api/fundbill/' + encodeURIComponent(SEL.num), 'DELETE').then(function(){ SEL=null; load(); }).catch(function(e){ alert(e.message); });
  };
  const filters = () => ({btype,partner:$('fb_partner').value,d1:$('fb_d1').value,d2:$('fb_d2').value,
    audit:$('fb_audit').value});
  financeExport(bar, 'fundbill', () => {
    if (partner.selectedIndex < 0) throw new Error('请先重新查询');
    return filters();
  }, label+btype+'查询');

  await load();

  async function load() {
    const id = ++revision, filter = filters(), qs = new URLSearchParams(filter).toString();
    controls.select(null);
    body.replaceChildren();
    let rows, partners;
    try {
      [rows,partners] = await Promise.all([api('/api/fundbill?' + qs),api(partnerPath)]);
    } catch (e) {
      if (id !== revision || !body.isConnected) return;
      SEL = null;
      partner.replaceChildren();
      status('查询失败');
      return ElementPlus.ElMessage.error(e.message);
    }
    if (id !== revision || !body.isConnected || qs!==new URLSearchParams(filters()).toString()) return;
    partner.innerHTML = '<option value="">全部</option>' + options(partners);
    partner.value = filter.partner;
    if (filter.partner && !partner.value) {
      SEL = null;
      status(label + '已变更，请重新查询');
      return ElementPlus.ElMessage.warning(label + '已变更，请重新查询');
    }
    SEL = rows.find(r=>r.num===SEL?.num) || null;
    controls.select(SEL);
    let total = 0;
    let h = '<table><tr><th>单据编号</th><th>' + label + '</th><th>' + (isPre?'付款':'收款') + '日期</th><th>金额</th><th>列表累计</th><th>' + (isPre?'付款':'收款') + '账户</th><th>制单人</th><th>经手人</th><th>审核人</th><th>备注</th><th>状态</th></tr>';
    rows.forEach(function(r, i) {
      total = jxcAmount.moneySum(total, r.amount);
      const sel = SEL === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '><td>' + esc(r.num) + '</td><td>' + esc(r.partner) + '</td><td>' + esc(r.mdate) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td style="text-align:right">' + jxcUI.money(total) + '</td>' +
        '<td>' + esc(r.account||'') + '</td><td>' + esc(r.operator||'') + '</td><td>' + esc(r.keyman||'') + '</td><td>' + esc(r.auditor||'') + '</td>' +
        '<td>' + esc(r.memo||'') + '</td><td style="color:' + ((r.audit||'待审核')==='已审核'?'#27863f':'#e67e22') + '">' + esc(r.audit||'待审核') + (r.period_closed?' · 已结账':'') + '</td></tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="3" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(total) + '</td><td colspan="7"></td></tr></tfoot>';
    body.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    body.querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() { SEL = rows[parseInt(tr.dataset.i)]; controls.select(SEL); };
      tr.ondblclick = controls.toggle;
    });
    status(label + btype + '查询: ' + rows.length + ' 张 | 金额合计 ' + jxcUI.money(total));
  }
}

/* ==== /static/newpages13.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次10: 查询页易特化(筛选区+完整列+合计行) 覆盖旧bqPage ================= */

const Q2_CFG = {
  q_cg_order: { title: '采购订单查询', api: '/api/porder/purchase', partnerField: 'supplier', partnerSrc: 'suppliers',
    dateKey: 'mdate', audit: false, statusField: 'status',
    cols: [['num','单据编号'],['status','状态'],['mdate','订货日期'],['supplier','供应商'],['total','订单金额','r'],['keyman','经手人'],['operator','制单'],['custom_num','自定义单号'],['memo','备注']],
    totals: [['total','订单金额']] },
  q_cg_in: { title: '采购入库查询', api: '/api/purchase?numfilter=main', partnerField: 'supplier', partnerSrc: 'suppliers',
    dateKey: 'mdate', audit: true,
    cols: [['num','单据编号'],['mdate','入库日期'],['supplier','供应商'],['custom_num','自定义单号'],['pay_account','付款银行'],['total','商品金额','r'],['freight','运费','r'],['discount','优惠','r'],['paid','已付','r'],['memo','备注'],['keyman','经手人'],['operator','制单'],['audit','审核']],
    totals: [['total','商品金额'],['freight','运费'],['paid','已付']] },
  q_cg_ret: { title: '采购退货查询', api: '/api/purchase?numfilter=CT', partnerField: 'supplier', partnerSrc: 'suppliers',
    dateKey: 'mdate', returned: true,
    cols: [['num','单据编号'],['mdate','日期'],['supplier','供应商'],['total','退货金额','r'],['memo','备注'],['operator','制单'],['status','状态']],
    totals: [['total','退货金额']] },
  q_xs_quote: { title: '销售报价查询', api: '/api/quote', partnerField: 'customer', partnerSrc: 'customers',
    dateKey: 'mdate', audit: false, statusField: 'status',
    cols: [['num','单据编号'],['status','状态'],['mdate','日期'],['customer','客户'],['total','金额','r'],['keyman','经手人'],['operator','制单'],['memo','备注']] },
  q_xs_order: { title: '销售订单查询', api: '/api/porder/sale', partnerField: 'customer', partnerSrc: 'customers',
    dateKey: 'mdate', audit: false, statusField: 'status',
    cols: [['num','单据编号'],['status','状态'],['mdate','订货日期'],['customer','客户'],['total','订单金额','r'],['keyman','经手人'],['operator','制单'],['custom_num','自定义单号'],['memo','备注']] },
  q_xs_out: { title: '销售出库查询', api: '/api/sale', partnerField: 'customer', partnerSrc: 'customers',
    dateKey: 'mdate', audit: true,
    cols: [['num','单据编号'],['mdate','出库日期'],['customer','客户'],['custom_num','自定义单号'],['pay_account','收款账户'],['total','商品金额','r'],['freight','运费','r'],['discount','优惠','r'],['paid','已收','r'],['memo','备注'],['keyman','经手人'],['operator','制单'],['audit','审核']],
    totals: [['total','商品金额'],['freight','运费'],['paid','已收']] },
  q_xs_ret: { title: '销售退货查询', api: '/api/purchase?numfilter=XT', partnerField: 'supplier', partnerSrc: 'customers',
    dateKey: 'mdate', returned: true,
    cols: [['num','单据编号'],['mdate','日期'],['supplier','客户'],['total','退货金额','r'],['memo','备注'],['operator','制单'],['status','状态']],
    totals: [['total','退货金额']] },
  q_prod_in:  { title: '生产入库查询', api: '/api/productions', ptype: '生产入库', noFilter: true, dateKey: 'mdate', edit: true, search: true, audit: true,
    cols: [['num','单号'],['mdate','日期'],['audit','审核状态'],['plan_num','计划号'],['pcode','产品编号'],['pname','产品名称'],['warehouse','仓库'],['qty','数量','r'],['operator','操作员']] },
  q_prod_out: { title: '生产领料查询', api: '/api/productions', ptype: '生产领料', noFilter: true, dateKey: 'mdate', edit: true, search: true, audit: true,
    cols: [['num','单号'],['mdate','日期'],['audit','审核状态'],['dept','部门'],['receiver','领料人'],['plan_num','计划号'],['pcode','产品编号'],['pname','产品名称'],['warehouse','仓库'],['qty','数量','r'],['operator','操作员']] },
  q_sc_ret:   { title: '生产退料查询', api: '/api/misc/scrt', partnerField: null, partnerSrc: null,
    dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['plan_num','计划号'],['warehouse','仓库'],['reason','事由'],['total','金额','r'],['operator','操作员']],
    totals: [['total','金额']] },
  q_ww_in:    { title: '委外加工入库查询', api: '/api/misc/wairu', dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','加工厂/事由'],['total','金额','r'],['operator','操作员']],
    totals: [['total','金额']] },
  q_ww_tui:   { title: '委外加工退料查询', api: '/api/misc/watui', dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额','r'],['operator','操作员']],
    totals: [['total','金额']] },
  q_ww_ling:  { title: '委外加工领料查询', api: '/api/misc/wailiao', dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','加工厂/事由'],['total','金额','r'],['operator','操作员']],
    totals: [['total','金额']] },
  q_qt_in:    { title: '其它入库查询', api: '/api/misc/misc_in/items', dateKey: 'mdate', audit: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['pcode','产品代码'],['pname','产品名称'],['qty','数量','r'],['total','金额','r'],['audit','审核'],['reason','事由'],['operator','操作员']],
    totals: [['total','金额']] },
  q_qt_out:   { title: '其它出库查询', api: '/api/misc/misc_out', dateKey: 'mdate', audit: true,
    cols: [['num','单号'],['mdate','日期'],['warehouse','仓库'],['reason','事由'],['total','金额','r'],['audit','审核'],['operator','操作员']],
    totals: [['total','金额']] },
  q_s_pay:    { title: '供应商付款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('付款单'), partnerField: 'partner', partnerSrc: 'suppliers',
    dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['account','付款账户'],['partner','供应商'],['amount','金额','r'],['way','方式'],['memo','备注'],['operator','操作员']],
    totals: [['amount','金额']] },
  q_c_rec:    { title: '客户收款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('收款单'), partnerField: 'partner', partnerSrc: 'customers',
    dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['account','收款账户'],['partner','客户'],['amount','金额','r'],['way','方式'],['memo','备注'],['operator','操作员']],
    totals: [['amount','金额']] },
  q_s_inv:    { title: '供应商发票查询', api: '/api/invoices?itype=' + encodeURIComponent('供应商发票'), partnerField: 'partner', partnerSrc: 'suppliers',
    dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['partner','供应商'],['amount','金额','r'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']] },
  q_c_inv:    { title: '客户发票查询', api: '/api/invoices?itype=' + encodeURIComponent('客户发票'), partnerField: 'partner', partnerSrc: 'customers',
    dateKey: 'mdate', audit: false,
    cols: [['num','单号'],['mdate','日期'],['partner','客户'],['amount','金额','r'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']] }
};
// query search fields
['q_prod_in','q_prod_out','q_sc_ret'].forEach(function(k){ if (Q2_CFG[k]) Q2_CFG[k].search = ['num','plan_num','pname','pcode','reason']; });
['q_sc_ret','q_ww_in','q_ww_tui','q_ww_ling','q_qt_in','q_qt_out'].forEach(function(k){ if (Q2_CFG[k]) Q2_CFG[k].search = ['num','warehouse']; });
Object.keys(Q2_CFG).forEach(function(k){ var c=Q2_CFG[k]; if (!c.search && c.cols && c.cols.some(function(x){return x[0]==='num';})) c.search=['num']; });
// mod 权限映射补齐(沿用旧定义)
(function() {
  const map = { q_cg_order:'purchase', q_cg_in:'purchase', q_cg_ret:'purchase', q_xs_quote:'sale',
    q_xs_order:'sale', q_xs_out:'sale', q_xs_ret:'sale', q_prod_in:'stock', q_prod_out:'stock',
    q_sc_ret:'stock', q_ww_in:'stock', q_ww_tui:'stock', q_ww_ling:'stock', q_qt_in:'stock',
    q_qt_out:'stock', q_s_pay:'bank', q_c_rec:'bank', q_s_inv:'bank', q_c_inv:'bank' };
  for (const k in map) { if (Q2_CFG[k]) Q2_CFG[k].mod = map[k]; }
})();

// Returns post on save. The default audit flag on the storage table does not apply.
function returnSummary({num,mdate,supplier,wid,keyman,total,operator,memo,period_closed}) {
  return {num,mdate,supplier,wid,keyman,total,operator,status:'已退货',memo,period_closed};
}

async function q2Page(key, bar, grid) {
  const cfg = Q2_CFG[key];
  const today = jxcUI.today();
  const monthStart = today.slice(0, 8) + '01';

  // 筛选区(易特式)
  let partnerOpts = '';
  if (cfg.partnerSrc) {
    const partners = await api('/api/' + cfg.partnerSrc);
    partnerOpts = partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  }
  bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
    (cfg.partnerField ? ' <label style="font-size:13px">' + (cfg.partnerSrc === 'suppliers' ? '供应商' : '客户') + ':</label><select id="q2_partner" style="width:130px"><option value="">全部</option>' + partnerOpts + '</select>' : '') +
    ' <label style="font-size:13px">日期:</label><input id="q2_d1" type="date" value="' + monthStart + '" style="width:120px">' +
    ' 至 <input id="q2_d2" type="date" value="' + today + '" style="width:120px">' +
    (cfg.audit ? ' <label style="font-size:13px">审核:</label><select id="q2_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' : '') +
    ' <button class="btn" id="q2_go">查询</button>' +
    ' <button class="btn gray" onclick="nav(\'' + key + '\')">刷新</button>' +
    ' <button class="btn gray" onclick="doExport(\'' + cfg.api.replace('/api/', '') + '\',\'' + cfg.title + '.xlsx\')">导出Excel</button>';
  $('q2_go').onclick = loadQ2;
  ['q2_partner','q2_d1','q2_d2'].forEach(function(id2) { if ($(id2)) $(id2).onchange = loadQ2; });
  const auSel = $('q2_audit'); if (auSel) auSel.onchange = loadQ2;

  await loadQ2();

  async function loadQ2() {
    let rows = await api(cfg.api);
    if (cfg.returned) rows = rows.map(returnSummary);
    if (cfg.ptype) rows = rows.filter(function(r){ return r.ptype === cfg.ptype; });
    const partner = $('q2_partner') ? $('q2_partner').value : '';
    const d1 = $('q2_d1') ? $('q2_d1').value : '';
    const d2 = $('q2_d2') ? $('q2_d2').value : '';
    const audit = $('q2_audit') ? $('q2_audit').value : '';
    if (cfg.partnerField && partner) rows = rows.filter(function(r){ return (r[cfg.partnerField] || '') === partner; });
    if (cfg.dateKey && d1) rows = rows.filter(function(r){ return (r[cfg.dateKey] || '').substring(0, 10) >= d1; });
    if (d2) rows = rows.filter(function(r){ return (r[cfg.dateKey] || '').substring(0, 10) <= d2; });
    if (cfg.audit && audit) rows = rows.filter(function(r){ return (r.audit || '待审核') === audit; });

    const hasOps = !!(cfg.edit || cfg.detail);
    let h = '<table><tr>' + (hasOps ? '<th>操作</th>' : '') + cfg.cols.map(function(c2){ return '<th' + (c2[2] === 'r' ? ' style="text-align:right"' : '') + '>' + c2[1] + '</th>'; }).join('') + '</tr>';
    rows.forEach(function(r) {
      const ops = hasOps ? '<td><button class="btn" style="padding:2px 8px;font-size:12px" data-pview="' + esc(r.num || '') + '">查看</button>' + (cfg.edit ? ' <button class="btn green" style="padding:2px 8px;font-size:12px" data-pedit="' + esc(r.num || '') + '">修改</button>' : '') + '</td>' : '';
      h += '<tr data-num="' + esc(r.num || '') + '">' + ops + cfg.cols.map(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'total' && r.freight !== undefined) v = jxcUI.money(jxcAmount.net(r.total,r.freight,r.misc_fee,r.discount));
        return '<td' + (c2[2] === 'r' ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    // 合计行(易特式底部)
    if (cfg.totals) {
      h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td style="text-align:right" colspan="' + cfg.cols.length + '">合计:</td></tr>';
      cfg.totals.forEach(function(t2) {
        const sum = jxcAmount.sumText(rows.map(r => t2[0] === 'total' && r.freight !== undefined
          ? jxcAmount.net(r.total,r.freight,r.misc_fee,r.discount) : r[t2[0]]));
        const idx = cfg.cols.findIndex(function(c2){ return c2[0] === t2[0]; });
        const rowCells = cfg.cols.map(function(c2, i) {
          if (i === idx - 1) return '<td style="text-align:right">合计:</td>';
          if (i === idx) return '<td style="text-align:right;color:#c0392b;font-weight:bold">' + jxcUI.money(sum) + '</td>';
          return '<td></td>';
        });
        h += '<tr style="background:#f4f6f9">' + rowCells.join('') + '</tr>';
      });
      h += '</tfoot>';
    }
    grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无单据</div>');
    status(cfg.title + ': ' + rows.length + ' 张单据');
    if (cfg.edit) {
      grid.querySelectorAll('button[data-pview]').forEach(function(b){ b.onclick = function(){ showProductionDetail(b.dataset.pview); }; });
      grid.querySelectorAll('button[data-pedit]').forEach(function(b){ b.onclick = function(){ if (key === 'q_prod_out') editProdIssue(b.dataset.pedit); else if (key === 'q_prod_in') editProdIn(b.dataset.pedit); }; });
    }
    grid.querySelectorAll('tr[data-num]').forEach(function(tr) {
      tr.ondblclick = function() {
        const num = tr.dataset.num;
        const detailApi = { q_cg_order: '/api/porder/purchase/', q_cg_in: '/api/purchase/', q_cg_ret: '/api/purchase/',
          q_xs_quote: '/api/quote/', q_xs_order: '/api/porder/sale/', q_xs_out: '/api/sale/', q_xs_ret: '/api/purchase/',
          q_plan: '/api/matplan/', q_sc_ret: '/api/misc/scrt/', q_ww_in: '/api/misc/wairu/', q_ww_tui: '/api/misc/watui/',
          q_ww_ling: '/api/misc/wailiao/', q_qt_in: '/api/misc/misc_in/', q_qt_out: '/api/misc/misc_out/' }[key];
        if (!detailApi || !num) return;
        api(detailApi + num).then(function(d) {
          const head = d.head || d;
          let h2 = '<h3>' + esc(cfg.title.replace('查询', '')) + ' ' + esc(num) + '</h3><div class="billhead">' +
            Object.keys(head).filter(function(k2){ return ['id','operator','makedate'].indexOf(k2) === -1; }).map(function(k2) {
              return '<label>' + k2 + '</label><span>' + esc(jxcUI.cell(head[k2])) + '</span>';
            }).join('') + '</div>';
          if (d.items) {
            h2 += '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th></tr>';
            d.items.forEach(function(it) {
              h2 += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + jxcUI.num(it.qty) + '</td><td>' + jxcUI.num(it.price) + '</td><td style="text-align:right">' + (it.total == null ? '' : jxcUI.money(it.total)) + '</td><td>' + esc(it.memo || '') + '</td></tr>';
            });
            h2 += '</table>';
          }
          h2 += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
          dlgOpen(h2);
        });
      };
    });
  }
}

/* ==== /static/printx.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* printx.js — 统一表格打印(独立打印窗口)
 * 表头 = 公司名称(来自 公司信息设置), 副标题 = 报表名 + 日期区间 + 行数
 * 支持横向A4 / 跨页表头 / 自动合计 / 打印时间
 */
(function () {
  function esc(v) {
    return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function token() {
    try { return localStorage.getItem('jxc_token') || ''; } catch (e) { return ''; }
  }
  var _compCache = null, _compAt = 0;
  async function getCompany() {
    if (_compCache && Date.now() - _compAt < 300000) return _compCache;
    try {
      var r = await fetch('/api/company', { headers: { 'Authorization': 'Bearer ' + token() } });
      if (r.ok) {
        var d = await r.json();
        _compCache = { name: d.company_name || '', addr: d.company_addr || '', phone: d.company_phone || '', footer: d.company_footer || '' };
        _compAt = Date.now();
        return _compCache;
      }
    } catch (e) {}
    return { name: '', addr: '', phone: '', footer: '' };
  }

  window.printGrid = async function (opts) {
    opts = opts || {};
    // 同步打开空白打印窗口(避免异步后被浏览器拦截)
    var w = opts.preview || window.open('', '_blank');
    if (!w) { alert('浏览器拦截了打印窗口，请允许本页弹出窗口后重试'); return; }
    try { w.document.write('<!DOCTYPE html><html><head><meta charset="utf-8"><title>准备打印...</title></head><body style="font-family:sans-serif;padding:20px;color:#333">正在准备打印数据...</body></html>'); } catch (e) {}
    var comp = opts.companyObj || await getCompany();
    var T = opts.tpl || {};
    var companyName = opts.company || (T.titleMode === 'custom' ? (T.title || '') : (comp.name || ''));
    var fontPx = T.fontPx || 12;
    var showTotal = (T.showTotal === 0 || T.showTotal === false) ? false : true;
    var landscape = (T.landscape === 0 || T.landscape === false) ? false : true;
    var headerText = T.headerText || '';
    var footerText = T.footerText || '';
    var cols = opts.cols || [];
    var isPair = cols.length && Array.isArray(cols[0]);
    var keys = isPair ? cols.map(function (c) { return c[0]; }) : cols.slice();
    var labels = isPair ? cols.map(function (c) { return c[1]; }) : cols.slice();
    var aligns = isPair ? cols.map(function (c) { return c[2] === 'r' ? 'right' : 'left'; })
      : cols.map(function (l) { return /金额|已付|已收|优惠|数量|单价|库存|应收|应付|余额/.test(l) ? 'right' : 'left'; });
    var rows = opts.rows || [];
    if (T.colKeys && T.colKeys.length) {
      var idxMap = {};
      for (var ci = 0; ci < keys.length; ci++) idxMap[keys[ci]] = ci;
      var ok2 = [], ol2 = [], oa2 = [];
      T.colKeys.forEach(function (k) {
        if (idxMap[k] !== undefined) { ok2.push(k); ol2.push(labels[idxMap[k]]); oa2.push(aligns[idxMap[k]]); }
      });
      if (ok2.length) { keys = ok2; labels = ol2; aligns = oa2; }
    }
    var numeric = opts.numeric || function (l) { return /金额|已付|已收|优惠|数量|单价|库存|应收|应付|余额/.test(l); };

    var totalRow = '<tr>' + labels.map(function (l, i) {
      if (i === 0) return '<td><b>合计</b></td>';
      if (!numeric(l)) return '<td></td>';
      var total = jxcUI.preview(() => jxcUI.sumText(rows, row => row[keys[i]], true));
      return '<td style="text-align:right"><b>' + esc(total) + '</b></td>';
    }).join('') + '</tr>';

    var body = rows.map(function (row) {
      return '<tr>' + keys.map(function (k, i) {
        var v = jxcUI.cell(row[k]);
        return '<td style="text-align:' + aligns[i] + '">' + esc(v == null ? '' : v) + '</td>';
      }).join('') + '</tr>';
    }).join('');

    var docTitle = (companyName || opts.title || '打印');   // 浏览器页眉只显示公司名称
    var titleLine = (opts.title || '');                     // 第二行: 报表名称
    var dateLine = (opts.subtitle || '') + (opts.showCount !== false ? (opts.subtitle ? '　' : '') + '共 ' + rows.length + ' 行' : '');
    var contact = [comp.addr, comp.phone].filter(Boolean).join('　');
    var html = '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + esc(docTitle) + '</title><style>' +
      '@page{size:A4 ' + (landscape ? 'landscape' : 'portrait') + ';margin:10mm}' +
      'body{font-family:"Microsoft YaHei",SimSun,Arial;color:#000;margin:0}' +
      'h1{font-size:19px;text-align:center;margin:0 0 3px;font-weight:700;letter-spacing:1px}' +
      '.sub{text-align:center;font-size:12.5px;color:#333;margin-bottom:8px}' +
      'table{border-collapse:collapse;width:100%;font-size:' + fontPx + 'px}' +
      'table{margin-left:auto;margin-right:auto}' +
      'th,td{border:1px solid #444;padding:4px 6px;word-break:break-all;text-align:center!important}' +
      'th{background:#eaeaea;font-weight:700}' +
      'tfoot td{background:#f5f5f5}' +
      '.foot{margin-top:8px;font-size:11px;color:#555;display:flex;justify-content:space-between}' +
      '@media print{thead{display:table-header-group}}' +
      '</style></head><body>' +
      '<h1>' + esc(companyName || '　') + '</h1>' +
      '<div class="sub" style="font-size:15px;font-weight:700;color:#000;margin-bottom:2px">' + esc(titleLine) + '</div>' +
      '<div class="sub">' + esc(dateLine) + '</div>' +
      (headerText ? '<div class="sub">' + esc(headerText) + '</div>' : '') +
      '<table><thead><tr>' + labels.map(function (l) { return '<th>' + esc(l) + '</th>'; }).join('') + '</tr></thead>' +
      '<tbody>' + (body || '<tr><td colspan="' + Math.max(labels.length, 1) + '" style="text-align:center">无数据</td></tr>') + '</tbody>' +
      '<tfoot>' + (showTotal ? totalRow : '') + '</tfoot></table>' +
      '<div class="foot"><span>' + esc(footerText || contact || comp.footer || '') + '</span><span>打印时间: ' + new Date().toLocaleString() + '</span></div>' +
      '<script>window.onload=function(){setTimeout(function(){window.print();},250);};<\/script>' +
      '</body></html>';
    w.document.open(); w.document.write(html); w.document.close();
  };
})();

/* ==== /static/reporttpl.js ==== */
/* reporttpl.js — 报表/查询 打印模板设计(表单式: 标题/字号/列/合计/页眉页脚 + 预览) */
(function () {
  function reportKeys() {
    var out = [];
    try {
      for (var k in REP2_LIST) { if (REP2_LIST.hasOwnProperty(k)) out.push(['report:' + REP2_LIST[k][0], '报表: ' + REP2_LIST[k][1], REP2_LIST[k][0], 'report']); }
    } catch (e) {}
    try {
      for (var q in Q2_CFG) { if (Q2_CFG.hasOwnProperty(q)) out.push(['query:' + q, '查询: ' + Q2_CFG[q].title, q, 'query']); }
    } catch (e) {}
    return out;
  }
  var CUR = { key: '', tpl: { titleMode: 'company', title: '', fontPx: 12, landscape: 1, showTotal: 1, headerText: '', footerText: '', colKeys: [] }, cols: [] };

  async function loadCols() {
    var kind = CUR.key.split(':')[0], k2 = CUR.key.split(':')[1];
    try {
      if (kind === 'report') {
        var r = await api('/api/report2/' + k2 + '?d1=2000-01-01&d2=2099-12-31');
        CUR.cols = r.cols || [];
      } else {
        var cfg = Q2_CFG[k2];
        CUR.cols = (cfg && cfg.cols || []).map(function (c) { return c[0]; });
      }
    } catch (e) { CUR.cols = []; }
  }
  function labelsFor() {
    var kind = CUR.key.split(':')[0], k2 = CUR.key.split(':')[1];
    if (kind === 'query') { var cfg = Q2_CFG[k2]; return (cfg && cfg.cols || []).map(function (c) { return [c[0], c[1]]; }); }
    return CUR.cols.map(function (c) { return [c, c]; });
  }

  async function reportTplPage(bar, grid) {
    var keys = reportKeys();
    bar.innerHTML = '<b style="color:#2b528c">报表/查询 打印模板设计</b> <span style="font-size:12px;color:#888">选报表 → 设置标题/字号/列/合计 → 保存；打印时自动套用</span>';
    grid.innerHTML =
      '<div style="display:flex;gap:14px;padding:10px;height:100%;box-sizing:border-box">' +
      '  <div style="width:260px;border-right:1px solid #e3e6eb;overflow:auto">' +
      '    <div style="font-size:12px;color:#888;padding:4px 6px">报表清单(' + keys.length + ')</div>' +
      '    <div id="rt_list"></div></div>' +
      '  <div style="flex:1;overflow:auto">' +
      '    <div class="frm" style="max-width:720px">' +
      '      <label>标题方式</label><select id="rt_mode" style="width:200px"><option value="company">公司名称</option><option value="custom">自定义</option></select>' +
      '      <label>自定义标题</label><input id="rt_title" placeholder="仅自定义时生效">' +
      '      <label>字号(px)</label><input id="rt_font" type="number" value="12" style="width:90px">' +
      '      <label>纸张</label><select id="rt_land" style="width:120px"><option value="1">横向A4</option><option value="0">纵向A4</option></select>' +
      '      <label>显示合计</label><select id="rt_total" style="width:120px"><option value="1">显示</option><option value="0">不显示</option></select>' +
      '      <label>页眉文字</label><input id="rt_head" placeholder="可选, 显示在标题下方">' +
      '      <label>页脚文字</label><input id="rt_foot" placeholder="可选, 替代地址电话">' +
      '    </div>' +
      '    <div style="margin:8px 0 4px;font-weight:600">打印列(勾选+排序)</div>' +
      '    <div id="rt_cols" style="border:1px solid #e3e6eb;border-radius:6px;padding:6px;max-height:230px;overflow:auto"></div>' +
      '    <div style="margin-top:10px"><button class="btn green" id="rt_save">保存模板</button> ' +
      '      <button class="btn" id="rt_prev">预览</button> <button class="btn gray" onclick="nav(\'reports\')">关闭</button></div>' +
      '  </div></div>';

    var curSel = '';
    function renderList() {
      var h = '';
      keys.forEach(function (k) {
        h += '<div class="rt-item" data-k="' + k[0] + '" style="padding:5px 8px;cursor:pointer;font-size:13px;border-radius:4px;' + (curSel === k[0] ? 'background:#e8f1fb;color:#2b528c;font-weight:600' : '') + '">' + k[1] + '</div>';
      });
      document.getElementById('rt_list').innerHTML = h;
      Array.prototype.forEach.call(document.querySelectorAll('#rt_list .rt-item'), function (el) {
        el.onclick = function () { selectKey(el.getAttribute('data-k')); };
      });
    }
    function renderCols() {
      var labs = labelsFor(); var chosen = CUR.tpl.colKeys || [];
      var h = '';
      labs.forEach(function (p) {
        var on = chosen.length === 0 || chosen.indexOf(p[0]) >= 0;
        h += '<label style="display:inline-block;width:150px;margin:2px 0;font-size:13px"><input type="checkbox" data-col="' + p[0] + '" ' + (on ? 'checked' : '') + '> ' + p[1] + '</label>';
      });
      document.getElementById('rt_cols').innerHTML = h || '<span style="color:#999">(该报表无列信息)</span>';
      // 已选顺序控制
      if (chosen.length) {
        var oh = '<div style="margin-top:6px;font-size:12px;color:#666">已选顺序(点箭头调整):</div>';
        chosen.forEach(function (k, i) {
          oh += '<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 6px;background:#f2f5fa;border-radius:4px;font-size:12px">' + k +
            ' <a href="javascript:;" data-up="' + i + '">↑</a> <a href="javascript:;" data-down="' + i + '">↓</a></span>';
        });
        var d = document.createElement('div'); d.innerHTML = oh; document.getElementById('rt_cols').appendChild(d);
        Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-up]'), function (a) {
          a.onclick = function () { var i = +a.getAttribute('data-up'); if (i > 0) { var x = CUR.tpl.colKeys.splice(i, 1)[0]; CUR.tpl.colKeys.splice(i - 1, 0, x); renderCols(); } };
        });
        Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-down]'), function (a) {
          a.onclick = function () { var i = +a.getAttribute('data-down'); if (i < CUR.tpl.colKeys.length - 1) { var x = CUR.tpl.colKeys.splice(i, 1)[0]; CUR.tpl.colKeys.splice(i + 1, 0, x); renderCols(); } };
        });
      }
    }
    function fillForm() {
      document.getElementById('rt_mode').value = CUR.tpl.titleMode || 'company';
      document.getElementById('rt_title').value = CUR.tpl.title || '';
      document.getElementById('rt_font').value = CUR.tpl.fontPx || 12;
      document.getElementById('rt_land').value = String(CUR.tpl.landscape === 0 ? 0 : 1);
      document.getElementById('rt_total').value = String(CUR.tpl.showTotal === 0 ? 0 : 1);
      document.getElementById('rt_head').value = CUR.tpl.headerText || '';
      document.getElementById('rt_foot').value = CUR.tpl.footerText || '';
    }
    async function selectKey(k) {
      curSel = k; renderList();
      try { CUR.tpl = await api('/api/report_tpl/' + encodeURIComponent(k)) || {}; } catch (e) { CUR.tpl = {}; }
      if (!CUR.tpl.colKeys) CUR.tpl.colKeys = [];
      await loadCols(); fillForm(); renderCols();
    }
    function collect() {
      CUR.tpl.titleMode = document.getElementById('rt_mode').value;
      CUR.tpl.title = document.getElementById('rt_title').value;
      CUR.tpl.fontPx = +document.getElementById('rt_font').value || 12;
      CUR.tpl.landscape = +document.getElementById('rt_land').value;
      CUR.tpl.showTotal = +document.getElementById('rt_total').value;
      CUR.tpl.headerText = document.getElementById('rt_head').value;
      CUR.tpl.footerText = document.getElementById('rt_foot').value;
      var sel = [];
      Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-col]'), function (cb) { if (cb.checked) sel.push(cb.getAttribute('data-col')); });
      // 保持已有顺序优先
      var ordered = (CUR.tpl.colKeys || []).filter(function (k) { return sel.indexOf(k) >= 0; });
      sel.forEach(function (k) { if (ordered.indexOf(k) < 0) ordered.push(k); });
      CUR.tpl.colKeys = ordered;
      return CUR.tpl;
    }
    document.getElementById('rt_save').onclick = async function () {
      if (!curSel) { alert('请先选择报表'); return; }
      var tpl = collect();
      try {
        await api('/api/report_tpl', 'POST', { btype: curSel, layout: JSON.stringify(tpl), name: curSel });
        ElementPlus.ElMessage.success('模板已保存: ' + curSel);
      } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
    };
    document.getElementById('rt_prev').onclick = async function () {
      if (!curSel) { alert('请先选择报表'); return; }
      collect();
      var kind = curSel.split(':')[0], k2 = curSel.split(':')[1];
      try {
        var cols = [], rows = [], title = k2;
        if (kind === 'report') {
          var r = await api('/api/report2/' + k2 + '?d1=2000-01-01&d2=2099-12-31');
          cols = r.cols; rows = r.rows; title = (REP2_LIST[k2] ? REP2_LIST[k2][1] : k2);
        } else {
          var cfg = Q2_CFG[k2]; title = cfg.title;
          cols = (cfg.cols || []).map(function (c) { return [c[0], c[1], c[2]]; });
          // 查询预览用空行示例
          rows = [];
        }
        printGrid({ title: title, subtitle: '（预览）', cols: cols, rows: rows, tpl: CUR.tpl });
      } catch (e) { alert('预览失败: ' + e.message); }
    };
    renderList();
    if (keys.length) selectKey(keys[0][0]);
  }
  window.reportTplPage = reportTplPage;
})();

/* ==== /static/vue_prod.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 产品资料 Element Plus 组件化页面 ================= */
/* 覆盖 productsPage: 用 Vue3 + Element Plus 渲染, 保留 增/改/删/导入/导出/条码打印/搜索/类别/分页 */

const __VUE_PROD_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品资料</h2><span class="list-count">共 {{total}} 个产品</span>
    <div class="list-tools">
    <el-button type="primary" :icon="icons.Plus" @click="openEdit()">新增</el-button>
    <el-button :disabled="!current || loading || deleting" :icon="icons.Edit" @click="openEdit(current)">修改</el-button>
    <el-button type="danger" plain :disabled="!current || loading || deleting" :icon="icons.Delete" @click="delRow">删除</el-button>
    <el-button v-if="canImport" :icon="icons.Upload" :disabled="importing" @click="$refs.file.click()">导入</el-button>
    <input v-if="canImport" ref="file" type="file" accept=".csv" style="display:none" @change="doImport">
    <el-button v-if="canExport" :icon="icons.Download" @click="exportCsv">导出</el-button>
    <el-button :icon="icons.Printer" :disabled="!current || loading || deleting || printing" @click="printBarcode">条码打印</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="kw" :prefix-icon="icons.Search" placeholder="产品编号、名称、拼音码或条形码" clearable class="filter-key product-key" @input="onKw" @keyup.enter="load"/>
    <el-select v-model="cat" placeholder="全部类别" filterable clearable class="filter-party" @change="changeCategory">
      <el-option v-for="c in cats" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
    <div class="list-tools">
      <el-button :icon="icons.Refresh" aria-label="刷新" title="刷新" @click="load"/>
      <el-button :icon="icons.SetUp" @click="openTblCfg">表格设置</el-button>
    </div>
  </div>
  <div class="vp-body">
    <div class="vp-tree">
      <div class="vp-tree-head">产品类别
        <button v-if="canConfigure" title="产品类别设置" aria-label="产品类别设置" @click="openCategories"><el-icon><Setting/></el-icon></button>
      </div>
      <button :class="['vp-node', {on:!cat}]" @click="changeCategory('')"><el-icon><Grid/></el-icon>所有类别</button>
      <button v-for="c in cats" :key="c.name" :class="['vp-node',{on:cat===c.name}]" @click="changeCategory(c.name)">
        <el-icon><Folder/></el-icon>{{ c.name }}
      </button>
    </div>
    <div class="vp-table" v-loading="loading">
      <el-table :data="rows" @sort-change="changeOrder" stripe size="small" height="100%" highlight-current-row
                @current-change="selectRow" @row-dblclick="openEdit" :row-class-name="()=>'vp-row'">
        <template #empty><div class="list-empty"><el-icon><FolderOpened/></el-icon>{{listError || '暂无符合条件的产品'}}</div></template>
        <el-table-column type="index" :index="i=>(page-1)*pageSize+i+1" label="#" width="46" align="center" fixed="left"/>
        <el-table-column v-for="(col,i) in columns" :key="col.field" :prop="col.field" :label="col.label"
          :fixed="i===0 && col.width<=200 ? 'left':false" :align="col.align" :width="col.width"
          :sortable="['code','name'].includes(col.field)?'custom':false" show-overflow-tooltip>
          <template #default="{row}">
            <span v-if="col.field==='stop'" class="state-label" :class="{complete:!row.stop}">{{row.stop?'停用':'正常'}}</span>
            <span v-else :class="{'ref-no':col.field==='code','numeric-value':col.field==='price_sale'}">{{displayValue(row,col.field)}}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
  <div class="vp-foot">
    <span class="vp-sum" role="status">{{printNotice || (current ? '已选中　'+current.code+'　'+current.name : '第 '+page+' 页')}}</span>
    <el-select v-model="pageSize" aria-label="每页条数" @change="firstPage">
      <el-option v-for="n in [50,100,200,500]" :key="n" :value="n" :label="n+' 条 / 页'"/>
    </el-select>
    <el-pagination background layout="prev,pager,next" :pager-count="5" :total="total" :page-size="pageSize" :current-page="page" @current-change="goPage"/>
  </div>

  <el-dialog v-model="dlg" :title="form.id ? '修改产品' : '新增产品'" width="930px" class="product-dialog" destroy-on-close
             :show-close="!saving" :close-on-click-modal="!saving" :close-on-press-escape="!saving">
    <el-alert v-if="notice" type="warning" :title="notice" :closable="false" show-icon/>
    <el-form ref="fref" :model="form" :rules="rules" label-width="92px" class="vp-form" scroll-to-error :disabled="saving || !!notice">
      <h3>基本信息</h3>
      <el-row :gutter="14">
        <el-col :span="8"><el-form-item label="产品编号" prop="code"><el-input v-model="form.code" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="产品名称" prop="name"><el-input v-model="form.name" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="拼音码" prop="pym"><el-input v-model="form.pym" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="条形码"><el-input v-model="form.barcode"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="CAS号"><el-input v-model="form.cas"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="计量单位" prop="unit"><el-select v-model="form.unit" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.unit" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="规格"><el-select v-model="form.spec" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.spec" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="颜色"><el-select v-model="form.color" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.color" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="品牌"><el-select v-model="form.brand" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.brand" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="产品类别" prop="sort"><el-select v-model="form.sort" placeholder="请选择" clearable style="width:100%"><el-option v-for="c in cats" :key="c.name" :label="c.name" :value="c.name"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="默认供应商"><el-select v-model="form.supplier" placeholder="请选择" clearable filterable style="width:100%"><el-option v-for="s in suppliers" :key="s.name" :label="s.name" :value="s.name"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="仓位"><el-input v-model="form.position"/></el-form-item></el-col>
      </el-row>
      <h3>库存与价格</h3>
      <el-row :gutter="14">
        <el-col :span="8"><el-form-item label="库存下限"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.lowqty)" @update:model-value="form.lowqty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="库存上限"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.maxqty)" @update:model-value="form.maxqty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设进价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_in)" @update:model-value="form.price_in=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最高进价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_maxin)" @update:model-value="form.price_maxin=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最低售价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_min)" @update:model-value="form.price_min=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价1"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale)" @update:model-value="form.price_sale=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价2"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale2)" @update:model-value="form.price_sale2=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价3"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale3)" @update:model-value="form.price_sale3=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价4"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale4)" @update:model-value="form.price_sale4=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="停用"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0"/></el-form-item></el-col>
      </el-row>
      <details class="extra-memos"><summary>补充备注</summary>
      <el-row :gutter="14">
        <el-col :span="8" v-for="(m,i) in ['memo','memo2','memo3']" :key="m"><el-form-item :label="'备注'+(i+1)"><el-input v-model="form[m]"/></el-form-item></el-col>
        <el-col :span="8" v-for="(m,i) in ['memo4','memo5','memo6']" :key="m"><el-form-item :label="'备注'+(i+4)"><el-input v-model="form[m]"/></el-form-item></el-col>
      </el-row>
      </details>
      <h3 v-if="!form.id && canOpenStock">期初信息</h3>
      <el-row :gutter="14" v-if="!form.id && canOpenStock">
        <el-col :span="8"><el-form-item label="期初仓库"><el-select v-model="form.init_wid" placeholder="请选择" style="width:100%"><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初库存"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.init_qty)" @update:model-value="form.init_qty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初成本"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.init_price)" @update:model-value="form.init_price=$event" style="width:100%"/></el-form-item></el-col>
      </el-row>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="dlg=false">取消</el-button>
      <el-button v-if="!form.id" type="success" plain :disabled="saving" @click="save(true)">保存并继续新增</el-button>
      <el-button type="primary" :disabled="saving || !!notice" @click="save(false)">保存</el-button>
    </template>
  </el-dialog>
</div>`;

function mountProductsVue(bar, grid) {
  let request = 0, selection = 0, editorData = null;
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-prod-app" style="height:100%"></div>';
  const { createApp } = Vue;
  const app = createApp({
    template: __VUE_PROD_TPL,
    data() {
      return {
        icons: Vue.markRaw(ElementPlusIconsVue), columns: [], canConfigure:navGuard('categories',true), canExport:navGuard('export_all',true),
        canOpenStock:navGuard('stock',true), canImport:navGuard('dataimport',true), saving:false, importing:false,
        rows: [], cats: [], suppliers: [], whs: [], dicts: { unit: [], spec: [], color: [], brand: [] },
        kw: '', cat: '', current: null, loading: false, dlg: false, page: 1, pageSize: 50, total: 0, orderBy: '', descending: false,
        form: {}, notice:'', deleting:false, printing:false, printNotice:'', listError:'',
        rules: { code: [{ required: true, message: '产品编号必填', trigger: 'blur' }], name: [{ required: true, message: '产品名称必填', trigger: 'blur' }], pym: [{ required: true, message: '拼音码必填', trigger: 'blur' }], unit: [{ required: true, message: '计量单位必填', trigger: 'change' }], sort: [{ required: true, message: '产品类别必填', trigger: 'change' }] }
      };
    },
    methods: {
      displayValue(row,key) {
        const value = row[key];
        return key.startsWith('price_') && typeof value==='number' ? jxcUI.money(value) : jxcUI.cell(value);
      },
      openCategories() {
        const host = document.body.classList.contains('embed') ? window.parent : window;
        host.nav('categories');
      },
      changeCategory(category) {
        this.cat = category || '';
        this.firstPage();
      },
      firstPage() { this.page = 1; return this.load(); },
      goPage(page) {
        if (page === this.page) return;
        this.page = page;
        this.load();
      },
      changeOrder({prop, order}) {
        this.orderBy = order ? prop : '';
        this.descending = order === 'descending';
        this.firstPage();
      },
      listPath(page) {
        const params = new URLSearchParams({kw:this.kw, category:this.cat, order_by:this.orderBy,
          descending:this.descending ? '1' : '0'});
        if (page) {
          params.set('page',page);
          params.set('page_size',this.pageSize);
          params.set('review','1');
        }
        return '/api/products?' + params;
      },
      clearList(error) {
        this.current = null;
        this.rows = [];
        this.total = 0;
        this.listError = error;
        this.printNotice = '';
      },
      async load() {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        this.printNotice = this.listError = '';
        try {
          const data = await api(this.listPath(this.page));
          if (id !== request) return;
          this.current = null;
          this.total = data.total;
          this.page = data.page;
          this.rows = jxcTableRows(data.rows);
        } catch (e) {
          if (id !== request) return;
          this.clearList('加载失败: ' + e.message);
        }
        finally { if (id === request) this.loading = false; }
      },
      onKw() {
        ++request;
        this.loading = true;
        clearTimeout(this._t);
        this._t = setTimeout(() => this.firstPage(), 200);
      },
      emptyForm() {
        return { id: 0, code: '', name: '', pym: '', barcode: '', cas: '', unit: '', spec: '', color: '', brand: '', sort: this.cat || '',
          supplier: '', position: '', lowqty: 0, maxqty: 0, price_in: 0, price_maxin: 0, price_min: 0,
          price_sale: 0, price_sale2: 0, price_sale3: 0, price_sale4: 0, memo: '', memo2: '', memo3: '', memo4: '', memo5: '', memo6: '',
          stop: 0, init_wid: this.whs[0]?.id, init_qty: 0, init_price: 0 };
      },
      async openEdit(r) {
        if (this.dlg || this.saving || this.deleting || (r && this.loading)) return;
        // 列表和查询不依赖编辑器用的供应商、仓库和四类字典。
        if (!editorData) {
          const keys = ['unit','spec','color','brand'];
          editorData = Promise.all([
            api('/api/suppliers?for_bill=1').catch(() => []),
            this.canOpenStock ? api('/api/warehouses') : [],
            ...keys.map(k => api('/api/dict/' + k).catch(() => []))
          ]).then(([suppliers,whs,...dicts]) => {
            this.suppliers = Vue.markRaw(suppliers);
            this.whs = whs.filter(w=>!w.stop);
            keys.forEach((k,i) => this.dicts[k] = dicts[i].map(x => x.name));
          });
        }
        try { await editorData; }
        catch (e) { editorData = null; ElementPlus.ElMessage.error('载入仓库失败，请重试'); return; }
        if (this.dlg || this.deleting || (r && !this.rows.some(row=>row.id===r.id && row.expected===r.expected))) return;
        this.notice = '';
        this.form = r ? Object.assign(this.emptyForm(), r) : this.emptyForm();
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      async save(keep) {
        if (this.saving || this.notice) return;
        this.saving = true;
        try {
          if (!await this.$refs.fref.validate().catch(()=>false)) return;
          const fields = ['lowqty','maxqty','price_in','price_maxin','price_min','price_sale','price_sale2',
            'price_sale3','price_sale4','init_qty','init_price'];
          const body = {...this.form, ...jxcUI.checkedFields(this.form,fields)};
          if (body.id || !this.canOpenStock) {
            for (const key of ['init_wid','init_qty','init_price']) delete body[key];
          } else if (+body.init_qty && !body.init_wid) {
            throw new Error('请选择可用的期初仓库');
          }
          if (body.id) {
            delete body.expected;
            await changeProduct(this.form, body);
          }
          else { await api('/api/products', 'POST', body); }
          ElementPlus.ElMessage.success('保存成功');
          if (keep) { this.form = this.emptyForm(); }
          else { this.dlg = false; }
          await this.load();
        } catch (e) {
          if (this.form.id && (e.stale || e.uncertain)) {
            this.notice = e.message;
            await this.load();
          } else ElementPlus.ElMessage.error('保存失败: ' + e.message);
        }
        finally { this.saving = false; }
      },
      async delRow() {
        if (!this.current || this.loading || this.deleting) return;
        const row = this.current;
        this.deleting = true;
        try {
          await ElementPlus.ElMessageBox.confirm('确定删除产品 ' + row.code + ' ' + row.name + '？', '提示', {type:'warning'});
          if (this.current?.id !== row.id || this.current.expected !== row.expected) {
            ElementPlus.ElMessage.warning('选中产品已变化，未删除');
            return;
          }
          await changeProduct(row, null);
          ElementPlus.ElMessage.success('已删除');
          await this.load();
        } catch (e) {
          if (e === 'cancel' || e === 'close') return;
          ElementPlus.ElMessage.error(e.message || e);
          if (e.stale || e.uncertain) await this.load();
        } finally { this.deleting = false; }
      },
      async exportCsv() {
        // 用相同查询条件导出全部匹配结果，避免只导出当前页。
        if (!this.canExport) return;
        let all;
        try { all = await jxcCsvRows(this.listPath(0)); }
        catch (e) { ElementPlus.ElMessage.error('导出失败: ' + e.message); return; }
        const cols = ['code','name','pym','barcode','unit','spec','color','brand','sort','supplier','lowqty','maxqty','price_in','price_maxin','price_min','price_sale','price_sale2','price_sale3','price_sale4','memo'];
        const head = ['产品编号','产品名称','拼音码','条形码','单位','规格','颜色','品牌','类别','默认供应商','库存下限','库存上限','预设进价','最高进价','最低售价','预设售价1','预设售价2','预设售价3','预设售价4','备注1'];
        jxcListCsv('产品资料', head, all, cols);
      },
      async doImport(ev) {
        const f = ev.target.files[0]; if (!f || this.importing) return;
        this.importing = true;
        try {
          const r = await importCatalogFile('products', f, ev.target);
          ElementPlus.ElMessage.success('导入完成: 新增 ' + (r.added||0) + ' 跳过 ' + (r.skipped||0));
          await this.load();
        } catch (e) { ElementPlus.ElMessage.error('导入失败: ' + e.message); }
        finally { ev.target.value = ''; this.importing = false; }
      },
      selectRow(row) {
        ++selection;
        this.current = row;
        if (row) this.printNotice = '';
      },
      async printBarcode() {
        const row = this.current, id = request, selected = selection;
        if (!row || this.loading || this.deleting || this.printing) return;
        this.printing = true;
        try {
          await printProductBarcode(row,
            () => this.$el.isConnected && id===request && selected===selection && this.current===row && !this.deleting,
            async message => {
              await this.load();
              if (id+1===request && !this.listError && !this.current) this.printNotice = message;
            },
            error => this.clearList('核对失败: ' + error.message));
        } finally { this.printing = false; }
      },
      openTblCfg() {
        if (typeof tblSettingsDialog === 'function') tblSettingsDialog();
        else ElementPlus.ElMessage.info('表格设置请使用经典模式');
      }
    },
    async mounted() {
      const [response, cats] = await Promise.all([
        api('/api/tblcfg?page=products').catch(()=>({})), api('/api/categories').catch(()=>[])
      ]);
      const allowed = new Set(PROD_DEFAULT_COLS.map(c=>c[0]));
      const custom = Array.isArray(response.cfg) ? response.cfg.filter(c=>c && allowed.has(c.field)) : [];
      PROD_COLS_CFG = custom.some(c=>c.show) ? custom : null;
      this.columns = prodCols().filter(c=>c.show).sort((a,b)=>a.order-b.order)
        .map(c=>({...c,width:Math.max(48,Math.min(600,Number(c.width)||100))}));
      this.cats = cats;
      this.load();
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  if (window.ElementPlusIconsVue) { for (const [k, v] of Object.entries(ElementPlusIconsVue)) app.component(k, v); }
  app.mount('#vue-prod-app');
  status('产品资料');
}

/* 覆盖原产品资料页 */
async function productsPage(bar, grid) { return mountProductsVue(bar, grid); }

/* ==== /static/vue_bill.js ==== */
/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 开单页 Element Plus 组件化 (采购入库单/销售出库单) ================= */

// 同一商品可能分多行开单。批次流水属于整张已保存的单据，不能回填到明细行。
const SaleBatchList = {
  props: { moves: Array },
  data() { return { currentPid: null }; },
  watch: { moves() { this.currentPid = null; } },
  computed: {
    groups() {
      const products = new Map();
      for (const m of this.moves || []) {
        if (!products.has(m.pid)) products.set(m.pid, { ...m, batches: [] });
        products.get(m.pid).batches.push(m);
      }
      return [...products.values()];
    }
  },
  template: `
    <section class="sale-batches" aria-label="实际出库批次">
      <strong>实际出库批次</strong> <small>按已保存单据显示 · 只读</small>
      <div v-if="!moves">暂时无法读取批次记录</div>
      <div v-else-if="!groups.length">该单没有批次流水</div>
      <div v-for="p in groups" :key="p.pid" class="sale-batch-product" tabindex="0"
           :aria-current="currentPid===p.pid?'true':null" @focus="currentPid=p.pid" @click="currentPid=p.pid">
        <span>{{p.pname || '商品 '+p.pid}} <small>{{p.pcode}}</small></span>
        <div>
          <div v-for="m in p.batches" :key="m.batchno" class="sale-batch-qty">
            <span>批号 {{m.batchno || '未记录'}}</span>
            <b>{{$decimal.num(m.qty)}} {{p.unit}}</b>
          </div>
        </div>
      </div>
    </section>`
};

const __VUE_BILL_TPL = `
<div class="vb-wrap" v-loading="loading">
  <div class="vb-toolbar">
    <div class="entry-heading">
      <strong>{{cfg.title}}</strong>
      <span class="entry-state" role="status" :class="{approved:!stale && audit==='已审核'}">{{ stale ? '待核对' : dirty ? '未保存修改' : audit }}{{!stale && periodClosed?' · 已结账':''}}</span>
      <span v-if="num" class="vb-num">{{ num }}</span>
    </div>
    <div class="entry-actions">
      <div v-if="canQuery" class="entry-pager">
        <el-button icon="ArrowLeft" title="上一单" aria-label="上一单" :disabled="loading || !bills.length" @click="navBill(-1)"/>
        <el-button icon="ArrowRight" title="下一单" aria-label="下一单" :disabled="loading || !bills.length" @click="navBill(1)"/>
      </div>
      <el-button v-if="canQuery && canPrint" icon="Printer" :disabled="loading || stale || !num || dirty" @click="doPrint">打印</el-button>
      <el-button icon="Refresh" :disabled="loading" @click="reset">重置</el-button>
      <el-button v-if="canQuery" icon="Search" @click="goQuery">单据查询</el-button>
      <div class="entry-commit">
        <el-button v-if="canQuery" icon="CircleCheck" :disabled="loading || dirty || !num || locked || review?.action!=='audit'" @click="setAudit('audit')">审核</el-button>
        <el-button v-if="canQuery" icon="RefreshLeft" :disabled="loading || dirty || !num || periodClosed || review?.action!==undo" @click="setAudit(undo)">{{ undo==='recall' ? '撤回审批' : '反审' }}</el-button>
        <el-button type="primary" icon="Check" :disabled="loading || locked || !!warehouseNotice" @click="save">保存</el-button>
      </div>
    </div>
  </div>

  <el-alert v-if="uncertain" type="warning" show-icon :closable="false" role="alert"
            title="上次保存结果待核对。请按日期、往来单位和金额查询原单，确认未入账后再保存。"/>
  <el-alert v-else-if="stale" type="warning" show-icon :closable="false" role="alert" :title="reviewNotice || '原单状态未确认，暂不可操作'">
    <el-button link type="primary" icon="Refresh" :disabled="loading" @click="loadBill(num)">重新读取</el-button>
  </el-alert>
  <el-alert v-else-if="reviewNotice" type="warning" show-icon role="alert" :title="reviewNotice" @close="reviewNotice=''"/>
  <el-alert v-if="!loading && warehouseNotice" type="warning" show-icon :closable="false" role="alert" :title="warehouseNotice">
    <el-button link type="primary" icon="Refresh" @click="refreshWarehouses()">重新读取仓库</el-button>
  </el-alert>
  <div class="vb-head">
    <el-form :model="h" :disabled="locked" label-width="78px" class="vb-form">
      <el-form-item :label="cfg.partnerLabel">
        <el-select-v2 v-model="h.partner" filterable clearable :placeholder="'选择'+cfg.partnerLabel"
          :options="partnerOpts" :filter-method="keepOptions" @input="searchPartner($event.target.value)"
          @visible-change="open => !open && searchPartner('')" @change="onPartner"/>
      </el-form-item>
      <el-form-item label="业务日期" required><el-date-picker v-model="h.mdate" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="仓库" required>
        <el-select v-model="h.wid" placeholder="选择仓库" :disabled="!activeWarehouses.length">
          <el-option v-if="h.wid && !validWarehouse" :value="h.wid" :label="unavailableWarehouse" disabled/>
          <el-option v-for="w in activeWarehouses" :key="w.id" :label="w.name" :value="w.id"/>
        </el-select>
      </el-form-item>
      <el-form-item label="经手人"><el-input v-model="h.keyman"/></el-form-item>
      <el-form-item label="联系人"><el-input v-model="h.contact"/></el-form-item>
      <el-form-item label="手机"><el-input v-model="h.mobile" type="tel"/></el-form-item>
      <el-form-item label="自定义单号"><el-input v-model="h.custom_num" placeholder="选填"/></el-form-item>
      <el-form-item label="开票状态"><el-select v-model="h.invoice_type"><el-option label="未开票" value="未开票"/><el-option label="已开票" value="已开票"/></el-select></el-form-item>
      <el-form-item :label="payment+'账户'"><el-select v-model="h.pay_account" clearable :disabled="!canPay" placeholder="未指定账户"><el-option v-for="a in accounts" :key="a.name" :label="a.name" :value="a.name" :disabled="!!a.stop"/></el-select></el-form-item>
      <el-form-item :label="payment+'日期'"><el-date-picker v-model="h.pay_date" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="交易类型"><el-select v-model="h.deal_type"><el-option label="现结" value="现结"/><el-option label="赊账" value="赊账"/></el-select></el-form-item>
      <el-form-item label="备注"><el-input v-model="h.memo" placeholder="选填"/></el-form-item>
    </el-form>
  </div>

  <div class="vb-quick">
    <strong class="entry-subtitle">商品明细 <small>{{items.length}} 项</small></strong>
    <template v-if="!locked">
    <el-select-v2 ref="picker" class="vb-picker" v-model="pickPid" filterable default-first-option clearable
      placeholder="名称、编号、条码或拼音码" :filter-method="keepOptions" :options="prodOpts"
      @input="searchProd($event.target.value)" @visible-change="open => !open && searchProd('')"
      :no-data-text="hasProducts ? '未找到商品' : '暂无商品'" no-match-text="未找到商品" @change="onPick">
      <template #prefix><el-icon><Search/></el-icon></template>
    </el-select-v2>
    <label for="pick-qty">数量</label><input id="pick-qty" type="number" :value="pickQty" @input="pickQty=$event.target.value" step="any" @keydown.enter.prevent="$refs.picker.focus()">
    </template>
    <span class="vb-sum">数量 <b>{{ sumQty }}</b>商品金额 <b>¥ {{ money(sumAmt) }}</b></span>
  </div>

  <div class="vb-table" @focusin="focusLine">
    <el-table ref="lineTable" :data="items" height="100%" highlight-current-row>
      <template #empty><div class="entry-empty"><el-icon><Box/></el-icon>暂无商品明细</div></template>
      <el-table-column type="index" label="序号" width="48" align="center"/>
      <el-table-column prop="pcode" label="商品编号" min-width="80" show-overflow-tooltip/>
      <el-table-column prop="pname" label="商品名称" min-width="112" class-name="line-name" show-overflow-tooltip/>
      <el-table-column prop="unit" label="单位" width="54" show-overflow-tooltip/>
      <el-table-column prop="spec" label="规格" min-width="60" show-overflow-tooltip/>
      <el-table-column label="数量" min-width="132" align="right"><template #default="s"><input :value="$decimal.cell(s.row.qty)" @input="s.row.qty=$event.target.value" type="number" step="any" aria-label="数量" :readonly="locked"/></template></el-table-column>
      <el-table-column label="单价" min-width="132" align="right"><template #default="s"><input :value="$decimal.cell(s.row.price)" @input="s.row.price=$event.target.value" type="number" min="0" step="any" aria-label="单价" :readonly="locked"/></template></el-table-column>
      <el-table-column label="金额" min-width="122" align="right"><template #default="s"><b>{{ money(lineAmount(s.row)) }}</b></template></el-table-column>
      <el-table-column :label="kind==='sale'?'指定批号':'批号'" min-width="126"><template #default="s">
        <input v-model.trim="s.row.batchno" aria-label="批号" :readonly="locked"
          :placeholder="kind==='sale'?'留空自动分配':'留空自动生成'"
          :title="kind==='sale'?'填写后仅扣指定批号，数量不足时请分行出库':'留空时系统自动生成批号'">
      </template></el-table-column>
      <el-table-column label="备注" min-width="92"><template #default="s"><input v-model="s.row.memo" aria-label="备注" placeholder="选填" :readonly="locked"/></template></el-table-column>
      <el-table-column v-if="!locked" label="操作" width="56" align="center" fixed="right"><template #default="s"><button class="entry-delete" title="删除明细" :aria-label="'删除第'+(s.$index+1)+'行'" @click.stop="removeLine(s.$index)"><el-icon><Delete/></el-icon></button></template></el-table-column>
    </el-table>
  </div>

  <sale-batch-list v-if="kind==='sale' && num && canQuery" :moves="batchMoves"/>
  <div class="vb-foot">
    <span>制单人　{{h.operator}}</span>
    <label v-for="(label,key) in {freight:'运费',misc_fee:'杂费',discount:'优惠',paid:'已'+direction}" :key="key">{{label}}
      <input type="number" min="0" step="any" :aria-label="label" :value="$decimal.cell(h[key])" @input="h[key]=$event.target.value" :readonly="locked || (key==='paid' && !canPay)" @blur="!$event.target.validity.badInput && (h[key] ||= 0)">
    </label>
    <div class="vb-balance">应{{direction}}金额 <b class="entry-money">¥ {{money(payable)}}</b></div>
  </div>
</div>`;

const __VB_CFG = {
  purchase: { title: '采购入库单', api: '/api/purchase', partnerLabel: '供应商', partnerSrc: 'suppliers', priceKey: 'price_in', queryPage: 'q_cg_in', listPage: 'purchase_order', prefix: 'CG' },
  sale: { title: '销售出库单', api: '/api/sale', partnerLabel: '客户', partnerSrc: 'customers', priceKey: 'price_sale', queryPage: 'q_xs_out', listPage: 'sale_order', prefix: 'XS' }
};

function mountBillVue(kind, bar, grid) {
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-bill-app" style="height:100%"></div>';
  const cfg = __VB_CFG[kind];
  // 选项只读，避免为整个商品和往来单位档案创建响应式代理。
  // 每个开单页独立持有索引，不跨用户、权限或页面复用。
  const products = new Map(), partners = new Map();
  let productOptions = [], partnerOptions = [];
  const app = Vue.createApp({
    template: __VUE_BILL_TPL,
    components: { SaleBatchList },
    data() {
      return {
        cfg, kind, loading: true, uncertain: false, periodClosed: false, attempt: null, initialHead: {}, num: '', audit: '待保存', partnerOpts: [], whs: null, accounts: [],
        canQuery:navGuard(cfg.queryPage,true), canPrint:!!ME?.is_admin || ME?.perms?.templates!==false, savedFields:'',
        canPay:navGuard(kind==='sale'?'shoukuan':'fukuan',true),
        prodOpts: [], hasProducts: false, pickPid: null, pickQty: 1, bills: [], idx: -1,
        h: { mdate: jxcUI.today(), pay_date: jxcUI.today(), paytype: '现金', custom_num: '',
             partner: '', contact: '', mobile: '', invoice_type: '未开票', wid: null, keyman: (window.ME&&ME.realname)||'',
             pay_account: '', deal_type: '现结', memo: '', paid: 0, freight: 0, misc_fee: 0, discount: 0,
             operator: (window.ME&&ME.realname)||'' },
        items: [], batchMoves: null, review:null, editExpected:'', reviewNotice:'', stale:false
      };
    },
    computed: {
      direction() { return this.kind==='sale' ? '收' : '付'; },
      payment() { return this.direction+'款'; },
      activeWarehouses() { return (this.whs || []).filter(w=>!w.stop); },
      defaultWarehouse() { return billWarehouses.preferred(this.activeWarehouses); },
      validWarehouse() { return this.activeWarehouses.some(w=>w.id===this.h.wid); },
      unavailableWarehouse() {
        const row = this.whs?.find(w=>w.id===this.h.wid);
        return row ? row.name+'（已停用）' : '仓库 '+this.h.wid+'（待核对）';
      },
      warehouseNotice() {
        if (!this.whs) return '仓库列表读取失败，暂不能保存';
        if (!this.activeWarehouses.length) return '没有在用仓库，暂不能保存';
        if (this.validWarehouse) return '';
        if (this.h.wid || this.num) return '原仓库不可用，当前单据未换仓';
        return this.defaultWarehouse ? '请选择在用仓库' : '默认仓库不可用，请选择在用仓库';
      },
      locked() { return !!this.num && (this.stale || this.periodClosed || !this.canQuery || !this.editExpected || this.audit!=='待审核'); },
      undo() { return this.audit==='审批中' ? 'recall' : 'reverse'; },
      sumQty() { return jxcUI.preview(() => jxcUI.sumText(this.items, r => jxcAmount.check(r.qty))); },
      sumAmt() { try { return jxcUI.sum(this.items,r=>this.lineAmount(r)); } catch { return NaN; } },
      payable() { try { return jxcAmount.net(this.sumAmt,this.h.freight,this.h.misc_fee,this.h.discount); } catch { return NaN; } },
      fields() { return JSON.stringify([this.h,this.items]); },
      dirty() { return !!this.num && this.fields!==this.savedFields; }
    },
    methods: {
      focusLine(event) {
        const row = event.target.closest('tr.el-table__row');
        if (row) this.$refs.lineTable.setCurrentRow(this.items[row.sectionRowIndex]);
      },
      removeLine(index) {
        this.$refs.lineTable.setCurrentRow();
        this.items.splice(index,1);
      },
      money(n) { return Number.isFinite(Number(n)) ? jxcUI.money(n) : '请核对金额'; },
      lineAmount(r) { try { return jxcAmount.line(jxcAmount.check(r.qty), jxcAmount.check(r.price), r.discont ?? 100); } catch { return NaN; } },
      // Select V2 在键盘直接输入而展开时会额外请求空串，可能覆盖扫码首个结果。
      // 仅按真实输入筛选，收起后恢复全量；禁用内置的标签二次过滤。
      keepOptions() {},
      searchPartner(kw) {
        const key = kw.toLowerCase();
        this.partnerOpts = key ? Vue.markRaw(partnerOptions.filter(p => p.search.includes(key))) : partnerOptions;
      },
      searchProd(kw) {
        const key = kw.toLowerCase();
        this.prodOpts = key ? Vue.markRaw(productOptions.filter(p => p.search.includes(key) || p.barcode === kw)) : productOptions;
        // 条码仅全码匹配。由零项变为有结果时，2.8.8 的默认首项会漏选。
        if (key && this.prodOpts.length) this.$nextTick(() => {
          const picker = this.$refs.picker;
          if (picker?.expanded && picker.states?.hoveringIndex === -1) picker.onKeyboardNavigate?.('forward');
        });
      },
      onPick(pid) {
        const p = products.get(pid);
        if (!p) return;
        this.pickPid = null;
        let qty;
        try { qty = jxcAmount.check(this.pickQty); }
        catch (e) { ElementPlus.ElMessage.warning(e.message); $('pick-qty').focus(); return; }
        if (!(qty>0)) { ElementPlus.ElMessage.warning('数量必须大于零'); $('pick-qty').focus(); return; }
        const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit||'', spec: p.spec||'',
          qty, price: p[cfg.priceKey] ?? 0, memo: '' };
        this.items.push(data);
      },
      onPartner(v) { const p = partners.get(v); this.h.contact = p?.person||''; this.h.mobile = p?.mobile||''; },
      discardDraft() {
        return !this.dirty || window.confirm('放弃当前单据未保存的修改？');
      },
      invalidate(message) {
        this.review=null; this.editExpected=''; this.stale=true; this.batchMoves=null;
        this.reviewNotice=message + (this.dirty?'。本页已保留草稿。':'');
      },
      async readWarehouses(useDefault) {
        const rows = await api('/api/warehouses').catch(()=>null);
        this.whs = billWarehouses.checked(rows);
        // 只有新开和重置时才选默认仓。重试读取不能替换原单或草稿的仓库。
        if (useDefault) this.h.wid = this.defaultWarehouse;
      },
      async refreshWarehouses(useDefault=false) {
        if (this.loading) return;
        this.loading = true;
        try { await this.readWarehouses(useDefault); }
        finally { this.loading = false; }
      },
      async reset() {
        if (this.loading || !this.discardDraft()) return;
        if (this.uncertain && !window.confirm('保存结果尚未确认。已核对原单，仍要重置吗？')) return;
        this.review=null; this.editExpected=''; this.stale=false; this.reviewNotice='';
        this.periodClosed=false; this.uncertain=false; this.attempt=null; this.num=''; this.audit='待保存'; this.items=[]; this.batchMoves=null; this.pickQty=1; this.pickPid=null; this.h={...this.initialHead};
        await this.refreshWarehouses(true);
      },
      async createBill(body) {
        const payload = JSON.stringify(body);
        if (this.uncertain && this.attempt?.payload !== payload) throw new Error('内容已改变，请核对原单后重置。');
        if (!this.attempt || this.attempt.payload!==payload) {
          this.attempt = {payload, id:Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('')};
        }
        body.request_id = this.attempt.id;
        try {
          const result = await api(cfg.api, 'POST', body);
          if (!result?.num) throw Object.assign(new Error('保存结果待核对，请查询原单。'), {uncertain:true});
          return result;
        } catch(e) {
          if (!e.uncertain || !this.canQuery) throw e;
          const receipt = await api('/api/trade-receipt/'+kind+'?request_id='+body.request_id).catch(()=>null);
          if (receipt?.request_id!==body.request_id || !receipt.num || !receipt.replayed) throw e;
          return receipt;
        }
      },
      async save() {
        if (this.loading || this.locked || !this.validWarehouse) return;
        if (!partners.has(this.h.partner)) { ElementPlus.ElMessage.warning('请选择在用' + cfg.partnerLabel); return; }
        if (this.uncertain && !window.confirm('请先查原单。已确认上次没有入账，要再次保存吗？')) return;
        const badFee = this.$el.querySelector('.vb-foot input:invalid');
        if (badFee) { badFee.reportValidity(); return; }
        const invalid = this.items.findIndex(x=>!(x.qty>0) || x.price==='' || !(x.price>=0));
        if (invalid!==-1) { ElementPlus.ElMessage.warning('请检查第'+(invalid+1)+'行的数量和单价'); return; }
        if (!this.items.length) { ElementPlus.ElMessage.warning('请先选择商品'); this.$refs.picker.focus(); return; }
        let body;
        try {
          const items = this.items.map(x => ({ pid:x.pid, qty:jxcAmount.check(x.qty), price:jxcAmount.check(x.price),
            memo:x.memo||'', batchno:x.batchno||'', discont:jxcAmount.check(x.discont ?? 100) }));
          // 下拉框清空时可能给出 undefined；漏传账户在改单接口中表示保留原值。
          body = {...this.h, pay_account:this.h.pay_account ?? '',
            ...jxcUI.checkedFields(this.h,['freight','misc_fee','discount','paid']), items};
        } catch (e) { ElementPlus.ElMessage.error(e.message); return; }
        if (!Number.isFinite(this.payable)) { ElementPlus.ElMessage.error('请核对数量、单价和费用，合计无法无损表示'); return; }
        if (this.payable<0) { ElementPlus.ElMessage.error('优惠不能超过本单金额'); return; }
        if (body.paid>0 && !body.pay_account && !window.confirm('未指定'+this.payment+'账户，'+this.money(body.paid)+' 元将记为随单收付待核。继续保存吗？')) return;
        body[cfg.partnerLabel === '供应商' ? 'supplier' : 'customer'] = this.h.partner;
        try {
          this.loading = true;
          const submitted = this.fields;
          let r;
          if (this.num) {
            r = await api(cfg.api + '/' + encodeURIComponent(this.num), 'PUT', body, this.editExpected);
            if (r?.num!==this.num || !Number.isFinite(r.total)) throw Object.assign(new Error(),{uncertain:true});
          }
          else { r = await this.createBill(body); }
          this.uncertain = false; this.attempt=null; this.num = r.num || this.num; this.audit=r.audit || '待审核'; this.savedFields=submitted;
          entryForms.success((r.replayed ? '已核实原单 ' : '已保存 ') + this.num);
          if (this.canQuery) await Promise.all([
            this.loadBills().catch(()=>ElementPlus.ElMessage.warning('单据已保存，列表刷新失败')),
            this.readBill(this.num)
          ]);
        } catch(e) {
          if (this.num && (e.stale || e.uncertain)) {
            this.invalidate(e.uncertain ? '修改结果未确认，请先查询原单' : e.message);
          } else if (e.uncertain) {
            this.uncertain = true;
            ElementPlus.ElMessage.warning(e.message);
          } else {
            ElementPlus.ElMessage.error('未能保存，' + e.message);
            if (e.message==='仓库不存在或已停用') await this.readWarehouses(false);
          }
        } finally {
          this.loading = false;
        }
      },
      async setAudit(action) {
        if (!this.canQuery || !this.num || this.loading || this.dirty || this.periodClosed || this.stale || this.review?.action!==action) return;
        const num=this.num, body=this.review;
        if (action!=='audit' && !window.confirm((action==='recall'?'撤回当前审批':'反审已审核单据')+' '+num+'？单据将恢复待审核，库存和往来不变。')) return;
        this.loading = true;
        this.review = null;
        this.reviewNotice = '';
        let notice='', status='';
        try {
          const result = await api(cfg.api + '/' + encodeURIComponent(num) + '/audit', 'POST', body);
          if (result?.ok!==1 || !(action==='audit'?['审批中','已审核']:['待审核']).includes(result.status)) throw new Error('操作结果未确认，请核对原单');
          status = result.status;
        }
        catch(e) {
          notice = e.uncertain || e instanceof TypeError || e instanceof SyntaxError ?
            '未收到明确结果，请核对当前状态和审核记录' : e.message;
        }
        finally {
          if (this.num===num) {
            await this.readBill(num);
            if (!this.stale && status===this.audit) entryForms.success('单据状态为' + status);
            else if (!this.stale) this.reviewNotice=notice || '单据又有变更，请核对最新状态';
          }
          this.loading = false;
        }
      },
      async doPrint() {
        try { await printBill(kind, this.num); }
        catch(e) { ElementPlus.ElMessage.error('打印失败: '+e.message); }
      },
      goQuery() { entryForms.openQuery(cfg.queryPage); },
      async loadBills() {
        if (!this.canQuery) return;
        this.bills = Vue.markRaw((await api(cfg.api + '?for_bill=1')).map(x => x.num));
        this.idx=this.bills.indexOf(this.num);
      },
      async navBill(dir) {
        if (this.loading || !this.bills.length) return;
        const i = this.num ? Math.max(0,Math.min(this.idx+dir,this.bills.length-1)) : 0;
        await this.loadBill(this.bills[i]);
      },
      async loadBill(num) {
        if (this.loading || !this.canQuery || !this.discardDraft()) return;
        this.loading = true;
        try { await this.readBill(num); this.idx=this.bills.indexOf(this.num); }
        finally { this.loading=false; }
      },
      async readBill(num) {
        try {
          const d = await api(cfg.api + '/' + encodeURIComponent(num));
          const hd = d.head || {};
          if (hd.num!==num || !Array.isArray(d.items) || !('review' in d)) throw new Error('请核对原单及服务器版本');
          this.stale=false; this.review=d.review; this.reviewNotice='';
          this.editExpected=/^[0-9a-f]{64}$/.test(d.changes?.edit) ? d.changes.edit : '';
          if (!this.editExpected && d.review?.action==='audit') this.reviewNotice='此版本暂不支持改单，请核对服务器版本';
          this.periodClosed = !!hd.period_closed;
          this.uncertain = false; this.attempt=null; this.num = num; this.audit = hd.audit || '待审核';
          this.batchMoves = d.batch_moves || null;
          this.h = Object.assign({}, this.h, {
            mdate: hd.mdate, pay_date: hd.pay_date ?? '', paytype: hd.paytype ?? '', custom_num: hd.custom_num || '',
            partner: hd.supplier || hd.customer || '', contact: hd.contact||'', mobile: hd.mobile||'',
            invoice_type: hd.invoice_type || '未开票', wid: hd.wid, keyman: hd.keyman||'',
            pay_account: hd.pay_account||'', deal_type: hd.deal_type||'现结', memo: hd.memo||'',
            paid: hd.paid||0, freight: hd.freight||0, misc_fee: hd.misc_fee||0, discount: hd.discount||0, operator: hd.operator||''
          });
          this.items = (d.items||[]).map(it => ({ pid: it.pid, pcode: it.pcode, pname: it.pname, unit: it.unit||'', spec: it.spec||'', qty: it.qty, price: it.price, memo: it.memo||'', batchno: it.batchno||'', discont: it.discont ?? 100 }));
          this.savedFields = this.fields;
        } catch(e) {
          if (this.num===num) this.invalidate(this.dirty?'读取失败，请先查询原单':'原单状态未确认，暂不可操作');
          else ElementPlus.ElMessage.error(e instanceof TypeError?'网络连接失败，请重新读取原单':'载入失败: ' + e.message);
          this.idx=this.bills.indexOf(this.num);
        }
      }
    },
    async mounted() {
      try {
        this.initialHead = {...this.h};
        const [rows, contacts, accounts] = await Promise.all([
          api('/api/products?for_bill=1').catch(()=>[]),
          api('/api/' + cfg.partnerSrc + '?for_bill=1').catch(()=>[]),
          this.canPay ? api('/api/bank/accounts').catch(()=>[]) : [],
          this.readWarehouses(true),
          this.loadBills().catch(e=>ElementPlus.ElMessage.error(e.message))
        ]);
        productOptions = Vue.markRaw(rows.map(p => {
          products.set(p.id, p);
          return Object.freeze({
            value: p.id, label: [p.code,p.name,p.spec].filter(Boolean).join(' · '),
            search: [p.code,p.name,p.pym].join('\0').toLowerCase(), barcode: p.barcode
          });
        }));
        partnerOptions = Vue.markRaw(contacts.map(p => {
          if (!partners.has(p.name)) partners.set(p.name, p);
          return Object.freeze({value:p.name, label:p.name, search:(p.name || '').toLowerCase()});
        }));
        this.hasProducts = productOptions.length > 0;
        this.prodOpts = productOptions;
        this.partnerOpts = partnerOptions;
        this.accounts = accounts;
      } finally { this.loading=false; }
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  for (const name of ['Check','CircleCheck','RefreshLeft','ArrowLeft','ArrowRight','Printer','Refresh','Search','Delete','Box']) app.component(name,ElementPlusIconsVue[name]);
  const __vm = app.mount('#vue-bill-app');
  window.__BILL_VM = __vm;
  grid.canLeaveEntry = () => !__vm.loading && __vm.discardDraft();
  grid.onDocumentChange = (path,num,change) => {
    if (path===cfg.api+'/' && num===__vm.num && change==='delete') __vm.invalidate('原单已删除');
  };
  status(cfg.title);
}

async function purchasePage(bar, grid) { return mountBillVue('purchase', bar, grid); }
async function salePage(bar, grid) { return mountBillVue('sale', bar, grid); }

/* ==== /static/vue_stock.js ==== */
/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Loaded before report, query and CRUD in the desktop bundle.
 * Lists are immutable snapshots. Only the table receives a slice; totals, sorting and exports use every match. */
const JXC_LIST_FOOT = `
  <div v-if="orderedRows.length > 50" style="display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:12px;padding:6px 12px">
    <label>每页 <select aria-label="每页行数" v-model.number="pageSize" style="color:inherit;background:inherit;padding:4px">
      <option :value="50">50</option><option :value="100">100</option><option :value="200">200</option><option :value="0">全部</option>
    </select></label>
    <span v-if="pageSize">{{ pageStart+1 }}–{{ pageStart+pageRows.length }} / {{ orderedRows.length }}</span>
    <el-pagination :key="orderedRows.length+'-'+pageSize" v-if="pageSize && orderedRows.length>pageSize" size="small" layout="prev, pager, next, jumper"
      :pager-count="5" :total="orderedRows.length" :page-size="pageSize" v-model:current-page="pageNo"/>
  </div>`;

// Element Plus compares a row with its current-row ref by identity. Keep raw
// snapshots raw at both levels, without changing existing reactive editors.
function jxcTableRows(rows) {
  if (Vue.isProxy(rows)) return rows;
  for (const row of rows) if (!Vue.isProxy(row)) Vue.markRaw(row);
  return Vue.markRaw(rows);
}

function jxcPagedList(source) {
  return {
    data() { return { pageNo: 1, pageSize: 50, sortKey: '', sortDirection: 0 }; },
    computed: {
      orderedRows() {
        const rows = this[source], key = this.sortKey, sign = this.sortDirection;
        if (!key || !sign) return rows;
        const value = this.sortValue || ((row, field) => row[field]);
        return Vue.markRaw(rows.slice().sort((a,b) => {
          const x = value(a,key), y = value(b,key);
          if (x == null || y == null) return sign * (Number(y == null) - Number(x == null));
          return (x < y ? -1 : x > y ? 1 : 0) * sign;
        }));
      },
      pageStart() { return (this.pageNo - 1) * this.pageSize; },
      pageRows() {
        return jxcTableRows(this.pageSize ? this.orderedRows.slice(this.pageStart, this.pageStart + this.pageSize) : this.orderedRows);
      }
    },
    watch: {
      pageSize() { this.pageNo = 1; },
      orderedRows(rows) {
        if (this.pageStart >= rows.length) this.pageNo = 1;
      },
      pageNo() { this.$nextTick(() => this.$refs.listTable?.setScrollTop?.(0)); }
    },
    methods: {
      sortList({prop, order}) {
        this.pageNo = 1;
        this.sortKey = prop;
        this.sortDirection = order === 'ascending' ? 1 : order === 'descending' ? -1 : 0;
      },
      listIndex(i) { return this.pageStart + i + 1; }
    }
  };
}

function jxcCsvRows(path) {
  return api(path + (path.includes('?') ? '&' : '?') + 'csv_export=1');
}

// A contact reassignment can replace a list with a different one of the same size.
async function jxcCheckPrintRows(vm, fields) {
  const shown = vm.orderedRows, {d1,d2} = vm;
  if (vm.loading || !await vm.load('print')) return false;
  const current = vm.orderedRows;
  if (vm.d1 !== d1 || vm.d2 !== d2 || shown.length !== current.length ||
      shown.some((row,i)=>fields.some(field=>row[field] !== current[i][field]))) {
    ElementPlus.ElMessage.warning('单据列表已变化，请核对后重新打印');
    return false;
  }
  return true;
}

// Keep the CSV in bounded chunks instead of retaining both an array of all lines and one huge string.
function jxcListCsv(title, head, rows, fields, read = (row,k) => row[k]) {
  const parts = ['\ufeff', head.join(',')];
  let chunk = '';
  for (const row of rows) {
    chunk += '\r\n' + fields.map(k => '"' + String(jxcUI.cell(read(row,k)) ?? '').replace(/"/g,'""') + '"').join(',');
    if (chunk.length >= 65536) { parts.push(chunk); chunk = ''; }
  }
  parts.push(chunk);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(parts, {type:'text/csv;charset=utf-8'}));
  a.download = title + '.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

/* ================= 产品库存 Element Plus 组件化 (覆盖 stockPage) ================= */
const __VUE_STOCK_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品库存</h2><span class="list-count">共 {{rows.length}} 条</span>
    <div class="list-tools">
      <el-button type="primary" :icon="icons.EditPen" :disabled="!canAdjust" @click="openAdj('qty')">调整库存</el-button>
      <el-button :icon="icons.Money" :disabled="!canAdjust" @click="openAdj('cost')">调整成本价</el-button>
      <el-button :icon="icons.Location" :disabled="!canAdjust" @click="openAdj('pos')">调整库位</el-button>
      <el-button type="warning" plain :icon="icons.Warning" @click="showWarn">库存预警</el-button>
      <el-button v-if="canExport" :disabled="loading" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="kw" :prefix-icon="icons.Search" placeholder="编号、名称、拼音码、条形码或规格" clearable class="filter-key product-key" @input="onKw" @keyup.enter="load"/>
    <el-select v-model="wid" class="filter-party" filterable @change="load">
      <el-option label="全部仓库" :value="0"/><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/>
    </el-select>
    <el-switch v-model="hide0" active-text="隐藏零库存" @change="load"/>
    <div class="list-tools"><el-button :icon="icons.Refresh" title="刷新" aria-label="刷新" @click="load"/></div>
  </div>
  <div class="vp-body">
    <div class="vp-tree">
      <div class="vp-tree-head">产品类别</div>
      <button :class="['vp-node', {on:!cat}]" @click="cat=''"><el-icon><component :is="icons.Grid"/></el-icon>所有类别</button>
      <button v-for="c in cats" :key="c.name" :class="['vp-node', {on:cat===c.name}]" @click="cat=c.name"><el-icon><component :is="icons.Folder"/></el-icon>{{c.name}}</button>
    </div>
    <div class="vp-table" v-loading="loading">
      <el-table ref="listTable" :data="pageRows" @sort-change="sortList" stripe size="small" height="100%" highlight-current-row show-summary :summary-method="summary"
                @current-change="r=>cur=r" :row-class-name="({row})=> row.lowqty>0 && row.qty<row.lowqty ? 'row-low' : ''">
        <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>暂无符合条件的库存</div></template>
        <el-table-column type="index" :index="listIndex" label="#" width="64" align="center" fixed="left"/>
        <el-table-column prop="code" label="商品编号" width="114" fixed="left" sortable="custom"/>
        <el-table-column prop="name" label="商品名称" min-width="150" show-overflow-tooltip/>
        <el-table-column prop="warehouse" label="仓库" width="110"/>
        <el-table-column prop="qty" label="库存数量" width="134" align="right" sortable="custom">
          <template #default="s"><b :class="{'below-limit':s.row.lowqty>0 && s.row.qty<s.row.lowqty}">{{ $decimal.num(s.row.qty) }}</b></template>
        </el-table-column>
        <el-table-column prop="unit" label="单位" width="60" align="center"/>
        <el-table-column prop="cost" label="成本价" width="132" align="right"><template #default="s">{{ $decimal.money(s.row.cost) }}</template></el-table-column>
        <el-table-column prop="amount" label="库存金额" width="148" align="right"><template #default="s"><span class="numeric-value">{{ $decimal.money(s.row.amount) }}</span></template></el-table-column>
        <el-table-column prop="spec" label="规格" width="112" show-overflow-tooltip/>
        <el-table-column prop="color" label="颜色" width="70"/>
        <el-table-column prop="brand" label="品牌" width="90"/>
        <el-table-column prop="sort" label="类别" width="90"/>
        <el-table-column prop="price_in" label="预设进价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price_maxin" label="最高进价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price_min" label="最低售价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="lowqty" label="库存下限" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="maxqty" label="库存上限" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="last_check" label="上次盘点" width="105"/>
        <el-table-column prop="last_sale" label="最后销售" width="105"/>
      </el-table>
    </div>
  </div>
  ${JXC_LIST_FOOT}

  <el-dialog v-model="dlg" :title="adjTitle" width="420px" :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <el-form v-if="reviewed" label-width="90px" :disabled="saving || !!blocked" @input="adjError=''">
      <el-form-item label="商品"><el-input :model-value="reviewed.code+' '+reviewed.name" readonly/></el-form-item>
      <el-form-item label="仓库"><el-input :model-value="reviewed.warehouse" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="当前库存"><el-input :model-value="$decimal.num(reviewed.qty)" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="调整方式"><el-radio-group v-model="adjMode"><el-radio value="add">增减</el-radio><el-radio value="set">设为</el-radio></el-radio-group></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="数量"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(adjVal)" @update:model-value="adjVal=$event"/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="当前成本"><el-input :model-value="$decimal.money(reviewed.cost)" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="新成本价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(adjVal)" @update:model-value="adjVal=$event"/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="当前库位"><el-input :model-value="reviewed.pos" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="新库位"><el-input v-model="adjPos"/></el-form-item>
    </el-form>
    <el-alert v-if="adjError" :title="adjError" type="warning" :closable="false" show-icon/>
    <template #footer>
      <el-button :disabled="saving" @click="dlg=false">{{blocked ? '关闭' : '取消'}}</el-button>
      <el-button type="primary" :disabled="!!blocked" :loading="saving" @click="doAdj">{{blocked || '确定'}}</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="warnDlg" title="库存预警 (低于下限)" width="640px">
    <el-table :data="warnRows.slice((warnPage-1)*50,warnPage*50)" highlight-current-row size="small" border max-height="420">
      <el-table-column prop="warehouse" label="仓库" width="100"/>
      <el-table-column prop="code" label="编号" width="110"/>
      <el-table-column prop="name" label="名称" min-width="140"/>
      <el-table-column prop="qty" label="库存" width="80" align="right"><template #default="s"><span style="color:#d9534f">{{$decimal.num(s.row.qty)}}</span></template></el-table-column>
      <el-table-column prop="lowqty" label="下限" width="80" align="right" :formatter="$decimal.column"/>
      <el-table-column label="缺口" width="80" align="right"><template #default="s">{{ shortage(s.row) }}</template></el-table-column>
    </el-table>
    <el-pagination v-if="warnRows.length>50" :total="warnRows.length" :page-size="50" v-model:current-page="warnPage" layout="total, prev, pager, next"/>
  </el-dialog>
</div>`;

function mountStockVue(bar, grid) {
  let request = 0;
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-stock-app" style="height:100%"></div>';
  const app = Vue.createApp({
    mixins: [jxcPagedList('rows')],
    template: __VUE_STOCK_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), allRows: [], cats: [], whs: [], cat: '', wid: 0, kw: '', hide0: true, loading: false, cur: null,
      canExport:navGuard('export_all',true), dlg:false, adjKind:'qty', adjMode:'add', adjVal:'', adjPos:'',
      reviewed:null, reviewing:false, saving:false, blocked:'', adjError:'', warnDlg:false, warnPage:1, warnRows:[] }; },
    watch: {
      cat() { this.$refs.listTable.setCurrentRow(); this.pageNo = 1; },
      dlg(open) { if (!open && this.blocked) this.load(); },
      wid() { this.pageNo = 1; },
      kw() { this.pageNo = 1; },
      hide0() { this.pageNo = 1; }
    },
    beforeUnmount() { clearTimeout(this._t); request++; },
    computed: {
      rows() {
        const cat = this.cat;
        return cat ? Vue.markRaw(this.allRows.filter(r => r.sort === cat)) : this.allRows;
      },
      canAdjust() { return !!this.cur && !this.loading && !this.reviewing && !this.dlg && !this.saving; },
      tq() { return jxcUI.preview(() => jxcUI.sumText(this.rows,r=>r.qty)); },
      ta() { return jxcUI.preview(() => jxcUI.sumText(this.rows,r=>r.amount, true)); },
      adjTitle() { return this.adjKind === 'qty' ? '调整库存' : this.adjKind === 'cost' ? '调整成本价' : '调整库位'; }
    },
    methods: {
      async load(mode) {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        this.$refs.listTable.setCurrentRow();
        try {
          const path = '/api/stock2?wid=' + this.wid + '&kw=' + encodeURIComponent(this.kw) + '&hide0=' + (this.hide0?1:0);
          const rows = await (mode==='csv' ? jxcCsvRows(path) : api(path));
          if (id !== request) return;
          this.allRows = Vue.markRaw(rows);
          return true;
        } catch(e) {
          if (id === request) {
            this.allRows = []; this.warnRows = []; this.warnDlg = false;
            ElementPlus.ElMessage.error('加载失败: ' + e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      onKw() { this.$refs.listTable.setCurrentRow(); clearTimeout(this._t); this._t = setTimeout(() => this.load(), 300); },
      summary({columns}) {
        const totals = {code:'合计',qty:this.tq,amount:this.ta};
        return columns.map(c=>totals[c.property] ?? '');
      },
      shortage(row) { return jxcUI.preview(() => jxcUI.num(jxcAmount.net(row.lowqty, 0, 0, row.qty))); },
      async openAdj(kind) {
        if (!this.canAdjust) return;
        const selected = this.cur, id = request;
        this.reviewing = true;
        try {
          const row = await reviewStockAdjustment(selected);
          if (id !== request || selected !== this.cur) return;
          this.reviewed = row;
          this.blocked = this.adjError = '';
          this.adjKind = kind; this.adjMode = 'add';
          this.adjVal = kind === 'cost' ? row.cost : '';
          this.adjPos = row.pos;
          this.dlg = true;
        } catch(e) {
          if (id !== request || selected !== this.cur) return;
          ElementPlus.ElMessage.error(e.message);
          await this.load();
        } finally { this.reviewing = false; }
      },
      async doAdj() {
        if (!this.dlg || this.saving || this.blocked || !this.reviewed) return;
        this.saving = true;
        this.adjError = '';
        try {
          const value = this.adjKind === 'pos' ? this.adjPos : this.adjVal;
          await saveStockAdjustment(this.reviewed,this.adjKind,value,this.adjMode);
          this.dlg=false; ElementPlus.ElMessage.success('已保存'); await this.load();
        } catch(e) {
          if (e.uncertain || e.stale) this.blocked = e.uncertain ? '待核对' : '需刷新';
          this.adjError = e.message;
        } finally { this.saving = false; }
      },
      showWarn() { this.warnPage = 1; this.warnRows = jxcTableRows(this.rows.filter(r => r.lowqty > 0 && r.qty < r.lowqty)); this.warnDlg = true; },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        const cols=['warehouse','code','name','unit','spec','color','brand','sort','price_in','qty','cost','amount','lowqty','maxqty'];
        const head=['仓库','商品编号','商品名称','单位','规格','颜色','品牌','类别','预设进价','库存数量','成本价','库存金额','库存下限','库存上限'];
        jxcListCsv('产品库存',head,this.orderedRows,cols);
      }
    },
    async mounted() {
      await Promise.all([
        api('/api/categories').then(rows => { this.cats = Vue.markRaw(rows); }).catch(()=>{}),
        api('/api/warehouses').then(rows => { this.whs = Vue.markRaw(rows); }).catch(()=>{}),
        this.load()
      ]);
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-stock-app');
  window.__STOCK_VM = vm;
  status('产品库存 (Element Plus 版)');
}
async function stockPage(bar, grid) { return mountStockVue(bar, grid); }

/* ==== /static/vue_report.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Shared desktop paging in vue_stock.js. */
/* ================= 统计报表 Element Plus 组件化 (覆盖 rep2Page, 覆盖全部 r2_* 报表) ================= */
const __VUE_REP_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>{{title}}</h2><span class="list-count">共 {{rows.length}} 行</span>
    <div class="list-tools">
      <el-button :icon="icons.Printer" :disabled="loading" @click="doPrint">打印</el-button>
      <el-button v-if="canExport" :disabled="loading" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <div class="date-pair">
      <el-date-picker v-model="d1" type="date" value-format="YYYY-MM-DD" placeholder="开始日期"/>
      <span>至</span>
      <el-date-picker v-model="d2" type="date" value-format="YYYY-MM-DD" placeholder="结束日期"/>
    </div>
    <el-button type="primary" :icon="icons.Search" aria-label="查询(Q)" :loading="loading" @click="load">查询</el-button>
  </div>
  <div class="vp-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" highlight-current-row @sort-change="sortList" stripe size="small" height="100%" show-summary :summary-method="summary">
      <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>所选日期内暂无数据</div></template>
      <el-table-column v-for="(c,i) in cols" :key="c" :prop="c" :label="c" :min-width="colWidth(c)" :align="isNum(c)?'right':'left'" sortable="custom" :formatter="$decimal.column"/>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

function mountReportVue(kind, bar, grid) {
  const info = (typeof REP2_LIST !== 'undefined' && REP2_LIST[kind]) ? REP2_LIST[kind] : [kind, kind];
  const apiKind = info[0], title = info[1];
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-rep-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  let request = 0;
  const app = Vue.createApp({
    mixins: [jxcPagedList('rows')],
    template: __VUE_REP_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), kind, apiKind, title, canExport:navGuard('export_all',true), rows: [], cols: [], loading: false, d1: today.slice(0,8)+'01', d2: today }; },
    computed: {
      fullSummary() {
        return this.cols.map((c,i) => {
          if (!i) return '合计';
          if (!this.isNum(c)) return '';
          return jxcUI.preview(() => jxcUI.sumText(this.rows,r => r[c], true));
        });
      }
    },
    methods: {
      isNum(c) { return /金额|已付|已收|优惠|数量|单价|库存|期初|本期收入|本期发出|期末结存/.test(c); },
      colWidth(c) { return /单号|单据编号/.test(c) ? 158 : this.isNum(c) ? 142 : 110; },
      async load(mode) {
        if (this.d1 && this.d2 && this.d1>this.d2) {
          ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
          return;
        }
        const id = ++request;
        this.loading = true;
        try {
          const path = '/api/report2/' + this.apiKind + '?d1=' + (this.d1||'') + '&d2=' + (this.d2||'');
          const r = await (mode==='csv' ? jxcCsvRows(path) : api(path));
          if (id !== request) return;
          if (mode!=='csv' && mode!=='print') this.pageNo = 1;
          this.cols = Vue.markRaw(r.cols);
          // 部分统计接口返回英文键，列标题为中文。依照接口列序映射，保留原始数值。
          const keys = r.rows.length ? Object.keys(r.rows[0]) : [];
          const map = r.cols.map((label,i) => keys.includes(label) ? label : keys[i]);
          const remap = map.some((k,i) => k !== r.cols[i]);
          this.rows = Vue.markRaw(remap ? r.rows.map(row => {
            const out = {};
            r.cols.forEach((label,i) => { out[label] = row[map[i]]; });
            return out;
          }) : r.rows);
          return true;
        } catch(e) {
          if (id === request) {
            this.rows = [];
            ElementPlus.ElMessage.error('加载失败: ' + e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      summary() { return this.fullSummary; },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        if (!this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        jxcListCsv(this.title,this.cols,this.orderedRows,this.cols);
      },
      async doPrint() {
        if (!this.rows || !this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        let tpl = {};
        try { tpl = await api('/api/report_tpl/report:' + this.apiKind) || {}; } catch (e) {}
        if (!await jxcCheckPrintRows(this,this.cols)) return;
        printGrid({ title: this.title, subtitle: '从 ' + this.d1 + ' 至 ' + this.d2, cols: this.cols, rows: this.orderedRows, numeric: (l) => this.isNum(l), tpl: tpl });
      }
    },
    async mounted() { await this.load(); }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-rep-app');
  window.__REP_VM = vm;
  status(title + ' (Element Plus 版)');
}
async function rep2Page(kind, bar, grid) { return mountReportVue(kind, bar, grid); }

/* ==== /static/vue_query.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Shared desktop paging in vue_stock.js. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 单据查询通用 Element Plus 组件 (覆盖 q2Page, 覆盖全部 q_* 查询页) ================= */
const __VUE_Q_TPL = `
<div class="vp-wrap query-page">
  <div class="vp-toolbar list-head">
    <h2>{{cfg.title}}</h2><span v-if="!loadError" class="list-count">共 {{filtered.length}} 条</span>
    <el-radio-group v-if="production" v-model="view" size="small" aria-label="生产单据范围" @change="changeView">
      <el-radio-button label="list">单据查询</el-radio-button>
      <el-radio-button label="mine">我制单的待审单据{{counts.mine==null?'':' · '+counts.mine}}</el-radio-button>
      <el-radio-button v-if="counts.review!=null" label="review">待我审核 · {{counts.review}}</el-radio-button>
    </el-radio-group>
    <div class="list-tools">
      <el-button :icon="icons.Printer" :disabled="loading || !!loadError" @click="doPrint">打印</el-button>
      <el-button v-if="canExport" :disabled="loading || !!loadError" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="keyword" clearable :prefix-icon="icons.Search" @keyup.enter="load"
      :placeholder="cfg.cols.some(c=>c[0]==='pcode')?'单号、产品或仓库':'搜索单号或单据内容'" aria-label="搜索单据" class="filter-key"/>
    <el-select-v2 v-if="canPickPartner" v-model="partner" filterable clearable class="filter-party" :options="partners" :disabled="!!flow && loading"
      :placeholder="cfg.partnerSrc==='suppliers'?'全部供应商':'全部客户'" @visible-change="(customerQuery || flow) && $event && refreshPartners()" @change="load"/>
    <span v-if="acrossDates" class="list-count">{{exactNum?'完整单号':flow?audit:'待审核'}} · 不限日期</span>
    <div v-else class="date-pair">
      <el-date-picker v-model="d1" type="date" placeholder="开始日期" value-format="YYYY-MM-DD"/>
      <span>至</span><el-date-picker v-model="d2" type="date" placeholder="结束日期" value-format="YYYY-MM-DD"/>
    </div>
    <el-select v-if="flow" v-model="audit" clearable placeholder="转单状态" class="filter-status" @change="load">
      <el-option v-for="state in flow.states" :key="state" :label="state" :value="state"/>
    </el-select>
    <el-select v-else-if="cfg.audit && view==='list'" v-model="audit" clearable placeholder="审核状态" class="filter-status" @change="production && load()">
      <el-option label="待审核" value="待审核"/><el-option v-if="cfgKey==='q_cg_in' || cfgKey==='q_xs_out'" label="审批中" value="审批中"/><el-option label="已审核" value="已审核"/>
    </el-select>
    <div class="filter-actions">
      <el-button type="primary" aria-label="查询(Q)" :icon="icons.Search" @click="load">查询</el-button>
      <el-button :icon="icons.RefreshLeft" @click="reset">重置</el-button>
    </div>
  </div>
  <div class="vp-table" :class="{'issue-table':cfgKey==='q_prod_out'}" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" highlight-current-row @sort-change="sortList" stripe size="small" height="100%" :show-summary="!!cfg.totals" :summary-method="summary" @row-dblclick="showDetail">
      <template #empty><div class="list-empty" :role="loadError?'alert':null"><el-icon><component :is="loadError?icons.Warning:icons.FolderOpened"/></el-icon>{{loadError || '暂无符合条件的单据'}}</div></template>
      <el-table-column v-if="cfgKey!=='q_prod_out' && !flow" type="index" :index="listIndex" label="#" width="64" align="center" fixed="left"/>
      <el-table-column v-for="c in displayCols" :key="c[0]" :prop="c[0]" :label="c[1]" :min-width="colWidth(c)"
        :align="c[2]==='r'?'right':'left'" sortable="custom" :fixed="c[0]==='num' && !flow?'left':false">
        <template #default="{row}">
          <span v-if="(c[0]==='audit'||c[0]==='status') && row[c[0]]" class="state-label" :class="{complete:String(row[c[0]]).startsWith('已'),progress:row[c[0]]==='审批中'}">{{row[c[0]]}}</span>
          <span v-else :class="{'numeric-value':c[0]==='total'||c[0]==='amount','ref-no':c[0]==='num'}">{{fmt(row,c[0])}}</span>
          <template v-if="compactOrder && c[0]==='num' && row.status">
            <br><span class="state-label" :class="{complete:row.status===flow.states[1]}">{{row.status}}</span>
          </template>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="actionWidth" fixed="right" class-name="query-actions" align="center">
        <template #default="s">
          <el-button size="small" @click="showDetail(s.row)">查看</el-button>
          <span v-if="s.row.period_closed" class="list-count"> 已结账</span>
          <template v-if="flow?.edit && s.row.status===flow.states[0]">
            <el-button v-if="flow.convert" size="small" type="success" plain :disabled="changing || unresolved.has(s.row.num)" @click="convertRow(s.row)">{{unresolved.has(s.row.num)?'待核对':flow.label}}</el-button>
            <el-button size="small" type="danger" plain :disabled="changing || unresolved.has(s.row.num)" @click="deleteRow(s.row)">删除</el-button>
          </template>
          <template v-if="production && !s.row.mobile_posted && !s.row.period_closed">
            <el-button v-if="s.row.actions?.includes('edit')" size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
            <el-button v-if="s.row.actions?.includes('delete')" size="small" type="danger" plain @click="showDetail(s.row)">删除</el-button>
            <el-button v-if="s.row.actions?.includes('audit')" size="small" type="success" plain @click="showDetail(s.row)">审核</el-button>
            <el-button v-if="s.row.actions?.includes('reverse')" size="small" type="warning" plain @click="showDetail(s.row)">反审</el-button>
          </template>
          <template v-if="canManageMisc && !s.row.period_closed">
            <template v-if="s.row.audit==='待审核'">
              <el-button size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
              <el-button size="small" type="danger" plain @click="showDetail(s.row)">删除</el-button>
              <el-button size="small" type="success" plain @click="showDetail(s.row)">审核</el-button>
            </template>
            <el-button v-else-if="s.row.audit==='已审核'" size="small" type="warning" plain @click="showDetail(s.row)">反审</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>

<el-dialog v-model="dlg" :title="'单据明细: ' + (curNum||'')" :width="production || misc?'min(900px,96%)':'min(840px,96%)'">
  <el-alert v-if="curHead?.period_closed" title="已结账 · 原单只读" type="info" :closable="false"/>
  <el-descriptions v-if="curHead" :column="detailColumns" border size="small">
    <el-descriptions-item v-for="k in headKeys()" :key="k" :label="headLabel(k)">{{ headValue(k, curHead[k]) }}</el-descriptions-item>
  </el-descriptions>
  <el-table v-if="curItems.length" :data="curItems" highlight-current-row size="small" border style="margin-top:10px" max-height="320">
    <el-table-column prop="pcode" label="编码" width="110"/>
    <el-table-column prop="pname" label="名称" min-width="140"/>
    <el-table-column v-if="production || misc" prop="unit" label="单位" width="78"/>
    <el-table-column prop="qty" label="数量" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="price" label="单价" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="total" label="金额" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="memo" label="备注" min-width="100"/>
  </el-table>
  <sale-batch-list v-if="cfgKey==='q_xs_out'" :moves="batchMoves"/>
  <div v-if="curLogs.length" style="margin-top:14px">
    <div style="font-weight:bold;margin-bottom:6px">审核记录</div>
    <el-table :data="curLogs" highlight-current-row size="small" border max-height="220">
      <el-table-column label="时间" width="170"><template #default="s">{{ s.row.created_at || s.row.ts }}</template></el-table-column>
      <el-table-column label="操作人" width="120"><template #default="s">{{ s.row.realname || s.row.username }}</template></el-table-column>
      <el-table-column prop="action" label="操作" width="130"/>
      <el-table-column v-if="curLogs.some(row=>row.to_status || row.status)" label="状态" min-width="150"><template #default="s">{{ s.row.from_status ? s.row.from_status + ' → ' : '' }}{{ s.row.to_status || s.row.status }}</template></el-table-column>
    </el-table>
  </div>
  <template #footer>
    <el-button v-if="directKey && inventoryActions.includes('edit')" type="primary" plain :disabled="changing" @click="editRow(curHead)">修改</el-button>
    <el-button v-if="inventoryActions.includes('delete')" type="danger" plain :disabled="changing" @click="changeInventory('delete')">删除单据</el-button>
    <el-button v-if="inventoryActions.includes('audit')" type="success" :disabled="changing" @click="changeInventory('audit')">确认审核</el-button>
    <el-button v-if="inventoryActions.includes('reverse')" type="warning" :disabled="changing" @click="changeInventory('reverse')">确认反审</el-button>
    <el-button v-if="tradeDelete" type="danger" plain :disabled="changing" @click="removeTrade">删除单据</el-button>
    <el-button @click="dlg=false">关闭</el-button>
  </template>
</el-dialog>`;

const __Q_DETAIL_API = {
  q_cg_order: '/api/porder/purchase/', q_cg_in: '/api/purchase/', q_cg_ret: '/api/purchase/',
  q_xs_quote: '/api/quote/', q_xs_order: '/api/porder/sale/', q_xs_out: '/api/sale/', q_xs_ret: '/api/purchase/',
  q_prod_in: '/api/production/', q_prod_out: '/api/production/', q_sc_ret: '/api/misc/scrt/', q_ww_in: '/api/misc/wairu/', q_ww_tui: '/api/misc/watui/', q_ww_ling: '/api/misc/wailiao/',
  q_qt_in: '/api/misc/misc_in/', q_qt_out: '/api/misc/misc_out/'
};

function mountQueryVue(key, bar, grid) {
  const cfg = {...Q2_CFG[key]};
  const flow = entryForms.orderFlow(key);
  const directKey = Object.keys(editableDirectQueries).find(type=>editableDirectQueries[type]===key);
  // 这里的总额包含运杂费并扣减优惠，不改动传统页面的商品金额列。
  if ((key === 'q_cg_in' || key === 'q_xs_out') && cfg.cols.some(([field]) => field === 'freight')) {
    const label = key === 'q_cg_in' ? '应付金额' : '应收金额';
    const relabel = col => col[0] === 'total' ? ['total', label, ...col.slice(2)] : col;
    cfg.cols = cfg.cols.map(relabel);
    cfg.totals = cfg.totals?.map(relabel);
  }
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-q-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const searchFields = [...new Set([...cfg.cols.map(c=>c[0]),'num','pcode','pname','name','dept','receiver','warehouse','status','audit'])];
  let request = 0, detailRequest = 0, partnerRequest = 0, orderResize;
  const app = Vue.createApp({
    mixins: [jxcPagedList('filtered')],
    template: __VUE_Q_TPL,
    components: { SaleBatchList },
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), cfg, cfgKey: key, rows: [], partners: [], partner: '', d1: today.slice(0,8)+'01', d2: today, audit: '', keyword: '', loading: false, loadError:'',
      production: ['q_prod_out','q_prod_in'].includes(key), view:'list', counts:{}, changing:false, flow, orderWidth:grid.clientWidth, unresolved:new Set(),
      canExport:navGuard('export_all',true), customerQuery:cfg.partnerSrc==='customers',
      canPickPartner:!!cfg.partnerField && (ME?.is_admin || ME?.perms?.[cfg.partnerSrc]!==false),
      directKey, misc: !!directKey || ['q_qt_in','q_qt_out'].includes(key),
      canManageMisc: (ME?.is_admin || ME?.perms?.products!==false) &&
        ((key==='q_qt_in' && navGuard('misc_in',true)) || (key==='q_qt_out' && navGuard('misc_out',true))),
      dlg: false, detailColumns:3, curNum: '', curHead: null, curItems: [], batchMoves: null, curLogs: [], tradeDelete:'' }; },
    watch: {
      exactNum() { this.load(); },
      keyword() { this.pageNo = 1; },
      partner() { this.pageNo = 1; },
      audit() { this.pageNo = 1; },
      d1() { this.pageNo = 1; },
      d2() { this.pageNo = 1; }
    },
    computed: {
      inventoryActions() {
        const h=this.curHead;
        if (directKey) return this.dlg && h?.num===this.curNum && this.curItems.length &&
          navGuard(directKey,true) ? directStockActions(h) : [];
        return (this.production || this.canManageMisc) && this.dlg && h?.num===this.curNum && !h.period_closed && !h.mobile_posted &&
          this.curItems.length && Array.isArray(h.actions) && /^[0-9a-f]{64}$/.test(h.expected) ? h.actions : [];
      },
      exactNum() {
        const num = this.keyword.trim().toUpperCase();
        if (flow) return /^(?:CGD|XSD|BJ)\d{11,}$/.test(num) ? num : '';
        return this.production && /^SC[QLR][0-9]{11,}$/.test(num) ? num : '';
      },
      acrossDates() {
        if (flow) return this.audit===flow.states[0] || !!this.exactNum;
        return this.production && (this.view!=='list' || this.audit==='待审核' || !!this.exactNum);
      },
      compactOrder() { return !!flow && this.orderWidth < 460; },
      displayCols() {
        return this.compactOrder ? this.cfg.cols.filter(c=>c[0]!=='status') : this.cfg.cols;
      },
      actionWidth() {
        if (this.compactOrder && flow.convert) return Math.min(195, Math.max(170, this.orderWidth - 160));
        if (flow?.edit) return flow.convert ? 195 : 112;
        if (this.production || this.canManageMisc) return 186;
        return __Q_DETAIL_API[key] && !flow ? 112 : 74;
      },
      filtered() {
        const {keyword, partner, audit, d1, d2} = this;
        const kw = keyword.trim().toLowerCase();
        return Vue.markRaw(this.rows.filter(row => {
          if (cfg.ptype && row.ptype !== cfg.ptype) return false;
          if (cfg.partnerField && partner && row[cfg.partnerField] !== partner) return false;
          if (flow && audit && row.status!==audit) return false;
          if (flow && this.exactNum && row.num!==this.exactNum) return false;
          if (cfg.audit && audit && (row.audit || '待审核') !== audit) return false;
          const day = String(row[cfg.dateKey] || '').slice(0,10);
          if (!this.acrossDates && ((d1 && day < d1) || (d2 && day > d2))) return false;
          return !kw || searchFields.some(k => String(row[k] ?? '').toLowerCase().includes(kw));
        }));
      },
      listTotals() {
        const out = {num:'合计'};
        for (const [key] of (cfg.totals || [])) {
          out[key] = jxcUI.preview(() => jxcUI.sumText(this.filtered,row=>perNum(row,key,cfg), true));
        }
        return out;
      }
    },
    methods: {
      async refreshPartners() {
        if (!this.canPickPartner) return;
        const id = ++partnerRequest;
        this.partners = [];
        const rows = await api('/api/' + cfg.partnerSrc + '?for_query=1').catch(()=>null);
        if (id !== partnerRequest || !rows) return;
        this.partners = Vue.markRaw(rows.map(p=>({label:p.name,value:p.name})));
        return rows;
      },
      async resumeOrderQuery() {
        // 切回标签时，先让旧列表、详情和下拉请求失效，包括尚未返回的请求。
        const id=++request, selected=this.partner;
        ++detailRequest;
        ++partnerRequest;
        this.loading=false;
        this.loadError='';
        this.rows=[];
        this.partner='';
        this.partners=[];
        this.dlg=false;
        this.curHead=null;
        this.curNum='';
        this.curItems=[];
        this.curLogs=[];
        if (selected) {
          this.loading=true;
          const options=await this.refreshPartners();
          if (id!==request) return;
          this.loading=false;
          if (!options) {
            this.loadError='无法核对往来单位，请重新查询';
            return;
          }
          if (options.some(p=>p.name===selected)) this.partner=selected;
          else ElementPlus.ElMessage.warning('原往来单位已不在可选范围内，已清除该筛选');
        }
        this.load();
      },
      colWidth(c) {
        if (this.compactOrder && c[0]==='num') return Math.max(144, this.orderWidth - this.actionWidth);
        if (flow) return {num:160,status:92,mdate:112,total:125,operator:88,keyman:95}[c[0]] || 120;
        if (c[0] === 'plan_num') return 150;
        if (this.cfgKey === 'q_prod_out') {
          return { num:150, mdate:112, audit:98, dept:78, receiver:84, pcode:104, pname:110, warehouse:80, qty:76, operator:84 }[c[0]] || 110;
        }
        if (c[0] === 'num') return 165;
        return c[2] === 'r' ? 142 : 115;
      },
      changeView() {
        this.pageNo = 1;
        this.keyword = this.audit = '';
        this.rows = [];
        this.load();
      },
      reset() {
        this.keyword = this.audit = this.partner = '';
        this.d1 = today.slice(0,8)+'01';
        this.d2 = today;
        this.load();
      },
      fmt(row, k) {
        if (k === 'wid') return row.warehouse || row.wid;
        if (k === 'pid') return row.pcode || row.pid;
        if (k === 'total' && row.freight !== undefined) return jxcUI.preview(() => jxcUI.money(perNum(row,k,cfg)));
        if (/(total|amount|paid|freight|discount|misc_fee)$/.test(k) && row[k] !== undefined && row[k] !== null && row[k] !== '') return jxcUI.money(row[k]);
        return jxcUI.cell(row[k]);
      },
      async load(mode) {
        if (!this.acrossDates && this.d1 && this.d2 && this.d1>this.d2) {
          ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
          return;
        }
        const id = ++request;
        this.loading = true;
        this.loadError = '';
        try {
          const params = [];
          if (this.cfg.ptype) params.push('ptype=' + encodeURIComponent(this.cfg.ptype));
          if (!this.acrossDates && this.d1) params.push('d1=' + encodeURIComponent(this.d1));
          if (!this.acrossDates && this.d2) params.push('d2=' + encodeURIComponent(this.d2));
          if (this.view==='mine') params.push('mine=1');
          if (this.view==='review') params.push('pending=1');
          if (this.production && this.audit==='待审核') params.push('awaiting=1');
          if (this.exactNum) params.push('num=' + encodeURIComponent(this.exactNum));
          let url = this.cfg.api;
          if (params.length) url += (url.indexOf('?') >= 0 ? '&' : '?') + params.join('&');
          const [rows, counts] = await Promise.all([mode==='csv' ? jxcCsvRows(url) : api(url), this.production ? api('/api/production_pending') : null]);
          if (id === request) {
            this.rows = Vue.markRaw(cfg.returned ? rows.map(returnSummary) : rows);
            this.counts = counts?.[key.slice(2)] || {};
            if (this.view==='review' && this.counts.review==null) this.view='list';
            return true;
          }
        } catch(e) {
          if (id === request) {
            this.rows=[]; this.counts={};
            if (flow) this.loadError='加载失败: '+e.message;
            else ElementPlus.ElMessage.error('加载失败: '+e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      summary({columns}) {
        const totals = this.listTotals;
        return columns.map(({property}) => totals[property] ?? '');
      },
      sortValue(row, key) {
        return key === 'total' ? perNum(row,key,cfg) : row[key];
      },
      async doPrint() {
        if (!this.orderedRows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const id = request;
        const cols = this.cfg.cols.map(c => [c[0], c[1], c[2]]);
        let tpl = {};
        try { tpl = await api('/api/report_tpl/query:' + this.cfgKey) || {}; } catch (e) {}
        if (flow && id !== request) return;
        if ((flow || this.customerQuery || this.production) && !await jxcCheckPrintRows(this,cols.map(c=>c[0]))) return;
        const rows = this.orderedRows;
        printGrid({ title: this.cfg.title, subtitle: this.acrossDates ? '不限日期' : '从 ' + (this.d1||'') + ' 至 ' + (this.d2||''), cols: cols, rows: rows.map(r=>r.freight===undefined ? r : {...r,total:perNum(r,'total',cfg)}), tpl: tpl });
      },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        if (!this.filtered.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const head = this.cfg.cols.map(c => c[1]), keys = this.cfg.cols.map(c => c[0]);
        jxcListCsv(this.cfg.title, head, this.orderedRows, keys, this.fmt);
      },
      headLabel(k) {
        if (k === 'plan_num') return '材料领用计划';
        if (flow && k === 'custom_num') return '自定义单号';
        if (cfg.returned && k === 'supplier') return cfg.partnerSrc==='customers' ? '客户' : '供应商';
        if (cfg.returned && k === 'total') return '退货金额';
        if (this.misc && k==='btype') return '单据类型';
        if (this.misc && k==='auditor') return miscAuditLabel(this.curHead,this.curLogs);
        if (this.misc && k==='reason') return directKey==='scrt'?'业务原因':
          (key==='q_qt_out' || directKey==='wailiao')?'发往单位':'来源单位';
        if (this.misc && k==='custom_num') return '自定义单号';
        if (key==='q_cg_in' || key==='q_xs_out') {
          const trade = {paid:key==='q_xs_out'?'已收':'已付',paytype:'结算方式',custom_num:'自定义单号',pay_date:'收付日期',
            invoice_type:'开票状态',deal_type:'交易类型',contact:'联系人',mobile:'手机',pay_account:'收付账户',
            freight:'运费',misc_fee:'杂费',discount:'优惠',total:'商品金额'};
          if (trade[k]) return trade[k];
        }
        const m = {num:'单号',mdate:'日期',ptype:'单据类型',wid:'仓库',wid_name:'仓库',dept:'部门',receiver:'领料人',keyman:'经手人',memo:'备注',audit:'审核',auditor:'审核人',operator:'制单',makedate:'制单时间',supplier:'供应商',customer:'客户',partner:'往来单位',total:'金额',status:'状态',qty:'数量',price:'单价',amount:'金额',code:'编号',name:'名称',pcode:'编码',pname:'名称',warehouse:'仓库',created_at:'创建时间',updated_at:'更新时间'};
        return m[k] || k;
      },
      headValue(k, v) {
        if (k === 'wid') return this.curHead?.wid_name || WAREHOUSES.find(w=>w.id===v)?.name || v;
        if ((cfg.returned || this.misc) && k === 'total') return jxcUI.money(v);
        return jxcUI.cell(v);
      },
      headKeys() {
        if (!this.curHead) return [];
        if (this.misc) {
          const h=this.curHead;
          return ['num','mdate','btype','wid',...(key==='q_sc_ret' && h.plan_num?['plan_num']:[]),'reason','keyman','operator','audit',
            ...(miscAuditLabel(h,this.curLogs)?['auditor']:[]),'total',
            ...(h.partner && h.partner!==h.reason?['partner']:[]),...(h.custom_num?['custom_num']:[])];
        }
        return Object.keys(this.curHead).filter(function(k){ return ['id','wid_name','dept_name','makedate','items','logs','dept_id','warehouse_id','mobile_posted','actions','expected','inventory_tracked','period_closed'].indexOf(k) < 0; });
      },
      editRow(row) {
        if (row.period_closed) return;
        if (this.cfgKey === 'q_prod_out') { if ((row.audit || '待审核') !== '已审核') editProdIssue(row.num); }
        else if (this.cfgKey === 'q_prod_in') { if ((row.audit || '待审核') !== '已审核') editProdIn(row.num); }
        else if (this.cfgKey === 'q_qt_in') editMisc('misc_in', row.num);
        else if (this.cfgKey === 'q_qt_out') editMisc('misc_out', row.num);
        else if (directKey && !this.changing && this.inventoryActions.includes('edit'))
          editMisc(directKey, row.num, row.expected);
      },
      async convertRow(row) {
        if (this.changing || this.unresolved.has(row.num)) return;
        this.changing=true;
        try {
          if (await entryForms.convertOrder(flow,row)) await this.load();
        } catch(e) {
          if (e.uncertain) this.unresolved.add(row.num);
          ElementPlus.ElMessage.error(e.message);
          await this.load();
        } finally { this.changing=false; }
      },
      async deleteRow(row) {
        if (key==='q_cg_in' || key==='q_xs_out') return this.showDetail(row);
        if (row.period_closed || this.changing || this.unresolved.has(row.num) || !confirm('删除单据 ' + row.num + ' ?')) return;
        this.changing=true;
        try {
          await api(__Q_DETAIL_API[key] + encodeURIComponent(row.num), 'DELETE');
          entryForms.documentChanged(__Q_DETAIL_API[key],row.num,'delete');
          ElementPlus.ElMessage.success('已删除');
        } catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { await this.load(); this.changing=false; }
      },
      async removeTrade() {
        const num=this.curNum, expected=this.tradeDelete, base=__Q_DETAIL_API[key];
        if (this.changing || !this.dlg || !expected || this.curHead?.num!==num ||
            !confirm('删除单据 '+num+'？库存、往来和随单收付将回冲，删除后不可恢复。')) return;
        this.changing=true;
        this.tradeDelete='';
        try {
          const result=await api(base+encodeURIComponent(num),'DELETE',null,expected);
          if (result?.ok!==1) throw new Error('删除结果未确认，请重新查单');
          entryForms.documentChanged(base,num,'delete');
          entryForms.success('已删除 '+num);
        } catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally {
          if (this.curNum===num) this.dlg=false;
          this.changing=false;
          await this.load();
        }
      },
      async changeInventory(action) {
        if (this.changing || !this.inventoryActions.includes(action)) return;
        const {num,expected}=this.curHead, base=__Q_DETAIL_API[key], path=base+encodeURIComponent(num);
        const remove=action==='delete', status=action==='audit'?'已审核':'待审核';
        if (remove && !confirm('删除'+(this.production?'生产单':this.curHead.btype+'单')+' '+num+'？'+
            (directKey?'库存将回冲，':'')+'删除后不可恢复。')) return;
        this.changing=true;
        try {
          const result=remove ? await api(path,'DELETE',null,expected) :
            await api(path+'/audit','POST',{status},expected);
          if (result?.ok!==1 || ((directKey || 'num' in result) && result.num!==num) ||
              (this.misc && !remove && result.unchanged!==true && !stockAuditMatches(result,num,expected,status,false)))
            throw Object.assign(new Error('操作结果未确认，请重新查单'),{uncertain:true});
          entryForms.documentChanged(base,num,remove?'delete':'audit');
          if (result.unchanged) ElementPlus.ElMessage.warning('单据状态已变化，未重复操作');
          else entryForms.success((remove?'已删除 ':action==='audit'?'已审核 ':'已反审 ')+num);
        } catch(e) {
          if (e.stale || e.uncertain) entryForms.documentChanged(base,num,'edit');
          ElementPlus.ElMessage.error(e.message);
        } finally {
          this.dlg=false;
          this.changing=false;
          await this.load();
        }
      },
      async showDetail(row) {
        if (this.changing) return;
        const id = ++detailRequest;
        this.tradeDelete='';
        this.detailColumns = window.innerWidth < 560 ? 1 : window.innerWidth < 800 ? 2 : 3;
        const apiBase = __Q_DETAIL_API[this.cfgKey];
        this.curNum = row.num;
        this.batchMoves = null;
        if (!apiBase || !row.num) {
          // 收款和发票没有独立详情接口，重新核对原单，不能沿用改权前的行。
          if (this.customerQuery) {
            this.dlg = false;
            this.curHead = null;
            if (!await this.load() || id !== detailRequest) return;
            const current = this.rows.find(r=>r.num===row.num);
            if (!current) return ElementPlus.ElMessage.warning('单据已不存在或不在当前查询范围内');
            row = current;
          }
          this.curHead = row;
          this.curItems = [];
          this.curLogs = [];
          this.dlg = true;
          return;
        }
        try {
          const d = await api(apiBase + encodeURIComponent(row.num));
          if (id !== detailRequest) return;
          if (this.production && (d.head?.num!==row.num || d.head.ptype!==(key==='q_prod_out'?'生产领料':'生产入库') ||
              !Array.isArray(d.items) || !d.items.length)) throw new Error('原单不匹配，请重新查询');
          if (this.misc) checkMiscDetail(d,directKey ? stockLabels[directKey] : key==='q_qt_in'?'其它入库':'其它出库',row.num,row);
          if (key==='q_cg_in' || key==='q_xs_out') {
            if (d.head?.num!==row.num || !Array.isArray(d.items)) throw new Error('原单不匹配，请重新查询');
            if (/^[0-9a-f]{64}$/.test(d.changes?.delete)) this.tradeDelete=d.changes.delete;
          }
          this.curHead = cfg.returned ? returnSummary(d.head) : d.head || (d.rows ? null : d);
          this.curItems = this.production ? d.items.map(item=>({...item,total:jxcAmount.line(item.qty,item.price ?? 0)})) : d.items || [];
          this.batchMoves = d.batch_moves || null;
          this.curLogs = d.logs || [];
        } catch(e) {
          if (id !== detailRequest) return;
          if (flow || this.production || this.misc || ['q_cg_in','q_cg_ret','q_xs_out','q_xs_ret'].includes(this.cfgKey)) {
            this.dlg=false; this.curHead=null; this.curItems=[]; this.curLogs=[];
            this.load();
            return ElementPlus.ElMessage.error(e.message);
          }
          this.curHead = Object.assign({}, row); this.curItems = []; this.curLogs = [];
        }
        this.dlg = true;
      }
    },
    beforeUnmount() {
      orderResize?.disconnect();
      if (flow) document.removeEventListener('jxc-pane-show',this.resumeOrderQuery);
    },
    async mounted() {
      if (flow) {
        document.addEventListener('jxc-pane-show',this.resumeOrderQuery);
        orderResize = new ResizeObserver(([entry])=>{
          if (entry.contentRect.width) this.orderWidth = Math.floor(entry.contentRect.width);
        });
        orderResize.observe(this.$refs.listTable.$el.parentElement);
      }
      await Promise.all([this.load(), flow || this.customerQuery ? null : this.refreshPartners()]);
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-q-app');
  grid.refreshQuery = vm.load;
  window.__Q_VM = vm;
  status(cfg.title + ' (Element Plus 版)');
}
function perNum(r, k, cfg) {
  if (k === 'total' && r.freight !== undefined) return jxcAmount.net(r.total,r.freight,r.misc_fee,r.discount);
  return r[k] ?? 0;
}
async function q2Page(key, bar, grid) { return mountQueryVue(key, bar, grid); }

/* ==== /static/vue_biz.js ==== */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.3-local. See CHANGELOG.md. */
/* ================= 业务增强中心 (审批/成本/信用 一体化管理页) ================= */
const __VUE_BIZ_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar"><b style="color:#2f6fb3;font-size:15px">业务增强中心</b>
    <el-tag type="info" style="margin-left:8px">审批流 · 成本核算 · 信用管控</el-tag>
    <el-button style="margin-left:auto" :icon="Refresh" :disabled="flowSaving || !!glSaving || modes.cost.saving || modes.credit.saving || !!snSaving || !!tierSaving" @click="refreshTab">刷新</el-button>
  </div>
  <el-tabs v-model="tab" @tab-change="tabChanged" style="padding:0 12px;flex:1;overflow:auto">
    <!-- 审批待办 -->
    <el-tab-pane lazy label="审批待办" name="pending">
      <el-alert :title="pendingError || (pendingLoading ? '正在查询审批待办' : '当前待审批 ' + pending.length + ' 张单据')"
        :type="pendingError?'error':'info'" :closable="false" style="margin-bottom:8px"/>
      <biz-list :rows="pending" style="width:100%">
        <el-table-column prop="billnum" label="单据编号" width="170"/>
        <el-table-column prop="btype" label="单据类型" width="110"/>
        <el-table-column prop="level" label="当前级别" width="90" align="center"/>
        <el-table-column prop="approver" label="指派人" width="110"/>
        <el-table-column label="操作" width="110" align="center">
          <template #default="s"><el-button type="primary" size="small" :disabled="approving || !!glSaving" @click="approve(s.row)">审批通过</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 流程配置 -->
    <el-tab-pane v-if="canManageFlow" lazy label="审批流程配置" name="flow">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px">
        <span>单据类型</span>
        <el-select v-model="flowType" aria-label="单据类型" style="width:140px" :disabled="flowSaving" @change="loadFlow">
          <el-option label="销售单" value="销售单"/><el-option label="采购单" value="采购单"/>
        </el-select>
        <el-button type="primary" plain :disabled="!flowOriginal || flowSaving" @click="addLevel">添加审批级</el-button>
        <el-button type="success" :disabled="!flowOriginal" :loading="flowSaving" @click="saveFlow">保存流程</el-button>
        <span class="vb-tip">(0 级=不启用审批，直接审核)</span>
      </div>
      <el-table ref="flowTable" :data="flowLevels" highlight-current-row border size="small" style="width:640px">
        <el-table-column prop="level" label="级别" width="80" align="center"/>
        <el-table-column label="审批人账号" >
          <template #default="s"><el-input v-model="s.row.approver" @focus="$refs.flowTable.setCurrentRow(s.row)" size="small" :disabled="flowSaving" placeholder="留空=任意管理员"/></template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="s"><el-button type="danger" link :disabled="flowSaving" @click.stop="$refs.flowTable.setCurrentRow();flowLevels.splice(s.$index,1);reindex()">删除</el-button></template>
        </el-table-column>
      </el-table>
    </el-tab-pane>
    <!-- 成本核算 -->
    <el-tab-pane v-if="canCost" lazy label="成本核算" name="cost">
      <el-alert v-if="modes.cost.notice" :title="modes.cost.notice" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:10px">
        <span>核算方法</span>
        <el-radio-group :model-value="modes.cost.value" :disabled="!modes.cost.expected || modes.cost.saving" @change="v=>saveMode('cost',v)">
          <el-radio-button value="moving">移动加权</el-radio-button>
          <el-radio-button value="fifo">先进先出(FIFO)</el-radio-button>
        </el-radio-group>
        <span class="vb-tip">库存估值合计: <b class="vb-amt">{{ modes.cost.expected ? $decimal.num(valuation.total) : '待核对' }}</b></span>
      </div>
      <el-row :gutter="12">
        <el-col :span="12">
          <div style="font-weight:600;margin-bottom:6px">库存成本估值</div>
          <biz-list :rows="valuation.rows" max-height="380" :empty-text="modes.cost.expected ? '暂无库存' : '待核对'">
            <el-table-column prop="code" label="编码" width="100"/>
            <el-table-column prop="name" label="名称" min-width="130"/>
            <el-table-column prop="warehouse" label="仓库" width="90"/>
            <el-table-column prop="qty" label="数量" width="80" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="cost" label="成本价" width="90" align="right"><template #default="s">{{ $decimal.money(s.row.cost) }}</template></el-table-column>
            <el-table-column prop="amount" label="金额" width="100" align="right"><template #default="s">{{ $decimal.money(s.row.amount) }}</template></el-table-column>
          </biz-list>
        </el-col>
        <el-col :span="12">
          <div style="font-weight:600;margin-bottom:6px">FIFO 批次层</div>
          <biz-list :rows="layers" max-height="380" :empty-text="modes.cost.expected ? '暂无成本层' : '待核对'">
            <el-table-column prop="code" label="编码" width="100"/>
            <el-table-column prop="name" label="名称" min-width="120"/>
            <el-table-column prop="qty_remain" label="剩余" width="80" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="unit_cost" label="单价" width="90" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="mdate" label="批次日期" width="120"/>
          </biz-list>
        </el-col>
      </el-row>
    </el-tab-pane>
    <!-- 信用看板 -->
    <el-tab-pane v-if="canCredit" lazy label="信用看板" name="credit">
      <el-alert v-if="modes.credit.notice" :title="modes.credit.notice" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:10px">
        <span>管控模式</span>
        <el-select :model-value="modes.credit.value" :disabled="!modes.credit.expected || modes.credit.saving"
                   placeholder="待核对" style="width:150px" @change="v=>saveMode('credit',v)">
          <el-option label="关闭" value="off"/><el-option label="仅提示" value="warn"/><el-option label="超额拦截" value="block"/>
        </el-select>
        <span v-if="modes.credit.expected" class="vb-tip">超额客户: <b style="color:#d9534f">{{ credit.filter(c=>c.over).length }}</b> / {{ credit.length }}</span>
      </div>
      <biz-list :rows="credit" :empty-text="modes.credit.expected ? '暂无客户' : '待核对'">
        <el-table-column prop="name" label="客户" min-width="160"/>
        <el-table-column prop="receivable" label="应收(欠款)" width="130" align="right"><template #default="s">{{ $decimal.money(s.row.receivable) }}</template></el-table-column>
        <el-table-column prop="credit_limit" label="信用额度" width="130" align="right"><template #default="s">{{ $decimal.money(s.row.credit_limit) }}</template></el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="s"><el-tag :type="s.row.over?'danger':'success'" size="small">{{ s.row.over?'超额':'正常' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="s"><el-button size="small" @click="editCredit(s.row)">设额度</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 阶梯价 -->
    <el-tab-pane v-if="canTier" lazy label="阶梯价" name="tier">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px">
        <span>产品</span>
        <el-select-v2 :model-value="tierPid" filterable clearable placeholder="选择产品" style="width:260px" :disabled="!!tierSaving"
                      @update:model-value="selectTier" :options="tierOptions"/>
        <span>起始数量</span><el-input v-model="tierQty" aria-label="起始数量" inputmode="decimal" class="decimal-field" :disabled="!tierReady" style="width:128px"/>
        <span>单价</span><el-input v-model="tierPrice" aria-label="阶梯单价" inputmode="decimal" class="decimal-field" :disabled="!tierReady" style="width:140px"/>
        <el-button type="primary" :loading="tierSaving==='save'" :disabled="!tierReady || !tierQty.trim() || !tierPrice.trim()" @click="changeTier()">保存阶梯</el-button>
        <span v-if="tierReview" class="vb-tip">预设售价 {{ $decimal.money(tierReview.price_sale) }}</span>
      </div>
      <el-alert v-if="tierNotice" type="warning" :title="tierNotice" :closable="false" show-icon style="margin-bottom:8px"/>
      <biz-list :rows="tierReview?.rows || []" max-height="410"
                :empty-text="tierLoading ? '正在查询' : tierNotice ? '待核对' : tierPid ? '暂无阶梯价' : '未选择产品'">
        <el-table-column prop="code" label="产品编码" width="135"/>
        <el-table-column prop="name" label="产品名称" min-width="150"/>
        <el-table-column prop="min_qty" label="起始数量" width="160" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price" label="单价" width="160" align="right"><template #default="s">{{ $decimal.money(s.row.price) }}</template></el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="s"><el-button type="danger" link :disabled="!tierReady" :loading="tierSaving===s.row.id" @click="changeTier(s.row)">删除</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 批次台账 -->
    <el-tab-pane v-if="canCost" lazy label="批次台账" name="batch">
      <el-alert v-if="batchError" :title="batchError" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px">
        <span>仅看有剩余</span><el-switch v-model="batchOnlyRemain" @change="loadBatches"/>
        <el-button :icon="Refresh" @click="loadBatches">刷新</el-button>
        <span v-if="!batchError && !batchLoading" class="vb-tip">{{batches.length===500 ? '最近 500 批' : '共 '+batches.length+' 批'}}</span>
      </div>
      <biz-list :rows="batches" max-height="440" :empty-text="batchLoading ? '正在查询' : batchError ? '待核对' : '暂无批次'">
        <el-table-column prop="batchno" label="批次号" width="200"/>
        <el-table-column prop="code" label="编码" width="100"/>
        <el-table-column prop="name" label="名称" min-width="140"/>
        <el-table-column prop="warehouse" label="仓库" width="90"/>
        <el-table-column prop="qty_in" label="入库量" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="qty_remain" label="剩余量" width="90" align="right"><template #default="s"><span :style="{color: s.row.qty_remain>0?'#2fa353':'#909399'}">{{s.row.qty_remain}}</span></template></el-table-column>
        <el-table-column prop="price" label="单价" width="90" align="right"><template #default="s">{{$decimal.money(s.row.price)}}</template></el-table-column>
        <el-table-column prop="mdate" label="批次日期" width="120"/>
        <el-table-column prop="billnum" label="来源单号" width="150"/>
      </biz-list>
    </el-tab-pane>
    <!-- BOM树 -->
    <el-tab-pane v-if="canBom" lazy label="BOM树/齐套" name="bom">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px">
        <span>成品</span>
        <el-select-v2 v-model="bomPid" filterable clearable placeholder="选择产品" style="width:240px" :options="prods" @change="clearBom"/>
        <span>计划数量</span>
        <el-input v-model="bomQty" aria-label="计划数量" inputmode="decimal" class="decimal-field" style="width:120px" @input="clearBom" @keyup.enter="loadBom"/>
        <el-button type="primary" :loading="bomLoading" :disabled="!bomPid" @click="loadBom">齐套分析</el-button>
        <span class="vb-tip">多级毛需求 · 含损耗 · 仅抵扣在用仓库存</span>
      </div>
      <el-alert v-if="bomError" type="error" :closable="false" :title="bomError"/>
      <el-alert v-else-if="bomTree && !bomTree.summary.length" type="warning" :closable="false" :title="bomTree.root+' 暂无 BOM'"/>
      <template v-else-if="bomTree">
      <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-bottom:10px">
        <el-radio-group v-model="bomView">
          <el-radio-button value="summary">材料汇总</el-radio-button>
          <el-radio-button value="details">展开明细</el-radio-button>
        </el-radio-group>
        <b>{{bomTree.root}} × {{$decimal.num(bomTree.qty)}}</b>
        <el-tag :type="bomShort ? 'danger' : 'success'">{{bomShort ? '缺料 '+bomShort+' 种' : '无缺口'}}</el-tag>
      </div>
      <biz-list :key="bomView" :rows="bomTree[bomView]" max-height="420">
        <el-table-column v-if="bomView==='details'" prop="level" label="层级" width="76" align="center"/>
        <el-table-column v-if="bomView==='details'" prop="path" label="上级路径" min-width="140" show-overflow-tooltip/>
        <el-table-column prop="code" label="编码" width="105"/>
        <el-table-column prop="name" label="名称" min-width="130"/>
        <el-table-column prop="unit" label="单位" width="65"/>
        <el-table-column v-if="bomView==='details'" prop="qty_per" label="含损单耗" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-else prop="occurrences" label="路径数" width="75" align="right"/>
        <el-table-column prop="total_qty" :label="bomView==='details'?'本项需求':'总需求'" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-if="bomView==='summary'" prop="stock" label="全仓库存" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-if="bomView==='summary'" prop="active_stock" label="在用仓库存" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column :label="bomView==='details'?'新增缺口':'总缺口'" min-width="110" align="right"><template #default="s"><span :style="{color: s.row.short>0?'#bf3c26':'#237452',fontWeight:600}">{{$decimal.num(s.row.short)}}</span></template></el-table-column>
        <el-table-column v-if="bomView==='details'" prop="substitute" label="替代料" width="100"/>
      </biz-list>
      </template>
    </el-tab-pane>
    <!-- 月结凭证 -->
    <el-tab-pane v-if="canLedger" lazy label="月结凭证" name="gl">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px">
        <span>期间</span>
        <el-date-picker v-model="glPeriod" type="month" value-format="YYYY-MM" format="YYYY-MM" aria-label="会计期间"
          :editable="false" :clearable="false" :disabled="!!glSaving" style="width:140px" @change="loadGl"/>
        <el-button :loading="glLoading" :disabled="!!glSaving" @click="loadGl">查询</el-button>
        <el-tag v-if="gl" disable-transitions :type="gl.status==='已结账'?'success':'info'">{{gl.status}}</el-tag>
        <span v-if="gl" class="vb-tip">凭证 {{vouchers.length}} 张<span v-if="gl.closed_at"> · {{gl.closed_at}}</span></span>
        <el-button type="success" :disabled="!canClose" :loading="glSaving==='close'" @click="changeGl(false)">期末结账</el-button>
        <el-button type="warning" plain :disabled="!canReopen" :loading="glSaving==='reopen'" @click="changeGl(true)">反结账</el-button>
        <span v-if="ledger" class="vb-tip">试算: 借 {{$decimal.num(ledger.total_debit)}} / 贷 {{$decimal.num(ledger.total_credit)}} →
          <b :style="{color: ledger.balanced?'#2fa353':'#d9534f'}">{{ledger.balanced?'平衡':'不平衡'}}</b></span>
      </div>
      <el-alert v-if="glNotice" :title="glNotice" type="warning" show-icon @close="glNotice=''" style="margin-bottom:10px"/>
      <el-alert v-if="glError" :title="glError" type="error" :closable="false" style="margin-bottom:10px"/>
      <el-row :gutter="10" v-if="gl" style="margin:0;row-gap:12px">
        <el-col :xs="24" :sm="24" :lg="16">
          <div style="font-weight:600;margin-bottom:6px">本期凭证</div>
          <biz-list :rows="vouchers" max-height="400">
            <el-table-column prop="vno" label="凭证号" width="130"/>
            <el-table-column prop="vdate" label="日期" width="115"/>
            <el-table-column prop="summary" label="摘要" min-width="150"/>
            <el-table-column prop="debit_acct" label="借方科目" width="120"/>
            <el-table-column prop="credit_acct" label="贷方科目" width="120"/>
            <el-table-column prop="amount" label="金额" width="100" align="right"><template #default="s">{{$decimal.money(s.row.amount)}}</template></el-table-column>
          </biz-list>
        </el-col>
        <el-col :xs="24" :sm="24" :lg="8">
          <div style="font-weight:600;margin-bottom:6px">科目试算平衡</div>
          <biz-list :rows="ledger?ledger.rows:[]" max-height="400">
            <el-table-column prop="acct" label="科目" min-width="110"/>
            <el-table-column prop="debit" label="借方" width="100" align="right"><template #default="s">{{$decimal.money(s.row.debit)}}</template></el-table-column>
            <el-table-column prop="credit" label="贷方" width="100" align="right"><template #default="s">{{$decimal.money(s.row.credit)}}</template></el-table-column>
          </biz-list>
        </el-col>
      </el-row>
    </el-tab-pane>
    <!-- 序列号 -->
    <el-tab-pane v-if="canSerial" lazy label="序列号" name="serial">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px;flex-wrap:wrap">
        <span>产品</span>
        <el-select-v2 v-model="snPid" filterable clearable placeholder="选择产品" style="width:220px" :options="prods"
                      :disabled="!!snSaving || !!snList.trim()" @change="loadSerials()"/>
        <span>仓库</span>
        <el-select v-model="snWid" filterable clearable placeholder="选择仓库" style="width:165px"
                   :disabled="!!snSaving || !!snList.trim()" @change="loadSerials()">
          <el-option v-for="w in snWarehouses" :key="w.id" :value="w.id" :label="w.name"/>
        </el-select>
        <el-input v-model="snList" clearable :disabled="!!snSaving || !snPid || !snWid" placeholder="序列号" style="width:260px"/>
        <el-button type="primary" :disabled="!snReady" :loading="snSaving==='in'" @click="saveSerials('in')">入库登记</el-button>
        <el-button type="warning" plain :disabled="!snReady" :loading="snSaving==='out'" @click="saveSerials('out')">出库核销</el-button>
      </div>
      <el-alert v-if="snNotice" type="warning" :title="snNotice" :closable="false" show-icon style="margin-bottom:8px"/>
      <biz-list :rows="serials" max-height="380" :empty-text="snNotice || snLoading ? '待核对' : '暂无序列号'">
        <el-table-column prop="sn" label="序列号" width="170"/>
        <el-table-column prop="code" label="编码" width="100"/>
        <el-table-column prop="name" label="名称" min-width="140"/>
        <el-table-column prop="warehouse" label="仓库" min-width="120"/>
        <el-table-column label="状态" width="90" align="center"><template #default="s"><el-tag :type="s.row.status==='在库'?'success':'info'" size="small">{{s.row.status}}</el-tag></template></el-table-column>
        <el-table-column prop="mdate_in" label="登记日期" width="110"/>
        <el-table-column prop="mdate_out" label="核销日期" width="110"/>
        <el-table-column prop="billnum_in" label="入库单" width="150"/>
        <el-table-column prop="billnum_out" label="出库单" width="150"/>
      </biz-list>
    </el-tab-pane>
  </el-tabs>
</div>`;

function mountBizCenter(bar, grid) {
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-biz-app" style="height:100%"></div>';
  let flowRequest = 0, glRequest = 0, pendingRequest = 0, batchRequest = 0, serialRequest = 0, tierRequest = 0, bomRequest = 0;
  const modeState = () => ({ value:'', expected:'', notice:'', saving:false, request:0 });
  const app = Vue.createApp({
    template: __VUE_BIZ_TPL,
    computed: {
      canManageFlow() { return !!ME?.is_admin; },
      canCost() { return !!ME?.is_admin || (ME?.perms?.stock !== false && ME?.perms?.['menu:stock'] !== false && ME?.perms?.['menu:bizcenter'] !== false); },
      canSerial() { return this.canCost && (!!ME?.is_admin || ME?.perms?.products !== false); },
      canBom() { return this.canCost && navGuard('bom_query',true); },
      bomShort() { return this.bomTree?.summary.filter(r=>r.short>0).length || 0; },
      canTier() { return ['bizcenter','products','sale'].every(key=>navGuard(key,true)); },
      tierReady() { return !!this.tierReview?.expected && this.tierReview.pid===this.tierPid && !this.tierLoading && !this.tierSaving; },
      snReady() { return !!this.snExpected && !this.snSaving && !this.snLoading && !!this.snList.trim(); },
      canCredit() { return !!ME?.is_admin || ME?.perms?.customers !== false; },
      canLedger() { return !!ME?.is_admin || ME?.perms?.bank !== false; },
      ledger() { return this.gl?.ledger; },
      vouchers() { return this.gl?.vouchers || []; },
      glReady() { return this.canLedger && !this.glSaving && !this.glLoading && !this.glError && this.gl?.period === this.glPeriod; },
      canClose() { return this.glReady && this.gl.status === '未结账'; },
      canReopen() { return this.glReady && this.gl.status === '已结账'; }
    },
    components: {
      // 各表独立翻页，仅切分渲染数据。库存估值、试算等仍展示服务端全量合计。
      BizList: {
        inheritAttrs: false,
        props: { rows: { type: Array, default: () => [] } },
        mixins: [jxcPagedList('rows')],
        template: `<el-table ref="listTable" :data="pageRows" highlight-current-row v-bind="$attrs" border size="small"><slot/></el-table>
          ${JXC_LIST_FOOT}`
      }
    },
    data() { return { tab: 'pending', pending: [], flowType: '销售单', flowLevels: [], flowOriginal:null, flowSaving:false,
      pendingLoading:true, pendingError:'', approving:false,
      modes: {cost:modeState(), credit:modeState()}, valuation: { rows: [] }, layers: [], credit: [], batchError:'',
      prods: [], batches: [], batchOnlyRemain: false, batchLoading:false,
      bomPid:null, bomQty:'1', bomTree:null, bomLoading:false, bomError:'', bomView:'summary',
      tierOptions:[], tierPid:null, tierQty:'1', tierPrice:'', tierReview:null, tierNotice:'', tierLoading:false, tierSaving:'',
      glPeriod: jxcUI.today().slice(0,7), gl: null, glSaving: '', glLoading: false, glError: '', glNotice: '',
      snPid: null, snWid:null, snWarehouses:[], snList:'', serials:[],
      snExpected:'', snNotice:'', snUnconfirmed:false, snLoading:false, snSaving:'' }; },
    methods: {
      tabChanged(name) {
        if (name==='gl') this.loadGl();
        if (name==='pending') this.loadPending();
        if (name==='tier' && !tierRequest) this.loadTiers(true);
        this.reviewStockTab(name);
      },
      reviewStockTab(name) {
        if (name==='cost' && this.canCost) this.loadMode('cost');
        if (name==='batch') this.loadBatches();
        if (name==='serial') this.loadSerials(true,true);
        if (name==='bom' && this.bomPid && (this.bomTree || this.bomLoading || this.bomError)) this.loadBom();
      },
      refreshTab() {
        if (this.tab==='cost') return this.loadMode('cost');
        if (this.tab==='batch') return this.loadBatches();
        if (this.tab==='bom') return this.loadBom();
        if (this.tab==='gl') return this.loadGl();
        if (this.tab==='serial') return this.loadSerials(true);
        if (this.tab==='tier') return this.loadTiers(true);
        return this.loadAll();
      },
      async loadPending() {
        const id = ++pendingRequest;
        this.pending = [];
        this.pendingError = '';
        this.pendingLoading = true;
        try {
          const rows = await api('/api/approvals/pending');
          if (id === pendingRequest) this.pending = rows;
        } catch (e) {
          if (id === pendingRequest) this.pendingError = '审批待办查询失败，请刷新重试';
        } finally {
          if (id === pendingRequest) this.pendingLoading = false;
        }
      },
      async loadAll() {
        const requests = [this.loadPending(), this.loadFlow()];
        if (this.canCredit) requests.push(this.loadMode('credit'));
        await Promise.all(requests);
      },
      async approve(row) {
        if (this.approving || this.glSaving || !this.pending.includes(row)) return;
        this.approving = true;
        try {
          const { id, btype, level } = row;
          const r = await api('/api/approve/' + encodeURIComponent(row.billnum), 'POST', { id, btype, level });
          ElementPlus.ElMessage.success('审批通过' + (r.audit ? '，单据已完成' : '，待下一级'));
        }
        catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { await this.loadPending(); this.approving = false; }
      },
      async loadFlow() {
        if (!this.canManageFlow || this.flowSaving) return;
        const id = ++flowRequest;
        this.flowOriginal = null;
        this.flowLevels = [];
        try {
          const levels = await api('/api/approval_flow/' + encodeURIComponent(this.flowType));
          if (id !== flowRequest) return;
          this.flowOriginal = levels;
          this.flowLevels = levels.map(row=>({...row}));
        } catch(e) {
          if (id === flowRequest) ElementPlus.ElMessage.error('审批流程读取失败：' + e.message);
        }
      },
      addLevel() { this.flowLevels.push({ level: this.flowLevels.length + 1, approver: '' }); },
      reindex() { this.flowLevels.forEach((l,i)=>l.level=i+1); },
      async saveFlow() {
        if (!this.flowOriginal || this.flowSaving) return;
        if (this.flowOriginal.length && !this.flowLevels.length && !confirm('确定关闭' + this.flowType + '的分级审批？')) return;
        this.reindex();
        const levels = this.flowLevels.map(l=>({level:l.level, approver:(l.approver||'').trim()}));
        this.flowSaving = true;
        try {
          await api('/api/approval_flow/' + encodeURIComponent(this.flowType), 'POST', { levels, expected:this.flowOriginal });
          this.flowOriginal = levels;
          this.flowLevels = levels.map(row=>({...row}));
          ElementPlus.ElMessage.success('流程已保存(' + levels.length + '级)');
        }
        catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { this.flowSaving = false; }
      },
      async loadMode(kind, notice='') {
        const state = this.modes[kind], cost = kind === 'cost';
        if (state.saving) return;
        const id = ++state.request;
        state.value = state.expected = '';
        state.notice = notice;
        if (cost) { this.valuation = {rows:[]}; this.layers = []; }
        else this.credit = [];
        try {
          // 计价方式、金额及成本层使用同一份库存快照。
          const [review, customers] = cost ? [await api('/api/cost/valuation?review=1')] :
            await Promise.all([api('/api/credit_mode?review=1'),api('/api/customers_credit')]);
          if (id !== state.request) return;
          const value = cost ? review.method : review.mode;
          if (!review.expected || !(cost ? ['moving','fifo'] : ['off','warn','block']).includes(value) ||
              !(cost ? Array.isArray(review.rows) && Array.isArray(review.layers) && review.total != null : Array.isArray(customers))) {
            throw new Error('返回数据不完整');
          }
          if (cost) { this.valuation = review; this.layers = review.layers; }
          else this.credit = customers;
          state.value = value;
          state.expected = review.expected;
        } catch (e) {
          if (id === state.request) state.notice = notice + '当前设置未确认，请刷新核对：' + e.message;
        }
      },
      async saveMode(kind, value) {
        const state = this.modes[kind], cost = kind === 'cost';
        if (!state.expected || state.saving || state.value === value) return;
        const expected = state.expected;
        state.saving = true;
        if (cost) { state.expected = ''; this.valuation = {rows:[]}; this.layers = []; }
        let notice = '';
        try {
          const body = cost ? {method:value} : {mode:value};
          const result = await api(cost ? '/api/cost_method' : '/api/credit_mode','POST',{...body,expected});
          if (result?.ok !== 1) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success(cost ? '计价方式已更新' : '信用模式已更新');
        } catch (e) {
          notice = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执'
            ? '保存结果未确认，请核对当前设置。' : e.message + '。';
        } finally {
          state.saving = false;
          await this.loadMode(kind, notice);
        }
      },
      selectTier(pid) {
        if (this.tierSaving || pid===this.tierPid) return;
        if ((this.tierPrice.trim() || this.tierQty!=='1') && !confirm('放弃当前产品未保存的阶梯价？')) return;
        this.tierPid = pid;
        this.tierQty = '1';
        this.tierPrice = '';
        this.loadTiers();
      },
      async loadTiers(refresh=false) {
        if (!this.canTier || this.tierSaving) return;
        const id = ++tierRequest, pid = this.tierPid;
        this.tierReview = null;
        this.tierLoading = true;
        this.tierNotice = '';
        try {
          if (refresh) {
            const products = await api('/api/products?for_bill=1');
            if (id!==tierRequest) return;
            this.tierOptions = Vue.markRaw(products.map(p=>({value:p.id,label:p.code+' '+p.name})));
          }
          if (!pid) return;
          const review = await api('/api/price_tiers?pid='+pid+'&review=1');
          if (id!==tierRequest || pid!==this.tierPid) return;
          if (review?.pid!==pid || !review.expected || !Array.isArray(review.rows) ||
              review.rows.some(row=>row.pid!==pid) ||
              !this.tierOptions.some(p=>p.value===pid && p.label===review.code+' '+review.name)) {
            throw new Error('产品或价目不一致，请刷新后核对');
          }
          this.tierReview = review;
        } catch(e) {
          if (id===tierRequest) this.tierNotice = '阶梯价未确认：' + e.message;
        } finally {
          if (id===tierRequest) this.tierLoading = false;
        }
      },
      async changeTier(row) {
        if (!this.tierReady) return;
        const review = this.tierReview;
        if (row && !review.rows.includes(row)) return;
        if (!row && (!this.tierQty.trim() || !this.tierPrice.trim())) return;
        const action = row ? '删除' : '保存';
        let submitted = false;
        this.tierSaving = row ? row.id : 'save';
        try {
          const qty = row ? row.min_qty : jxcUI.atLeast(this.tierQty,0.0000000001);
          const price = row ? row.price : jxcUI.atLeast(this.tierPrice,0);
          const matches = review.rows.filter(r=>r.min_qty===qty);
          if (row || matches.length || price===0) {
            const item = review.code+' '+review.name+'，起始数量 '+jxcUI.num(qty);
            const old = matches.map(r=>jxcUI.money(r.price)).join('、');
            const note = row ? '，删除单价 '+jxcUI.money(price)+' 元的记录' :
              (old ? '，原价 '+old+' 元，整档改为 ' : '，新增单价 ')+jxcUI.money(price)+' 元';
            await ElementPlus.ElMessageBox.confirm(item+note+'？', '确认'+action+'阶梯价', {
              type:'warning', confirmButtonText:'确认'+action, cancelButtonText:'取消'
            });
          }
          if (review!==this.tierReview || review.pid!==this.tierPid) return;
          submitted = true;
          const result = row ? await api('/api/price_tiers/'+row.id,'DELETE',null,review.expected) :
            await api('/api/price_tiers','POST',{pid:review.pid,min_qty:qty,price},review.expected);
          if (result?.ok!==1) throw new Error('未收到有效回执');
          if (!row) { this.tierQty = '1'; this.tierPrice = ''; }
          ElementPlus.ElMessage.success('阶梯价已'+action);
        } catch(e) {
          if (submitted) {
            this.tierReview = null;
            this.tierNotice = e.uncertain || e.message==='未收到有效回执' ?
              action+'结果未确认，请刷新并核对阶梯价。' : e.message;
          } else if (e instanceof Error) ElementPlus.ElMessage.error(e.message);
          return;
        } finally {
          this.tierSaving = '';
        }
        await this.loadTiers();
      },
      async loadBatches() {
        const id = ++batchRequest;
        this.batches = [];
        this.batchError = '';
        this.batchLoading = this.canCost;
        if (!this.canCost) return;
        try {
          const rows = await api('/api/batches?only_remain=' + (this.batchOnlyRemain?1:0));
          if (!Array.isArray(rows)) throw new Error('返回数据不完整');
          if (id === batchRequest) this.batches = rows;
        } catch (e) {
          if (id === batchRequest) this.batchError = '批次台账查询失败：' + e.message;
        } finally {
          if (id === batchRequest) this.batchLoading = false;
        }
      },
      clearBom() {
        ++bomRequest;
        this.bomTree=null;
        this.bomError='';
        this.bomLoading=false;
      },
      async loadBom() {
        if (!this.canBom) return;
        this.clearBom();
        const id=bomRequest;
        if (!this.bomPid) { this.bomError='请选择成品'; return; }
        try {
          const qty=jxcAmount.check(this.bomQty);
          if (qty<=0) throw new Error('计划数量必须大于零');
          this.bomLoading=true;
          const tree=await api('/api/bom_tree/'+this.bomPid+'?qty='+encodeURIComponent(qty)+'&depth=32');
          if (id!==bomRequest) return;
          if (tree.qty!==qty || !Array.isArray(tree.summary) || !Array.isArray(tree.details)) throw new Error('未能核对齐套结果，请重新查询');
          if (tree.summary.some(r=>!Number.isFinite(r.active_stock))) throw new Error('在用仓库存不完整，请核对服务版本并重新查询');
          this.bomView='summary';
          this.bomTree=Vue.markRaw(tree);
        } catch(e) {
          if (id===bomRequest) this.bomError=e.message;
        } finally {
          if (id===bomRequest) this.bomLoading=false;
        }
      },
      async loadGl() {
        if (!this.canLedger || this.glSaving) return;
        const id = ++glRequest, period = this.glPeriod;
        this.gl = null;
        this.glError = '';
        this.glNotice = '';
        this.glLoading = true;
        try {
          const review = await api('/api/periods/' + encodeURIComponent(period));
          if (id !== glRequest || period !== this.glPeriod) return;
          if (review?.period !== period || !review.expected || !review.ledger || !Array.isArray(review.vouchers)) {
            throw new Error('期间数据不完整，请重新查询');
          }
          this.gl = review;
          if (review.status === '未结账' && review.vouchers.length) {
            this.glError = '未结账期间已有凭证，已暂停结账。请核对原凭证。';
          }
        } catch (e) {
          if (id === glRequest && period === this.glPeriod) {
            const reason = e instanceof TypeError ? '连接中断，请重新查询' : e.message;
            this.glError = period + ' 月结查询失败：' + reason;
          }
        } finally {
          if (id === glRequest) this.glLoading = false;
        }
      },
      async changeGl(reopen) {
        if (reopen ? !this.canReopen : !this.canClose) return;
        const {period, expected, vouchers} = this.gl;
        const action = reopen ? '反结账' : '期末结账';
        const note = reopen ? '将撤销本期 ' + vouchers.length + ' 张凭证，解锁本期单据。'
                            : '将按已入账业务生成凭证，锁定本期单据。';
        this.glSaving = reopen ? 'reopen' : 'close';
        this.glNotice = '';
        let submitted = false, notice = '';
        try {
          await ElementPlus.ElMessageBox.confirm(period + ' ' + note, '确认' + action, {
            type: 'warning', confirmButtonText: '确认' + action, cancelButtonText: '取消'
          });
          if (period !== this.glPeriod || expected !== this.gl?.expected) return;
          submitted = true;
          const r = await api((reopen ? '/api/period_reopen/' : '/api/month_close/') + period, 'POST', {expected});
          if (r?.ok !== 1) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success(period + (reopen ? ' 已反结账' : ' 已结账，生成凭证 ' + r.vouchers + ' 张'));
        } catch (e) {
          if (submitted) {
            const reason = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执'
              ? '未收到有效回执，请核对最新期间状态' : e.message;
            notice = period + ' ' + action + '：' + reason;
          }
        } finally {
          this.glSaving = '';
          if (submitted) {
            if (this.tab === 'pending') this.loadPending();
            await this.loadGl();
            if (period === this.glPeriod) this.glNotice = notice;
          }
        }
      },
      async loadSerials(refresh=false,returning=false) {
        if (!this.canSerial || this.snSaving) return;
        const id = ++serialRequest, prior = this.snExpected;
        const draft = returning && !!this.snList.trim();
        this.snLoading = true;
        this.snExpected = this.snNotice = '';
        this.serials = [];
        try {
          if (refresh) {
            const [products, warehouses] = await Promise.all([api('/api/products?for_bill=1'),api('/api/warehouses')]);
            if (id !== serialRequest) return;
            this.setProducts(products);
            this.snWarehouses = warehouses.filter(w=>!w.stop);
            if (this.snWid && !this.snWarehouses.some(w=>w.id===this.snWid) ||
                this.snPid && !this.prods.some(p=>p.value===this.snPid)) {
              throw new Error('产品或仓库不可用，请重新选择');
            }
          }
          const params = new URLSearchParams();
          if (this.snPid) params.set('pid',this.snPid);
          if (this.snWid) params.set('wid',this.snWid);
          const review = this.snPid && this.snWid;
          if (review) params.set('review','1');
          const result = await api('/api/serials?' + params);
          if (id !== serialRequest) return;
          const rows = review ? result.rows : result;
          if (!Array.isArray(rows) || (review && !result.expected)) throw new Error('返回数据不完整');
          this.serials = rows;
          // 自动回查不能把旧草稿绑定到新商品、仓库、账号或账套，也不能代替人工确认丢失的回执。
          if (draft && this.snList.trim() && (this.snUnconfirmed || prior!==result.expected)) {
            this.snNotice = this.snUnconfirmed ? '处理结果未确认，请刷新并核对序列号台账。' :
              '草稿已保留，请刷新后核对产品、仓库和序列号。';
            return;
          }
          this.snUnconfirmed = false;
          this.snExpected = review ? result.expected : '';
        } catch(e) {
          if (id === serialRequest) this.snNotice = '序列号查询失败：' + e.message;
        } finally {
          if (id === serialRequest) this.snLoading = false;
        }
      },
      parseSns() { return this.snList.split(/[,，\s]+/).map(x=>x.trim()).filter(Boolean); },
      async saveSerials(action) {
        if (!this.snReady) return;
        const sns = this.parseSns();
        if (!sns.length || new Set(sns).size !== sns.length) return ElementPlus.ElMessage.warning('序列号不能为空或重复');
        const data = {pid:this.snPid, wid:this.snWid, sns, expected:this.snExpected};
        this.snSaving = action;
        this.serials = [];
        this.snExpected = this.snNotice = '';
        try {
          const result = await api('/api/serials/'+action,'POST',data);
          if (result?.ok !== sns.length) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success((action==='in' ? '已登记 ' : '已核销 ') + sns.length + ' 个序列号');
          this.snList = '';
        } catch(e) {
          this.snUnconfirmed = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执';
          this.snNotice = this.snUnconfirmed
            ? '处理结果未确认，请刷新并核对序列号台账。' : e.message + '，请刷新后核对。';
          return;
        } finally {
          this.snSaving = '';
        }
        await this.loadSerials();
      },
      setProducts(products) {
        this.prods = Vue.markRaw(products.map(p => Object.freeze({ value:p.id, label:p.code+' '+p.name })));
      },
      async editCredit(row) {
        try {
          const { value } = await ElementPlus.ElMessageBox.prompt('设置 [' + row.name + '] 信用额度 (0=不限)', '信用额度', { inputValue: String(row.credit_limit||0) });
          await api('/api/customer_credit/' + row.id, 'POST', { credit_limit: jxcAmount.check(value) });
          ElementPlus.ElMessage.success('已保存'); this.loadMode('credit');
        } catch(e) { if (e instanceof Error) ElementPlus.ElMessage.error(e.message); }
      }
    },
    async mounted() {
      if (ME?.is_admin || ME?.perms?.products !== false) {
        const products = await api('/api/products?for_bill=1').catch(()=>[]);
        if (!serialRequest) this.setProducts(products);
      }
      await this.loadAll();
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-biz-app');
  if (window.frameElement) document.addEventListener('jxc-pane-show',()=>vm.reviewStockTab(vm.tab));
  window.__BIZ_VM = vm;
  status('业务增强中心 (审批/成本/信用)');
}
async function bizCenterPage(bar, grid) { return mountBizCenter(bar, grid); }
