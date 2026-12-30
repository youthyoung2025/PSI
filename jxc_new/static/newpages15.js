/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= BOM查询 易特化(覆盖旧bomQueryPage) ================= */

async function bomQueryPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <input id="bq_kw" placeholder="编号、名称、拼音码或条形码" style="width:240px">' +
    ' <button class="btn" id="bq_refresh">'+entryForms.icon('Refresh')+' 刷新</button>' +
    ' <button class="btn" id="bq_qitao" disabled>'+entryForms.icon('DataAnalysis')+' 齐套计算</button>' +
    ' <button class="btn" id="bq_rev">逆向查询</button>';
  const search=$('bq_kw'), plan=$('bq_qitao');
  let selected=null, queryId=0;
  search.oninput=loadBQ;
  $('bq_refresh').onclick=loadBQ;
  if (!ME.is_admin && (ME.perms.products===false || !navGuard('stock',true))) plan.remove();
  plan.onclick=async ()=>{
    const item=selected;
    if (!item || plan.disabled) return;
    plan.disabled=true;
    try {
      const {value}=await ElementPlus.ElMessageBox.prompt(item.code+' '+item.name,'计划生产数量',{
        inputValue:'10',confirmButtonText:'计算',cancelButtonText:'取消',
        inputValidator(v) {
          try { return jxcAmount.check(v)>0 || '计划数量必须大于零'; }
          catch (e) { return e.message; }
        }
      });
      if (item!==selected || !plan.isConnected) return;
      const qty=jxcAmount.check(value);
      const rows=await api('/api/mrp?pid='+item.id+'&qty='+encodeURIComponent(qty));
      if (item!==selected || !plan.isConnected) return;
      // A removed BOM falls back to demand for the finished product itself.
      if (!rows.length || rows.some(r=>r.pid===item.id)) {
        await loadBQ();
        throw new Error('未找到当前成品的材料清单，请核对 BOM');
      }
      let h='<h3>齐套计算 · '+esc(item.code)+' '+esc(item.name)+' · '+jxcUI.num(qty)+'</h3>'+mrpTable(rows);
      const short_n = rows.filter(function(x){ return x.short > 0; }).length;
      h += '<div style="color:' + (short_n ? '#c0392b' : '#27863f') + ';padding:6px">一级 BOM · 不含损耗 · 仅抵扣在用仓库存 · ' + (short_n ? '缺料 ' + short_n + ' 项' : '无缺口') + '</div>';
      h += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    } catch (e) {
      if (e?.message && plan.isConnected && (item===selected || !selected)) ElementPlus.ElMessage.error(e.message);
    } finally { if (item===selected) plan.disabled=false; }
  };
  $('bq_rev').onclick = function() {
    const kw = prompt('逆向查询: 输入材料名称/编码', '');
    if (!kw) return;
    const id=queryId, reverse=$('bq_rev');
    reverse.disabled=true;
    api('/api/bom_reverse?kw=' + encodeURIComponent(kw)).then(function(rows) {
      if (id!==queryId || !reverse.isConnected) return;
      let h = '<h3>逆向查询: 使用 "' + esc(kw) + '" 的产品</h3><table><tr><th>产品编码</th><th>产品名称</th><th>材料编码</th><th>材料名称</th><th>单件用量</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.mcode) + '</td><td>' + esc(r.mname) + '</td><td style="text-align:right">' + jxcUI.num(r.qty) + '</td></tr>';
      });
      h += '</table><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    }).catch(e=>{
      if (id===queryId && reverse.isConnected) ElementPlus.ElMessage.error(e.message);
    }).finally(()=>{ reverse.disabled=false; });
  };

  grid.innerHTML = '<div style="display:flex;flex-direction:column;height:100%">' +
    '<div id="bq_main" style="flex:1;overflow:auto"></div>' +
    '<div style="border-top:2px solid #3a6ea5;padding-top:6px"><b style="color:#2b528c" id="bq_det_title">BOM明细 (点击上方产品行)</b>' +
    '<div id="bq_detail"></div></div></div>';

  await loadBQ();

  async function loadBQ() {
    const id=++queryId;
    selected=null;
    plan.disabled=true;
    $('bq_main').innerHTML=$('bq_detail').innerHTML='';
    $('bq_det_title').textContent='BOM明细';
    let rows;
    try { rows=await api('/api/bom_query?kw='+encodeURIComponent(search.value.trim())); }
    catch (e) {
      if (id===queryId && search.isConnected) $('bq_main').textContent=e.message;
      return;
    }
    if (id!==queryId || !search.isConnected) return;
    const cols = [['code','产品编号'],['name','产品名称'],['pym','拼音码'],['barcode','条形码'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['supplier','供应商'],['bomcost','BOM成本'],['lowqty','库存下限'],['maxqty','库存上限'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['price_sale','预设售价1'],['price_sale2','预设售价2'],['price_sale3','预设售价3'],['price_sale4','预设售价4'],['memo','备注1']];
    let h = '<table><tr><th></th>' + cols.map(function(c2){ return '<th>' + c2[1] + '</th>'; }).join('') + '</tr>';
    rows.forEach(function(r) {
      h += '<tr data-pid="' + r.id + '"><td style="text-align:center"></td>';
      cols.forEach(function(c2) {
        const v = (c2[0] === 'bomcost') ? jxcUI.num(r.bomcost) : r[c2[0]];
        h += '<td' + (c2[2] === 'r' || typeof v === 'number' ? ' style="text-align:right"' : '') + '>' + esc(jxcUI.cell(v)) + '</td>';
      });
      h += '</tr>';
    });
    $('bq_main').innerHTML = h + '</table>';
    status('有BOM的产品: ' + rows.length + ' 个');
    $('bq_main').querySelectorAll('tr[data-pid]').forEach(function(tr,i) {
      tr.onclick = function() {
        if (selected?.tr===tr) return;
        if (selected) {
          selected.tr.cells[0].textContent='';
          selected.tr.style.background='';
        }
        tr.cells[0].textContent='▶';
        tr.style.background='#dceafa';
        selected={...rows[i],tr};
        plan.disabled=true;
        loadBQDetail(selected);
      };
    });
  }

  async function loadBQDetail(item) {
    $('bq_detail').innerHTML='';
    $('bq_det_title').textContent='BOM明细: '+item.name;
    let rows;
    try { rows=await api('/api/bom_cost/'+item.id); }
    catch (e) {
      if (item===selected && search.isConnected) $('bq_detail').textContent=e.message;
      return;
    }
    if (item!==selected || !search.isConnected) return;
    plan.disabled=!rows.length;
    $('bq_det_title').textContent = 'BOM明细: ' + item.name + ' (材料 ' + rows.length + ' 种)';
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
