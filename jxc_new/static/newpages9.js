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
