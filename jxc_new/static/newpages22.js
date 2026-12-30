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

let MQ_CUR = null;

async function miscqPage(bname, bar, grid) {
  const cfg = MISCQ_CFG[bname];
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = new Date().toISOString().slice(0, 10);
  const monthStart = new Date().toISOString().slice(0, 8) + '01';
  const whOpts = '<option value="0">全部</option>' + WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  MQ_CUR = null;

  bar.innerHTML = '<b style="color:#2b528c">' + cfg.title + '</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" id="mq_del">删除</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  // 事件绑定(避免内联引号转义问题)
  bar.querySelector('[data-act="add"]').onclick = function(){ nav(cfg.addPage); };
  financeExport(bar,'miscq',()=>({btype:bname, ...filters()}),cfg.title);

  let filterHtml = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">';
  if (cfg.masterFilter === 'transfer') {
    filterHtml += '<label>调出仓库</label><select id="mq_wf">' + whOpts + '</select><label>调入仓库</label><select id="mq_wt">' + whOpts + '</select>';
  } else {
    filterHtml += '<label>仓库</label><select id="mq_w">' + whOpts + '</select>';
  }
  filterHtml += '<select id="mq_days"><option value="30">最近30天</option><option value="all">全部</option><option value="month">本月</option></select>' +
    '<label>日期</label><input id="mq_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="mq_d2" type="date" value="' + today + '" style="width:118px">' +
    '<label>审核</label><select id="mq_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="mq_go">查询(Q)</button></div>';

  grid.innerHTML = filterHtml + '<div id="mq_master"></div>' +
    '<div style="border-top:2px solid #3a6ea5;margin-top:8px;padding-top:6px"><b style="color:#2b528c" id="mq_dethead">明细 (点击上方单据行)</b><div id="mq_detail"></div></div>';

  $('mq_go').onclick = loadMQ;
  ['mq_d1','mq_d2','mq_audit'].forEach(function(id2){ $(id2).onchange = loadMQ; });
  if ($('mq_wf')) { $('mq_wf').onchange = loadMQ; $('mq_wt').onchange = loadMQ; }
  if ($('mq_w')) $('mq_w').onchange = loadMQ;
  $('mq_days').onchange = function(){ const v=$('mq_days').value; const d=new Date(); const iso=function(x){return x.toISOString().slice(0,10);};
    if (v==='all'){ $('mq_d1').value=''; $('mq_d2').value=''; } else if (v==='month'){ $('mq_d1').value=monthStart; $('mq_d2').value=iso(d); } else { $('mq_d1').value=iso(new Date(d.getTime()-30*86400000)); $('mq_d2').value=iso(d); } loadMQ(); };
  $('mq_del').onclick = function() {
    if (!MQ_CUR) { alert('请先点击选择一张单据'); return; }
    if (MQ_CUR.period_closed) return;
    if (!confirm('确定删除单据 ' + MQ_CUR.num + ' ? 库存将自动回冲')) return;
    const num = MQ_CUR.num;
    const path = ['报损','报溢'].includes(bname) ? '/api/misc/' + cfg.addPage + '/' : '/api/miscq/';
    api(path + num, 'DELETE').then(function(){
      entryForms.documentChanged(path,num,'delete');
      MQ_CUR=null; loadMQ(); $('mq_detail').innerHTML=''; status('已删除');
    }).catch(function(e){ alert(e.message); });
  };

  grid.refreshQuery = loadMQ;
  let revision = 0, detailRevision = 0;
  const canWrite = navGuard(cfg.addPage,true);
  const controls = entryForms.listActions(bar,canWrite && ['调拨','盘点'].includes(bname) ? '/api/miscq/' : null);
  if (!canWrite) {
    bar.querySelector('[data-act="add"]').remove();
    $('mq_del').remove();
  }
  await loadMQ();

  function filters() {
    const fields = {d1:$('mq_d1').value, d2:$('mq_d2').value, audit:$('mq_audit').value};
    if (cfg.masterFilter === 'transfer') return {...fields, wfrom:$('mq_wf').value, wto:$('mq_wt').value};
    return {...fields, wid:$('mq_w').value};
  }
  async function loadMQ() {
    const id = ++revision, body = $('mq_master');
    ++detailRevision;
    controls.select(null);
    body.replaceChildren();
    $('mq_dethead').textContent='明细';
    $('mq_detail').replaceChildren();
    let rows;
    try { rows = await api('/api/miscq?' + new URLSearchParams({bname,...filters()})); }
    catch (e) {
      if (id === revision && body.isConnected) ElementPlus.ElMessage.error(e.message);
      return;
    }
    if (id !== revision || !body.isConnected) return;
    MQ_CUR = rows.find(r=>r.num===MQ_CUR?.num) || null;
    controls.select(MQ_CUR);
    let h = '<table><tr>' + cfg.cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tot = jxcAmount.sumText(rows.map(r => r.total));
    rows.forEach(function(r, i) {
      const sel = (MQ_CUR && MQ_CUR.num === r.num) ? ' style="background:#dceafa"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cfg.cols.map(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'total') v = jxcUI.money(v);
        if (c2[0] === 'audit') { const st = v || '待审核'; return '<td style="color:' + (st === '已审核' ? '#27863f' : '#e67e22') + '">' + esc(st) + (r.period_closed?' · 已结账':'') + '</td>'; }
        const right = ['total'].indexOf(c2[0]) >= 0;
        return '<td' + (right ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    h += '<tr style="background:#f4f6f9;font-weight:bold"><td colspan="' + (cfg.cols.length - 2) + '" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(tot) + '</td><td></td><td></td><td></td></tr>';
    $('mq_master').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无单据</div>');
    $('mq_master').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        MQ_CUR = rows[parseInt(tr.dataset.i)];
        controls.select(MQ_CUR);
        $('mq_master').querySelectorAll('tr[data-i]').forEach(function(x){ x.style.background=''; });
        tr.style.background = '#dceafa';
        loadDetail(MQ_CUR.num);
      };
    });
    status(cfg.title + ': ' + rows.length + ' 张单据');
    if (MQ_CUR) await loadDetail(MQ_CUR.num);
  }

  async function loadDetail(num) {
    const id = ++detailRevision, body = $('mq_detail');
    $('mq_dethead').textContent='明细: ' + num;
    body.replaceChildren();
    let d;
    try { d = await api('/api/miscq/' + encodeURIComponent(num)); }
    catch (e) {
      if (id === detailRevision && body.isConnected) {
        controls.select(null);
        ElementPlus.ElMessage.error(e.message);
      }
      return;
    }
    if (id !== detailRevision || MQ_CUR?.num!==num || !body.isConnected) return;
    const head = d.head, items = d.items || [];
    Object.assign(MQ_CUR,{audit:head.audit,period_closed:head.period_closed});
    controls.select(MQ_CUR);
    $('mq_dethead').textContent = '明细: ' + num + ' (' + items.length + ' 项)' + (head.period_closed?' · 已结账':'');
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th></tr>';
    const ta = jxcAmount.sumText(items.map(it => it.total));
    items.forEach(function(it) {
      h += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + esc(it.unit || '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(it.qty) + '</td><td style="text-align:right">' + jxcUI.num(it.price) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(it.total) + '</td><td>' + esc(it.memo || '') + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:4px;font-weight:bold">合计: ' + jxcUI.money(ta) + '</div>';
    $('mq_detail').innerHTML = h;
  }
}
