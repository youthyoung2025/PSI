/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 第四阶段: 订单/生产/MRP/改密码 ================= */

// Early order screens use inline controls. Keep edited text until it passes
// the same precision check used by the newer line editor and the API.
function pageDecimal(id, fallback = 0) {
  const field = $(id);
  if (field?.validity?.badInput) throw new jxcAmount.AmountError('请填写有效的十进制数');
  return jxcAmount.check(field?.value || fallback);
}
function pageLineTotal(row) {
  return jxcAmount.line(jxcAmount.check(row.qty), jxcAmount.check(row.price), row.discont ?? 100);
}
function pageDocumentLines(rows) {
  const items = rows.filter(x => x.pid).map(x => {
    const qty = jxcAmount.check(x.qty), price = jxcAmount.check(x.price);
    if (qty <= 0) throw new jxcAmount.AmountError('数量必须大于零');
    return {...x, qty, price};
  });
  jxcUI.sum(items, pageLineTotal);
  return items;
}
function pageLineEdit(input, row, recalc) {
  row[input.dataset.field] = input.value;
  input.closest('tr').querySelector('.line-amount').textContent =
    jxcUI.preview(() => jxcUI.money(pageLineTotal(row)));
  recalc();
}

let PO_ITEMS = [];
async function porderPage(kind, title, bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  const partnerLbl = kind === 'sale' ? '客户' : '供应商';
  const listId = kind + '_plist';
  bar.innerHTML = '<b style="color:#2b528c">' + title + '开单</b> <button class="btn gray" onclick="nav(\'' + kind + '_order\')">重置</button>';
  grid.innerHTML = '<div class="billhead"><label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>' + partnerLbl + '</label><input id="b_partner" list="' + listId + '"><datalist id="' + listId + '"></datalist>' +
    '<label>仓库</label><select id="b_wid">' + whOpts + '</select>' +
    '<label>经手人</label><input id="b_keyman" value="' + esc(ME ? ME.realname : '') + '" style="width:90px"></div>' +
    '<div style="margin-top:8px"><button class="btn green" id="add_row">添加商品行</button><button class="btn" id="pick_row">从商品列表选择</button>' +
    '<div id="bill_items"></div>' +
    '<div class="totline"><span>金额合计: <b id="b_total">0.00</b></span><label style="font-size:13px">备注</label><input id="b_memo" style="width:180px"></div>' +
    '<div style="margin-top:10px;text-align:right"><button class="btn green" style="padding:9px 26px" id="save_bill">保存订单</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">' + title + '列表</b></div><div id="polist"></div>';
  apiGet('/api/' + (kind === 'sale' ? 'customers' : 'suppliers')).then(function(rows){ const el = $(listId); if (el) el.innerHTML = rows.map(function(s){ return '<option value="' + esc(s.name) + '">'; }).join(''); });
  PO_ITEMS = []; addPoRow();
  $('add_row').onclick = function(){ addPoRow(); };
  $('pick_row').onclick = function(){ pickProduct(function(p) {
    const row = PO_ITEMS.find(function(x){ return !x.pid; });
    if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = p.price_sale; }
    else PO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: p.price_sale });
    renderPo();
  }); };
  $('save_bill').onclick = function() {
    const items = pageDocumentLines(PO_ITEMS);
    if (!items.length) { alert('无有效明细'); return; }
    api('/api/porder/' + kind, 'POST', { mdate: $('b_date').value, partner: $('b_partner').value.trim() || '未指定',
      wid: parseInt($('b_wid').value), keyman: $('b_keyman').value, memo: $('b_memo').value, items: items })
    .then(function(r) { alert('订单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)); nav(kind + '_order'); })
    .catch(function(e) { alert(e.message); });
  };
  loadPoList(kind);
}
function addPoRow() { PO_ITEMS.push({ pid: 0, pcode: '', pname: '', qty: 1, price: 0 }); renderPo(); }
function renderPo() {
  const box = $('bill_items');
  let h = '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>单价</th><th>金额</th><th>删除</th></tr>';
  PO_ITEMS.forEach(function(it, i) {
    h += '<tr><td><input value="' + esc(it.pcode) + '" onchange="PO_ITEMS[' + i + '].pcode=this.value"></td>' +
      '<td><input value="' + esc(it.pname) + '" style="width:160px" onchange="PO_ITEMS[' + i + '].pname=this.value"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,PO_ITEMS[' + i + '],calcPo)"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,PO_ITEMS[' + i + '],calcPo)"></td>' +
      '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px" onclick="PO_ITEMS.splice(' + i + ',1);renderPo()">删</button></td></tr>';
  });
  box.innerHTML = h + '</table>'; calcPo();
}
function calcPo() {
  $('b_total').textContent = jxcUI.preview(() => jxcUI.money(jxcUI.sum(PO_ITEMS, pageLineTotal)));
}
function bindOrderConversions(el, rows, flow, refresh) {
  el.querySelectorAll('button[data-to]').forEach(b=>{
    b.onclick = async () => {
      const buttons = b.closest('tr').querySelectorAll('button');
      buttons.forEach(button=>button.disabled=true);
      try {
        if (await entryForms.convertOrder(flow,rows.find(r=>r.num===b.dataset.to))) return refresh();
      } catch (e) {
        alert(e.message);
        if (e.uncertain) return;
      }
      buttons.forEach(button=>button.disabled=false);
    };
  });
}
async function loadPoList(kind) {
  const flow = entryForms.orderFlow(kind==='sale'?'q_xs_order':'q_cg_order');
  const rows = await api('/api/porder/' + kind);
  const el = $('polist');
  if (!el) return;
  const pl = kind === 'sale' ? '客户' : '供应商';
  const waitStatus = kind === 'sale' ? '待出库' : '待入库';
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>' + pl + '</th><th>金额</th><th>状态</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' +
      (flow.convert && r.status === waitStatus ? '<button class="btn green" data-to="' + esc(r.num) + '">' + flow.label + '</button> ' : '') +
      (flow.edit && r.status === waitStatus ? '<button class="btn red" data-del="' + esc(r.num) + '">删</button>' : '') + '</td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(kind === 'sale' ? r.customer : r.supplier) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.total) + '</td><td>' + esc(r.status) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  bindOrderConversions(el,rows,flow,()=>loadPoList(kind));
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除订单 ' + b.dataset.del + ' ?')) return;
      api('/api/porder/' + kind + '/' + b.dataset.del, 'DELETE').then(function(){ loadPoList(kind); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ================= BOM ================= */
async function reviewBom(pid) {
  const data = await api('/api/bom/'+pid+'?review=1');
  if (data?.pid!==pid || !data.expected || !Array.isArray(data.rows)) throw new Error('材料清单未确认，请刷新');
  return data;
}

function bomChangeNote(review, row, qty) {
  const title = review.code+' '+review.name+'，材料 '+row.mcode+' '+row.mname;
  if (qty!==undefined) return title+'，单件用量从 '+jxcUI.num(row.qty)+' 改为 '+jxcUI.num(qty)+'？';
  return title+'，单件用量 '+jxcUI.num(row.qty)+'，确认删除？'+(review.rows.length===1 ?
    '这是最后一项材料，删除后成品将按无 BOM 产品处理，新建生产入库将不再强制关联领料计划。' : '');
}

async function writeBom(review, row, body) {
  if (!review?.expected || (row ? !review.rows.includes(row) : body.pid!==review.pid)) throw new Error('请刷新核对 BOM');
  const result = row ? await api('/api/bom/'+row.id,'DELETE',null,review.expected) :
    await api('/api/bom','POST',body,review.expected);
  if (result?.ok!==1) throw Object.assign(new Error('未收到有效回执'),{uncertain:true});
}

// 新版和备用页都保留未提交用量，但不能把草稿自动绑定到其他配方或材料。
function bomEditor() {
  return {
    products:[], pid:null, mid:null, qty:'1', review:null, stamp:'', request:0, loading:false,
    saving:false, confirming:false, masked:false, notice:'',
    get rows() { return this.review?.rows || []; },
    get existing() { return this.rows.find(r=>r.mid===this.mid); },
    get ready() { return !!this.review?.expected && this.review.pid===this.pid && !this.loading && !this.saving; },
    async load(mode='refresh') {
      const resume=mode==='resume';
      if (resume) {
        this.masked=true;
        this.review=null;
        if (this.confirming) this.confirming=this.saving=false;
        if (this.saving || this.notice) {
          this.notice ||= '请刷新后核对材料清单。';
          return;
        }
      }
      if (this.saving) return;
      const id=++this.request;
      this.loading=true;
      this.review=null;
      this.notice='';
      if (mode==='select') {
        this.mid=null;
        this.qty='1';
        this.stamp='';
      }
      try {
        if (resume || mode==='refresh') {
          const products=await apiGet('/api/products?for_bill=1');
          if (id!==this.request) return;
          const options=products.map(p=>({value:p.id,label:p.code+' '+p.name}));
          if (this.mid) {
            const before=this.products.find(p=>p.value===this.mid);
            if (!options.some(p=>p.value===this.mid && p.label===before?.label)) {
              if (resume) throw new Error('所选材料已变化，请刷新核对');
              this.mid=null;
            }
          }
          this.products=Object.freeze(options);
          if (!this.pid && !resume && options.length) this.pid=options[0].value;
          if (this.pid && !options.some(p=>p.value===this.pid)) {
            this.pid=this.mid=null;
            this.masked=false;
            throw new Error('成品已变化，请重新选择');
          }
        }
        if (this.pid) {
          const data=await reviewBom(this.pid);
          if (id!==this.request) return;
          if (!this.products.some(p=>p.value===data.pid && p.label===data.code+' '+data.name))
            throw new Error('成品已变化，请刷新核对');
          if (resume && (this.mid || this.qty!=='1') && this.stamp && this.stamp!==data.expected)
            throw new Error('材料清单已变化，请刷新核对');
          // 表格和删除校验必须引用同一条原始记录，避免响应式包装改变行身份。
          Object.freeze(data.rows);
          this.review=Object.freeze(data);
          this.stamp=data.expected;
        }
        this.masked=false;
      } catch(e) {
        if (id===this.request) {
          if (this.pid) this.masked=true;
          this.notice='材料清单未确认：'+e.message;
        }
      } finally {
        if (id===this.request) this.loading=false;
      }
    },
    async change(row, ask) {
      if (!this.ready || (row && !this.rows.includes(row))) return;
      if (!row && (!this.mid || this.mid===this.pid || !this.qty.trim())) return;
      const review=this.review, body=row ? null : {pid:this.pid,mid:this.mid,qty:jxcUI.atLeast(this.qty,0.0000000001)};
      const existing=row || this.existing;
      if (existing) {
        this.confirming=this.saving=true;
        const accepted=await ask(bomChangeNote(review,existing,body?.qty));
        if (review!==this.review) return;
        this.confirming=this.saving=false;
        if (!accepted) return;
      }
      this.saving=true;
      try {
        await writeBom(review,row,body);
        if (!row && review===this.review) { this.mid=null; this.qty='1'; }
      } catch(e) {
        this.review=null;
        if (e.stale) this.masked=true;
        this.notice=e.uncertain ? '处理结果未确认，请刷新并核对材料清单。' : e.message;
        return;
      } finally { this.saving=false; }
      if (review!==this.review) return;
      await this.load('saved');
      return true;
    }
  };
}

async function bomPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品BOM管理</b> <button class="btn" id="bom_refresh">刷新</button>';
  grid.innerHTML = '<div style="padding:10px">' +
    '<div class="frm" style="max-width:600px;grid-template-columns:90px 1fr 90px 1fr 60px auto">' +
    '<label>成品</label><select id="bom_pid"></select>' +
    '<label>材料</label><select id="bom_mid"></select>' +
    '<label>用量</label><input id="bom_qty" type="number" step="any" value="1">' +
    '<label></label><button class="btn green" id="bom_add">添加材料</button></div>' +
    '<div id="bom_list" style="margin-top:14px"></div></div>';
  const pid=$('bom_pid'), mid=$('bom_mid'), qty=$('bom_qty'), add=$('bom_add'), refresh=$('bom_refresh'), el=$('bom_list');
  const editor=bomEditor();
  let options;
  function render() {
    const data=editor.review;
    if (options!==editor.products || editor.masked) {
      options=editor.masked ? null : editor.products;
      const html=(options || []).map(p=>'<option value="'+p.value+'">'+esc(p.label)+'</option>').join('');
      pid.innerHTML=html;
      mid.innerHTML='<option value="">选择材料</option>'+html;
    }
    pid.value=editor.pid || '';
    mid.value=editor.mid || '';
    qty.value=editor.masked ? '' : editor.qty;
    pid.disabled=editor.masked || editor.saving || editor.loading;
    refresh.disabled=editor.saving || editor.loading;
    mid.disabled=qty.disabled=add.disabled=!editor.ready;
    el.textContent=editor.notice;
    if (!data) return;
    const stock=data.warehouse ? '<th>'+esc(data.warehouse)+'库存</th>' : '';
    el.innerHTML='<table><tr><th>材料编码</th><th>材料名称</th><th>单位</th><th>单件用量</th>'+stock+'<th>操作</th></tr>'+
      data.rows.map(r=>'<tr><td>'+esc(r.mcode)+'</td><td>'+esc(r.mname)+'</td><td>'+esc(r.unit)+'</td><td>'+jxcUI.num(r.qty)+'</td>'+
        (stock ? '<td>'+jxcUI.num(r.stock_qty)+'</td>' : '')+'<td><button class="btn red">删除</button></td></tr>').join('')+'</table>'+
      (data.rows.length ? '' : '该成品暂无 BOM');
    el.querySelectorAll('button').forEach((b,i)=>{
      b.disabled=!editor.ready;
      b.onclick=()=>update(editor.change(data.rows[i],text=>confirm(text)));
    });
  }
  async function update(pending) {
    render();
    try { await pending; }
    catch(e) { alert(e.message); }
    finally { render(); }
  }
  mid.onchange=()=>{ editor.mid=Number(mid.value) || null; };
  qty.oninput=()=>{ editor.qty=qty.value; };
  add.onclick=()=>!editor.mid || editor.mid===editor.pid ? alert('请选择不同于成品的材料') : update(editor.change(null,text=>confirm(text)));
  refresh.onclick=()=>update(editor.load());
  pid.onchange=()=>{ editor.pid=Number(pid.value); update(editor.load('select')); };
  document.addEventListener('jxc-pane-show',()=>{ if (refresh.isConnected) update(editor.load('resume')); });
  await update(editor.load());
}

/* ================= 生产入库/领料 ================= */
async function _legacy_prodPage_unused(kind, title, bar, grid) {
  return kind === 'prod_in' ? prodInPage(bar, grid) : prodOutPage(bar, grid);
}
async function loadProdList() {
  const rows = await api('/api/productions');
  const el = $('prod_list');
  if (!el) return;
  let h = '<table><tr><th>单号</th><th>日期</th><th>类型</th><th>商品ID</th><th>仓库</th><th>数量</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.ptype) + '</td><td>' + r.pid + '</td><td>' + r.wid + '</td><td>' + jxcUI.num(r.qty) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
}

/* ================= MRP ================= */
function mrpTable(rows, history=false) {
  // 历史结果没有在用仓快照，不能用当前仓库状态补算。
  const legacy=history && rows.every(r=>!('active_stock' in r));
  if (!legacy && rows.some(r=>!Number.isFinite(r.active_stock))) throw new Error('在用仓库存不完整，请核对服务版本并重新查询');
  const stock=history?'运算时全仓库存':'全仓库存';
  const gap=legacy?'<th>缺口（全仓）</th>':'<th>在用仓库存</th><th>缺口</th>';
  return '<table><tr><th>编码</th><th>材料/商品</th><th>需求量</th><th>'+stock+'</th>'+gap+'<th>需求来源</th></tr>' +
    rows.map(r=>'<tr><td>'+esc(r.code)+'</td><td>'+esc(r.name)+'</td><td style="text-align:right">'+jxcUI.num(r.need)+'</td>' +
      '<td style="text-align:right">'+jxcUI.num(r.stock)+'</td>' +
      (legacy?'':'<td style="text-align:right">'+jxcUI.num(r.active_stock)+'</td>') +
      '<td style="text-align:right;color:'+(r.short>0?'#c0392b;font-weight:bold':'#27863f')+'">'+jxcUI.num(r.short)+'</td>' +
      '<td style="font-size:12px">'+esc(r.src)+'</td></tr>').join('')+'</table>';
}

async function mrpPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">MRP运算</b><span>待出库销售订单 · 一级 BOM · 不含损耗 · 仅抵扣在用仓库存</span>' +
    '<button class="btn" id="mrp_run">'+entryForms.icon('DataAnalysis')+' 运算</button>' +
    '<button class="btn green" id="mrp_save" disabled>'+entryForms.icon('FolderChecked')+' 保存运算结果</button>' +
    (navGuard('mrp_log',true)?'<button class="btn gray" id="mrp_history">'+entryForms.icon('Clock')+' 运算记录</button>':'') +
    '<span id="mrp_state" role="status"></span>';
  const run=$('mrp_run'), save=$('mrp_save'), state=$('mrp_state'), history=$('mrp_history');
  if (history) history.onclick=()=>entryForms.openQuery('mrp_log');
  let expected='', request=0, saving=false, unconfirmed=false;
  grid.innerHTML=mrpTable([]);
  function message(text, failed=false) {
    state.style.color=failed?'#b63426':'#265d4a';
    state.textContent=text;
    status(text);
  }
  document.addEventListener('jxc-pane-show',()=>{
    if (!run.isConnected) return;
    ++request;
    expected='';
    save.disabled=true;
    run.disabled=saving;
    grid.innerHTML=mrpTable([]);
    if (!unconfirmed) message(saving?'正在保存…':'请重新运算');
  });
  run.onclick=async ()=>{
    if (run.disabled) return;
    const id=++request;
    unconfirmed=false;
    run.disabled=save.disabled=true;
    expected='';
    grid.innerHTML=mrpTable([]);
    message('正在运算…');
    try {
      const data=await api('/api/mrp?review=1');
      if (id!==request || !run.isConnected) return;
      if (!data?.expected || !Array.isArray(data.rows)) throw new Error('未能核对运算结果，请刷新页面');
      const rows=data.rows;
      grid.innerHTML=mrpTable(rows);
      message(rows.length?`${rows.length} 项需求，${rows.filter(r=>r.short>0).length} 项缺料`:'暂无待出库订单');
      if (rows.length) expected=data.expected;
      save.disabled=!expected;
    } catch (e) {
      if (id===request && run.isConnected) message(e.message,true);
    } finally { if (id===request) run.disabled=false; }
  };
  save.onclick=async ()=>{
    if (save.disabled || !expected) return;
    const original=expected, id=++request;
    expected='';
    saving=run.disabled=save.disabled=true;
    message('正在保存…');
    try {
      const result=await api('/api/mrp/run','POST',{pid:0,qty:0,note:'汇总待出库订单'},original);
      if (!result?.num) throw Object.assign(new Error(),{uncertain:true});
      if (save.isConnected) message(id===request ? '已保存 '+result.num : '已保存，请核对运算记录');
    } catch (e) {
      if (!save.isConnected) return;
      grid.innerHTML=mrpTable([]);
      unconfirmed=!!e.uncertain;
      message(unconfirmed?'保存结果未确认，请先核对运算记录，避免重复保存。':id===request?e.message:'保存失败，请重新运算',true);
    } finally { saving=run.disabled=false; }
  };
}

/* ================= 修改密码 ================= */
async function changepwPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">修改密码</b>';
  grid.innerHTML = '<div style="padding:20px;max-width:440px"><div class="frm">' +
    '<label>原密码</label><input id="pw_old" type="password">' +
    '<label>新密码</label><input id="pw_new" type="password" autocomplete="new-password" placeholder="6 至 256 个字符">' +
    '<label>确认新密码</label><input id="pw_new2" type="password"></div>' +
    '<div class="dlgbtns"><button class="btn green" id="pw_save">保存</button></div></div>';
  $('pw_save').onclick = function() {
    if (pw_new.value !== pw_new2.value) { alert('两次新密码不一致'); return; }
    api('/api/changepassword', 'POST', { old: pw_old.value, new: pw_new.value })
      .then(function() { passwordChanged(); })
      .catch(function(e) { alert(e.message); });
  };
}
