/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Keep decimal text intact through editing; validate before converting it for the API. */
const jxcUI = (() => {
  const num = jxcAmount.fmt;
  function money(value) {
    return padMoney(num(value));
  }
  function padMoney(text) {
    const digits = text.split('.')[1];
    return digits === undefined ? text + '.00' : text + (digits.length === 1 ? '0' : '');
  }
  function preview(calculate) {
    try { return calculate(); }
    catch (e) {
      if (e.name !== 'AmountError') throw e;
      return '请核对数值';
    }
  }
  function sum(rows, read) { return jxcAmount.moneySumArray(rows.map(read)); }
  function sumText(rows, read, currency = false) {
    const text = jxcAmount.sumText(rows.map(read));
    return currency ? padMoney(text) : text;
  }
  function cell(value) { return typeof value === 'number' ? num(value) : value; }
  function column(row, col, value) { return cell(value); }
  function atLeast(value, minimum) {
    const number = jxcAmount.check(value);
    if (number < minimum) throw new jxcAmount.AmountError('数值不能低于 ' + num(minimum));
    return number;
  }
  function checkedFields(source, fields) {
    return Object.fromEntries(fields.map(k => [k, jxcAmount.check(source[k])]));
  }
  function today(offset=0) {
    const day = new Date();
    day.setDate(day.getDate()+offset);
    return new Date(day.getTime()-day.getTimezoneOffset()*60000).toISOString().slice(0,10);
  }
  function inventoryDates(prefix, load) {
    const preset = $(prefix+'_days'), start = $(prefix+'_d1'), end = $(prefix+'_d2');
    for (const [value, label] of [['30','最近30天'],['7','最近7天'],['0','今天'],
      ['month','本月'],['all','全部'],['','自定义']]) {
      preset.add(new Option(label, value));
    }
    function apply() {
      const key = preset.value;
      if (!key) return;
      end.value = key === 'all' ? '' : today();
      start.value = key === 'month' ? end.value.slice(0,8)+'01' :
        key === '30' || key === '7' ? today(1-Number(key)) : end.value;
    }
    apply();
    preset.onchange = () => { apply(); return load(); };
    start.onchange = end.onchange = () => { preset.value = ''; return load(); };
  }
  function notify(event) {
    const err = event.reason || event.error;
    if (err?.name !== 'AmountError') return;
    event.preventDefault();
    ElementPlus.ElMessage.error(err.message);
  }
  window.addEventListener('error',notify);
  window.addEventListener('unhandledrejection',notify);
  return Object.freeze({num, money, preview, sum, sumText, cell, column, atLeast, checkedFields, today, inventoryDates});
})();

// 开单只选在用仓。完整列表仍供历史单据、打印和查询使用。
const billWarehouses = (() => {
  function checked(rows) {
    return Array.isArray(rows) && rows.every(w=>Number.isSafeInteger(w?.id) && w.id>0 &&
      typeof w.name==='string' && w.name.trim() && [0,1,null].includes(w.stop)) ? rows : null;
  }
  function preferred(rows) {
    const id = window.jxcDefaultWid;
    return rows.find(w=>!w.stop && (!id || String(w.id)===id))?.id ?? null;
  }
  function fill(field, destination=false) {
    const rows = checked(WAREHOUSES);
    const active = rows?.filter(w=>!w.stop) || [];
    const selected = destination ? null : preferred(active);
    field.replaceChildren();
    if (!selected) {
      const text = !rows?.length ? '仓库未载入' : !active.length ? '没有在用仓库' :
        destination ? (active.length===1 ? '无其他在用仓库' : '请选择调入仓库') : '默认仓库不可用，请选择';
      const placeholder = new Option(text,'',true,true);
      placeholder.disabled = true;
      field.add(placeholder);
    }
    for (const w of active) field.add(new Option(w.name,String(w.id),false,w.id===selected));
    field.required = true;
  }
  function restore(field, wid) {
    fill(field);
    field.value = String(wid);
    if (field.value) return;
    const old = checked(WAREHOUSES)?.find(w=>w.id===wid);
    const text = old ? old.name+'（已停用）' : '原仓库'+(wid ?? '')+'（待核对）';
    const option = new Option(text,String(wid ?? ''),false,true);
    option.disabled = true;
    field.add(option);
  }
  function valid(field) {
    return !!field.value && !field.selectedOptions[0]?.disabled;
  }
  return {checked,preferred,fill,restore,valid};
})();

/* Shared line editor for the non-Vue document pages. */
const entryForms = (() => {
  const { money, num, preview, sumText } = jxcUI;
  const lineTotal = it => jxcAmount.line(jxcAmount.check(it.qty), jxcAmount.check(it.price), it.discont ?? 100);
  const icons = new Map();
  function icon(name) {
    if (!icons.has(name)) {
      const holder = document.createElement('i');
      Vue.render(Vue.h(ElementPlusIconsVue[name]), holder);
      icons.set(name, `<i class="el-icon" aria-hidden="true">${holder.innerHTML}</i>`);
      Vue.render(null, holder);
    }
    return icons.get(name);
  }

  function button(id, label, glyph, primary = false) {
    return `<button type="button" id="${id}" class="el-button${primary ? ' el-button--primary' : ''}">${icon(glyph)}<span>${esc(label)}</span></button>`;
  }

  let feedback;
  function success(message) {
    feedback?.close();
    feedback = ElementPlus.ElMessage.success({message,customClass:'entry-feedback',duration:2200});
  }

  function openQuery(page) {
    if (!navGuard(page)) return;
    // Keep the document (including unsaved lines) in its own workspace tab.
    if (window.parent !== window && window.parent.nav) {
      const tab = window.parent.document.querySelector(`iframe[src*="pg=${page}&"]`)?.contentWindow;
      const grid = tab?.document.getElementById('grid');
      if (tab?.__JXC_CUR_PG && tab.__JXC_CUR_PG !== page) {
        if (grid?.canLeaveEntry && !grid.canLeaveEntry()) return;
        if (tab !== window) window.parent.nav(page);
        return tab.nav(page);
      }
      window.parent.nav(page);
      if (tab?.__JXC_CUR_PG === page) grid?.refreshQuery?.();
    } else nav(page);
  }

  function documentChanged(path, number, change) {
    for (const tab of window.parent.OPEN_TABS || []) {
      const pane = tab.iframe?.contentWindow;
      if (pane && pane !== window) pane.document.getElementById('grid')?.onDocumentChange?.(path,number,change);
    }
  }

  async function printDocument(title, path, num, returned, expected, transfer) {
    const preview = window.open('', '_blank');
    if (!preview) return alert('请允许本页打开打印窗口');
    try {
      const detail = await apiGet(path + encodeURIComponent(num));
      const {head,items} = detail;
      if (transfer) checkTransferReadback(detail,num,transfer);
      if (expected && expected!==head.expected) throw new Error('原单已变更，请重新核对');
      const warehouse = id => WAREHOUSES.find(w=>w.id===id)?.name || id;
      const subtitle = [num, head.mdate, returned ? '已退货' : head.audit, head.wid_name || warehouse(head.wid),
        warehouse(head.wid_to), head.dept, head.receiver, head.customer || head.supplier || head.partner || head.reason,
        head.plan_num, transfer && head.keyman ? '经手人：'+head.keyman : head.keyman, head.memo].filter(Boolean).join(' · ');
      if (!items.length && head.btype==='盘点') {
        return await printGrid({preview,title,subtitle,cols:[['detail','盘点结果']],rows:[{detail:'无库存差异'}],
          showCount:false,tpl:{showTotal:false}});
      }
      const rows = items.map(it=>({...it,total:it.total ?? (it.price==null ? null : lineTotal(it))}));
      const cols = [['pcode','商品编号'],['pname','商品名称'],['unit','单位'],['qty','数量','r'],
        ['price','单价','r'],['total','金额','r'],['memo','备注']].filter(([key])=>rows.some(it=>it[key]!=null && it[key]!==''));
      await printGrid({preview,title,subtitle,cols,rows,numeric:label=>['数量','金额'].includes(label)});
    } catch (e) {
      preview.close();
      ElementPlus.ElMessage.error('打印失败，' + e.message);
    }
  }

  function checkTransferReadback(detail,num,body) {
    checkMiscDetail(detail,'调拨',num);
    const {head,items} = detail;
    if (!transferContentMatches({...head,memo:head.reason,items},body))
      throw new Error('调拨单内容不匹配，请重新查询');
  }

  async function postVerified(path, body, canRead, lookup, matches, warning, validNumber = () => true, field = 'num') {
    const id = Array.from(crypto.getRandomValues(new Uint32Array(4)), n=>n.toString(16).padStart(8,'0')).join('');
    const valid = r => typeof r?.[field]==='string' && r[field].trim() && validNumber(r[field],r,id);
    try {
      const result = await api(path,'POST',{...body,request_id:id});
      if (valid(result)) return result;
    } catch (e) {
      if (!e.uncertain) throw e;
    }
    // 旧服务器可能忽略请求号，断线后只核对回执，绝不自动重发。
    if (canRead) {
      const r = await api(lookup+id).catch(()=>null);
      if (r?.request_id===id && r.replayed===true && valid(r) && matches(r)) return r;
    }
    throw Object.assign(new Error(warning),{uncertain:true});
  }

  function orderFlow(key) {
    const kind = {q_cg_order:'purchase',q_xs_order:'sale',q_xs_quote:'quote'}[key];
    if (!kind) return null;
    const purchase = kind==='purchase', quote = kind==='quote';
    const target = purchase?'purchase':'sale';
    const edit = navGuard(key,true) && navGuard(quote?'quote':kind+'_order',true);
    const label = purchase?'转采购入库':'转销售出库';
    return {kind,edit,convert:edit && navGuard(target,true),label,
      states:purchase?['待入库','已入库']:quote?['待下单','已下单']:['待出库','已出库']};
  }

  async function convertOrder(flow, row) {
    if (!flow?.convert || row.status!==flow.states[0]) return;
    const {kind,label} = flow, purchase = kind==='purchase';
    const mdate = jxcUI.today(), party = purchase?row.supplier:row.customer;
    if (!confirm(`${label}？\n${row.num} · ${party} · ${jxcUI.money(row.total)} 元\n${mdate} 整单转入，立即${purchase?'增加库存并记应付':'扣减库存并记应收'}。`)) return;
    const body = {num:row.num,mdate};
    const path = kind==='quote'?'/api/quote/tosale':`/api/porder/${kind}/tobill`;
    const saved = await postVerified(path,body,navGuard(purchase?'q_cg_in':'q_xs_out',true),
      `/api/order-receipt/${kind}?request_id=`,r=>r.kind===kind,
      '转单结果未确认，请先核对来源单和出入库记录，避免重复过账。',
      (_,r,id)=>conversionMatches(r,kind,body,row.total,id),'billnum');
    success((saved.replayed?'已核实原单 ':'已生成') + (purchase?'采购入库单 ':'销售出库单 ') + saved.billnum);
    return saved;
  }

  function postFunds(path, body, canRead = true) {
    const btype = body.btype || body.ietype;
    return postVerified(path,body,canRead,'/api/bank/receipt?btype='+encodeURIComponent(btype)+'&request_id=',
      r=>r.btype===btype && r.amount===body.amount,'资金入账结果未确认，请先核对原单或银行流水，避免重复入账。');
  }

  function postInvoice(form, canRead) {
    feedback?.close();
    const body = {...form,amount:jxcAmount.check(form.amount),billnum:form.billnum.trim(),invoicenum:form.invoicenum.trim()};
    if (!body.partner || !body.mdate) throw new Error('请选择往来单位和开票日期');
    if (body.amount<=0) throw new Error('发票金额必须大于零');
    const number = body.itype==='客户发票' ? /^KP\d{11,}$/ : /^GP\d{11,}$/;
    return postVerified('/api/invoices',body,canRead,'/api/invoices/receipt?itype='+encodeURIComponent(body.itype)+'&request_id=',
      r=>['itype','partner','amount','mdate','billnum','invoicenum'].every(k=>r[k]===body[k]),
      '发票登记结果未确认，请先核对发票记录，避免重复登记。',num=>number.test(num));
  }

  // Reviewed inventory documents are operable only after their own actions have loaded.
  function toolbar(bar, grid, options) {
    const {prefix, title, query, path, rule, audit, hint, onStockChange} = options;
    const page = window.__JXC_CUR_PG;
    const returned = query==='q_xs_ret' || query==='q_cg_ret';
    const reviewedMisc = ['q_qt_in','q_qt_out'].includes(query);
    const direct = options.directMisc;
    const versioned = path==='/api/production/' || reviewedMisc || !!direct;
    const posted = path==='/api/miscq/';
    let submittedTransfer;
    let canQuery = query && navGuard(query,true) && (!rule || rule.read);
    const canPrint = path && canQuery;
    function postOrder(key,body) {
      const endpoint = path.slice(0,-1);
      return postVerified(endpoint,body,canQuery,endpoint+'/receipt?request_id=',
        r=>r.kind===key,title+'保存结果未确认，'+(canQuery?'请先核对原单。':'请联系有查询权限的同事核对。'),
        (_,r,id)=>orderMatches(r,key,body,id));
    }
    function postMisc(key,body) {
      const endpoint = '/api/misc/'+key;
      return postVerified(endpoint,body,canQuery,endpoint+'/receipt?request_id=',
        r=>r.kind===key,title+'保存结果未确认，请先核对原单和库存流水，避免重复过账。',
        (_,r,id)=>miscMatches(r,key,body,id));
    }
    function postCount(body) {
      return postVerified('/api/check',body,canQuery,'/api/check/receipt?request_id=',
        r=>r.kind==='check','盘点保存结果未确认，请先核对盘点单和库存流水。',
        (_,r,id)=>countMatches(r,body,id));
    }
    function postPlan(body) {
      return postVerified('/api/matplan',body,canQuery,'/api/matplan/receipt?request_id=',
        r=>r.kind==='matplan',canQuery?'计划生成结果未确认，请先核对计划列表。':'计划生成结果未确认，请联系有查询权限的同事核对。',
        (number,r,id)=>{
          if (!/^JH\d{11,}$/.test(number) || !Number.isSafeInteger(r.materials) || r.materials<1) return false;
          if (Object.keys(r).length===2) return true; // 旧服务直接返回单号和材料种数。
          return r.kind==='matplan' && r.request_id===id &&
            ['mdate','wid','pid','qty','memo'].every(key=>r[key]===body[key]);
        });
    }
    function postTransfer(body) {
      return postVerified('/api/transfer',body,canQuery,'/api/transfer/receipt?request_id=',
        r=>r.kind==='transfer','调拨结果未确认，请先核对调拨单和两仓流水，避免重复调拨。',
        (_,r,id)=>transferMatches(r,body,id));
    }
    function postProductionIn(body) {
      return postVerified('/api/production/in_batch',body,canQuery,'/api/production/in-receipt?request_id=',
        r=>r.kind==='prod_in','生产入库结果未确认，请先查询原单，避免重复入库。',
        (_,r,id)=>productionInMatches(r,body,id,canQuery));
    }
    function postReturn(body) {
      const sale = query==='q_xs_ret';
      const kind = sale ? 'sale_return' : 'purchase_return';
      const total = jxcAmount.moneySumArray(body.items.map(lineTotal));
      return postVerified('/api/'+kind,body,canQuery,'/api/trade-receipt/'+kind+'?request_id=',
        r=>r.kind===kind && r.total===total && (sale ? /^XT\d{11,}$/ : /^CT\d{11,}$/).test(r.num),
        '退货结果未确认，请先核对原单及库存流水，避免重复退货。');
    }
    const saveId = options.saveId || prefix + '_save';
    const withState = !!path;
    bar.innerHTML = `<div class="entry-heading"><b>${esc(title)}</b>
      ${withState || options.showNumber ? `<span class="entry-state" role="status" id="${prefix}_badge">待保存</span>` : ''}
      ${hint ? `<span class="entry-hint" id="${prefix}_hint">${esc(hint)}</span>` : ''}
      </div><div class="entry-actions">
      ${options.extra || ''}
      ${canPrint ? button(prefix+'_print','打印','Printer') : ''}
      ${!rule || rule.create ? button(prefix+'_reset','重置','Refresh') : ''}
      ${canQuery ? button(prefix+'_query','单据查询','Search') : ''}
      <div class="entry-commit">
        ${audit && canQuery && (!rule || rule.audit) ? button(prefix+'_audit','审核','CircleCheck') : ''}
        ${audit && canQuery && (!rule || rule.reverse) ? button(prefix+'_unaudit','反审','RefreshLeft') : ''}
        ${button(saveId,options.saveLabel || '保存','Check',true)}
      </div>
      </div>`;
    const get = name => $(prefix+'_'+name);
    const save = $(saveId), badge = get('badge'), print = get('print'), reset = get('reset');
    const approve = get('audit'), reverse = get('unaudit');
    let num = '', state = '待保存', busy = false, dirty = false, actions = ['edit'], stale = false, refreshPending = false;
    let uncertain = false, periodClosed = false, expected, entryAllowed = true, draftBlocked = false;
    const active = () => save.isConnected;
    const locked = () => !entryAllowed || draftBlocked || busy || uncertain || stale || !actions.includes('edit');
    function blockDraft(blocked) {
      draftBlocked = blocked;
      sync();
    }
    function setEntryAccess(create, read) {
      entryAllowed = create;
      canQuery = read;
      const lookup = get('query');
      if (lookup) {
        lookup.disabled = !read;
        lookup.style.display = read ? '' : 'none';
      }
      sync();
    }
    let warehouses = [];
    function bindWarehouses(...ids) {
      warehouses = ids.map($);
      const [source,target] = warehouses;
      billWarehouses.fill(source);
      if (target) billWarehouses.fill(target,true);
      function update() {
        if (target) {
          if (source.value===target.value) target.value='';
          for (const option of target.options) option.disabled = !option.value || option.value===source.value;
        }
        sync();
      }
      for (const field of warehouses) field.addEventListener('change',update);
      update();
    }
    function sync() {
      if (!active()) return;
      const readOnly = locked();
      if (badge) {
        badge.textContent = uncertain ? '待核对' : periodClosed ? state+' · 已结账' :
          dirty && !stale ? (state==='已审核' ? '已审核，修改未保存' : '未保存修改') : state;
        if (options.showNumber && num) badge.textContent += ' ' + num;
        badge.classList.toggle('approved',!dirty && ['已审核','已保存','已退货'].includes(state));
      }
      if (reset) reset.disabled = busy || !entryAllowed;
      if (print) print.disabled = draftBlocked || busy || uncertain || !num || dirty || stale || state==='载入失败';
      if (approve) approve.disabled = busy || uncertain || stale || dirty || !num || state!=='待审核' || !actions.includes('audit');
      if (reverse) reverse.disabled = busy || uncertain || stale || !num || state!=='已审核' || !actions.includes('reverse');
      save.disabled = readOnly || !warehouses.every(billWarehouses.valid);
      // Preserve fields that were already disabled, e.g. receiver before choosing a department.
      for (const field of grid.querySelectorAll(readOnly ? 'input:enabled,select:enabled,button:enabled' : '[data-entry-lock]')) {
        field.disabled = readOnly;
        field.toggleAttribute('data-entry-lock', readOnly);
      }
    }
    function changed() {
      if (num && !dirty && !locked()) { dirty = true; sync(); }
    }
    async function run(fn) {
      if (!entryAllowed || draftBlocked || busy || uncertain || stale || !active()) return;
      busy = true;
      sync();
      try { await fn(); }
      catch (e) {
        if ((versioned || posted) && e.stale) expire();
        if (e.uncertain && (options.funds || options.postedMisc || returned || versioned || ['ck','tr','mp','po','qo'].includes(prefix))) {
          uncertain = true;
          state = '待核对';
          if (!versioned) save.querySelector('span').textContent = '待核对';
        }
        if (state==='载入中') state = '载入失败';
        if (active()) alert(e.message);
      }
      finally {
        busy = false;
        if (refreshPending && active() && !stale) {
          refreshPending = false;
          await run(()=>refresh(num));
        } else sync();
      }
    }
    function expire(message = '原单已修改，请重新查询') {
      feedback?.close();
      stale = true;
      setDocument(num,message,[],true);
    }
    function setDocument(number, status, allowed, keepChanges = false, closed = false, version) {
      num = number;
      state = status;
      expected = version;
      periodClosed = closed;
      if (!keepChanges) dirty = false;
      if (periodClosed || (!canQuery && number)) actions = [];
      else if (rule || versioned || posted || allowed) actions = allowed || [];
      else if (!audit) actions = options.editable ? ['edit'] : [];
      else actions = status==='待审核' ? ['edit','audit'] : status==='已审核' ? ['reverse'] : [];
      if (options.createOnly) actions = actions.filter(a=>a!=='edit');
      if (versioned && actions.length && !/^[0-9a-f]{64}$/.test(expected)) return expire('缺少原单版本，请重新查询');
      sync();
    }
    async function saved(number, status = audit ? '待审核' : returned ? '已退货' : '已保存', change = 'edit', version, submitted) {
      if (num) documentChanged(path,number,change);
      if (stale) return false;
      if (prefix==='tr' && submitted) submittedTransfer = submitted;
      setDocument(number,status,undefined,change==='audit',false,version);
      await refresh(number,false,submitted);
      return !stale && state!=='载入失败';
    }
    async function refresh(number,fromQuery = true,submitted) {
      if (rule?.read || ((versioned || posted) && canQuery) || fromQuery) {
        try {
          const detail = await apiGet(path + encodeURIComponent(number));
          if (!active() || stale) return;
          const {head,items} = detail;
          if (posted) {
            if (submittedTransfer) checkTransferReadback(detail,number,submittedTransfer);
            else checkMiscDetail(detail,prefix==='ck'?'盘点':'调拨',number);
            if (!fromQuery && (head.audit!==state || expected && expected!==head.expected)) return expire();
          }
          // A later read may already describe another edit. Never pair it with our old lines.
          if (direct) {
            checkMiscDetail(detail,stockLabels[direct],number);
            if (!submitted || !miscTotalMatches(head,submitted) || !miscContentMatches({...head,items},direct,submitted) ||
                expected!==head.expected) return expire();
            options.onReadback(head,items);
            const allowed = options.editable ? directStockActions(head) : [];
            setDocument(number,'已保存',allowed,true,head.period_closed,head.expected);
          } else if (versioned) {
            if (head.num!==number || head.audit!==state || !Array.isArray(items) || !items.length ||
                !Array.isArray(head.actions) ||
                (head.actions?.length && (!expected || expected!==head.expected))) return expire();
            if (expected && expected===head.expected) options.onReadback(head,items);
          }
          if (!direct) setDocument(number,head.audit,posted?postedStockActions(head):head.actions,true,head.period_closed,head.expected);
        } catch (e) {
          if (!active() || stale) return;
          setDocument(number,'载入失败',[],true);
          ElementPlus.ElMessage.warning('单据状态刷新失败，请重新查询原单。' + e.message);
        }
      }
      if (active() && onStockChange && !dirty) {
        try { await onStockChange(); }
        catch (e) { if (active()) ElementPlus.ElMessage.warning('库存刷新失败，' + e.message); }
      }
    }
    function changeAudit(next) {
      if (periodClosed || (posted && !actions.includes(next==='已审核'?'audit':'reverse'))) return;
      return run(async () => {
        let result;
        try { result = await api(path + encodeURIComponent(num) + '/audit','POST',{status:next},expected); }
        catch (e) {
          if (e.message.includes('已结账')) {
            if (versioned || posted) expire('已结账，请重新查询');
            else refreshPending = true;
          }
          throw e;
        }
        if (!active()) return;
        if ((posted || reviewedMisc) && !stockAuditMatches(result,num,expected,next,posted))
          return expire(result?.unchanged?'状态已变化，请重新查询':'审核结果未确认，请重新查询');
        if (versioned && (result?.ok!==1 || result.unchanged)) return expire('状态已变化，请重新查询');
        if (await saved(num,next,'audit',result?.expected) && active()) success(next==='已审核' ? '已审核' : '已反审');
      });
    }
    if (print) print.onclick = () => printDocument(title,path,num,returned,expected,submittedTransfer);
    if (reset) reset.onclick = () => {
      if (uncertain && !confirm('上次提交结果未确认。已核对原单或流水，仍要重置吗？')) return;
      if (warehouses.length) WAREHOUSES = [];
      nav(page);
    };
    if (canQuery) get('query').onclick = () => openQuery(query);
    if (approve) approve.onclick = () => changeAudit('已审核');
    if (reverse) reverse.onclick = () => changeAudit('待审核');
    if (withState) {
      grid.oninput = e => { if (e.target.closest('.entry-fields,#be_items,.paired-fields')) changed(); };
      grid.onchange = grid.oninput;
      grid.onentrychange = changed;
      grid.canLeaveEntry = () => !busy && (!(dirty || (!num && grid.querySelector('[data-line]'))) ||
        confirm('当前单据有未保存的修改，放弃修改并返回查询吗？'));
      // A review cycle also invalidates drafts, even after a reversal.
      grid.onDocumentChange = (source,number,change) => {
        if (!active() || source!==path || number!==num || !num) return;
        if (versioned || change==='delete' || change==='edit') {
          expire(change==='delete' ? '已删除' : undefined);
        } else if (busy) refreshPending = true;
        else if (!stale) run(()=>refresh(num));
      };
    }
    sync();
    return {run, saved, setDocument, setEntryAccess, blockDraft, active, postOrder, postReturn, postProductionIn, postTransfer, postCount, postPlan, postMisc, bindWarehouses,
      get editable() { return active() && !locked(); },
      get expected() { return expected; }};
  }

  // The selected record may disappear when a status or date filter changes.
  function listActions(bar, path) {
    const title = bar.querySelector('b');
    const buttons = Array.from(bar.querySelectorAll('button'));
    const add = bar.querySelector('[data-act="add"]');
    const remove = bar.querySelector('[data-act="del"],#mq_del');
    const heading = document.createElement('div');
    heading.className = 'entry-heading';
    heading.append(title);
    const group = document.createElement('div');
    group.className = 'entry-actions';
    for (const control of buttons) {
      const glyph = {add:'Plus',del:'Delete',exp:'Download',close:'Close',names:'Setting'}[control.dataset.act] || 'Delete';
      const type = control===add ? ' el-button--primary' : control===remove ? ' el-button--danger is-plain' : '';
      control.className = 'el-button'+type;
      control.innerHTML = icon(glyph)+'<span>'+esc(control.textContent.trim())+'</span>';
      group.append(control);
    }
    if (path) group.insertAdjacentHTML('beforeend',button('list_audit','审核','CircleCheck')+button('list_unaudit','反审','RefreshLeft'));
    group.append(add);
    bar.replaceChildren(heading,group);
    group.querySelector('[data-act="close"]').onclick = () => {
      const index = window.parent.OPEN_TABS?.findIndex(tab=>tab.iframe===window.frameElement);
      if (index>=0) window.parent.document.querySelector(`[data-tab-close="${index}"]`)?.click();
      else history.back();
    };
    const approve = $('list_audit'), reverse = $('list_unaudit');
    const posted = path==='/api/miscq/';
    let selected, busy = false;
    function select(row) {
      selected = row;
      const locked = busy || !row || row.period_closed;
      const denied = action => locked || (posted && !postedStockActions(row).includes(action));
      remove.disabled = denied('delete') || (['/api/income_expense/','/api/fundbill/'].includes(path) && row.audit!=='待审核');
      if (approve) approve.disabled = denied('audit') || (row.audit || '待审核')!=='待审核';
      if (reverse) reverse.disabled = denied('reverse') || row.audit!=='已审核';
    }
    select(null);
    async function submit(next) {
      if (busy || !selected || selected.period_closed) return;
      const num = selected.num, expected = posted ? selected.expected : undefined;
      if (posted && !postedStockActions(selected).includes(next==='已审核'?'audit':'reverse')) return;
      busy = true;
      select(selected);
      try {
        const result=await api(path+encodeURIComponent(num)+'/audit','POST',{status:next},expected);
        if (posted && !stockAuditMatches(result,num,expected,next,true))
          throw new Error(result?.unchanged?'单据状态已变化，未重复操作':'审核结果未确认，请重新查单');
        documentChanged(path,num,'audit');
        if (!group.isConnected) return;
        select(null);
        await $('grid').refreshQuery();
        success(next==='已审核' ? '已审核' : '已反审');
      } catch (e) {
        alert(e.message);
        if (posted) documentChanged(path,num,'edit');
        if ((posted || e.message.includes('已结账')) && group.isConnected) {
          select(null);
          await $('grid').refreshQuery();
        }
      }
      finally { busy=false; select(selected); }
    }
    if (approve) approve.onclick=()=>submit('已审核');
    if (reverse) reverse.onclick=()=>submit('待审核');
    return {select, toggle:()=>selected?.audit==='已审核' ? reverse.click() : approve.click()};
  }

  function detail(prefix) {
    return `<div class="entry-quick">
      <strong class="entry-subtitle">商品明细 <small id="entry-count">0 项</small></strong>
      <div class="entry-search">${icon('Search')}<input id="be_quick" aria-label="搜索商品" placeholder="名称、编号、条码或拼音码"></div>
      <label for="be_qty">数量</label><input id="be_qty" type="number" step="any" value="1">
      <button class="btn green" id="be_addq">${icon('Plus')}添加</button>
      <button class="btn" id="be_pick">${icon('Goods')}选择商品</button>
    </div>
    <div id="be_items"></div>
    <div class="entry-total"><span>合计数量 <b id="${prefix}_tqty">0</b></span>
      ${prefix==='tr' ? '' : `<span>合计金额 <b class="entry-money">¥ <span id="${prefix}_tamt">0.00</span></b></span>`}
    </div>`;
  }

  function selectRow(row) {
    if (row.hasAttribute('aria-current')) return;
    row.closest('table').querySelector(':scope > tbody > tr[aria-current]')?.removeAttribute('aria-current');
    row.setAttribute('aria-current','true');
  }

  // Only native business tables. Components and guarded master lists own their selection.
  function selectCell(event) {
    const row = event.target.closest('tbody > tr > td')?.parentElement;
    if (!row?.isConnected || row.closest('.el-table,.el-descriptions,.el-picker-panel,#tpl_canvas,[data-managed-selection]')) return;
    selectRow(row);
  }
  for (const id of ['grid','dlg']) {
    const container = document.getElementById(id);
    container?.addEventListener('click',selectCell);
    container?.addEventListener('focusin',selectCell);
  }

  // A product can appear more than once. Keep the line object, not its SKU or position.
  const currentLines = new WeakMap();
  function lines(prefix, items, render, options = {}) {
    const box = $('be_items');
    $('grid').onentrychange?.();
    const priced = prefix !== 'tr';
    const stock = options.stock;
    const memo = options.memo;
    const cols = ['序号','商品编号','商品名称','单位'];
    if (priced) cols.push('规格');
    cols.push('数量');
    if (priced) cols.push(options.priceLabel || '单价', '金额');
    if (stock) cols.push('库存');
    if (memo) cols.push('备注');
    cols.push('操作');
    const numeric = ['数量','单价','报价','入库成本','金额','库存'];
    const headers = cols.map(c=>`<th class="${numeric.includes(c)?'num':''}">${c}</th>`).join('');
    const rows = items.map((it,i) => {
      function field(key, label) {
        const number = key !== 'memo';
        return `<td><input data-field="${key}" aria-label="第${i+1}行${label}" ${
          number ? 'type="number" required step="any" inputmode="decimal"' : 'placeholder="选填"'
        } value="${esc(String(number ? jxcUI.cell(it[key]) ?? '' : it[key] ?? ''))}"></td>`;
      }
      return `<tr data-line="${i}"><td>${i+1}</td><td class="line-code">${esc(it.pcode)}</td>
        <td class="line-name">${esc(it.pname)}</td><td class="line-unit">${esc(it.unit || '')}</td>
        ${priced ? `<td class="line-spec">${esc(it.spec || '')}</td>` : ''}
        ${field('qty','数量')}
        ${priced ? (options.fixedPrice ? `<td class="num">${esc(num(it.price))}</td>` : field('price',options.priceLabel || '单价'))+'<td class="num line-amount"></td>' : ''}
        ${stock ? '<td class="num line-stock"></td>' : ''}${memo ? field('memo','备注') : ''}
        <td><button type="button" class="entry-delete" title="删除明细" aria-label="删除第${i+1}行">${icon('Delete')}</button></td></tr>`;
    });
    box.innerHTML = `<table><thead><tr>${headers}</tr></thead><tbody>${rows.join('')}</tbody></table>` +
      (items.length ? '' : `<div class="entry-empty">${icon('Box')}暂无商品明细</div>`);

    function updateLine(row, it) {
      if (priced) row.querySelector('.line-amount').textContent = preview(() => money(lineTotal(it)));
      for (const input of row.querySelectorAll('input[type=number]')) {
        try {
          const value = jxcAmount.check(input.value);
          input.setCustomValidity(input.dataset.field==='qty' && value<=0 ? '数量必须大于零' : '');
        } catch (e) { input.setCustomValidity(e.message); }
      }
      if (stock) {
        const available = stock.get(it.pid) || 0;
        const short = options.outgoing && it.qty > available;
        row.classList.toggle('short', !!short);
        row.querySelector('.line-stock').textContent = (short ? '不足 · ' : '') + num(available);
      }
    }
    function totals() {
      $('entry-count').textContent = items.length + ' 项';
      $(prefix+'_tqty').textContent = preview(() => sumText(items, it => jxcAmount.check(it.qty)));
      if (priced) $(prefix+'_tamt').textContent = preview(() => sumText(items, lineTotal, true));
    }
    const body = box.querySelector('tbody');
    items.forEach((it,i)=>updateLine(body.rows[i],it));
    const current = items.indexOf(currentLines.get(box));
    if (current >= 0) body.rows[current].setAttribute('aria-current','true');
    else currentLines.delete(box);
    const remember = event => {
      const row = event.target.closest('tr[data-line]');
      if (row) currentLines.set(box,items[row.dataset.line]);
    };
    body.addEventListener('click',remember);
    body.addEventListener('focusin',remember);
    totals();
    // Keep the active input in place while recalculating, including during Tab navigation.
    body.oninput = e => {
      const input = e.target;
      const row = input.closest('tr');
      const it = items[row.dataset.line];
      const key = input.dataset.field;
      if (key === 'memo') { it.memo = input.value; return; }
      if (key !== 'price' && key !== 'qty') return;
      try { it[key] = jxcAmount.check(input.value); }
      catch (e) { it[key] = input.value; }
      updateLine(row,it);
      totals();
    };
    body.onclick = e => {
      const remove = e.target.closest('.entry-delete');
      if (!remove) return;
      items.splice(Number(remove.closest('tr').dataset.line),1);
      render();
    };
  }

  function setup(bar, grid) {
    const simple = grid.querySelector('.frm:has(#b_amount,#ie_amount,#iv_amount),.billhead:has(#load_check)');
    if (simple) {
      simple.classList.add('paired-fields');
      for (const label of simple.querySelectorAll(':scope > label')) {
        const input=label.nextElementSibling;
        if (!input?.matches('input,select')) continue;
        label.htmlFor=input.id;
        const field=document.createElement('div');
        label.before(field);
        field.append(label,input);
      }
    }
    if (!grid.querySelector('.entry-quick')) return;
    const head = grid.firstElementChild;
    const fields = head.nextElementSibling;
    bar.querySelector('[id$="_save"]')?.addEventListener('click', e => {
      const invalid = grid.querySelector('#be_items input:invalid');
      if (invalid) { e.stopImmediatePropagation(); invalid.reportValidity(); }
    },true);
    const form = document.createElement('div');
    form.className = 'entry-fields';
    const labels = [...head.querySelectorAll('label'), ...fields.querySelectorAll('label')];
    labels.forEach((label,i) => {
      const input = label.nextElementSibling;
      const group = document.createElement('div');
      input.id ||= 'entry-field-'+i;
      label.htmlFor = input.id;
      if (label.textContent.includes('*')) input.setAttribute('aria-required','true');
      if (input.id.endsWith('_memo')) group.className = 'wide';
      group.append(label,input);
      form.append(group);
    });
    head.replaceWith(form);
    fields.remove();
    const qty = $('be_qty');
    function validateQuantity(e) {
      if (e.type==='keydown' && e.key!=='Enter') return;
      try { qty.setCustomValidity(jxcAmount.check(qty.value)>0 ? '' : '数量必须大于零'); }
      catch (err) { qty.setCustomValidity(err.message); }
      if (!qty.reportValidity()) e.stopImmediatePropagation();
    }
    $('be_quick').addEventListener('keydown',validateQuantity,true);
    $('be_pick').addEventListener('click',validateQuantity,true);
    $('be_qty').addEventListener('keydown',e=>{ if (e.key==='Enter') $('be_addq').click(); });
  }
  for (const id of ['app-logo','login-logo']) {
    const logo=document.getElementById(id);
    if (logo) logo.innerHTML=icon('Box');
  }
  return {detail, lines, setup, selectRow, icon, toolbar, button, openQuery, documentChanged, listActions, success, postFunds, postInvoice, orderFlow, convertOrder};
})();
