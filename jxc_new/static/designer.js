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
