/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 财务往来账务 易特化(单据流水主从, 覆盖financeFlowPage) ================= */

function financeExport(bar, table, filters, filename, ready = () => true) {
  const button = bar.matches('button') ? bar : bar.querySelector('[data-act="exp"]');
  button.hidden = !navGuard('export_all',true) || (table==='bankflow' && !navGuard('bank_flow',true));
  let downloading = false;
  const sync = () => { button.disabled = downloading || !ready(); };
  sync();
  button.onclick = async () => {
    if (button.disabled || !ready()) return;
    downloading = true;
    sync();
    try {
      const params = new URLSearchParams(filters());
      const res = await fetch('/api/export/' + table + '?' + params, {headers:{Authorization:'Bearer '+TOKEN}});
      if (!res.ok) {
        if (res.status===401) showLogin();
        const data = await res.json().catch(()=>({}));
        throw new Error(data.detail || '导出失败');
      }
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = filename + '.xlsx';
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    } catch (e) { ElementPlus.ElMessage.error(e.message); }
    finally { downloading = false; sync(); }
  };
  return sync;
}

function financeDates(prefix, load) {
  const preset = $(prefix+'_days'), start = $(prefix+'_d1'), end = $(prefix+'_d2');
  preset.onchange = () => {
    if (!preset.value) return;
    end.value = jxcUI.today();
    start.value = preset.value==='all' ? '' : preset.value==='month' ? end.value.slice(0,8)+'01' : jxcUI.today(-29);
    return load();
  };
  start.onchange = end.onchange = () => { preset.value=''; return load(); };
}

async function financeFlowPage(kind, bar, grid) {
  const isSup = kind === 'supplier';
  const src = isSup ? 'suppliers' : 'customers';
  const label = isSup ? '供应商' : '客户';
  const partners = await api('/api/' + src + '?for_query=1');
  const today = jxcUI.today();
  const opts = partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  let selected = null, revision = 0, detailRevision = 0;

  bar.innerHTML = '<b style="color:#2b528c">' + label + '往来账务</b>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  financeExport(bar,kind+'_flow',()=>({partner:$('ff_partner').value,d1:$('ff_d1').value,d2:$('ff_d2').value}),label+'往来账务');
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML =
    '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="ff_partner" style="width:160px"><option value="">全部</option>' + opts + '</select>' +
    '<select id="ff_days"><option value="30">最近30天</option><option value="all">全部</option><option value="month">本月</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="ff_d1" type="date" style="width:118px"> 至 <input id="ff_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="ff_go">查询(Q)</button>' +
    '<label><input type="checkbox" id="ff_filter"> 筛选</label></div>' +
    '<div id="ff_master"></div>' +
    '<div style="border-top:2px solid #3a6ea5;margin-top:8px;padding-top:6px"><b style="color:#2b528c" id="ff_dethead">明细 (点击上方单据行)</b><div id="ff_detail"></div></div>';

  $('ff_go').onclick = loadFF;
  $('ff_partner').onchange = loadFF;
  financeDates('ff', loadFF);
  $('ff_d1').value = jxcUI.today(-29);

  await loadFF();

  async function loadFF() {
    const id = ++revision, master = $('ff_master');
    ++detailRevision;
    master.replaceChildren();
    $('ff_detail').replaceChildren();
    $('ff_dethead').textContent = '明细 (点击上方单据行)';
    const qs = '?kind=' + kind + '&partner=' + encodeURIComponent($('ff_partner').value || '') +
      '&d1=' + ($('ff_d1').value || '') + '&d2=' + ($('ff_d2').value || '');
    let rows;
    try { rows = await api('/api/finance/bills' + qs); }
    catch (e) {
      if (id === revision && master.isConnected) {
        selected = null;
        master.textContent = e.message;
        status(label + '往来账务: 查询失败');
      }
      return;
    }
    if (id !== revision || !master.isConnected) return;
    selected = rows.find(r=>r.num===selected?.num) || null;
    const cols = [['num','单据编号'],['custom_num','自定义单号'],['partner',label],['btype','类型'],['warehouse','仓库'],
      ['mdate','日期'],['bank','银行'],['total',isSup?'应付金额':'应收金额'],['paid',isSup?'实付':'实收'],['discount','优惠'],['owe','欠款变动'],
      ['keyman','经手人'],['auditor','审核人'],['operator','制单人'],['memo','备注']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tT = jxcAmount.sumText(rows.map(r => r.total));
    const tP = jxcAmount.sumText(rows.map(r => r.paid));
    const tD = jxcAmount.sumText(rows.map(r => r.discount));
    const tO = jxcAmount.sumText(rows.map(r => r.owe));
    rows.forEach(function(r, i) {
      const sel = selected === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cols.map(function(c2) {
        let v = r[c2[0]];
        if (['total','paid','discount','owe'].indexOf(c2[0]) >= 0) v = jxcUI.money(v);
        const right = ['total','paid','discount','owe'].indexOf(c2[0]) >= 0;
        return '<td' + (right ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="7" style="text-align:right">合计:</td>' +
      '<td style="text-align:right">' + jxcUI.money(tT) + '</td><td style="text-align:right">' + jxcUI.money(tP) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(tD) + '</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(tO) + '</td>' +
      '<td colspan="4"></td></tr></tfoot>';
    master.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无单据</div>');
    master.querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() {
        selected = rows[parseInt(tr.dataset.i)];
        loadDetail(selected.num);
      };
    });
    status(label + '往来账务 ' + rows.length + ' 张单据 | ' + (isSup?'应付 ':'应收 ') + jxcUI.money(tT) + ' | 欠款变动 ' + jxcUI.money(tO));
    if (selected) await loadDetail(selected.num);
  }

  async function loadDetail(num) {
    const id = ++detailRevision, detail = $('ff_detail');
    $('ff_dethead').textContent = '明细: ' + num;
    detail.replaceChildren();
    let d;
    try { d = await api('/api/finance/bill/' + encodeURIComponent(num)); }
    catch (e) {
      if (id === detailRevision && detail.isConnected) detail.textContent = e.message;
      return;
    }
    if (id !== detailRevision || !detail.isConnected) return;
    const items = d.items || [];
    $('ff_dethead').textContent = '明细: ' + num + ' (' + items.length + ' 项)';
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>数量</th><th>单价</th><th>金额</th><th>备注</th></tr>';
    const ta = jxcAmount.sumText(items.map(it => it.total));
    items.forEach(function(it) {
      h += '<tr><td>' + esc(it.pcode) + '</td><td>' + esc(it.pname) + '</td><td>' + esc(it.unit||'') + '</td><td>' + esc(it.spec||'') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(it.qty) + '</td><td style="text-align:right">' + jxcUI.num(it.price) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(it.total) + '</td><td>' + esc(it.memo||'') + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:4px;font-weight:bold">合计: ' + jxcUI.money(ta) + '</div>';
    detail.innerHTML = h;
  }
}


/* ================= 应付/应收 汇总 易特化(覆盖financeSummaryPage) ================= */
async function financeSummaryPage(kind, title, bar, grid) {
  const isSup = kind === 'supplier';
  const label = isSup ? '供应商' : '客户';
  const today = jxcUI.today();
  bar.innerHTML = '<b style="color:#2b528c">' + title + '</b>' +
    ' <button class="btn" data-act="det">查看明细</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  const detailPage = isSup ? 's_flow' : 'c_flow';
  bar.querySelector('[data-act="det"]').hidden = !navGuard(detailPage,true);
  bar.querySelector('[data-act="det"]').onclick = function(){ nav(detailPage); };
  financeExport(bar,kind+'_summary',()=>({partner:$('fs_partner').value,d1:$('fs_d1').value,d2:$('fs_d2').value}),title);
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>' + label + '</label><select id="fs_partner" style="width:150px"><option value="">全部</option></select>' +
    '<label>日期</label><input id="fs_d1" type="date" style="width:118px"> 至 <input id="fs_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="fs_go">查询(Q)</button></div><div id="fs_body"></div>';

  const partners = await api('/api/' + (isSup ? 'suppliers' : 'customers') + '?for_query=1');
  $('fs_partner').innerHTML = '<option value="">全部</option>' + partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  $('fs_go').onclick = loadFS;
  $('fs_partner').onchange = loadFS;
  ['fs_d1','fs_d2'].forEach(function(id2){ $(id2).onchange = loadFS; });
  await loadFS();

  async function loadFS() {
    let rows = await api('/api/finance/summary2?kind=' + kind + '&d1=' + ($('fs_d1').value||'') + '&d2=' + ($('fs_d2').value||''));
    const pf = $('fs_partner').value;
    if (pf) rows = rows.filter(function(r){ return r.partner === pf; });
    const cols = [['partner',label],['payable',isSup?'应付金额':'应收金额'],['paid',isSup?'实付金额':'实收金额'],['discount','优惠金额'],['owed','期末欠款'],['invoiced','已开票金额'],['uninvoiced','未开票金额'],['prev_owed','期初欠款']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const s = cols.slice(1).map(([key]) => jxcAmount.sumText(rows.map(r => r[key])));
    rows.forEach(function(r) {
      h += '<tr>';
      cols.forEach(function(c2, ci) {
        let v = r[c2[0]];
        if (ci > 0) v = jxcUI.money(v);
        h += '<td' + (ci > 0 ? ' style="text-align:right"' + (c2[0]==='owed' ? ';color:#c0392b' : '') : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td style="text-align:right">合计:</td>' +
      s.map(function(x){ return '<td style="text-align:right">' + jxcUI.money(x) + '</td>'; }).join('') + '</tr></tfoot>';
    $('fs_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无数据</div>');
    status(title + ' ' + rows.length + ' 个' + label + ' | ' + (isSup?'应付':'应收') + '合计 ' + jxcUI.money(s[0]) + ' | 期末欠款 ' + jxcUI.money(s[3]));
  }
}


/* ================= 对账单(打印式报表) ================= */
async function statementPage(kind, bar, grid) {
  const isSup = kind === 'supplier';
  const label = isSup ? '供应商' : '客户';
  const partners = await api('/api/' + (isSup ? 'suppliers' : 'customers') + '?for_query=1');
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  bar.innerHTML = '<b style="color:#2b528c">' + label + '对账单</b>' +
    ' <button class="btn" data-act="print">打印</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';
  bar.querySelector('[data-act="print"]').onclick = function(){ window.print(); };
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>' + label + '</label><select id="st_partner" style="width:170px"><option value="">(请选择)</option>' +
    partners.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('') + '</select>' +
    '<label>日期</label><input id="st_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="st_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="st_go">生成对账单</button></div><div id="st_body" style="padding:6px"></div>';

  $('st_go').onclick = gen;
  $('st_partner').onchange = gen;

  async function gen() {
    const partner = $('st_partner').value;
    if (!partner) { $('st_body').innerHTML = '<div style="padding:20px;color:#888">请选择' + label + '后生成对账单</div>'; return; }
    const d = await api('/api/finance/statement?kind=' + kind + '&partner=' + encodeURIComponent(partner) + '&d1=' + $('st_d1').value + '&d2=' + $('st_d2').value);
    const s = d.summary;
    let h = '<div style="background:#fff;padding:16px;border:1px solid #dde3ea">';
    h += '<div style="text-align:center;font-size:20px;font-weight:bold">' + esc(d.company || '公司名称') + '</div>';
    h += '<div style="text-align:center;font-size:16px;margin:4px 0 10px">' + label + '对账单</div>';
    h += '<div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:6px"><span>' + label + ': ' + esc(partner) + '</span><span>对账期间: ' + esc(d.d1 || '起始') + ' 至 ' + esc(d.d2) + '</span></div>';
    h += '<table><tr><th>No.</th><th>单据编号</th><th>单据日期</th><th>产品编号</th><th>产品名称</th><th>单位</th><th>规格</th><th>数量</th><th>单价</th><th>金额</th></tr>';
    d.rows.forEach(function(r, i) {
      h += '<tr><td style="text-align:center">' + (i+1) + '</td><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.pcode) + '</td><td>' + esc(r.pname) + '</td>' +
        '<td>' + esc(r.unit || '') + '</td><td>' + esc(r.spec || '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.price) + '</td><td style="text-align:right">' + jxcUI.money(r.total) + '</td></tr>';
    });
    h += '</table>';
    h += '<div style="margin-top:10px;font-size:13px;display:grid;grid-template-columns:repeat(3,1fr);gap:6px">' +
      '<div>本期' + (isSup?'应付':'应收') + ' <b>' + jxcUI.money(s.payable) + '</b></div>' +
      '<div>优惠: <b>' + jxcUI.money(s.discount) + '</b></div>' +
      '<div>本期' + (isSup?'实付':'实收') + ' <b>' + jxcUI.money(s.paid) + '</b></div>' +
      '<div>上期欠款: <b>' + jxcUI.money(s.prev_owed) + '</b></div>' +
      '<div>本期欠款: <b>' + jxcUI.money(s.cur_owed) + '</b></div>' +
      '<div>总欠款: <b style="color:#c0392b">' + jxcUI.money(s.total_owed) + '</b></div></div>';
    h += '</div>';
    $('st_body').innerHTML = h;
    status(label + '对账单已生成: ' + d.rows.length + ' 行 | 总欠款 ' + jxcUI.money(s.total_owed));
  }
}


/* ================= 收入/支出管理 易特化(覆盖iePage) ================= */
async function iePage(ietype, bar, grid) {
  const itype = (ietype === 'income' || ietype === '收入') ? '收入' : '支出';
  const label = itype;
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  const accounts = await api('/api/bank/accounts');
  const acctOpts = accounts.filter(a=>!a.stop).map(function(a){ return '<option value="' + esc(a.name) + '">' + esc(a.name) + '</option>'; }).join('');
  const dict = await api('/api/dict/' + (itype === '收入' ? 'income_name' : 'expense_name')).catch(function(){ return []; });

  bar.innerHTML = '<b style="color:#2b528c">' + label + '管理</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" data-act="del">删除</button>' +
    ' <button class="btn" data-act="names">' + label + '名称维护</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';

  const catOpts = (dict || []).map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="ie_cat" style="width:140px"><option value="">全部</option>' + catOpts + '</select>' +
    '<select id="ie_days"><option value="month">本月</option><option value="30">最近30天</option><option value="all">全部</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="ie_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="ie_d2" type="date" value="' + today + '" style="width:118px">' +
    '<label>审核</label><select id="ie_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="ie_go">查询(Q)</button></div>' +
    '<div id="ie_body"></div>';

  let SEL = null, revision = 0;
  const controls = entryForms.listActions(bar,'/api/income_expense/');
  grid.refreshQuery = load;
  $('ie_go').onclick = load;
  $('ie_cat').onchange = $('ie_audit').onchange = load;
  financeDates('ie', load);
  bar.querySelector('[data-act="add"]').onclick = function() {
    dlgOpen('<h3>新增' + label + '</h3><div class="frm">' +
      '<label>' + label + '名称</label><input id="ie_n_cat" list="ie_dl_cat" value="' + esc((dict[0]||{}).name || '') + '"><datalist id="ie_dl_cat">' + catOpts + '</datalist>' +
      '<label>' + label + '账户</label><select id="ie_n_acct">' + acctOpts + '</select>' +
      '<label>日期</label><input id="ie_n_date" type="date" value="' + today + '">' +
      '<label>金额</label><input id="ie_n_amt" type="number" step="any" value="0">' +
      '<label>经手人</label><input id="ie_n_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
      '<label>备注</label><input id="ie_n_memo"></div>' +
      '<div class="dlgbtns entry-actions"><button class="el-button" onclick="dlgClose()">取消</button>'+entryForms.button('ie_n_ok','保存','Check',true)+'</div>');
    $('ie_n_ok').onclick = async function() {
      if (this.disabled) return;
      this.disabled = true;
      try {
        const r = await entryForms.postFunds('/api/income_expense', { ietype: itype, category: $('ie_n_cat').value, account: $('ie_n_acct').value,
          mdate: $('ie_n_date').value, amount: pageDecimal('ie_n_amt'), keyman: $('ie_n_keyman').value, memo: $('ie_n_memo').value, way: '' });
        if (!this.isConnected) return;
        dlgClose();
        SEL = r;
        entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
        await load();
      } catch(e) {
        if (!e.uncertain) this.disabled = false;
        else this.querySelector('span').textContent = '待核对';
        alert(e.message);
      }
    };
  };
  bar.querySelector('[data-act="del"]').onclick = function() {
    if (!SEL) { alert('请先点击选择一行'); return; }
    if (SEL.period_closed) return;
    if (!confirm('删除单据 ' + SEL.num + ' ? 账户余额将回冲')) return;
    api('/api/income_expense/' + SEL.num, 'DELETE').then(function(){ SEL = null; load(); }).catch(function(e){ alert(e.message); });
  };
  bar.querySelector('[data-act="names"]').onclick = function() {
    const key = itype === '收入' ? 'income_name' : 'expense_name';
    dlgOpen('<h3>' + label + '名称维护</h3><div style="display:flex;gap:6px;margin-bottom:8px"><input id="dn_name" placeholder="名称"><button class="btn green" id="dn_add">新增</button></div><div id="dn_list"></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>');
    const loadN = function() { api('/api/dict/' + key).then(function(rows){ $('dn_list').innerHTML = '<table><tr><th>名称</th><th>删除</th></tr>' + rows.map(function(x){ return '<tr><td>' + esc(x.name) + '</td><td><button class="btn red" style="padding:1px 6px" data-dn="' + esc(x.name) + '">删</button></td></tr>'; }).join('') + '</table>'; $('dn_list').querySelectorAll('button[data-dn]').forEach(function(b){ b.onclick = function(){ api('/api/dict/' + key + '/' + encodeURIComponent(b.dataset.dn), 'DELETE').then(loadN); }; }); }); };
    $('dn_add').onclick = function() { if (!$('dn_name').value.trim()) { alert('请输入名称'); return; } api('/api/dict/' + key, 'POST', { name: $('dn_name').value.trim() }).then(function(){ $('dn_name').value=''; loadN(); }).catch(function(e){ alert(e.message); }); };
    loadN();
  };
  const filters = () => ({ietype:itype,d1:$('ie_d1').value,d2:$('ie_d2').value,
    category:$('ie_cat').value,audit:$('ie_audit').value});
  financeExport(bar, itype === '收入' ? 'income' : 'expense', filters, label+'管理');

  await load();

  async function load() {
    const id = ++revision, body = $('ie_body'), qs = new URLSearchParams(filters()).toString();
    controls.select(null);
    body.replaceChildren();
    let rows;
    try { rows = await api('/api/income_expense_q?' + qs); }
    catch (e) {
      if (id === revision && body.isConnected) ElementPlus.ElMessage.error(e.message);
      return;
    }
    if (id !== revision || !body.isConnected || qs!==new URLSearchParams(filters()).toString()) return;
    SEL = rows.find(r=>r.num===SEL?.num) || null;
    controls.select(SEL);
    const cols = [['num','单据编号'],['category',label + '名称'],['account',label + '账户'],['mdate','日期'],['amount','金额'],['operator','制单人'],['keyman','经手人'],['auditor','审核人'],['memo','备注'],['audit','状态']];
    let h = '<table><tr>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    const tot = jxcAmount.sumText(rows.map(r => r.amount));
    rows.forEach(function(r, i) {
      const sel = SEL === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '>' + cols.map(function(c2) {
        let v = r[c2[0]];
        if (c2[0] === 'amount') v = jxcUI.money(v);
        if (c2[0] === 'audit') { const st = v || '待审核'; return '<td style="color:' + (st==='已审核' ? '#27863f' : '#e67e22') + '">' + esc(st) + (r.period_closed?' · 已结账':'') + '</td>'; }
        return '<td' + (c2[0]==='amount' ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      }).join('') + '</tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="4" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(tot) + '</td><td colspan="5"></td></tr></tfoot>';
    $('ie_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    $('ie_body').querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() { SEL = rows[parseInt(tr.dataset.i)]; controls.select(SEL); };
      tr.ondblclick = controls.toggle;
    });
    status(label + '管理: ' + rows.length + ' 条 | 金额合计 ' + jxcUI.money(tot));
  }
}

/* ================= 银行流水账 ================= */
async function bankFlowPage(bar, grid) {
  const accounts = await api('/api/bank/accounts');
  const today = jxcUI.today();
  bar.innerHTML = '<b style="color:#2b528c">银行流水账</b> <button class="btn gray" data-act="exp">导出</button> <button class="btn gray" data-act="close">关闭</button>';
  const filters = () => ({account:$('bf_acct').value,d1:$('bf_d1').value,d2:$('bf_d2').value});
  financeExport(bar, 'bankflow', filters, '银行流水账');
  bar.querySelector('[data-act="close"]').onclick = function(){ nav('finance'); };
  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;margin-bottom:6px">' +
    '<label>账户</label><select id="bf_acct" style="width:160px"><option value="">全部</option>' + accounts.map(function(a){ return '<option value="' + esc(a.name) + '">' + esc(a.name) + '</option>'; }).join('') + '</select>' +
    '<label>日期</label><input id="bf_d1" type="date" style="width:118px"> 至 <input id="bf_d2" type="date" value="' + today + '" style="width:118px">' +
    '<button class="btn" id="bf_go">查询(Q)</button></div><div id="bf_body"></div>';
  $('bf_go').onclick = load;
  grid.refreshQuery = load;
  $('bf_acct').onchange = $('bf_d1').onchange = $('bf_d2').onchange = load;
  await load();
  async function load() {
    const qs = new URLSearchParams(filters()).toString();
    const rows = await api('/api/bankflow?' + qs);
    if (!$('bf_body') || qs!==new URLSearchParams(filters()).toString()) return;
    let h = '<table><tr><th>日期</th><th>账户</th><th>类型</th><th>单号</th><th>对方/摘要</th><th>借贷方式</th><th>收入(借方)</th><th>支出(贷方)</th><th>余额</th><th>操作员</th></tr>';
    const ti = jxcAmount.sumText(rows.map(r => r.inflow));
    const to = jxcAmount.sumText(rows.map(r => r.outflow));
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.mdate) + '</td><td>' + esc(r.account) + '</td><td>' + esc(r.btype) + '</td><td>' + esc(r.num) + '</td>' +
        '<td>' + esc(r.partner) + '</td><td>' + esc(r.way) + '</td>' +
        '<td style="text-align:right;color:#27863f">' + (r.inflow ? jxcUI.money(r.inflow) : '') + '</td>' +
        '<td style="text-align:right;color:#c0392b">' + (r.outflow ? jxcUI.money(r.outflow) : '') + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(r.balance) + '</td><td>' + esc(r.operator) + '</td></tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="6" style="text-align:right">合计:</td>' +
      '<td style="text-align:right">' + jxcUI.money(ti) + '</td><td style="text-align:right">' + jxcUI.money(to) + '</td><td colspan="2"></td></tr></tfoot>';
    $('bf_body').innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    status('银行流水账: ' + rows.length + ' 笔 | 收入 ' + jxcUI.money(ti) + ' | 支出 ' + jxcUI.money(to));
  }
}


/* ================= 预付款/预收款 资金单据列表 ================= */
async function fundBillPage(kind, bar, grid) {
  const isPre = kind === '预付';
  const btype = isPre ? '预付款' : '预收款';
  const label = isPre ? '供应商' : '客户';
  const today = jxcUI.today();
  const monthStart = today.slice(0,8) + '01';
  const partnerPath = '/api/' + (isPre ? 'suppliers' : 'customers') + '?for_query=1';
  const options = rows => rows.map(p=>`<option value="${esc(p.name)}">${esc(p.name)}</option>`).join('');

  bar.innerHTML = '<b style="color:#2b528c">' + label + btype + '查询</b>' +
    ' <button class="btn green" data-act="add">新增</button>' +
    ' <button class="btn red" data-act="del">删除</button>' +
    ' <button class="btn gray" data-act="exp">导出</button>' +
    ' <button class="btn gray" data-act="close">关闭</button>';

  grid.innerHTML = '<div style="display:flex;gap:6px;align-items:center;background:#f4f6f9;padding:7px;font-size:13px;flex-wrap:wrap;margin-bottom:6px">' +
    '<label>' + label + '名称</label><select id="fb_partner" style="width:150px"><option value="">全部</option></select>' +
    '<select id="fb_days"><option value="month">本月</option><option value="30">最近30天</option><option value="all">全部</option><option value="">自定义</option></select>' +
    '<label>日期</label><input id="fb_d1" type="date" value="' + monthStart + '" style="width:118px"> 至 <input id="fb_d2" type="date" value="' + today + '" style="width:118px">' +
    '<label>审核</label><select id="fb_audit"><option value="">全部</option><option>待审核</option><option>已审核</option></select>' +
    '<button class="btn" id="fb_go">查询(Q)</button></div><div id="fb_body"></div>';

  let SEL = null, revision = 0;
  const body = $('fb_body'), partner = $('fb_partner');
  const controls = entryForms.listActions(bar,'/api/fundbill/');
  grid.refreshQuery = load;
  $('fb_go').onclick = load;
  $('fb_partner').onchange = $('fb_audit').onchange = load;
  financeDates('fb', load);
  bar.querySelector('[data-act="add"]').onclick = async function() {
    this.disabled = true;
    let partners, accounts;
    try {
      [partners,accounts] = await Promise.all([api(partnerPath),api('/api/bank/accounts')]);
    } catch (e) {
      return ElementPlus.ElMessage.error(e.message);
    } finally { this.disabled = false; }
    if (!this.isConnected) return;
    const activeOpts = options(partners.filter(p=>!p.stop));
    const acctOpts = options(accounts.filter(a=>!a.stop));
    dlgOpen('<h3>新增' + btype + '</h3><div class="frm">' +
      '<label>' + label + '</label><select id="fb_n_partner">' + activeOpts + '</select>' +
      '<label>' + (isPre ? '付款' : '收款') + '日期</label><input id="fb_n_date" type="date" value="' + today + '">' +
      '<label>金额</label><input id="fb_n_amt" type="number" step="any" value="0">' +
      '<label>' + (isPre ? '付款' : '收款') + '账户</label><select id="fb_n_acct">' + acctOpts + '</select>' +
      '<label>经手人</label><input id="fb_n_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
      '<label>备注</label><input id="fb_n_memo"></div>' +
      '<div class="dlgbtns entry-actions"><button class="el-button" onclick="dlgClose()">取消</button>'+entryForms.button('fb_n_ok','保存','Check',true)+'</div>');
    $('fb_n_ok').onclick = async function() {
      if (this.disabled) return;
      this.disabled = true;
      try {
        const r = await entryForms.postFunds('/api/fundbill', { btype: btype, partner: $('fb_n_partner').value, mdate: $('fb_n_date').value,
          amount: pageDecimal('fb_n_amt'), account: $('fb_n_acct').value, keyman: $('fb_n_keyman').value, memo: $('fb_n_memo').value, way: '' });
        if (!this.isConnected) return;
        dlgClose();
        SEL = r;
        entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
        await load();
      } catch (e) {
        if (!e.uncertain) this.disabled = false;
        else this.querySelector('span').textContent = '待核对';
        alert(e.message);
      }
    };
  };
  bar.querySelector('[data-act="del"]').onclick = function() {
    if (!SEL) { alert('请先选择一行'); return; }
    if (SEL.period_closed) return;
    if (!confirm('删除 ' + SEL.num + ' ? 账户余额将回冲')) return;
    api('/api/fundbill/' + encodeURIComponent(SEL.num), 'DELETE').then(function(){ SEL=null; load(); }).catch(function(e){ alert(e.message); });
  };
  const filters = () => ({btype,partner:$('fb_partner').value,d1:$('fb_d1').value,d2:$('fb_d2').value,
    audit:$('fb_audit').value});
  financeExport(bar, 'fundbill', () => {
    if (partner.selectedIndex < 0) throw new Error('请先重新查询');
    return filters();
  }, label+btype+'查询');

  await load();

  async function load() {
    const id = ++revision, filter = filters(), qs = new URLSearchParams(filter).toString();
    controls.select(null);
    body.replaceChildren();
    let rows, partners;
    try {
      [rows,partners] = await Promise.all([api('/api/fundbill?' + qs),api(partnerPath)]);
    } catch (e) {
      if (id !== revision || !body.isConnected) return;
      SEL = null;
      partner.replaceChildren();
      status('查询失败');
      return ElementPlus.ElMessage.error(e.message);
    }
    if (id !== revision || !body.isConnected || qs!==new URLSearchParams(filters()).toString()) return;
    partner.innerHTML = '<option value="">全部</option>' + options(partners);
    partner.value = filter.partner;
    if (filter.partner && !partner.value) {
      SEL = null;
      status(label + '已变更，请重新查询');
      return ElementPlus.ElMessage.warning(label + '已变更，请重新查询');
    }
    SEL = rows.find(r=>r.num===SEL?.num) || null;
    controls.select(SEL);
    let total = 0;
    let h = '<table><tr><th>单据编号</th><th>' + label + '</th><th>' + (isPre?'付款':'收款') + '日期</th><th>金额</th><th>列表累计</th><th>' + (isPre?'付款':'收款') + '账户</th><th>制单人</th><th>经手人</th><th>审核人</th><th>备注</th><th>状态</th></tr>';
    rows.forEach(function(r, i) {
      total = jxcAmount.moneySum(total, r.amount);
      const sel = SEL === r ? ' aria-current="true"' : '';
      h += '<tr data-i="' + i + '"' + sel + '><td>' + esc(r.num) + '</td><td>' + esc(r.partner) + '</td><td>' + esc(r.mdate) + '</td>' +
        '<td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td style="text-align:right">' + jxcUI.money(total) + '</td>' +
        '<td>' + esc(r.account||'') + '</td><td>' + esc(r.operator||'') + '</td><td>' + esc(r.keyman||'') + '</td><td>' + esc(r.auditor||'') + '</td>' +
        '<td>' + esc(r.memo||'') + '</td><td style="color:' + ((r.audit||'待审核')==='已审核'?'#27863f':'#e67e22') + '">' + esc(r.audit||'待审核') + (r.period_closed?' · 已结账':'') + '</td></tr>';
    });
    h += '<tfoot><tr style="background:#f4f6f9;font-weight:bold"><td colspan="3" style="text-align:right">合计:</td><td style="text-align:right;color:#c0392b">' + jxcUI.money(total) + '</td><td colspan="7"></td></tr></tfoot>';
    body.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:12px;color:#888">无记录</div>');
    body.querySelectorAll('tr[data-i]').forEach(function(tr) {
      tr.onclick = function() { SEL = rows[parseInt(tr.dataset.i)]; controls.select(SEL); };
      tr.ondblclick = controls.toggle;
    });
    status(label + btype + '查询: ' + rows.length + ' 张 | 金额合计 ' + jxcUI.money(total));
  }
}
