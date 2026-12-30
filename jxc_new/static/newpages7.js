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
  const plan = key==='q_plan';
  if (plan) {
    bar.innerHTML = `<b>${cfg.title}</b>
      <input id="bq_kw" placeholder="计划号、成品、仓库、制单人" style="width:220px">
      ${entryForms.button('bq_refresh','刷新','Refresh')}
      ${navGuard('r2_matplan',true) && navGuard('export_all',true) ? entryForms.button('bq_export','导出全部计划报表','Download') : ''}`;
    $('bq_refresh').onclick=loadBQ;
    if ($('bq_export')) financeExport($('bq_export'),'matplan',()=>({}),'材料领用计划报表');
    grid.onDocumentChange=path=>{ if (path==='/api/matplan/') loadBQ(); };
  } else bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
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
    let rows;
    if (plan) {
      const current=grid.planRequest={};
      grid.textContent='正在查询…';
      status('');
      try {
        rows=await api(cfg.api+'?review=1&kw='+encodeURIComponent(kw));
      } catch(e) {
        if (search.isConnected && current===grid.planRequest) grid.textContent=e.message;
        return;
      }
      if (!search.isConnected || current!==grid.planRequest) return;
      if (kw) rows=rows.filter(r=>cfg.cols.some(([field])=>String(r[field]??'').includes(kw)));
    } else {
      const url = cfg.api + (cfg.api.indexOf('?') >= 0 ? '&' : '?') + 'kw=' + encodeURIComponent(kw);
      rows = await api(url);
      if (kw) rows = rows.filter(r=>JSON.stringify(r).includes(kw));
    }
    if (cfg.ptype) rows = rows.filter(function(r){ return r.ptype === cfg.ptype; });
    let h = '<table><tr><th>操作</th>' + cfg.cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    rows.forEach(function(r) {
      const num = r.num || '';
      h += '<tr><td>' +
        (cfg.detail ? '<button class="btn" style="padding:2px 8px;font-size:12px" data-view="' + esc(num) + '">查看</button> ' : '') +
        (plan ? planDeleteButton(r) : cfg.del && !trade ? '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(num) + '">删</button>' : '') +
        '</td>';
      cfg.cols.forEach(function(c2) { h += '<td>' + esc(jxcUI.cell(r[c2[0]])) + '</td>'; });
      h += '</tr>';
    });
    grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">无单据</div>');
    status(cfg.title + ': ' + rows.length + ' 张');
    grid.querySelectorAll('button[data-view]').forEach(function(b) {
      b.onclick = async function() {
        if (plan) return showMaterialPlan(b, loadBQ);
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
    if (plan) return bindPlanDeletes(grid,rows,loadBQ);
    grid.querySelectorAll('button[data-del]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除单据 ' + b.dataset.del + ' ?\n相关库存/账务将自动回冲!')) return;
        api(cfg.delApi + b.dataset.del, 'DELETE').then(function(){ loadBQ(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}
