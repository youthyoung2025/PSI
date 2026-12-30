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
  const monthStart = new Date().toISOString().slice(0, 8) + '01';
  const today = new Date().toISOString().slice(0, 10);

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
      h += '<tr style="background:#f4f6f9;font-weight:bold"><td style="text-align:right" colspan="' + cfg.cols.length + '">合计:</td></tr>';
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
