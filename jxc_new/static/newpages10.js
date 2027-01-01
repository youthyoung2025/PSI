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
function partnoPage(bar, grid) {
  return customerItemPage(bar, grid, 'partno');
}

function customerItemPage(bar, grid, key) {
  const editor = customerItemEditor(key);
  bar.innerHTML = '<b>'+editor.title+'</b> <button class="btn">刷新</button>';
  const refresh = bar.querySelector('button');
  grid.innerHTML = `<div style="padding:12px">
    <div class="vcfg-form">
      <label>客户 <select aria-label="客户"></select></label>
      <label>商品 <select aria-label="商品"></select></label>
      <label>${editor.label} <input aria-label="${editor.label}" ${editor.price?'inputmode="decimal"':''}></label>
      <button class="btn green">保存</button>
      <label>查看客户 <select aria-label="查看客户"></select></label>
    </div><p role="status"></p><div class="item-list"></div></div>`;
  const [customer,product,filter] = grid.querySelectorAll('select');
  const input = grid.querySelector('input'), save = grid.querySelector('button');
  const notice = grid.querySelector('[role=status]'), list = grid.querySelector('.item-list');
  const options = items => items.map(r=>`<option value="${esc(r.value)}">${esc(r.label)}</option>`).join('');
  function render() {
    if (!list.isConnected) return;
    grid.querySelector('.vcfg-form').style.display = editor.masked ? 'none' : '';
    customer.innerHTML = '<option value="">选择客户</option>'+options(editor.customers);
    product.innerHTML = '<option value="">选择商品</option>'+options(editor.products);
    filter.innerHTML = '<option value="">全部</option>'+options(editor.customers);
    customer.value = editor.customer;
    product.value = editor.pid || '';
    filter.value = editor.viewCust;
    input.value = editor.draft;
    notice.textContent = editor.notice || editor.current;
    notice.style.color = editor.notice ? '#b42318' : '';
    refresh.disabled = editor.saving || editor.loading;
    customer.disabled = product.disabled = editor.locked;
    filter.disabled = editor.locked || editor.selecting;
    input.disabled = editor.locked || !editor.pair;
    save.disabled = !editor.ready;
    list.innerHTML = `<table><tr><th>客户</th><th>商品编码</th><th>商品名称</th><th>${editor.label}</th><th>操作</th></tr>`+
      editor.rows.map(r=>`<tr><td>${esc(r.customer)}</td><td>${esc(r.code)}</td><td>${esc(r.name)}</td>
        <td>${esc(editor.display(r[editor.field]))}</td><td><button class="btn red">删除</button></td></tr>`).join('')+'</table>';
    list.querySelectorAll('button').forEach((button,i)=>{
      const row = editor.rows[i];
      button.disabled = editor.locked || editor.selecting;
      button.onclick = ()=>run(editor.change(row, text=>confirm(text)));
    });
  }
  async function run(action) {
    render();
    try { await action; } catch (e) { alert(e.message); }
    render();
  }
  customer.onchange = product.onchange = ()=>{
    editor.customer = customer.value;
    editor.pid = Number(product.value) || null;
    run(editor.load('select'));
  };
  filter.onchange = ()=>{ editor.viewCust = filter.value; run(editor.load('filter')); };
  input.oninput = ()=>{ editor.draft = input.value; save.disabled = !editor.ready; };
  save.onclick = ()=>run(editor.change(null, text=>confirm(text)));
  refresh.onclick = ()=>run(editor.load());
  document.addEventListener('jxc-pane-show',()=>{
    if (list.isConnected) run(editor.resume());
  });
  return run(editor.load());
}
