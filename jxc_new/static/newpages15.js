/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= BOM查询 易特化(覆盖旧bomQueryPage) ================= */

async function bomQueryPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <input id="bq_kw" placeholder="请输入编号名称拼音码条形码规格查询" style="width:240px">' +
    ' <label style="font-size:13px"><input type="checkbox" id="bq_hasbom" checked> 有BOM</label>' +
    ' <button class="btn" onclick="nav(\'bom_query\')">刷新</button>' +
    ' <button class="btn" id="bq_qitao">齐套计算</button>' +
    ' <button class="btn" id="bq_rev">逆向查询</button>' +
    ' <button class="btn gray" onclick="nav(\'bom_query\')">关闭</button>';
  $('bq_kw').oninput = loadBQ;
  $('bq_hasbom').onchange = loadBQ;
  $('bq_qitao').onclick = function() {
    const pid = window._bq_sel ? window._bq_sel.id : 0;
    if (!pid) { alert('请先在表格中点击选择一个有BOM的产品'); return; }
    const qty = prompt('齐套计算: 计划生产数量', '10');
    if (!qty) return;
    api('/api/mrp?pid=' + pid + '&qty=' + jxcUI.num(jxcAmount.check(qty))).then(function(rows) {
      let h = '<h3>齐套计算 (计划生产 ' + jxcUI.num(qty) + ')</h3><table><tr><th>编码</th><th>材料</th><th>需求量</th><th>当前库存</th><th>缺口</th></tr>';
      rows.forEach(function(x) {
        h += '<tr><td>' + esc(x.code) + '</td><td>' + esc(x.name) + '</td><td style="text-align:right">' + jxcUI.num(x.need) + '</td>' +
          '<td style="text-align:right">' + jxcUI.num(x.stock) + '</td>' +
          '<td style="text-align:right;color:' + (x.short > 0 ? '#c0392b;font-weight:bold' : '#27863f') + '">' + jxcUI.num(x.short) + '</td></tr>';
      });
      const short_n = rows.filter(function(x){ return x.short > 0; }).length;
      h += '</table><div style="color:' + (short_n ? '#c0392b' : '#27863f') + ';padding:6px">' + (short_n ? '缺料 ' + short_n + ' 项, 不能齐套!' : '材料齐套, 可安排生产') + '</div>';
      h += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    }).catch(function(e) { alert(e.message); });
  };
  $('bq_rev').onclick = function() {
    const kw = prompt('逆向查询: 输入材料名称/编码', '');
    if (!kw) return;
    api('/api/bom_reverse?kw=' + encodeURIComponent(kw)).then(function(rows) {
      let h = '<h3>逆向查询: 使用 "' + esc(kw) + '" 的产品</h3><table><tr><th>产品编码</th><th>产品名称</th><th>材料编码</th><th>材料名称</th><th>单件用量</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.mcode) + '</td><td>' + esc(r.mname) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td></tr>';
      });
      h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    });
  };

  grid.innerHTML = '<div style="display:flex;flex-direction:column;height:100%">' +
    '<div id="bq_main" style="flex:1;overflow:auto"></div>' +
    '<div style="border-top:2px solid #3a6ea5;padding-top:6px"><b style="color:#2b528c" id="bq_det_title">BOM明细 (点击上方产品行)</b>' +
    '<div id="bq_detail"></div></div></div>';

  await loadBQ();

  async function loadBQ() {
    const kw = $('bq_kw').value.trim();
    const rows = await api('/api/bom_query?kw=' + encodeURIComponent(kw));
    const cols = [['code','产品编号'],['name','产品名称'],['pym','拼音码'],['barcode','条形码'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['supplier','供应商'],['bomcost','BOM成本'],['lowqty','库存下限'],['maxqty','库存上限'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['price_sale','预设售价1'],['price_sale2','预设售价2'],['price_sale3','预设售价3'],['price_sale4','预设售价4'],['memo','备注1']];
    let h = '<table><tr><th></th>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    rows.forEach(function(r) {
      const sel = (window._bq_sel && window._bq_sel.id === r.id) ? ' style="background:#dceafa"' : '';
      h += '<tr data-pid="' + r.id + '" data-code="' + esc(r.code) + '" data-name="' + esc(r.name) + '"' + sel + '><td style="text-align:center">' + ((window._bq_sel && window._bq_sel.id === r.id) ? '▶' : '') + '</td>';
      cols.forEach(function(c2) {
        const v = (c2[0] === 'bomcost') ? jxcUI.num(r.bomcost) : r[c2[0]];
        h += '<td' + (c2[2] === 'r' || typeof v === 'number' ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    $('bq_main').innerHTML = h + '</table>';
    status('有BOM的产品: ' + rows.length + ' 个');
    $('bq_main').querySelectorAll('tr[data-pid]').forEach(function(tr) {
      tr.onclick = function() {
        window._bq_sel = { id: parseInt(tr.dataset.pid), code: tr.dataset.code, name: tr.dataset.name };
        loadBQ();
        loadBQDetail(parseInt(tr.dataset.pid), tr.dataset.name);
      };
    });
  }

  async function loadBQDetail(pid, pname) {
    const rows = await api('/api/bom_cost/' + pid);
    $('bq_det_title').textContent = 'BOM明细: ' + pname + ' (材料 ' + rows.length + ' 种)';
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>颜色</th><th>品牌</th><th>数量</th><th>成本单价</th><th>金额</th></tr>';
    const ta = jxcAmount.sumText(rows.map(r => r.amount));
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.unit) + '</td><td>' + esc(r.spec) + '</td><td>' + esc(r.color) + '</td><td>' + esc(r.brand) + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.costprice) + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:6px;font-weight:bold">合计: ' + jxcUI.money(ta) + '</div>';
    $('bq_detail').innerHTML = h;
  }
}
