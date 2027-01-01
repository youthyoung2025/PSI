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
