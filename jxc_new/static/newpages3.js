/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次2: 报价单/客户协议价/材料领用计划/委外加工 ================= */

/* 委外类型并入 misc 体系 */
if (typeof MISC_TYPES !== 'undefined') {
  MISC_TYPES.wailiao = ['委外加工领料单', '委外加工领料', -1];
  MISC_TYPES.watui = ['委外加工退料单', '委外加工退料', 1];
  MISC_TYPES.wairu = ['委外加工入库单', '委外加工入库', 1];
}

/* ---- 销售报价单 ---- */
let QO_ITEMS = [];
async function quotePage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const whOpts = WAREHOUSES.map(function(w){ return '<option value="' + w.id + '">' + esc(w.name) + '</option>'; }).join('');
  bar.innerHTML = '<b style="color:#2b528c">销售报价单开单</b> <button class="btn gray" onclick="nav(\'quote\')">重置</button>';
  grid.innerHTML = '<div class="billhead"><label>日期</label><input id="b_date" type="date" value="' + today + '">' +
    '<label>客户</label><input id="b_customer" list="qlist"><datalist id="qlist"></datalist>' +
    '<label>仓库</label><select id="b_wid">' + whOpts + '</select>' +
    '<label>经手人</label><input id="b_keyman" value="' + esc(ME ? ME.realname : '') + '" style="width:90px"></div>' +
    '<div style="margin-top:8px"><button class="btn green" id="add_row">添加商品行</button><button class="btn" id="pick_row">从商品列表选择</button>' +
    '<div id="bill_items"></div>' +
    '<div class="totline"><span>金额合计: <b id="b_total">0.00</b></span><label style="font-size:13px">备注</label><input id="b_memo" style="width:180px"></div>' +
    '<div style="margin-top:10px;text-align:right"><button class="btn green" style="padding:9px 26px" id="save_bill">保存报价单</button></div>' +
    '<div style="margin-top:16px"><b style="color:#2b528c">报价单列表</b></div><div id="qolist"></div>';
  apiGet('/api/customers').then(function(rows){ const el = $('qlist'); if (el) el.innerHTML = rows.map(function(s){ return '<option value="' + esc(s.name) + '">'; }).join(''); });
  QO_ITEMS = []; addQoRow();
  $('add_row').onclick = function(){ addQoRow(); };
  $('pick_row').onclick = function(){ pickProduct(function(p) {
    const cust = $('b_customer').value.trim();
    if (cust) {
      api('/api/custprice/get?customer=' + encodeURIComponent(cust) + '&pid=' + p.id).then(function(r2) {
        const price = (r2 && r2.price != null) ? r2.price : p.price_sale;
        const row = QO_ITEMS.find(function(x){ return !x.pid; });
        if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = price; }
        else QO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: price });
        renderQo();
      });
    } else {
      const row = QO_ITEMS.find(function(x){ return !x.pid; });
      if (row) { row.pid = p.id; row.pcode = p.code; row.pname = p.name; row.price = p.price_sale; }
      else QO_ITEMS.push({ pid: p.id, pcode: p.code, pname: p.name, qty: 1, price: p.price_sale });
      renderQo();
    }
  }); };
  $('save_bill').onclick = function() {
    const items = pageDocumentLines(QO_ITEMS);
    if (!items.length) { alert('无有效明细'); return; }
    api('/api/quote', 'POST', { mdate: $('b_date').value, customer: $('b_customer').value.trim() || '未指定',
      wid: parseInt($('b_wid').value), keyman: $('b_keyman').value, memo: $('b_memo').value, items: items })
    .then(function(r) { alert('报价单已保存!\n单号: ' + r.num + '\n金额: ' + jxcUI.money(r.total)); nav('quote'); })
    .catch(function(e) { alert(e.message); });
  };
  loadQoList();
}
function addQoRow() { QO_ITEMS.push({ pid: 0, pcode: '', pname: '', qty: 1, price: 0 }); renderQo(); }
function renderQo() {
  const box = $('bill_items');
  let h = '<table><tr><th>编码</th><th>名称</th><th>数量</th><th>报价</th><th>金额</th><th>删除</th></tr>';
  QO_ITEMS.forEach(function(it, i) {
    h += '<tr><td><input value="' + esc(it.pcode) + '" onchange="QO_ITEMS[' + i + '].pcode=this.value"></td>' +
      '<td><input value="' + esc(it.pname) + '" style="width:160px" onchange="QO_ITEMS[' + i + '].pname=this.value"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="qty" value="' + esc(jxcUI.cell(it.qty)) + '" style="width:15ch" oninput="pageLineEdit(this,QO_ITEMS[' + i + '],calcQo)"></td>' +
      '<td><input type="text" inputmode="decimal" data-field="price" value="' + esc(jxcUI.cell(it.price)) + '" style="width:15ch" oninput="pageLineEdit(this,QO_ITEMS[' + i + '],calcQo)"></td>' +
      '<td class="line-amount" style="text-align:right">' + jxcUI.preview(() => jxcUI.money(pageLineTotal(it))) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px" onclick="QO_ITEMS.splice(' + i + ',1);renderQo()">删</button></td></tr>';
  });
  box.innerHTML = h + '</table>'; calcQo();
}
function calcQo() {
  $('b_total').textContent = jxcUI.preview(() => jxcUI.money(jxcUI.sum(QO_ITEMS, pageLineTotal)));
}
async function loadQoList() {
  const flow = entryForms.orderFlow('q_xs_quote');
  const rows = await api('/api/quote');
  const el = $('qolist');
  if (!el) return;
  let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>客户</th><th>金额</th><th>状态</th><th>操作员</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' +
      (flow.convert && r.status === '待下单' ? '<button class="btn green" data-to="' + esc(r.num) + '">' + flow.label + '</button> ' : '') +
      (flow.edit && r.status === '待下单' ? '<button class="btn red" data-del="' + esc(r.num) + '">删</button>' : '') + '</td>' +
      '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.customer) + '</td>' +
      '<td style="text-align:right">' + jxcUI.money(r.total) + '</td><td>' + esc(r.status) + '</td><td>' + esc(r.operator) + '</td></tr>';
  });
  el.innerHTML = h + '</table>';
  bindOrderConversions(el,rows,flow,loadQoList);
  el.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除报价单 ' + b.dataset.del + ' ?')) return;
      api('/api/quote/' + b.dataset.del, 'DELETE').then(function(){ loadQoList(); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 客户协议价与客户料号共用同一套核对和提交规则 ---- */
function customerItemEditor(key) {
  const price = key === 'custprice', field = price ? 'price' : 'partno';
  const base = '/api/' + key, review = base + '?review=1';
  const label = price ? '协议价' : '客户料号';
  const display = value => value == null || value === '' ? '空白' : price ? jxcUI.money(value) : value;
  return {
    price, field, label, display, title: price ? '客户协议价' : '客户料号维护',
    customer:'', pid:null, draft:'', viewCust:'', customers:[], products:[], rows:[], pair:null,
    request:0, loading:false, selecting:false, saving:false, masked:false, notice:'',
    get locked() { return this.masked || this.saving || this.loading || !!this.notice; },
    get ready() {
      return !this.locked && !this.selecting && !!this.draft.trim() && !!this.pair?.expected &&
        this.pair.customer === this.customer && this.pair.pid === this.pid;
    },
    get current() {
      if (this.masked || !this.pair) return '';
      return this.pair.id == null ? '尚未设置' : '当前' + label + '：' + display(this.pair[field]);
    },
    resume() {
      this.masked = true;
      this.rows = [];
      // 切回页面不能替代操作员核对冲突或丢失的保存回执。
      if (this.saving || this.notice) {
        this.notice ||= '请刷新后核对'+label+'。';
        return;
      }
      return this.load('resume');
    },
    async load(mode='refresh') {
      const refresh = mode==='refresh' || mode==='resume';
      if (this.saving || (!refresh && this.locked)) return;
      const expected = mode==='resume' && this.draft && this.pair?.expected;
      const request = ++this.request;
      this.notice = '';
      this.selecting = mode==='select';
      this.loading = !this.selecting;
      if (this.selecting) this.draft = '';
      if (mode!=='filter' && mode!=='resume') this.pair = null;
      if (!this.selecting) this.rows = [];
      try {
        if (refresh) {
          const [customers, products] = await Promise.all([apiGet('/api/customers?for_bill=1'), apiGet('/api/products?for_bill=1')]);
          if (request!==this.request) return;
          this.customers = Object.freeze(customers.map(c=>({value:c.name,label:c.name})));
          this.products = Object.freeze(products.map(p=>({value:p.id,code:p.code,name:p.name,
            label:p.code+' '+p.name+(price ? ' (售价'+jxcUI.num(p.price_sale)+')' : '')})));
          if (!this.customers.some(c=>c.value===this.customer)) this.customer = '';
          if (!this.customers.some(c=>c.value===this.viewCust)) this.viewCust = '';
          if (!this.products.some(p=>p.value===this.pid)) this.pid = null;
          if (!this.customer || !this.pid) this.draft = '';
        }
        const {customer, pid, viewCust} = this;
        const [rows, pair] = await Promise.all([
          this.selecting ? this.rows : apiGet(review + (viewCust ? '&customer='+encodeURIComponent(viewCust) : '')),
          mode==='filter' ? this.pair : customer && pid ? apiGet(review+'&customer='+encodeURIComponent(customer)+'&pid='+pid) : null
        ]);
        if (request!==this.request) return;
        if (!Array.isArray(rows) || rows.some(r=>!r.expected || !r.id || (viewCust && r.customer!==viewCust))) {
          throw new Error('列表未确认，请刷新后核对');
        }
        if (customer && pid) {
          if (expected && expected!==pair?.expected) throw new Error(label+'已变化，请刷新后核对');
          const product = this.products.find(p=>p.value===pid);
          if (!pair?.expected || pair.customer!==customer || pair.pid!==pid || !product ||
              product.code!==pair.code || product.name!==pair.name) throw new Error('客户或商品已变化，请刷新后核对');
          if (!viewCust || viewCust===customer) {
            const listed = rows.find(r=>r.pid===pid && r.customer===customer);
            if (listed?.expected !== (pair.id == null ? undefined : pair.expected)) throw new Error(label+'已变化，请刷新后核对');
          }
        }
        this.rows = Object.freeze(rows);
        this.pair = pair && Object.freeze(pair);
        if (refresh) this.masked = false;
      } catch (e) {
        if (request!==this.request) return;
        this.pair = null;
        this.rows = [];
        this.notice = '加载失败：'+e.message;
      } finally {
        if (request===this.request) this.loading = this.selecting = false;
      }
    },
    async change(row, ask) {
      if (this.locked || this.selecting || (row ? !this.rows.includes(row) : !this.ready)) return;
      const original = row || this.pair;
      const title = original.customer+'，'+original.code+' '+original.name+'，';
      const value = row ? null : price ? jxcUI.atLeast(this.draft,0) : this.draft;
      const before = original.id == null ? '未设置' : display(original[field]);
      this.saving = true;
      try {
        if (row || original.id != null || value===0) {
          const note = row ? '确认删除'+label+' '+before+'？' : label+'从 '+before+' 改为 '+display(value)+'？';
          if (!await ask(title+note, row ? '确认删除' : '确认保存')) return;
        }
        if (this.masked) return;
        const body = row ? null : {customer:original.customer,pid:original.pid,[field]:value};
        const result = await api(row ? base+'/'+row.id : base, row ? 'DELETE' : 'POST',body,original.expected);
        if (result?.ok!==1) throw Object.assign(new Error(),{uncertain:true});
        if (!row || row.id===this.pair?.id) this.draft = '';
      } catch (e) {
        this.pair = null;
        this.rows = [];
        this.notice = e.uncertain ? '处理结果未确认，请刷新核对'+label+'。' : e.message;
        return;
      } finally { this.saving = false; }
      await this.load(row && row.id!==this.pair?.id ? 'filter' : 'saved');
      return true;
    }
  };
}

function custPricePage(bar, grid) {
  return customerItemPage(bar, grid, 'custprice');
}

/* ---- 材料领用计划 ---- */
async function materialPlanField(id, receipt) {
  const rows = await api('/api/matplan/options');
  const opts = rows.map(p => `<option value="${esc(p.num)}">${esc([p.num,p.pname,p.warehouse,p.status].filter(Boolean).join(' · '))}</option>`);
  return `<label>材料领用计划</label><select id="${id}"><option value="">${receipt ? '有 BOM 的成品必选' : '未关联计划'}</option>${opts.join('')}</select>`;
}

async function matplanPage(bar, grid) {
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const products = await apiGet('/api/products?for_bill=1');
  const prodOpts = products.map(function(r){ return '<option value="' + r.id + '">' + esc(r.code) + ' ' + esc(r.name) + '</option>'; }).join('');
  grid.innerHTML = `<div style="padding:16px;max-width:1200px">
    <div id="mp_fields" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;align-items:end">
      <label>日期<input style="display:block;width:100%;margin-top:6px" id="b_date" type="date" value="${today}"></label>
      <label>成品<select style="display:block;width:100%;margin-top:6px" id="mp_pid">${prodOpts}</select></label>
      <label>生产数量<input style="display:block;width:100%;margin-top:6px" id="mp_qty" type="number" step="any" value="1"></label>
      <label>领料仓库<select style="display:block;width:100%;margin-top:6px" id="b_wid"></select></label>
      <label>备注<input style="display:block;width:100%;margin-top:6px" id="mp_memo"></label></div>
    <section id="mp_history"><div style="display:flex;align-items:center;gap:12px;margin:18px 0 12px">
      <h3>领料计划列表</h3>${entryForms.button('mp_refresh','刷新','Refresh')}</div>
      <div id="mp_rows" style="overflow:auto"></div></section></div>`;
  // 锁定已提交的输入区，计划列表仍可查单和转领料。
  const tools = entryForms.toolbar(bar,$('mp_fields'),{prefix:'mp',title:'材料领用计划',query:'q_plan',
    saveLabel:'生成领料计划',showNumber:true});
  tools.bindWarehouses('b_wid');
  const loadMplList=materialPlanList(grid,$('mp_refresh'),null,tools);
  let problem;
  $('mp_save').onclick = () => tools.run(async () => {
    problem?.close();
    try {
      const body={mdate:$('b_date').value, wid:Number($('b_wid').value), pid:Number($('mp_pid').value),
        qty:pageDecimal('mp_qty'), memo:$('mp_memo').value};
      if (!body.mdate || !body.wid || !body.pid || body.qty<=0) throw new Error('请核对日期、仓库、成品和生产数量');
      const result=await tools.postPlan(body);
      entryForms.documentChanged('/api/matplan/',result.num,'create');
      if (!tools.active()) return;
      tools.setDocument(result.num,'已保存',[]);
      entryForms.success((result.replayed?'已核实原计划 ':'已生成 ') + result.num + '，材料 ' + result.materials + ' 种');
      await loadMplList();
    } catch (e) {
      if (e.uncertain) {
        entryForms.documentChanged('/api/matplan/','','refresh');
        if (tools.active()) loadMplList();
        throw e;
      }
      if (tools.active()) problem=ElementPlus.ElMessage.error(e.message);
    }
  });
  await loadMplList();
}

// 开单和查询共用同一套列表、权限、弹窗与在途操作。刷新列表不能重置开单回执。
function materialPlanList(grid,refresh,search,tools) {
  const cfg=BQ_CFG.q_plan, area=tools ? $('mp_rows') : grid;
  const history=tools && $('mp_history'), fields=tools && $('mp_fields');
  let request, dialog, confirming=false, writing=false, loading=false, unconfirmed='';
  function clearDialog() {
    if (dialog) {
      dialog=null;
      dlgClose();
      $('dlg').replaceChildren();
    }
    if (confirming) {
      confirming=false;
      ElementPlus.ElMessageBox.close();
    }
  }
  async function load() {
    if (!refresh.isConnected) return;
    const current=request={};
    clearDialog();
    if (tools) {
      tools.setEntryAccess(false,false);
      history.hidden=false;
      area.innerHTML='<div id="mpl_list"></div>';
    } else {
      status('');
      $('bq_export')?.remove();
    }
    const list=tools ? $('mpl_list') : area;
    list.textContent=unconfirmed || (writing?'正在提交…':'正在查询…');
    if (writing || unconfirmed) return;
    const kw=search?.value.trim() || '';
    const params=tools?'workspace=entry':'workspace=query&kw='+encodeURIComponent(kw);
    loading=true;
    try {
      const data=await api(cfg.api+'?review=1&'+params);
      if (!refresh.isConnected || request!==current) return;
      if (!Array.isArray(data?.rows) || typeof data.can_read!=='boolean' || (!tools && !data.can_read)) {
        throw new Error('计划权限未确认，请刷新后核对。');
      }
      if (tools) {
        fields.style.display=data.can_create===true?'grid':'none';
        tools.setEntryAccess(data.can_create===true,data.can_read);
        if (!data.can_read) {
          area.replaceChildren();
          history.hidden=true;
          return;
        }
      } else if (data.can_export===true) {
        refresh.insertAdjacentHTML('afterend',entryForms.button('bq_export','导出全部计划报表','Download'));
        financeExport($('bq_export'),'matplan',()=>({}),'材料领用计划报表');
      }
      const rows=kw ? data.rows.filter(r=>cfg.cols.some(([key])=>String(r[key]??'').includes(kw))) : data.rows;
      render(list,rows,tools && data.can_convert===true);
      if (search) status(cfg.title+': '+rows.length+' 张');
    } catch(e) {
      if (refresh.isConnected && request===current) {
        if (fields) fields.style.display='none';
        list.textContent=e.message;
      }
    } finally { if (current===request) loading=false; }
  }
  function render(list,rows,convert) {
    const columns=cfg.cols.map(([,label])=>`<th>${esc(label)}</th>`).join('');
    const byNumber=new Map(rows.map(row=>[row.num,row]));
    const lines=rows.map(row=>{
      const num=esc(row.num);
      const cells=cfg.cols.map(([key])=>{
        if (key==='plan_qty') return `<td style="text-align:right">${jxcUI.num(row[key])}</td>`;
        return `<td>${esc(jxcUI.cell(key==='pname' ? row.pname || row.pid : row[key]))}</td>`;
      }).join('');
      return `<tr><td style="white-space:nowrap">
        <button class="btn" data-view="${num}">${tools?'明细':'查看'}</button>
        ${convert && row.status==='待领料'?`<button class="btn green" data-to="${num}">转领料</button>`:''}
        ${row.expected?`<button class="btn red" data-del="${num}">${entryForms.icon('Delete')} 删除</button>`:''}
        </td>${cells}</tr>`;
    });
    list.innerHTML=`<table><tr><th>操作</th>${columns}</tr>${lines.join('')}</table>`+
      (rows.length?'':'<div style="padding:10px;color:#888">无单据</div>');
    for (const button of list.querySelectorAll('button')) {
      button.onclick=()=>{
        if (writing || confirming || !button.isConnected) return;
        clearDialog();
        const current=dialog={};
        const active=()=>button.isConnected && dialog===current;
        if (button.dataset.view) return showMaterialPlan(button,active,change);
        if (button.dataset.to) return convertMaterialPlan(button,active,change,load);
        return remove(byNumber.get(button.dataset.del),active);
      };
    }
  }
  async function remove(row,active) {
    const message=`删除计划 ${row.num}？${row.pname || row.pid} × ${jxcUI.num(row.plan_qty)}，${row.warehouse}。不影响库存和账款。`;
    confirming=true;
    try {
      await ElementPlus.ElMessageBox.confirm(message,'删除计划',{type:'warning',confirmButtonText:'确认删除',cancelButtonText:'取消'});
    } catch { return; }
    finally { if (active()) confirming=false; }
    await change(row.num,'删除',active,()=>api(cfg.detail+encodeURIComponent(row.num),'DELETE',null,row.expected));
  }
  async function change(num,action,active,send,issueButton) {
    if (writing || !active()) return;
    writing=refresh.disabled=true;
    try {
      const result=await send();
      if (issueButton && result===undefined) {
        if (active()) return; // 取消相似领料确认，保留本次填写。
      } else {
        const valid=issueButton ? result?.plan_num===num && result.request_id===issueButton.issueId &&
          /^SCL\d{11,}$/.test(result.num) && ['待审核','已审核'].includes(result.audit) &&
          Number.isSafeInteger(result.materials) && result.materials>0 : result?.ok===1;
        if (!valid) throw Object.assign(new Error(),{uncertain:true});
        if (active() && window.frameElement?.style.display!=='none') {
          if (issueButton) alert(`领料单 ${result.num} `+(result.audit==='已审核'?'已审核':'待审核，审核后扣减原料库存'));
          else entryForms.success('已'+action+' '+num);
        }
      }
    } catch(e) {
      if (e.uncertain) unconfirmed=action+'结果未确认，请刷新后核对原计划。';
      else if (active()) ElementPlus.ElMessage.error(e.message);
    } finally { writing=refresh.disabled=false; }
    entryForms.documentChanged(cfg.detail,num,'refresh');
    await load();
  }
  refresh.onclick=()=>{ unconfirmed=''; return load(); };
  if (search) {
    search.oninput=load;
    grid.refreshQuery=()=>{ if (!loading && !writing && !unconfirmed) return load(); };
  }
  grid.onDocumentChange=path=>{ if (path===cfg.detail) load(); };
  document.addEventListener('jxc-pane-show',load);
  window.addEventListener('jxc-nav',()=>{
    document.removeEventListener('jxc-pane-show',load);
    clearDialog();
  },{once:true});
  return load;
}
async function showMaterialPlan(button,active,change) {
  const num=button.dataset.view;
  const url = '/api/matplan/' + encodeURIComponent(num);
  try {
    const d = await api(url);
    if (!active()) return;
    if (d?.head?.num!==num) throw new Error('计划单号不符，请重新查询。');
    const fmt = jxcUI.num;
    const stock=d.items.some(it=>it.stock_qty!=null);
    const snapshot=it=>!stock?[]:it.stock_qty==null?[null,null]:[it.stock_qty,Math.max(0,jxcAmount.moneySum(it.qty,-it.stock_qty))];
    const lines = d.items.map(it => `<tr><td>${esc(it.pname)} ${esc(it.unit || '')}</td>
      ${[it.qty,...snapshot(it),it.issued,it.returned,it.net,it.expected,it.variance].map(n=>`<td style="text-align:right">${n==null?'-':fmt(n)}</td>`).join('')}
      <td style="text-align:right">${jxcUI.money(it.amount)}</td></tr>`).join('');
    const docs = d.documents.map(doc=>`<tr><td>${esc(doc.kind)}</td><td>${esc(doc.num)}</td><td>${esc(doc.audit)}</td></tr>`).join('');
    dlgOpen(`<div style="max-width:85vw;overflow:auto">
      <h3>领料计划 ${esc(d.head.num)}</h3>
      <p style="margin:12px 0">${esc(d.head.status)} · 成品入库 ${fmt(d.received)} / ${fmt(d.head.plan_qty)} · 净领料估算金额 ¥${jxcUI.money(jxcAmount.sumText(d.items.map(it => it.amount)))}</p>
      <table style="white-space:nowrap"><tr><th>材料</th><th>计划用量</th>${stock?'<th>建单库存</th><th>建单缺口</th>':''}<th>已领</th><th>已退</th><th>净领</th><th>理论用量</th><th>差异</th><th>估算金额</th></tr>${lines}</table>
      <p style="margin:12px 0 16px;color:#526275">理论用量按已入库数量折算。差异为净领减理论用量，金额按领料均价估算。</p>
      ${docs ? `<table><tr><th>关联业务</th><th>单号</th><th>状态</th></tr>${docs}</table>` : '<p>暂无可见的关联单据</p>'}
      <div class="dlgbtns">${d.can_link===true ? '<input id="mp_issue" placeholder="已审核的生产领料单号"><button class="btn" id="mp_link">关联已有领料</button>' : ''}
      <button class="btn gray" id="mp_close">关闭</button></div></div>`);
    $('mp_close').onclick=()=>{ dlgClose(); $('dlg').replaceChildren(); };
    if ($('mp_link')) $('mp_link').onclick = async function() {
      if (this.disabled || !active() || !this.isConnected) return;
      const issue = $('mp_issue').value.trim();
      if (!issue) return $('mp_issue').focus();
      if (!confirm(`将领料单 ${issue} 关联到计划 ${d.head.num}？仅补关联，不再扣减库存。`)) return;
      this.disabled=$('mp_issue').disabled=$('mp_close').disabled=true;
      await change(num,'关联',active,()=>api(url+'/link','POST',{issue_num:issue}));
    };
  } catch(e) { if (active()) ElementPlus.ElMessage.error(e.message); }
}
async function submitIssue(path, body, button, active=()=>button.isConnected) {
  const payload = JSON.stringify(body);
  if (button.issuePayload !== payload) {
    button.issuePayload = payload;
    button.issueId = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8,'0')).join('');
  }
  body.request_id = button.issueId;
  try {
    return await api(path, 'POST', body);
  } catch (e) {
    if (!e.duplicate) throw e;
    if (!active() || !confirm(e.message + '\n\n确定另开一张领料单吗？')) return;
    return api(path, 'POST', {...body, duplicate_confirmation:e.duplicate});
  }
}
async function convertMaterialPlan(b,active,change,reload) {
  try {
    const rule = (await apiGet('/api/production_permissions')).prod_out;
    if (!active()) return;
    if (!rule.create) return reload();
    const depts = (await apiGet('/api/departments')).filter(d=>rule.scope!=='department' || rule.departments.includes(String(d.id)));
    if (!active()) return;
    dlgOpen(`<h3>转生产领料 · ${esc(b.dataset.to)}</h3><div class="frm">
      <label>领料日期</label><input type="date" id="mp_day" value="${esc($('b_date').value)}">
      <label>领料部门</label><select id="mp_dept"><option value="">请选择部门</option>${depts.map(d=>`<option value="${d.id}">${esc(d.name)}</option>`).join('')}</select>
      <label>领料人</label><input id="mp_receiver"></div>
      <div class="dlgbtns"><button class="btn gray" id="mp_cancel">取消</button><button class="btn green" id="mp_convert">生成待审核领料单</button></div>`);
    $('mp_cancel').onclick=()=>{ dlgClose(); $('dlg').replaceChildren(); };
    $('mp_convert').onclick = async function() {
      if (this.disabled || !active() || !this.isConnected) return;
      const dept = $('mp_dept').value, receiver = $('mp_receiver').value.trim(), mdate = $('mp_day').value;
      if (!dept || !receiver || !mdate) return alert('请填写日期、领料部门和领料人');
      const current=()=>active() && this.isConnected;
      const fields=$('dlg').querySelectorAll('input,select,button');
      fields.forEach(field=>{field.disabled=true;});
      try {
        const send=()=>submitIssue('/api/matplan/toling',{num:b.dataset.to,mdate,dept,receiver},this,
          ()=>current() && window.frameElement?.style.display!=='none');
        await change(b.dataset.to,'转领料',current,send,this);
      } finally { if (current()) fields.forEach(field=>{field.disabled=false;}); }
    };
  } catch(e) { if (active()) ElementPlus.ElMessage.error(e.message); }
}
