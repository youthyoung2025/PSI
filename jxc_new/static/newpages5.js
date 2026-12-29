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
  const today = new Date().toISOString().slice(0, 10);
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
