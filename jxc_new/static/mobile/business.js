/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
// Document metadata mirrors the desktop pages. The server decides access at request time.
const groups = [
  ['采购', 'green', [
    ['purchase_order','采购订单','Tickets','porder/purchase','supplier','order'],
    ['purchase','采购入库','Download','purchase','supplier','bill'],
    ['purchase_return','采购退货','Back','purchase_return','supplier','return','purchase?numfilter=CT']
  ]],
  ['销售', 'blue', [
    ['quote','销售报价','Document','quote','customer','order'],
    ['sale_order','销售订单','ShoppingCart','porder/sale','customer','order'],
    ['sale','销售出库','Upload','sale','customer','bill'],
    ['sale_return','销售退货','RefreshLeft','sale_return','customer','return','purchase?numfilter=XT']
  ]],
  ['生产', 'orange', [
    ['prod_out','生产领料','Box','production/out_batch','','production','productions?ptype=生产领料'],
    ['prod_in','生产入库','SetUp','production/in_batch','','production','productions?ptype=生产入库'],
    ['scrt','生产退料','RefreshRight','misc/scrt','','misc']
  ]],
  ['库存', 'green', [
    ['stock','实时库存','Goods','stock','','stock'],
    ['moves','出入库明细','Sort','moves','','moves'],
    ['transfer','库存调拨','Switch','transfer','','transfer','miscq?bname=调拨'],
    ['check','库存盘点','Finished','check','','check','miscq?bname=盘点'],
    ['misc_in','其它入库','BottomLeft','misc/misc_in','','misc'],
    ['misc_out','其它出库','TopRight','misc/misc_out','','misc'],
    ['baoyi','库存报溢','CirclePlus','misc/baoyi','','misc'],
    ['baosun','库存报损','Remove','misc/baosun','','misc']
  ]],
  ['往来', 'blue', [
    ['c_sum','应收对账','DataLine','finance/summary2?kind=customer','customer','summary'],
    ['s_sum','应付对账','DataAnalysis','finance/summary2?kind=supplier','supplier','summary'],
    ['shoukuan','客户收款','Wallet','bank/bill','customer','bank','bank/bills?btype=收款单','收款单'],
    ['fukuan','供应商付款','Money','bank/bill','supplier','bank','bank/bills?btype=付款单','付款单'],
    ['c_inv','客户发票','Postcard','invoices','customer','invoice','invoices?itype=客户发票','客户发票'],
    ['s_inv','供应商发票','DocumentChecked','invoices','supplier','invoice','invoices?itype=供应商发票','供应商发票'],
    ['c_prepaid','客户预收','Coin','fundbill','customer','prepaid','fundbill?btype=预收款','预收款'],
    ['s_prepaid','供应商预付','CreditCard','fundbill','supplier','prepaid','fundbill?btype=预付款','预付款']
  ]],
  ['资金', 'orange', [
    ['income','收入单','Bottom','income_expense','','expense','income_expense?ietype=收入','收入'],
    ['expense','支出单','Top','income_expense','','expense','income_expense?ietype=支出','支出'],
    ['zhuanzhang','银行转账','Connection','bank/bill','','bank','bank/bills?btype=银行转账','银行转账']
  ]],
  ['资料', 'green', [
    ['products','产品资料','Files','products','','master'],
    ['customers','客户资料','User','customers','','master'],
    ['suppliers','供应商资料','OfficeBuilding','suppliers','','master']
  ]]
]
const docs = {}
for (const [group, color, pages] of groups) {
  for (const [key, label, icon, path, party, type, query, kind] of pages) {
    const lines = ['bill','return','order','production','transfer','check','misc'].includes(type)
    const priced = lines && !['transfer','check'].includes(type)
    const funds = ['bank','prepaid','expense','invoice'].includes(type)
    const review = ['bill','prepaid','expense','transfer','check','production'].includes(type) || ['misc_in','misc_out'].includes(key)
    const receipt = type === 'bill' || type === 'return' || type === 'order' || funds || key === 'prod_in' || key === 'transfer' || key === 'check' ||
      !!miscReceiptNumbers[key]
    docs[key] = {key, label, icon, color, group, path, party, type, kind, lines, priced, funds, review, receipt,
      query:query || path, partnerLabel:key==='misc_in'?'来源单位':key==='misc_out'?'发往单位':
        party === 'customer' ? '客户' : party === 'supplier' ? '供应商' : '往来单位'}
  }
}
const actionLabels = {
  approve:'审批通过', audit:'确认审核', recall:'撤回审批', reverse:'反审核'
}
const messages = {
  bill:'保存后立即更新库存和往来余额。审核不会重复记账。',
  return:'保存后立即退货，调整库存和往来余额。',
  order:'保存后等待转单，暂不变更库存。',
  production:'保存后等待审核。审核只增加成品库存，原料由生产领料单扣减。',
  prod_out:'保存为待审核的生产领料单，审核时扣减领料仓库库存。',
  transfer:'保存后立即从调出仓转入调入仓。',
  check:'保存后用实盘数覆盖所选商品的库存，数量为 0 将清空该商品库存。',
  misc:'保存后立即更新库存。',
  bank:'保存后立即更新账户余额。收付款按往来单位入账。',
  prepaid:'保存后立即更新账户余额，预收付单独记录。',
  expense:'保存后立即更新账户余额。',
  invoice:'登记发票，不改变资金余额。',
  master:'保存到系统基础资料。'
}
// Keep the raw input text until validation. Vue coerces type="number" to a
// binary float before the application can reject an eleventh decimal place.
function qty(value) {
  try { return jxcAmount.fmt(value) } catch { return '—' }
}
function money(value) {
  const text = qty(value)
  if (text === '—') return text
  const [whole, fraction = ''] = text.split('.')
  return '¥' + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + fraction.padEnd(2, '0')
}
const amount = r => {
  try { return jxcAmount.net(r.total, ...[r.freight,r.misc_fee,r.discount].map(jxcAmount.check)) }
  catch { return NaN }
}
const lineTotal = x => {
  try { return jxcAmount.line(...[x.qty,x.price,x.discont ?? 100].map(jxcAmount.check)) }
  catch { return NaN }
}
function miscAuditMatches(result,confirmation) {
  return typeof result.expected==='string' && /^[a-f0-9]{64}$/.test(result.expected) &&
    result.expected!==confirmation.expected && (!('num' in result) || result.num===confirmation.num) &&
    (!('unchanged' in result) || result.unchanged===false) &&
    (!('audit' in result) || result.audit==='已审核') && (!('status' in result) || result.status==='已审核') &&
    (!('stock_applied' in result) || result.stock_applied===1)
}
function tradeApproval(data,key,num,tasks) {
  const btype=key==='sale'?'销售单':'采购单'
  const record=r=>r && typeof r==='object' && !Array.isArray(r)
  // Never combine lines or approval history from different documents.
  if(typeof num!=='string' || !num.trim() || data.head?.num!==num ||
      !Array.isArray(data.items) || !data.items.length ||
      data.items.some(r=>!record(r) || r.num!==num) || !documentTrailMatches(data.steps,num,btype) ||
      !documentTrailMatches(data.logs,num,btype))
    throw new Error('原单明细或审批记录不匹配，请重新查询')
  const step=data.steps?.find(r=>r.status!=='已审批')
  if(data.head.audit!=='审批中' || data.head.period_closed || step?.status!=='待审批' ||
      !Number.isInteger(step.id) || step.id<1 || !Number.isInteger(step.level) || step.level<1 ||
      step.billnum!==num || step.btype!==btype || !Array.isArray(tasks))return null
  const {id,level}=step
  return tasks.some(t=>t?.key===key && t.num===num && t.billnum===num && t.btype===btype &&
    t.status==='待审批' && t.id===id && t.level===level) ? {id,btype,level} : null
}
function tradeMatches(result,key,body) {
  if (typeof result?.num !== 'string' ||
      !(key === 'sale' ? /^XS\d{11,}$/ : /^CG\d{11,}$/).test(result.num) ||
      ('kind' in result && result.kind !== key) ||
      ('request_id' in result && result.request_id !== body.request_id) ||
      ('billnum' in result && result.billnum !== result.num) ||
      ('audit' in result && !['待审核','审批中','已审核'].includes(result.audit))) return false
  // The posting response is the sum of discounted lines, before document fees.
  return Number.isFinite(result.total) && result.total === jxcAmount.moneySumArray(body.items.map(lineTotal))
}
function sumRows(rows, key) {
  try {
    return jxcAmount.sumText(rows.map(row => key ? jxcAmount.check(row[key]) : lineTotal(row)))
  } catch { return NaN }
}
const dateOf = r => (r.mdate || r.created_at || r.updated_at || '').slice(0,10)
const partner = r => r.customer || r.supplier || r.partner || ''
const stateOf = (d,r) => {
  if (d.type === 'return') return '已退货'
  if (d.type === 'bank') return '已记账'
  if (d.type === 'invoice') return '已登记'
  if (d.type === 'moves') return r.direction > 0 ? '入库' : '出库'
  if (d.type === 'master') return r.stop ? '停用' : ''
  return r.status || r.audit || (d.review ? '待审核' : '')
}
function rowText(d,r) {
  const name = r.name || partner(r) || r.dept || r.warehouse || r.category || r.account || r.reason || d.label
  const sub = [r.num || r.billnum || r.code, dateOf(r), r.plan_num]
  if (d.type==='invoice') sub.push(r.invoicenum,r.billnum)
  let value = ''
  if (d.key === 'prod_out') sub.push(r.receiver, r.warehouse)
  if (d.type === 'transfer') sub.push(r.wname_from + ' → ' + r.wname_to)
  if (d.type === 'summary') return [name,`发生 ${money(r.payable)} · 已${d.key==='c_sum'?'收':'付'} ${money(r.paid)}`,money(r.owed)]
  if (['moves','stock'].includes(d.type)) {
    sub.push(r.warehouse, r.spec, r.btype)
    value = qty(r.qty) + (r.unit || '')
  } else if (d.type === 'master') {
    sub.push(r.spec,r.person,r.mobile || r.phone)
  } else if (d.funds) value = money(r.amount)
  else if (d.priced && r.total != null) value = money(amount(r))
  return [name,sub.filter(Boolean).join(' · '),value]
}
function consolidate(rows) {
  const heads = new Map()
  for (const r of rows) {
    if (!heads.has(r.num)) heads.set(r.num,{...r, total:0, names:[]})
    const h = heads.get(r.num)
    h.total = jxcAmount.moneySum(h.total, jxcAmount.line(r.qty, r.price))
    h.names.push(r.pname)
  }
  return [...heads.values()]
}
function buildBody(d,f,opts) {
  const required = (ok,text) => { if (!ok) throw new Error(text) }
  const valid = n => n != null && String(n).trim() !== '' && jxcAmount.check(n) >= 0
  if (d.type === 'master') {
    required(f.name,'请填写名称')
    if (d.key === 'products') {
      for (const k of ['code','pym','unit','sort']) required(f[k],'请补齐编号、拼音码、单位和类别')
      required(valid(f.price_in) && valid(f.price_sale),'请核对进价和售价')
      return {...f,price_in:jxcAmount.check(f.price_in),price_sale:jxcAmount.check(f.price_sale)}
    }
    return {...f}
  }
  const body = {mdate:f.mdate, memo:f.memo, keyman:f.keyman}
  required(f.mdate,'请选择日期')
  if (d.party) {
    required(f.partner && opts.partners?.some(x => x.name === f.partner),'请选择' + d.partnerLabel)
    body[d.type === 'bill' || d.key === 'quote' ? d.party : 'partner'] = f.partner
  }
  if (d.funds) {
    required(valid(f.amount) && f.amount > 0,'金额须大于零，最多 10 位小数')
    body.amount = jxcAmount.check(f.amount)
    if (d.type === 'invoice') {
      required(f.invoicenum,'请填写发票号码')
      return {...body,itype:d.kind,invoicenum:f.invoicenum,billnum:f.billnum}
    }
    required(f.account,'请选择资金账户')
    if (d.key === 'zhuanzhang') required(f.account_to && f.account !== f.account_to,'请选择不同的转入账户')
    if (d.type === 'expense') required(f.category,'请填写收支类别')
    return {...body,[d.type === 'expense' ? 'ietype' : 'btype']:d.kind,account:f.account,
      account_to:f.account_to,way:f.way,category:f.category}
  }
  const wh = opts.warehouses.find(w => w.id === f.wid)
  required(wh,'请选择仓库')
  if (d.key === 'transfer') {
    required(f.wid_to && f.wid_to !== f.wid,'请选择不同的调入仓库')
    Object.assign(body,{wid_from:f.wid,wid_to:f.wid_to})
  } else body.wid = f.wid
  if (d.key === 'prod_out') {
    required(f.dept,'请选择领料部门')
    required(f.receiver,'请填写领料人')
    Object.assign(body,{dept:String(f.dept),receiver:f.receiver})
  }
  if (d.key === 'prod_in') body.dept = f.dept
  if (opts.plans) body.plan_num = f.plan_num || ''
  if (d.type === 'misc') body.reason = f.memo
  required(f.items.length,'请添加商品')
  body.items = f.items.map((x,i)=>{
    const row = `第 ${i+1} 行`
    required(valid(x.qty) && (d.key === 'check' || +x.qty > 0),row+'数量有误')
    if (d.priced) required(valid(x.price),row+'单价有误')
    if (['sale','sale_order','quote'].includes(d.key)) required(+x.price > 0,row+'销售单价须大于零')
    if (d.key === 'sale') required(valid(x.discont) && x.discont <= 100,row+'折扣须在 0 至 100 之间')
    const qty = jxcAmount.check(x.qty), price = jxcAmount.check(x.price), discont = jxcAmount.check(x.discont ?? 100)
    if (d.key === 'check') {
      required(/^[a-f0-9]{64}$/.test(x.count_version),row+'缺少盘点确认信息，请重新选品或升级服务')
      return {pid:x.pid,qty,count_version:x.count_version}
    }
    return {pid:x.pid,qty,price,discont,batchno:x.batchno || '',memo:x.memo || ''}
  })
  const total = d.priced ? jxcAmount.moneySumArray(body.items.map(x => jxcAmount.line(x.qty,x.price,x.discont))) : 0
  if (d.type === 'bill') {
    for (const k of ['freight','misc_fee','discount']) {
      required(valid(f[k]),'请检查运费、杂费和优惠')
      body[k] = jxcAmount.check(f[k])
    }
    required(jxcAmount.net(total,body.freight,body.misc_fee,body.discount) >= 0,'优惠不能超过本单金额')
    body.deal_type = '赊账'
  }
  return body
}
