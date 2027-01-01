/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= BOM查询 易特化(覆盖旧bomQueryPage) ================= */

async function bomQueryPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM查询</b>' +
    ' <input id="bq_kw" placeholder="编号、名称、拼音码或条形码" style="width:240px">' +
    ' <button class="btn" id="bq_refresh">'+entryForms.icon('Refresh')+' 刷新</button>' +
    ' <button class="btn" id="bq_qitao" disabled>'+entryForms.icon('DataAnalysis')+' 齐套计算</button>' +
    ' <button class="btn" id="bq_rev">逆向查询</button>';
  const search=$('bq_kw'), plan=$('bq_qitao'), reverse=$('bq_rev');
  let selected=null, queryId=0, wanted=null, prompting=false;
  search.oninput=()=>loadBQ(null);
  $('bq_refresh').onclick=()=>loadBQ(wanted);
  if (!ME.is_admin && (ME.perms.products===false || !navGuard('stock',true))) plan.remove();
  plan.onclick=async ()=>{
    const item=selected;
    if (!item || plan.disabled) return;
    plan.disabled=true;
    prompting=true;
    try {
      const {value}=await ElementPlus.ElMessageBox.prompt(item.code+' '+item.name,'计划生产数量',{
        inputValue:'10',confirmButtonText:'计算',cancelButtonText:'取消',
        inputValidator(v) {
          try { return jxcAmount.check(v)>0 || '计划数量必须大于零'; }
          catch (e) { return e.message; }
        }
      });
      if (item!==selected || !plan.isConnected) return;
      prompting=false;
      const qty=jxcAmount.check(value);
      const rows=await loadBQDetail(item,qty);
      if (!rows || item!==selected || !plan.isConnected) return;
      let h='<h3>齐套计算 · '+esc(item.code)+' '+esc(item.name)+' · '+jxcUI.num(qty)+'</h3>'+mrpTable(rows);
      const short_n = rows.filter(function(x){ return x.short > 0; }).length;
      h += '<div style="color:' + (short_n ? '#c0392b' : '#27863f') + ';padding:6px">一级 BOM · 不含损耗 · 仅抵扣在用仓库存 · ' + (short_n ? '缺料 ' + short_n + ' 项' : '无缺口') + '</div>';
      h += '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>';
      dlgOpen(h);
    } catch (e) {
      if (e?.message && plan.isConnected && item===selected) ElementPlus.ElMessage.error(e.message);
    } finally {
      if (item===selected) { prompting=false; plan.disabled=false; }
    }
  };
  reverse.onclick = function() {
    const kw = prompt('逆向查询: 输入材料名称/编码', '');
    if (!kw) return;
    const id=queryId;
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
      if (id===queryId && reverse.isConnected) reset(e.message);
    }).finally(()=>{ if (id===queryId) reverse.disabled=false; });
  };

  grid.innerHTML = '<div style="display:flex;flex-direction:column;height:100%">' +
    '<div id="bq_main" style="min-height:0;overflow:auto"></div>' +
    '<div style="flex-shrink:0;max-height:48%;overflow:auto;margin-top:16px;border-top:2px solid #3a6ea5;padding-top:10px"><b style="color:#2b528c" id="bq_det_title">BOM明细</b>' +
    '<div id="bq_detail"></div></div></div>';

  document.addEventListener('jxc-pane-show',()=>{ if (search.isConnected) loadBQ(wanted); });
  await loadBQ(null);

  function reset(error='') {
    ++queryId;
    if (prompting) ElementPlus.ElMessageBox.close();
    prompting=false;
    dlgClose();
    $('dlg').replaceChildren();
    selected=null;
    wanted=null;
    plan.disabled=true;
    reverse.disabled=false;
    $('bq_main').textContent=error;
    $('bq_detail').replaceChildren();
    $('bq_det_title').textContent='BOM明细';
    status(error);
  }

  async function loadBQ(pid) {
    reset();
    wanted=pid;
    const id=queryId;
    let rows;
    try { rows=await api('/api/bom_query?kw='+encodeURIComponent(search.value.trim())); }
    catch (e) {
      if (id===queryId && search.isConnected) reset(e.message);
      return;
    }
    if (id!==queryId || !search.isConnected) return;
    const cols = [['code','产品编号'],['name','产品名称'],['pym','拼音码'],['barcode','条形码'],['unit','单位'],['spec','规格'],['color','颜色'],['brand','品牌'],['sort','类别'],['supplier','供应商'],['bomcost','BOM成本'],['lowqty','库存下限'],['maxqty','库存上限'],['price_in','预设进价'],['price_maxin','最高进价'],['price_min','最低售价'],['price_sale','预设售价1'],['price_sale2','预设售价2'],['price_sale3','预设售价3'],['price_sale4','预设售价4'],['memo','备注1']];
    const cells=r=>cols.map(([key])=>{
      const v=key!=='bomcost'?r[key]:r.bomcost==null?'待核对':jxcUI.num(r.bomcost);
      return '<td'+(typeof r[key]==='number'?' style="text-align:right"':'')+'>'+esc(jxcUI.cell(v))+'</td>';
    }).join('');
    $('bq_main').innerHTML='<table><tr><th></th>'+cols.map(c=>'<th>'+c[1]+'</th>').join('')+'</tr>'+
      rows.map(r=>'<tr data-pid="'+r.id+'"><td></td>'+cells(r)+'</tr>').join('')+'</table>';
    status('有BOM的产品: ' + rows.length + ' 个');
    wanted=null;
    $('bq_main').querySelectorAll('tr[data-pid]').forEach(function(tr,i) {
      tr.onclick = function() {
        if (selected?.tr===tr) return;
        if (selected) {
          selected.tr.cells[0].textContent='';
          selected.tr.removeAttribute('aria-current');
        }
        tr.setAttribute('aria-current','true');
        tr.cells[0].textContent='▶';
        wanted=rows[i].id;
        selected={id:wanted,tr,cells};
        plan.disabled=true;
        if (rows[i].bomcost==null) {
          $('bq_det_title').textContent='BOM明细: '+rows[i].name;
          $('bq_detail').textContent='材料缺失、与成品相同或用量无效，请核对 BOM';
          return;
        }
        loadBQDetail(selected);
      };
      if (rows[i].id===pid) {
        tr.click();
        tr.scrollIntoView({block:'nearest'});
      }
    });
  }

  async function loadBQDetail(item,qty) {
    $('bq_detail').replaceChildren();
    $('bq_det_title').textContent='BOM明细';
    const path='/api/bom_cost/'+item.id+'?review=1&kw='+encodeURIComponent(search.value.trim());
    let data;
    try {
      data=await api(path+(qty ? '&plan_qty='+encodeURIComponent(qty) : ''));
      if (data?.product?.id!==item.id || !data.rows?.length || data.product.mats!==data.rows.length ||
          (qty && !data.plan?.length)) throw new Error('材料清单未确认，请刷新核对');
    } catch (e) {
      if (item===selected && search.isConnected) reset(e.message);
      return;
    }
    if (item!==selected || !search.isConnected) return;
    const {product,rows}=data;
    item.code=product.code;
    item.name=product.name;
    item.tr.innerHTML='<td>▶</td>'+item.cells(product);
    if (data.can_plan) {
      if (!plan.isConnected) reverse.before(plan);
      plan.disabled=false;
    } else plan.remove();
    $('bq_det_title').textContent = 'BOM明细: ' + item.name + ' (材料 ' + rows.length + ' 种)';
    let h = '<table><tr><th>产品编号</th><th>品名</th><th>单位</th><th>规格</th><th>颜色</th><th>品牌</th><th>数量</th><th>成本单价</th><th>金额</th></tr>';
    rows.forEach(function(r) {
      h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.unit) + '</td><td>' + esc(r.spec) + '</td><td>' + esc(r.color) + '</td><td>' + esc(r.brand) + '</td>' +
        '<td style="text-align:right">' + jxcUI.num(r.qty) + '</td><td style="text-align:right">' + jxcUI.num(r.costprice) + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td></tr>';
    });
    h += '</table><div style="text-align:right;padding:6px;font-weight:bold">合计: ' + jxcUI.money(product.bomcost) + '</div>';
    $('bq_detail').innerHTML = h;
    return data.plan;
  }
}
