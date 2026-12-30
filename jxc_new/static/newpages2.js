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
  const today = new Date().toISOString().slice(0, 10);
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
