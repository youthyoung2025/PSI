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
  const today = new Date().toISOString().slice(0, 10);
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
