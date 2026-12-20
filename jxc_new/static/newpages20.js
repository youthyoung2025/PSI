/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次5: 财务页易特化(日期筛选/期间参数) 覆盖旧版 ================= */

async function _legacy_financeFlowPage_unused(kind, bar, grid) {
  const info = FLOW_CFG[kind];
  const src = kind === 'supplier' ? 'suppliers' : 'customers';
  const rows0 = await api('/api/' + src);
  const opts = rows0.map(function(s){ return '<option value="' + esc(s.name) + '">' + esc(s.name) + '</option>'; }).join('');
  const monthStart = new Date().toISOString().slice(0, 8) + '01';
  const today = new Date().toISOString().slice(0, 10);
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
  const monthStart = new Date().toISOString().slice(0, 8) + '01';
  const today = new Date().toISOString().slice(0, 10);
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
