/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次9: BOM查询/客户资料授权/客户料号维护 ================= */

/* ---- 产品BOM查询(只读) ---- */
async function _legacy_bomQueryPage_unused(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <span style="font-size:12px;color:#888">查询成品的材料组成(只读), 编辑请到 产品BOM</span>' +
    ' <select id="bq_pid"></select>' +
    ' <button class="btn" onclick="nav(\'bom_query\')">刷新</button>';
  const products = await apiGet('/api/products');
  $('bq_pid').innerHTML = products.map(function(r){ return '<option value="' + r.id + '">' + esc(r.code) + ' ' + esc(r.name) + '</option>'; }).join('');
  $('bq_pid').onchange = loadBQ;
  grid.innerHTML = '<div style="padding:10px;color:#888">选择成品查看BOM</div>';
  if (products.length) loadBQ();
  async function loadBQ() {
    const pid = parseInt($('bq_pid').value);
    const rows = await api('/api/bom/' + pid);
    const el = $('grid').querySelector('#bq_list') || grid;
    let h = '<table><tr><th>材料编码</th><th>材料名称</th><th>单位</th><th>单件用量</th><th>当前库存</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.mcode) + '</td><td>' + esc(r.mname) + '</td><td>' + esc(r.unit) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.stock_qty) + '</td></tr>';
    });
    el.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">该成品暂无BOM</div>');
    status('BOM材料: ' + rows.length + ' 种');
  }
}

/* ---- 客户资料授权(接洽权) ---- */
async function custAuthPage(bar, grid) {
  const users = await api('/api/users');
  const customers = await api('/api/customers');
  const userOpts = users.map(function(u2){ return '<option value="' + esc(u2.username) + '">' + esc(u2.username) + '(' + esc(u2.realname || '') + ')</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">客户资料授权</b>' +
    ' <span style="font-size:12px;color:#888">未勾选客户表示不限范围，管理员不受限制</span>';
  grid.innerHTML = '<div style="display:flex;gap:14px;padding:12px;align-items:flex-start">' +
    '<div style="width:220px"><b style="color:#2b528c">操作员</b>' +
    '<select id="ca_user" style="width:100%;padding:6px;margin:8px 0"><option value="">选择操作员...</option>' + userOpts + '</select>' +
    '<div id="ca_current"></div></div>' +
    '<div style="flex:1"><b style="color:#2b528c">客户名单(勾选=授权)</b>' +
    '<div id="ca_list" style="max-height:400px;overflow:auto;border:1px solid #dde3ea;border-radius:4px;padding:8px;margin-top:8px"></div>' +
    '<div class="dlgbtns"><button class="btn green" id="ca_save" disabled>保存授权</button></div></div></div>';
  const user = $('ca_user'), save = $('ca_save'), list = $('ca_list'), current = $('ca_current');
  let generation = 0, expected = null;
  user.onchange = loadAuth;
  save.onclick = async function() {
    const username = user.value;
    if (!username || !expected || save.disabled) return;
    const selected = Array.from(list.querySelectorAll('.ca_chk:checked'), chk => chk.dataset.cust);
    if (!selected.length && !confirm('不勾选客户将允许「' + username + '」接洽全部客户。确认保存？')) return;
    save.disabled = user.disabled = true;
    try {
      await api('/api/custauth', 'POST', {username, customers:selected, expected});
      alert('授权已保存：' + username + ' / ' + (selected.length ? selected.length + ' 个客户' : '不限客户'));
    } catch(e) { alert(e.message); }
    finally { user.disabled = false; await loadAuth(); }
  };
  async function loadAuth() {
    const request = ++generation, username = user.value;
    save.disabled = true;
    expected = null;
    list.innerHTML = '';
    current.textContent = '';
    if (!username) return;
    try {
      const authRows = await api('/api/custauth?username=' + encodeURIComponent(username));
      if (request !== generation) return;
      expected = authRows.map(r => r.customer);
      const allowed = new Set(expected);
      list.innerHTML = customers.map(function(c2) {
        return '<label style="display:block;padding:4px;font-size:13px"><input type="checkbox" class="ca_chk" data-cust="' + esc(c2.name) + '"' +
          (allowed.has(c2.name) ? ' checked' : '') + '> ' + esc(c2.name) + (c2.money ? ' <span style="color:#888">(应收' + jxcUI.money(c2.money) + ')</span>' : '') + '</label>';
      }).join('');
      current.textContent = allowed.size ? '已授权：' + allowed.size + ' 个客户' : '不限客户';
      save.disabled = false;
    } catch(e) { if (request === generation) current.textContent = e.message; }
  }
}

/* ---- 客户料号维护 ---- */
async function partnoPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">客户料号维护</b>' +
    ' <span style="font-size:12px;color:#888">维护客户自编料号与本系统商品编码的对应关系</span>' +
    ' <button class="btn" onclick="nav(\'partno\')">刷新</button>';
  const [customers, products] = await Promise.all([apiGet('/api/customers'), apiGet('/api/products')]);
  const custOpts = customers.map(function(x){ return '<option value="' + esc(x.name) + '">' + esc(x.name) + '</option>'; }).join('');
  const prodOpts = products.map(function(x){ return '<option value="' + x.id + '">' + esc(x.code) + ' ' + esc(x.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="padding:10px"><div class="frm" style="grid-template-columns:90px 1fr 90px 1fr 90px auto;max-width:720px">' +
    '<label>客户</label><select id="pn_cust">' + custOpts + '</select>' +
    '<label>商品</label><select id="pn_pid">' + prodOpts + '</select>' +
    '<label>客户料号</label><input id="pn_no" placeholder="客户自编料号">' +
    '<label></label><button class="btn green" id="pn_save">保存</button></div>' +
    '<div style="margin-top:8px"><label style="font-size:13px">查看客户</label><select id="pn_view"><option value="">全部</option>' + custOpts + '</select></div>' +
    '<div id="pn_list" style="margin-top:10px"></div></div>';
  $('pn_save').onclick = function() {
    if (!$('pn_cust').value) { alert('请选择客户'); return; }
    api('/api/partno', 'POST', { customer: $('pn_cust').value, pid: parseInt($('pn_pid').value), partno: $('pn_no').value })
      .then(function(){ loadPn(); status('已保存'); }).catch(function(e){ alert(e.message); });
  };
  $('pn_view').onchange = loadPn;
  loadPn();
  async function loadPn() {
    const cust = $('pn_view').value;
    const rows = await api('/api/partno' + (cust ? '?customer=' + encodeURIComponent(cust) : ''));
    const el = $('pn_list');
    let h = '<table><tr><th>客户</th><th>商品编码</th><th>商品名称</th><th>客户料号</th><th>删除</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.customer) + '</td><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.partno) + '</td>' +
        '<td><button class="btn red" style="padding:2px 8px;font-size:12px" data-id="' + r.id + '">删</button></td></tr>';
    });
    el.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无料号记录</div>');
    el.querySelectorAll('button[data-id]').forEach(function(b) {
      b.onclick = function() {
        api('/api/partno/' + b.dataset.id, 'DELETE').then(function(){ loadPn(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}
