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
