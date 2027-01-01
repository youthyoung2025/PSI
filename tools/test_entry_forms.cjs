// Run with Node, Playwright and the server's Python environment. Never use an existing database.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {once} = require('node:events');
const {spawn} = require('node:child_process');
const {randomBytes} = require('node:crypto');
const {chromium} = require('playwright');

const root = path.resolve(__dirname,'../jxc_new');
const temp = fs.mkdtempSync(path.join(os.tmpdir(),'psi-entry-'));
const password = randomBytes(24).toString('hex');
const output = process.env.TEST_SCREENSHOTS;
const env = Object.fromEntries(Object.entries(process.env).filter(([k])=>! /^(JXC_|PG|REDIS_|RQ_|DATABASE_URL)/i.test(k)));
const errors = [];
const actions = ['打印','重置','单据查询','审核','反审','保存'];
const miscDeltas = {scrt:1, baoyi:1, baosun:-1, wailiao:-1, watui:1, wairu:1};
const reviewedMisc = ['misc_in','misc_out'];
const queries = {
  prod_out:'q_prod_out', prod_in:'q_prod_in', misc_out:'q_qt_out', misc_in:'q_qt_in', purchase:'q_cg_in', sale:'q_xs_out',
  transfer:'r2_diaobo', check:'r2_pandian', purchase_order:'q_cg_order', sale_order:'q_xs_order',
  quote:'q_xs_quote', purchase_return:'q_cg_ret', sale_return:'q_xs_ret', baoyi:'r2_baoyi', baosun:'r2_baosun',
  scrt:'q_sc_ret', wailiao:'q_ww_ling', watui:'q_ww_tui', wairu:'q_ww_in', matplan:'q_plan',
  shoukuan:'q_c_rec', fukuan:'q_s_pay', bankaccess:'bank_flow', zhuanzhang:'bank_flow', cunru:'bank_flow',
  qukuan:'bank_flow', s_inv:'q_s_inv', c_inv:'q_c_inv'
};

async function main() {
  if (output) fs.mkdirSync(output,{recursive:true});
  for (const name of fs.readdirSync(root)) {
    if (name==='static' || name==='VERSION' || name.endsWith('.py')) {
      fs.cpSync(path.join(root,name),path.join(temp,name),{recursive:true});
    }
  }
  const server = spawn(process.env.TEST_PYTHON || 'python',
    ['-B','-X','utf8','-m','uvicorn','server:app','--host','127.0.0.1','--port','0','--no-access-log'],
    {cwd:temp,windowsHide:true,env:{...env,JXC_LOCAL_MODE:'1',JXC_ADMIN_PASSWORD:password,JXC_QPS_LIMIT:'5000'}});
  let browser;
  try {
    const url = await new Promise((resolve,reject)=>{
      let log = '';
      server.stderr.on('data',data=>{
        log += data;
        const match = log.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) resolve(match[1]);
      });
      server.on('error',reject);
      server.on('exit',()=>reject(new Error(log.slice(-1000))));
      setTimeout(()=>reject(new Error('Server startup timed out')),30000).unref();
    });
    let token;
    async function api(route,body,method=body?'POST':'GET',expected) {
      const headers = {'Content-Type':'application/json'};
      if (token) headers.Authorization=`Bearer ${token}`;
      if (expected) headers['X-JXC-Expected']=expected;
      const res = await fetch(url+'/api/'+route,{method,headers,body:body && JSON.stringify(body)});
      if (!res.ok) throw new Error(`${route} ${res.status} ${await res.text()}`);
      return res.json();
    }
    assert.equal((await api('version')).version,fs.readFileSync(path.join(root,'VERSION'),'utf8').trim());
    token = (await api('login',{username:'admin',password})).token;
    const pid = (await api('products',{name:'绝缘套管',code:'RM-001',pym:'JYTG',sort:'原料',unit:'米',price_in:10,price_sale:12,init_wid:1,init_qty:100,init_price:10})).id;
    const dept = (await api('departments'))[0];
    await api('staff',{dept_id:dept.id,name:'装配一组'});
    await api('warehouses',{name:'备用仓库',code:'ZZ'});
    await api('customers',{name:'试用客户'});
    await api('suppliers',{name:'试用供应商'});
    await api('custprice',{customer:'试用客户',pid,price:0});
    await api('bank/accounts',{name:'备用金账户',balance:1000});
    await api('users',{username:'maker',password,realname:'制单员'});
    await api('custauth',{username:'maker',customers:['试用客户']});
    const user = (await api('users')).find(r=>r.username==='maker');
    await api(`users/${user.id}/perms`,{perms:{customers:false,bank:false,'menu:q_qt_out':false,production:{
      prod_out:{scope:'self',create:true,edit:'self',audit:true,self_audit:false,reverse:false},
      prod_in:{scope:'self',create:true,audit:false,reverse:false}
    }}},'PUT');
    browser = await chromium.launch({channel:process.env.TEST_BROWSER || undefined,headless:true});
    let scopeWarnings=0, flowWarnings=0, fundsWarnings=0, returnWarnings=0, reverseNum='', discardDraft=null, clearAccount=null;
    let changeParty=null;
    const login = async (username,options={})=>{
      const page = await browser.newPage({viewport:{width:1440,height:860},...options});
      page.setDefaultTimeout(7000);
      page.on('pageerror',e=>errors.push(e.message));
      page.on('dialog',async d=>{
        if (changeParty!==null && d.type()==='confirm' && /^更换(客户|供应商)会清空当前明细和备注/.test(d.message())) {
          const accept=changeParty;
          changeParty=null;
          return accept?d.accept():d.dismiss();
        }
        if (clearAccount && d.type()==='confirm' && d.message().includes('随单收付待核')) {
          const accept=clearAccount==='accept';
          clearAccount=null;
          return accept?d.accept():d.dismiss();
        }
        if (d.type()==='confirm' && d.message().includes('接洽全部客户')) {
          scopeWarnings++;
          return d.dismiss();
        }
        if (d.type()==='confirm' && d.message().includes('关闭采购单的分级审批')) {
          flowWarnings++;
          return d.dismiss();
        }
        if (d.type()==='alert' && d.message().includes('资金入账结果未确认')) {
          fundsWarnings++;
          return d.accept();
        }
        if (d.type()==='alert' && d.message().includes('退货结果未确认')) {
          returnWarnings++;
          return d.accept();
        }
        if (d.type()==='confirm' && reverseNum && d.message().includes(reverseNum)) return d.accept();
        if (d.type()==='confirm' && discardDraft!==null && ['放弃当前单据未保存的修改？',
            '当前单据有未保存的修改，放弃修改并返回查询吗？'].includes(d.message())) {
          const accept=discardDraft;
          discardDraft=null;
          return accept?d.accept():d.dismiss();
        }
        if (d.type()==='confirm' && /^(撤回当前审批|反审已审核单据) (XS|CG)\d+？单据将恢复待审核，库存和往来不变。$/.test(d.message())) return d.accept();
        if (d.type()==='confirm' && /^转(销售出库|采购入库)？/.test(d.message()) &&
            d.message().includes('2026-12-01 整单转入')) return d.accept();
        if (!/已保存|已修改|已提交|调拨完成|^初始化完成, 已清空: 库存$/.test(d.message())) errors.push(d.message());
        await d.accept();
      });
      page.on('response',r=>{if (r.status()>=400) errors.push(new URL(r.url()).pathname+' '+r.status());});
      await page.goto(url);
      await page.fill('#lg_user',username);
      await page.fill('#lg_pass',password);
      await page.click('#lg_btn');
      await page.locator('iframe[src*="pg=products&"]').waitFor();
      return page;
    };
    const pc = await login('admin');
    const frame = (page,key)=>page.frameLocator(`iframe[src*="pg=${key}&"]`);
    const open = async (key,page=pc)=>{
      await page.evaluate(pg=>nav(pg),key);
      const f = frame(page,key);
      await f.locator('#vue-page-shell .entry-heading,.vb-toolbar .entry-heading,.vinv-head .entry-heading').waitFor();
      await f.locator('.el-loading-mask').first().waitFor({state:'hidden'});
      return f;
    };
    const btn = (f,name)=>f.locator('.entry-actions').getByRole('button',{name,exact:true});
    const state = async (f,label,enabled)=>{
      await f.locator('.entry-state').filter({hasText:label}).waitFor();
      await f.locator('.entry-actions button:enabled').filter({hasText:enabled}).first().waitFor();
    };
    async function shot(page,name) {
      if (!output) return;
      await page.mouse.move(0,0);
      await page.waitForTimeout(240);
      await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
    }
    async function settings() {
      const page = await login('maker');
      assert.equal(await page.evaluate(()=>navGuard('sysinit',true)),false);
      const changes = [];
      page.on('request', r=>{
        if (r.method()==='POST' && /\/api\/(sysconfig|userprefs)$/.test(r.url())) changes.push(r.postDataJSON().kv);
      });
      await page.evaluate(()=>nav('personal'));
      const prefs = frame(page,'personal');
      const warehouse = prefs.locator('.el-form-item').filter({hasText:'默认仓库ID'}).locator('input');
      await prefs.locator('.default-pages .el-checkbox').first().waitFor();
      await prefs.getByRole('button',{name:'森系绿'}).click();
      await warehouse.fill('2');
      await prefs.getByRole('button',{name:'保存设置'}).click();
      await page.locator('body.theme-green').waitFor();
      assert.deepEqual(changes,[{ui_theme:'green',ui_default_wid:'2',ui_home_tabs:'[]'}]);
      await page.reload();
      await page.locator('body.theme-green').waitFor();
      await prefs.locator('.theme-card.on').filter({hasText:'森系绿'}).waitFor();
      assert.equal(await warehouse.inputValue(),'2');
      await shot(page,'settings-maker');
      await page.evaluate(()=>nav('sms'));
      const sms = frame(page,'sms');
      await sms.locator('#sms_send').waitFor();
      assert.equal(await sms.locator('#sms_secret,#sms_key,#sms_save').count(),0);
      await page.evaluate(()=>logoutSystem());
      await page.fill('#lg_user','admin');
      await page.fill('#lg_pass',password);
      await page.click('#lg_btn');
      await page.locator('iframe[src*="pg=products&"]').waitFor();
      assert.equal(await page.evaluate(()=>navGuard('sysinit',true)),true);
      assert.equal(await page.locator('body.theme-green').count(),0);
      await page.evaluate(()=>nav('sysinit'));
      const reset = frame(page,'sysinit');
      const go = reset.locator('#in_go'), confirm = reset.locator('#in_confirm');
      await go.waitFor();
      assert.equal(await reset.locator('input[id^="in_"]:checked').count(),0);
      await confirm.fill('RESET');
      assert.ok(await go.isDisabled());
      await reset.locator('#in_stock').check();
      assert.equal(await confirm.inputValue(),'');
      assert.ok(await go.isDisabled());
      await confirm.fill('RESET');
      assert.ok(await go.isEnabled());
      const attempts = [];
      let release;
      const pause = new Promise(resolve=>{ release = resolve; });
      // Never send the destructive request; inspect the selection and simulate a slow response.
      await page.route('**/api/init_data',async route=>{
        attempts.push(route.request().postDataJSON());
        await pause;
        await route.fulfill({json:{cleared:['库存']}});
      });
      try {
        await Promise.all([page.waitForRequest('**/api/init_data'),go.click()]);
        assert.ok(await go.isDisabled());
        assert.ok(await reset.locator('#in_bills').isDisabled());
        await go.evaluate(button=>button.click());
      } finally {
        release();
      }
      await reset.locator('#in_stock:enabled:not(:checked)').waitFor();
      assert.equal(await confirm.inputValue(),'');
      assert.ok(await go.isDisabled());
      assert.deepEqual(attempts,[{confirm:'RESET',clear_stock:1,clear_bills:0,clear_products:0,clear_partners:0}]);
      await page.evaluate(()=>nav('personal'));
      await prefs.locator('.default-pages .el-checkbox').first().waitFor();
      assert.equal(await warehouse.inputValue(),'');
      await page.evaluate(()=>nav('sms'));
      await sms.locator('#sms_secret').waitFor();
      await sms.locator('#sms_provider').selectOption('腾讯云');
      await sms.locator('#sms_save').click();
      await sms.locator('#sms_result').filter({hasText:'已保存'}).waitFor();
      await page.reload();
      await sms.locator('#sms_provider').waitFor();
      assert.equal(await sms.locator('#sms_provider').inputValue(),'腾讯云');
      await page.close();
      console.log('Verified account switch, personal settings, single save, SMS and explicit reset selection');
    }
    const stock = async ()=>(await api('stock')).find(r=>r.pid===pid && r.wid===1)?.qty;
    const cash = async ()=>(await api('bank/accounts')).find(a=>a.name==='备用金账户').balance;
    const cashEntries = async ()=>api('bankflow?account='+encodeURIComponent('备用金账户'));
    if (process.argv.includes('--line-selection')) {
      await lineSelection();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--entry-layout')) {
      await entryLayout();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--catalog-csv')) {
      await catalogCsv();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--product-fields')) {
      await productFields();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--product-review')) {
      await productReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--product-print')) {
      await productPrint();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--barcode-entry')) {
      await barcodeEntry();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--warehouse-review')) {
      await warehouseReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--trade-warehouse')) {
      await tradeWarehouse();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--entry-warehouse')) {
      await entryWarehouse();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--product-opening')) {
      await productOpening();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--stock-history')) {
      await stockHistory();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--stock-adjust')) {
      await stockAdjust();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--count-review')) {
      await countReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--count-receipt')) {
      await cycle('check');
      await countReceipts();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--stock-read')) {
      await stockRead();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--plan-review')) {
      await planReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--plan-receipt')) {
      await planReceipts();
      assert.deepEqual(errors,[]);
      return;
    }
    for (const suite of ['plan-scope','plan-actions','plan-delay','plan-confirm']) {
      if (!process.argv.includes('--'+suite)) continue;
      await planWorkspace(suite);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--partner-reads')) {
      await partnerReads();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--partner-drafts')) {
      await partnerDrafts();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--order-drafts')) {
      await orderDrafts();
      assert.deepEqual(errors,[]);
      return;
    }
    const miscCheck=process.argv.find(a=>/^--mobile-(misc|posted)-(lists|pending|review|detail|history|uncertain|deletion|delete-reply|reply|drafts|save|write)$/.test(a) ||
      /^--mobile-direct-(lists|detail|drafts|save|write|plan|reply|uncertain)$/.test(a));
    if (miscCheck) {
      await mobileMisc(miscCheck.replace(/^--mobile-\w+-/,''),miscCheck.split('-')[3]);
      assert.deepEqual(errors,[]);
      return;
    }
    const tradeCheck=process.argv.find(a=>/^--mobile-trade-(lists|review|steps|identity|uncertain|deletion|reply)$/.test(a));
    if (tradeCheck) {
      await mobileTradeRecords(tradeCheck);
      assert.deepEqual(errors,[]);
      return;
    }
    const billCheck=process.argv.find(a=>/^--mobile-bill-(drafts|save|receipt|mismatch|write)$/.test(a));
    if (billCheck) {
      await mobileBillDrafts(billCheck);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--mobile-order-drafts')) {
      await mobileOrderDrafts();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--mobile-order-resume') || process.argv.includes('--mobile-order-lists')) {
      await mobileOrderResume(process.argv.includes('--mobile-order-lists'));
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--mobile-order-details')) {
      await mobileOrderDetails();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--quote-pricing')) {
      await quotePricing();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--order-receipt')) {
      await orderReceipts();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--order-conversion')) {
      await orderConversions();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--order-conversion-context')) {
      for (const mobile of [true,false]) {
        await checkConversion('sale',mobile,'wrong-source');
        await checkConversion('purchase',mobile,'recover-source');
      }
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--bom-tree')) {
      await bomTreeReview();
      assert.deepEqual(errors,[]);
      return;
    }
    for (const suite of ['bom-scope','bom-draft','mrp-scope']) {
      if (!process.argv.includes('--'+suite)) continue;
      await bomScopes(suite);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--mrp-review')) {
      await mrpReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--bom-review')) {
      await bomReview();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--customer-items')) {
      await api('customers',{name:'复核客户'});
      await customerItem('custprice');
      await customerItem('partno');
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--tier-prices')) {
      await tierPrices();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--serial-scope')) {
      await serialRegistry(true);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--business-modes')) {
      await businessModes();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--business-stock')) {
      await businessStock();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--batch-scope')) {
      await batchScope();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--perm-version')) {
      await permissionVersion();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--stock-report-scope')) {
      await stockReportScope();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--misc-version')) {
      await miscVersion();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--posted-version')) {
      await postedVersion();
      assert.deepEqual(errors,[]);
      return;
    }
    for (const mode of ['returns','adjustments','readback','reposted','edit','reply','scope']) {
      if (process.argv.includes('--direct-'+mode)) {
        await directVersion(mode);
        assert.deepEqual(errors,[]);
        return;
      }
    }
    for (const mode of ['version','reposted','edit','reply','scope']) {
      if (process.argv.includes('--outsource-'+mode)) {
        for (const key of ['wailiao','watui','wairu']) await directVersion(mode,key);
        assert.deepEqual(errors,[]);
        return;
      }
    }
    if (process.argv.includes('--misc-history')) {
      await miscHistory();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--misc-reply')) {
      await miscReply();
      assert.deepEqual(errors,[]);
      return;
    }
    const productionCheck=process.argv.find(a=>/^--production-(resume|lists|uncertain|identity|handoff|drafts|edit-resume|save-resume|draft-result|edit-result)$/.test(a));
    if (productionCheck) {
      await productionResume(productionCheck);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--production-version')) {
      await productionVersion();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--production-receipt')) {
      await cycle('prod_in');
      await mobileLostReply('prod_in');
      await wrongStockReceipt('prod_in');
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--transfer-receipt')) {
      await cycle('transfer');
      await mobileLostReply('transfer');
      await wrongStockReceipt('transfer');
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--transfer-keyman')) {
      await transferKeyman();
      await mobileLostReply('transfer',true);
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--misc-receipt')) {
      await miscReceipts();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--reviewed-misc-receipt')) {
      for (const key of reviewedMisc) {
        await cycle(key);
        await mobileLostReply(key);
        await mobileLostReply(key,true);
        await wrongStockReceipt(key);
        await miscWithoutQuery(key);
        await reviewBeforeReceipt(key,false);
        await reviewBeforeReceipt(key,true);
      }
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--inventory-dates')) {
      await inventoryDates();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--trade-terms')) {
      await tradeTerms();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--trade-edit')) {
      await tradeEdit();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--approval')) {
      await approvalConflict();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--sales-scope')) {
      await salesScope();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--report-scope')) {
      await productionPrintScope();
      await verifyReportExport();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--finance-read')) {
      await financePicker();
      await mobileBankReply('客户收款','bank/bill','收款单',1);
      await mobileBankReply('供应商预付','fundbill','预付款',-1);
      await mobileBankReply('收入单','income_expense','收入',1);
      await invoiceDesktop();
      await invoiceMobile('sale');
      await invoiceMobile('purchase');
      await mobileInvoiceSummary();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--period')) {
      await periodEditor();
      assert.deepEqual(errors,[]);
      return;
    }
    if (process.argv.includes('--closed-queue')) {
      await closedQueue();
      assert.deepEqual(errors,[]);
      return;
    }
    await permissionVersion();
    await businessModes();
    await serialRegistry();
    await tierPrices();
    await bomReview();
    await mrpReview();
    await bomTreeReview();
    await planReview();
    await settings();
    async function adjustStock(value) {
      const {expected}=await api('stock/adjust?pid='+pid+'&wid=1');
      return api('stock/adjust',{pid,wid:1,value,mode:'add'},'POST',expected);
    }
    async function stockAdjust() {
      await pc.evaluate(()=>nav('stock'));
      const f=frame(pc,'stock');
      const row=f.locator('.el-table__body-wrapper .el-table__row').filter({hasText:'RM-001'}).first();
      const dialog=f.locator('.el-dialog:visible');
      const field=dialog.locator('input:not([readonly]):not([type=radio])').last();
      const confirm=dialog.getByRole('button',{name:'确定',exact:true});
      const posts=[];
      pc.on('request',r=>{
        if (r.method()==='POST' && r.url().startsWith(url+'/api/stock/adj')) posts.push(r);
      });
      async function select(title) {
        await f.locator('.el-loading-mask').first().waitFor({state:'hidden'});
        await row.click();
        await f.getByRole('button',{name:title,exact:true}).click();
        await dialog.getByText(title,{exact:true}).first().waitFor();
      }
      async function closeBlocked(label) {
        assert.ok(await dialog.getByRole('button',{name:label}).isDisabled());
        const refresh=pc.waitForResponse(r=>r.url().startsWith(url+'/api/stock2?'));
        await dialog.locator('.el-dialog__footer').getByRole('button',{name:'关闭'}).click();
        await refresh;
        await dialog.waitFor({state:'hidden'});
      }
      const initial=await stock();
      await select('调整库存');
      await dialog.getByText('设为',{exact:true}).click();
      assert.equal(await field.inputValue(),'');
      await confirm.click();
      await dialog.getByText('请输入调整值',{exact:true}).waitFor();
      assert.equal(posts.length,0);
      await field.fill(String(initial));
      await dialog.getByText('请输入调整值',{exact:true}).waitFor({state:'hidden'});
      await adjustStock(-3);
      await confirm.click();
      await dialog.getByText(/调整依据缺失或已变化/).waitFor();
      assert.deepEqual(errors.splice(0),['/api/stock/adjust 409']);
      assert.equal(await field.inputValue(),String(initial));
      assert.equal(await stock(),initial-3);
      await shot(pc,'stock-adjust-conflict');
      await closeBlocked('需刷新');
      await select('调整库存');
      await field.fill('-2');
      await pc.route(url+'/api/stock/adjust',async route=>{
        const response=await route.fetch();
        assert.equal(response.status(),200);
        await route.abort('connectionreset');
      },{times:1});
      await confirm.evaluate(b=>{b.click();b.click();});
      await dialog.getByText(/调整结果未确认/).waitFor();
      assert.equal(posts.length,2);
      assert.equal(await stock(),initial-5);
      await shot(pc,'stock-adjust-uncertain');
      await closeBlocked('待核对');
      for (const [title,value,key] of [['调整成本价','12.345','cost'],['调整库位','R-01','pos']]) {
        await select(title);
        await field.fill(value);
        const refresh=pc.waitForResponse(r=>r.url().startsWith(url+'/api/stock2?'));
        await confirm.evaluate(b=>{b.click();b.click();});
        await refresh;
        await dialog.waitFor({state:'hidden'});
        const current=await api('stock/adjust?pid='+pid+'&wid=1');
        assert.equal(String(current[key]),value);
        assert.equal(current.qty,initial-5);
      }
      assert.equal(posts.length,4);
      const versions=posts.map(r=>r.headers()['x-jxc-expected']);
      assert.ok(versions.every(v=>/^[0-9a-f]{64}$/.test(v)));
      assert.equal(new Set(versions).size,4);
      await row.click();
      await adjustStock(1);
      await f.getByRole('button',{name:'调整库存',exact:true}).click();
      await f.getByText(/库存列表已变化/).waitFor();
      assert.equal(await dialog.count(),0);
      assert.equal(posts.length,4);
      // Keep shared table helpers but leave the source page's original stockPage in place.
      await pc.route(/\/static\/vue_stock\.js/,async route=>{
        const response=await route.fetch(), source=await response.text();
        const end=source.indexOf('const __VUE_STOCK_TPL');
        assert.ok(end>0);
        await route.fulfill({response,body:source.slice(0,end)});
      });
      await pc.goto(url+'/static/index.src.html');
      await pc.waitForFunction(()=>window.__JXC_CUR_PG==='products');
      await pc.evaluate(()=>nav('stock'));
      const original=pc.locator('#stk_body tr[data-i]').filter({hasText:'RM-001'});
      await original.click();
      await pc.locator('#stk_adj').click();
      await pc.locator('#aj_val').fill('1');
      await pc.locator('#aj_ok').evaluate(b=>{b.click();b.click();});
      await pc.locator('#dlg_bg').waitFor({state:'hidden'});
      assert.equal(await stock(),initial-3);
      assert.equal(posts.length,5);
      await original.click();
      await pc.locator('#stk_adjpos').click();
      await pc.locator('#ap_val').fill('R-02');
      await adjustStock(1);
      await pc.locator('#ap_ok').click();
      await pc.locator('#ap_ok:disabled').filter({hasText:'需刷新'}).waitFor();
      assert.equal(errors.shift(),'/api/stock/adjpos 409');
      assert.match(errors.shift(),/调整依据缺失或已变化/);
      assert.equal((await api('stock/adjust?pid='+pid+'&wid=1')).pos,'R-01');
      await pc.locator('#dlg').getByText('取消').click();
      await pc.locator('#stk_reload').click();
      await original.waitFor();
      assert.equal(posts.length,6);
      console.log('Verified outdated list, blank set, double click, lost reply, reviewed cost, position and fallback stock page');
    }
    async function countReview() {
      const before=await stock(), phone=await mobileLogin();
      const count=await open('check'), save=count.locator('#save_check');
      const input=count.locator(`#bill_items input[data-pid="${pid}"]`);
      const posts=[];
      for (const page of [phone,pc]) page.on('request',r=>{
        if (r.method()==='POST' && r.url()===url+'/api/check') posts.push(r.postDataJSON());
      });
      try {
        await count.locator('#load_check').click();
        assert.equal(await input.inputValue(),String(before));
        await phone.locator('.group').getByRole('button',{name:'库存盘点',exact:true}).click();
        await phone.getByRole('button',{name:'新建'}).click();
        const warehouse=phone.locator('.doc-fields select').first();
        await warehouse.selectOption('1');
        await phone.getByRole('button',{name:'添加商品'}).click();
        await phone.locator('.choices button').filter({hasText:'RM-001'}).click();
        assert.ok(await warehouse.isDisabled());
        await phone.getByLabel('实盘数量').fill(String(before));
        await adjustStock(-3);
        const alert=pc.waitForEvent('dialog');
        await save.click();
        const message=(await alert).message();
        assert.match(message,/整单未保存/);
        assert.deepEqual(errors.splice(0),['/api/check 409',message]);
        assert.equal(await input.inputValue(),String(before));
        await phone.getByRole('button',{name:'确认保存'}).click();
        await phone.getByRole('dialog').getByRole('button',{name:'确认',exact:true}).click();
        await phone.getByText(/整单未保存/).first().waitFor();
        await shot(phone,'count-mobile-conflict');
        assert.equal(await phone.getByLabel('实盘数量').inputValue(),String(before));
        assert.equal(await stock(),before-3);
        assert.equal(posts.length,2);
        assert.equal(posts[0].items[0].count_version,posts[1].items[0].count_version);
        await phone.getByRole('button',{name:'删除明细'}).click();
        assert.ok(await warehouse.isEnabled());
        await count.locator('#load_check').click();
        assert.equal(await input.inputValue(),String(before-3));
        await input.fill(String(before));
        let saved;
        await pc.route(url+'/api/check',async route=>{
          saved=await (await route.fetch()).json();
          await route.abort('connectionreset');
        },{times:1});
        const [lookup]=await Promise.all([
          pc.waitForResponse(r=>new URL(r.url()).pathname==='/api/check/receipt'),
          save.evaluate(b=>{b.click();b.click();})
        ]);
        await state(count,'待审核','审核');
        assert.deepEqual(await lookup.json(),{...saved,replayed:true});
        assert.equal(await count.locator('#ck_num').inputValue(),saved.num);
        assert.equal(saved.request_id,posts[2].request_id);
        assert.deepEqual(saved.items,[{pid,qty:before}]);
        assert.ok(await save.isDisabled());
        assert.equal(await stock(),before);
        assert.equal(posts.length,3);
        assert.notEqual(posts[0].items[0].count_version,posts[2].items[0].count_version);
        await shot(pc,'count-desktop-recovered');
      } finally { await phone.close(); }
      console.log('Verified stale desktop and phone counts, original inputs, refreshed quantities and lost save reply');
    }
    async function countReceipts() {
      const username='count-writer';
      await api('users',{username,password,realname:'盘点制单员'});
      const user=(await api('users')).find(u=>u.username===username);
      await api(`users/${user.id}/perms`,{perms:{reports:false,'menu:stock':false}},'PUT',user.expected);
      for (const mobile of [false,true]) for (const mode of ['recover','mismatch','no-query']) {
        const limited=mode==='no-query', name=limited?username:'admin', before=await stock();
        const page=mobile?await mobileLogin(name):await login(name);
        const requests=[];
        let saved,submit,form,save;
        try {
          if (mobile) {
            await page.locator('.group').getByRole('button',{name:'库存盘点',exact:true}).click();
            if (!limited) await page.getByRole('button',{name:'新建'}).click();
            await page.locator('.doc-fields select').first().selectOption('1');
            await page.getByRole('button',{name:'添加商品'}).click();
            await page.locator('.choices button').filter({hasText:'RM-001'}).click();
            await page.getByLabel('实盘数量').fill(String(before));
            save=page.getByRole('button',{name:'确认保存'});
            await save.click();
            submit=page.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
          } else {
            form=await open('check',page);
            await form.locator('#load_check').click();
            await form.locator(`#bill_items input[data-pid="${pid}"]`).fill(String(before));
            submit=save=form.locator('#save_check');
          }
          await page.route(/\/api\/check(?:$|\/receipt\?)/,async route=>{
            const req=route.request(), response=await route.fetch();
            requests.push(req.method());
            const data=await response.json();
            if (req.method()==='POST') {
              saved=data;
              assert.match(saved.request_id,/^[a-f0-9]{32}$/);
              assert.equal(saved.request_id,req.postDataJSON().request_id);
              assert.deepEqual(saved.items,[{pid,qty:before}]);
              return route.abort('connectionreset');
            }
            assert.equal(new URL(req.url()).searchParams.get('request_id'),saved.request_id);
            assert.deepEqual(data,{...saved,replayed:true});
            if (mode==='mismatch') data.items[0].qty+=1;
            await route.fulfill({json:data});
          });
          await submit.click();
          if (mode==='recover') {
            if (mobile) {
              await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
              await page.locator('main .panel b').filter({hasText:saved.num}).first().waitFor();
            } else {
              await state(form,'待审核','审核');
              assert.equal(await form.locator('#ck_num').inputValue(),saved.num);
              assert.ok(await save.isDisabled());
            }
          } else {
            if (mobile) {
              // The warning can appear while the receipt lookup is still in flight.
              await page.getByRole('dialog').waitFor({state:'hidden'});
              await page.locator('.warning').filter({hasText:'提交结果未知'}).waitFor();
            } else {
              await form.locator('.entry-state').filter({hasText:'待核对'}).waitFor();
              assert.match(errors.pop(),/盘点保存结果未确认/);
              if (!limited) assert.ok(await btn(form,'审核').isDisabled());
            }
            assert.ok(await save.isDisabled());
          }
          assert.deepEqual(requests,limited?['POST']:['POST','GET']);
          assert.deepEqual((await api('miscq/'+saved.num)).items,[]);
          assert.equal(await stock(),before);
          await shot(page,`count-${mobile?'mobile':'desktop'}-${mode}`);
          await api('miscq/'+saved.num,null,'DELETE');
          assert.equal(await stock(),before);
          console.log('Verified zero-difference count',mobile?'mobile':'desktop',mode);
        } finally { await page.close(); }
      }
    }
    async function catalogCsv() {
      const csv=text=>({name:'data.csv',mimeType:'text/csv',buffer:Buffer.from(text)});
      const products=frame(pc,'products'), route='**/api/import/csv';
      const input=products.locator('input[type=file]');
      const [submitted]=await Promise.all([pc.waitForResponse(route),
        input.setInputFiles(csv('\ufeff名称,编码,进价,售价\r\n螺钉,CSV-A,6.25,9.8'))]);
      assert.equal(submitted.status(),200);
      await products.locator('.vp-row').filter({hasText:'CSV-A'}).first().waitFor();
      const [a]=await api('products?kw=CSV-A');
      assert.deepEqual([a.code,a.name,a.price_in,a.price_sale],['CSV-A','螺钉',6.25,9.8]);
      const [download]=await Promise.all([pc.waitForEvent('download'),products.getByRole('button',{name:'导出',exact:true}).click()]);
      const exported=fs.readFileSync(await download.path(),'utf8');
      assert.ok(exported.includes('CSV-A'));
      await pc.evaluate(()=>nav('dataimport'));
      const imports=frame(pc,'dataimport'), result=imports.locator('#im_result');
      const file=imports.locator('#im_file'), go=imports.locator('#im_go');
      async function send(text,status=200) {
        await file.setInputFiles(csv(text));
        const [response]=await Promise.all([pc.waitForResponse(route),go.click()]);
        assert.equal(response.status(),status);
        await imports.locator('#im_go:enabled').waitFor();
        if (status!==200) assert.equal(errors.pop(),'/api/import/csv '+status);
        return response.json();
      }
      assert.deepEqual(await send(exported),{added:0,skipped:2});
      const head='编码,名称,规格,进价,售价\n';
      const row='CSV-B,"线夹,大号",12,6.25,9.8';
      await send(head+row+'\nCSV-C,漏列,10,1',400);
      await result.filter({hasText:'第 3 行列数'}).waitFor();
      const rejectedColor=await result.evaluate(el=>getComputedStyle(el).color);
      assert.deepEqual(await api('products?kw=CSV-B'),[]);
      await shot(pc,'catalog-csv-rejected');
      await file.setInputFiles(csv([0xff,0xfe,0x00]));
      assert.equal(await result.textContent(),'');
      await go.click();
      await result.filter({hasText:'UTF-8'}).waitFor();
      assert.deepEqual(await send(head+row),{added:1,skipped:0});
      const [b]=await api('products?kw=CSV-B');
      assert.deepEqual([b.name,b.spec,b.price_in,b.price_sale],['线夹,大号','12',6.25,9.8]);
      await imports.locator('#im_kind').selectOption('customers');
      await send('客户名称,地址,电话\n"新,客户","一层\n二层",00123');
      const party=(await api('customers')).find(c=>c.name==='新,客户');
      assert.deepEqual([party.address,party.phone],['一层\n二层','00123']);
      assert.notEqual(await result.evaluate(el=>getComputedStyle(el).color),rejectedColor);
      await shot(pc,'catalog-csv-accepted');
      console.log('Verified exported CSV, reordered fields, quoted products, atomic rejection, UTF-8 and multiline customer');
    }
    async function productFields() {
      const code='KEEP-047';
      const product=(await api('products',{code,name:'停用套管',pym:'TYTG',sort:'耗材',unit:'件',stop:1,cas:'REF',
        safeqty:7,price_member:8.3,price_sale:9.75,price_in:6.25,barcode:'003',lowqty:3,memo:'原备注'})).id;
      const read=async()=>(await api('products?kw='+code))[0];
      const before=await read();
      const page=await login('admin'), f=frame(page,'products'), dialog=f.locator('.product-dialog');
      const save=async button=>{
        const [response]=await Promise.all([
          page.waitForResponse(r=>r.url()===url+'/api/products/'+product && r.request().method()==='PUT'),
          button.click()
        ]);
        assert.equal(response.status(),200);
        return response.request().postDataJSON();
      };
      try {
        await f.locator('.vp-row').filter({hasText:code}).first().dblclick();
        await dialog.locator('.el-form-item').filter({hasText:'产品名称'}).locator('input').fill('新版套管');
        await shot(page,'product-fields-main');
        await save(dialog.getByRole('button',{name:'保存',exact:true}));
        await dialog.waitFor({state:'hidden'});
        assert.deepEqual(await read(),{...before,name:'新版套管'});
        await f.locator('body').evaluate((_,id)=>prodDialog(id),product);
        await f.locator('#pf_name').fill('旧版套管');
        await shot(page,'product-fields-legacy');
        const body=await save(f.locator('#pf_save_close'));
        for (const k of ['cas','safeqty','price_member']) assert.ok(!(k in body));
        assert.deepEqual(await read(),{...before,name:'旧版套管'});
        assert.deepEqual(await api('products?for_bill=1&kw='+code),[]);
        console.log('Verified both product editors preserve hidden prices, stock limits and stopped status');
      } finally { await page.close(); }
    }
    async function entryWarehouse() {
      const fields=f=>f.locator('#be_wid,#b_wid,#tr_from');
      const optionNames=field=>field.locator('option:enabled').allTextContents();
      const turn=(id,stop)=>api('warehouses/'+id,{name:id===1?'主仓':'备用仓库',stop},'PUT');
      const mdate=await pc.evaluate(()=>jxcUI.today());
      const docs=[];
      for (const key of ['prod_out','prod_in','misc_in','misc_out']) {
        const issue=key==='prod_out', prod=key.startsWith('prod');
        const {num}=await api(prod?'production/'+(issue?'out':'in')+'_batch':'misc/'+key,{
          mdate,wid:1,dept:issue?String(dept.id):dept.name,keyman:'经手人',receiver:issue?'装配一组':'',
          reason:'装配车间',items:[{pid,qty:1,price:10}]
        });
        docs.push({key,num});
      }
      const before=await stock();
      await api('userprefs',{kv:{ui_default_wid:'2'}});
      const pref=await open('prod_out');
      assert.equal(await fields(pref).inputValue(),'2');
      await pref.locator('#be_prod_dl option').filter({hasText:'库存 0'}).waitFor({state:'attached'});
      const transfer=await open('transfer');
      const from=fields(transfer), to=transfer.locator('#tr_to'), save=btn(transfer,'保存');
      assert.equal(await from.inputValue(),'2');
      assert.equal(await to.inputValue(),'');
      assert.ok(await save.isDisabled());
      assert.deepEqual(await optionNames(to),['总仓库']);
      await to.selectOption('1');
      assert.ok(await save.isEnabled());
      await from.selectOption('1');
      assert.equal(await to.inputValue(),'');
      assert.deepEqual(await optionNames(to),['备用仓库']);
      assert.ok(await save.isDisabled());
      await shot(pc,'warehouse-transfer-reselect');
      await turn(2,1);
      await open('prod_out');
      await btn(pref,'重置').click();
      await pref.locator('#be_wid option:checked').filter({hasText:'默认仓库不可用'}).waitFor({state:'attached'});
      assert.ok(await btn(pref,'保存').isDisabled());
      assert.doesNotMatch(await pref.locator('#be_prod_dl').textContent(),/库存/);
      await fields(pref).selectOption('1');
      assert.ok(await btn(pref,'保存').isEnabled());
      assert.match(await pref.locator('#be_prod_dl').textContent(),new RegExp('库存 '+before));
      const count=await open('check');
      assert.ok(await count.locator('#load_check').isDisabled());
      assert.ok(await btn(count,'保存').isDisabled());
      await fields(count).selectOption('1');
      await count.locator('#bill_items input[data-pid]').first().waitFor();
      assert.ok(await count.locator('#load_check').isEnabled());
      await turn(1,1);
      const allStopped=await open('matplan');
      assert.ok(await allStopped.locator('#mp_save').isDisabled());
      assert.equal(await fields(allStopped).inputValue(),'');
      await turn(2,0);
      await api('userprefs',{kv:{ui_default_wid:''}});
      const page=await login('admin');
      const keys=['prod_out','prod_in','matplan','misc_out','misc_in','scrt','wailiao','watui','wairu',
        'baoyi','baosun','transfer','purchase_order','sale_order','sale_return','purchase_return','quote','check'];
      for (const key of keys) {
        const f=await open(key,page);
        assert.deepEqual(await optionNames(fields(f)),['备用仓库'],key);
        assert.equal(await fields(f).inputValue(),'2',key);
        assert.equal(await btn(f,key==='matplan'?'生成领料计划':'保存').isDisabled(),key==='transfer',key);
        if (key==='transfer') assert.deepEqual(await optionNames(f.locator('#tr_to')),[]);
      }
      for (const {key,num} of docs) {
        const f=await open(key,page);
        await f.locator('body').evaluate((_,{key,num})=>{
          if (key==='prod_out') editProdIssue(num);
          else if (key==='prod_in') editProdIn(num);
          else editMisc(key,num);
        },{key,num});
        await state(f,'待审核','审核');
        assert.equal(await fields(f).inputValue(),'1');
        assert.equal(await fields(f).locator('option:checked:disabled').textContent(),'主仓（已停用）');
        assert.ok(await btn(f,'保存').isDisabled());
        assert.ok(await btn(f,'打印').isEnabled());
        if (key==='prod_out') await shot(page,'warehouse-issue-original');
        await fields(f).selectOption('2');
        await state(f,'未保存修改','保存');
        for (const action of ['打印','审核']) assert.ok(await btn(f,action).isDisabled());
        assert.equal((await api((key.startsWith('prod')?'production':'misc/'+key)+'/'+num)).head.wid,1);
      }
      await page.evaluate(()=>nav('moves'));
      const moves=frame(page,'moves');
      await moves.locator('#mv_wid').selectOption('1');
      assert.equal(await moves.locator('#mv_wid option:checked').textContent(),'主仓');
      await page.close();

      await pc.route(url+'/api/warehouses',r=>r.abort('connectionreset'));
      const offline=await open('misc_out');
      assert.equal(await fields(offline).inputValue(),'');
      assert.ok(await btn(offline,'保存').isDisabled());
      assert.doesNotMatch(await offline.locator('#be_prod_dl').textContent(),/库存/);
      await offline.locator('#be_quick').fill('RM-001');
      await offline.locator('#be_quick').press('Enter');
      await offline.locator('[data-line]').first().waitFor();
      assert.doesNotMatch(await offline.locator('#be_items').textContent(),/库存/);
      await shot(pc,'warehouse-offline-stock');
      assert.equal(await stock(),before);
      console.log('Verified',keys.length,'entry pages, stopped originals, warehouse switch, counts, stock hints and history');
    }
    async function tradeWarehouse() {
      const route=url+'/api/warehouses', writes=[];
      const listen=page=>page.on('request',r=>{
        if (r.method()!=='GET' && /^\/api\/(sale|purchase)(\/[^/]+)?$/.test(new URL(r.url()).pathname)) {
          writes.push([r.method(),r.postDataJSON().wid]);
        }
      });
      const select=f=>f.locator('.vb-form .el-form-item').filter({hasText:'仓库'}).locator('.el-select');
      const wid=f=>f.locator('.vb-wrap').evaluate(()=>window.__BILL_VM.h.wid);
      const readStock=async()=> (await api('stock2?wid=1')).map(r=>[r.qty,r.amount]);
      const turn=(id,stop)=>api('warehouses/'+id,{name:id===1?'主仓':'备用仓库',stop},'PUT');
      const fill=f=>f.locator('.vb-wrap').evaluate((_,pid)=>{
        const v=window.__BILL_VM;
        v.h.partner=v.kind==='sale'?'试用客户':'试用供应商';
        v.onPick(pid);
      },pid);
      const blocked=async(f,notice)=>{
        await f.locator('.el-alert').filter({hasText:notice}).waitFor();
        assert.ok(await btn(f,'保存').isDisabled());
        const count=writes.length;
        await f.locator('.vb-wrap').evaluate(()=>window.__BILL_VM.save());
        assert.equal(writes.length,count);
      };
      const retry=async f=>{
        await f.getByRole('button',{name:'重新读取仓库'}).click();
        await f.locator('.el-loading-mask').first().waitFor({state:'hidden'});
      };
      const choose=async(f,name)=>{
        await select(f).click();
        await f.locator('.el-select-dropdown__item:visible').filter({hasText:name}).click();
      };
      const docs={};
      listen(pc);
      for (const key of ['sale','purchase']) {
        const before=await readStock();
        await pc.route(route,r=>r.abort('connectionreset'),{times:1});
        const f=await open(key);
        await fill(f);
        await blocked(f,'仓库列表读取失败');
        assert.equal(await wid(f),null);
        assert.deepEqual(await readStock(),before);
        assert.deepEqual(await api(key+'?for_bill=1'),[]);
        if (key==='sale') await shot(pc,'trade-warehouse-offline');
        await pc.route(route,r=>r.fulfill({json:[{id:1,name:'无状态'}]}),{times:1});
        await retry(f);
        await blocked(f,'仓库列表读取失败');
        await retry(f);
        await blocked(f,'请选择在用仓库');
        await choose(f,'总仓库');
        await btn(f,'保存').click();
        await state(f,'待审核','审核');
        docs[key]=await f.locator('.vb-num').innerText();
        assert.equal((await api(key+'/'+docs[key])).head.wid,1);
        assert.deepEqual(await readStock(),key==='sale'?[[99,990]]:[[100,1000]]);
      }
      assert.deepEqual(writes,[['POST',1],['POST',1]]);
      await api('userprefs',{kv:{ui_default_wid:'2'}});
      const preferred=await login('admin');
      listen(preferred);
      const purchase=await open('purchase',preferred);
      assert.equal(await wid(purchase),2);
      await fill(purchase);
      await turn(2,1);
      await btn(purchase,'保存').click();
      await blocked(purchase,'原仓库不可用');
      assert.equal(errors.pop(),'/api/purchase 400');
      assert.equal(await wid(purchase),2);
      assert.equal((await api('purchase?for_bill=1')).length,1);
      assert.deepEqual(await readStock(),[[100,1000]]);
      await btn(purchase,'重置').click();
      await blocked(purchase,'默认仓库不可用');
      assert.equal(await wid(purchase),null);
      await shot(preferred,'trade-warehouse-default');
      await turn(1,1);
      const none=await open('sale',preferred);
      await fill(none);
      await blocked(none,'没有在用仓库');
      assert.equal(await wid(none),null);
      await preferred.close();

      await turn(2,0);
      await api('userprefs',{kv:{ui_default_wid:''}});
      const page=await login('admin');
      listen(page);
      for (const key of ['purchase','sale']) {
        const f=await open(key,page);
        assert.equal(await wid(f),2);
        await select(f).filter({hasText:'备用仓库'}).waitFor();
        await f.locator('.vb-wrap').evaluate((_,num)=>window.__BILL_VM.loadBill(num),docs[key]);
        assert.equal(await wid(f),1);
        await blocked(f,'原仓库不可用');
        await select(f).filter({hasText:'主仓（已停用）'}).waitFor();
        await btn(f,'审核').click();
        await state(f,'已审核','反审');
        assert.ok(await btn(f,'打印').isEnabled());
        await btn(f,'反审').click();
        await state(f,'待审核','审核');
        assert.equal((await api(key+'/'+docs[key])).head.wid,1);
        await select(f).click();
        await f.locator('.el-select-dropdown__item.is-disabled:visible').filter({hasText:'主仓'}).waitFor();
        if (key==='sale') await shot(page,'trade-warehouse-original');
        await f.locator('.el-select-dropdown__item:visible').filter({hasText:'备用仓库'}).click();
        await state(f,'未保存修改','保存');
        assert.equal(await wid(f),2);
        assert.ok(await btn(f,'审核').isDisabled());
        discardDraft=true;
        await btn(f,'重置').click();
        await state(f,'待保存','保存');
        assert.equal(await wid(f),2);
      }
      assert.deepEqual(writes,[['POST',1],['POST',1],['POST',2]]);
      assert.deepEqual(await readStock(),[[100,1000]]);
      await page.evaluate(()=>nav('stock_query'));
      const history=frame(page,'stock_query');
      await history.locator('#sh_date').fill('2099-12-31');
      await history.locator('#sh_wid').selectOption('1');
      await history.locator('tr').filter({hasText:'RM-001'}).filter({hasText:'100'}).waitFor();
      const phone=await mobileLogin();
      await phone.locator('.group').getByRole('button',{name:'销售出库',exact:true}).click();
      await phone.getByRole('button',{name:'新建'}).click();
      const wh=phone.locator('.doc-fields select').first();
      await wh.locator('option[value="2"]').waitFor({state:'attached'});
      assert.equal(await wh.inputValue(),'2');
      assert.equal(await wh.locator('option[value="1"]').count(),0);
      await phone.close();
      await page.close();
      console.log('Verified trade warehouse failure, draft retry, personal defaults, stopped originals, stock history and mobile choices');
    }
    async function warehouseReview() {
      const page=await login('maker'), f=frame(page,'warehouses');
      const warehouses=()=>api('warehouses');
      const original=(await warehouses()).find(w=>w.code==='ZZ');
      const path='warehouses/'+original.id, target=url+'/api/'+path;
      const read=async()=>(await warehouses()).find(w=>w.id===original.id);
      const current=f.locator('.vw-table tr').filter({hasText:'ZZ'});
      const dialog=f.getByRole('dialog');
      const field=label=>dialog.locator('.el-form-item').filter({hasText:label}).locator('input');
      const save=dialog.getByRole('button',{name:'保存',exact:true});
      const writes=[];
      page.on('request',r=>{
        if (r.url()===target) writes.push({method:r.method(),expected:r.headers()['x-jxc-expected']});
      });
      const close=async()=>{
        await dialog.getByRole('button',{name:'取消',exact:true}).click();
        await dialog.waitFor({state:'hidden'});
        await f.locator('.vw-table .el-loading-mask').waitFor({state:'hidden'});
      };
      const remove=async(before,status)=>{
        await current.getByRole('button',{name:'删除'}).click();
        const box=f.locator('.el-message-box');
        await box.waitFor();
        if (before) await before();
        const [response]=await Promise.all([page.waitForResponse(target),box.locator('.el-button--primary').click()]);
        assert.equal(response.status(),status);
      };
      try {
        await page.evaluate(()=>nav('warehouses'));
        await current.getByRole('button',{name:'修改'}).click();
        await field('仓库名称').fill('旧窗口改名');
        await api(path,{name:'停用仓库',stop:1,person:'管理员',phone:'0012'},'PUT');
        const stopped=await read();
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.ok(await save.isDisabled());
        assert.equal(await field('仓库名称').inputValue(),'旧窗口改名');
        assert.deepEqual(await read(),stopped);
        await shot(page,'warehouse-edit-conflict');
        await close();
        await current.filter({hasText:'停用仓库'}).waitFor();
        await remove(()=>api(path,{name:'仓库最新名称'},'PUT'),409);
        assert.equal(errors.pop(),'/api/'+path+' 409');
        await current.filter({hasText:'仓库最新名称'}).waitFor();
        assert.deepEqual(await read(),{...stopped,name:'仓库最新名称'});
        await current.getByRole('button',{name:'修改'}).click();
        await field('地址').fill('西楼');
        await save.click();
        await dialog.waitFor({state:'hidden'});
        await current.filter({hasText:'西楼'}).waitFor();
        assert.deepEqual(await read(),{...stopped,name:'仓库最新名称',address:'西楼'});
        await remove(null,200);
        await current.waitFor({state:'detached'});
        assert.equal(await read(),undefined);
        assert.deepEqual(writes.map(r=>r.method),['PUT','DELETE','PUT','DELETE']);
        for (const r of writes) assert.match(r.expected,/^[0-9a-f]{64}$/);

        await f.getByRole('button',{name:'新增仓库'}).click();
        await field('仓库名称').fill('新分仓');
        let posts=0;
        await page.route(url+'/api/warehouses',async route=>{
          if (route.request().method()!=='POST') return route.continue();
          posts++;
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        });
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'结果未确认'}).waitFor();
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        assert.equal(posts,1);
        const added=(await warehouses()).filter(w=>w.name==='新分仓');
        assert.equal(added.length,1);
        await shot(page,'warehouse-create-lost-reply');
        await close();
        await f.locator('body').evaluate(()=>whPage($('bar'),$('grid')));
        await f.locator(`[data-wedit="${added[0].id}"]`).click();
        await f.locator('#we_phone').fill('0034');
        const [legacy]=await Promise.all([page.waitForResponse(url+'/api/warehouses/'+added[0].id),
          f.locator('#we_save').click()]);
        assert.equal(legacy.status(),200);
        assert.match(legacy.request().headers()['x-jxc-expected'],/^[0-9a-f]{64}$/);
        assert.equal((await warehouses()).find(w=>w.id===added[0].id).phone,'0034');
        console.log('Verified warehouse conflict drafts, reviewed delete, lost creation reply and classic edit');
      } finally { await page.close(); }
    }
    async function entryLayout() {
      const code='MAT'+'0123456789'.repeat(10), spec='AB'.repeat(55);
      await api('products',{name:'长规格套管',code,spec,pym:'CGGTG',sort:'原料',unit:'piece',price_sale:12});
      const before=await api('stock');
      for (const key of ['quote','sale_order','purchase_order','prod_out','prod_in','misc_in','sale_return','transfer']) {
        await pc.setViewportSize({width:1440,height:820});
        const f=await open(key);
        await f.locator('#be_prod_dl').waitFor({state:'attached'});
        const party={quote:'#qo_cust',sale_order:'#be_partner',purchase_order:'#be_partner',sale_return:'#xt_partner'}[key];
        if (party) await f.locator(party).selectOption(key==='purchase_order'?'试用供应商':'试用客户');
        const input=f.locator('#be_quick'), row=f.locator('#be_items [data-line]');
        await input.fill(code);
        await input.press('Enter');
        await row.waitFor();
        assert.equal(await row.locator('.line-code').textContent(),code);
        if (key!=='transfer') assert.equal(await row.locator('.line-spec').textContent(),spec);
        for (const width of key==='quote'?[1440,1024]:[1440]) {
          await pc.setViewportSize({width,height:820});
          const geometry=await row.evaluate(el=>{
            const box=document.getElementById('be_items');
            const right=el.lastElementChild.getBoundingClientRect().left;
            const visible=Array.from(el.querySelectorAll('input')).every(field=>field.getBoundingClientRect().right<=right);
            const wrapped=Array.from(el.querySelectorAll('.line-code,.line-unit,.line-spec')).every(cell=>
              cell.scrollWidth<=cell.clientWidth && cell.scrollHeight<=cell.clientHeight);
            return {wrapped,visible,page:document.documentElement.scrollWidth<=innerWidth,table:box.scrollWidth<=box.clientWidth};
          });
          assert.deepEqual(geometry,{wrapped:true,visible:true,page:true,table:true},key+' at '+width);
          if (key==='quote' || key==='prod_out') await shot(pc,`layout-${key}-${width}`);
        }
      }
      const page=await mobileLogin(), posts=[];
      page.on('request',r=>{if (r.method()==='POST' && r.url()===url+'/api/quote') posts.push(r.method());});
      let release;
      try {
        await page.locator('.group').getByRole('button',{name:'销售报价',exact:true}).click();
        await page.getByRole('button',{name:'新建'}).click();
        await page.locator('.doc-fields select').first().selectOption('1');
        const add=page.getByRole('button',{name:'添加商品'}), choice=page.locator('.choices button').filter({hasText:'RM-001'});
        const verify=async (container,text)=>{
          const note=page.locator(container+' .form-note').filter({hasText:text});
          await note.waitFor();
          assert.equal(await page.locator('.toast').count(),0);
          assert.ok(await note.evaluate(el=>{
            const rect=el.getBoundingClientRect();
            const fields=document.querySelectorAll(el.closest('.sheet')?'.sheet :is(input,button)':'header button,main :is(input,select,textarea,button)');
            return rect.top>=0 && rect.bottom<=innerHeight && document.documentElement.scrollWidth<=innerWidth &&
              Array.from(fields).every(field=>{
                const box=field.getBoundingClientRect();
                return box.top>=rect.bottom || box.bottom<=rect.top || box.left>=rect.right || box.right<=rect.left;
              });
          }));
        };
        for (const width of [390,320]) {
          await page.setViewportSize({width,height:740});
          await page.getByRole('button',{name:'确认保存'}).click();
          await verify('header','请选择客户');
          await shot(page,'layout-phone-'+width);
        }
        await page.locator('.party .choice').tap();
        assert.equal(await page.locator('.form-note').count(),0);
        await page.locator('.choices button').filter({hasText:'试用客户'}).tap();
        const path=url+'/api/mobile/options/quote/products?wid=1&kw=';
        const hold=new Promise(resolve=>release=resolve);
        await page.route(path,async route=>{await hold;await route.abort('connectionreset');},{times:1});
        await Promise.all([page.waitForRequest(path),add.tap()]);
        await page.getByLabel('检索').fill('RM-001');
        await choice.tap();
        await page.locator('.doc-items .item').waitFor();
        const failed=page.waitForEvent('requestfailed',r=>r.url()===path);
        release();
        await failed;
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await page.locator('.form-note,.toast').count(),0);
        await add.tap();
        await choice.tap();
        await verify('.sheet','已添加此商品');
        await shot(page,'layout-picker-320');
        await page.getByRole('button',{name:'关闭',exact:true}).tap();
        assert.equal(await page.locator('.form-note,.toast').count(),0);
        assert.equal(await page.locator('.doc-items .item').count(),1);
        assert.deepEqual(posts,[]);
        assert.deepEqual(await api('stock'),before);
        console.log('Verified eight long-code forms, phone validation and duplicate picker messages, late search error and unchanged stock');
      } catch (e) {
        await shot(page,'layout-failure');
        throw e;
      } finally { release?.(); await page.close(); }
    }
    async function barcodeEntry() {
      const before=await api('stock'), wrong=[];
      const labels=[['00Ab91','大写标签','SCAN-1'],['00ab91','小写标签','SCAN-2']];
      for (const [barcode,name,code] of labels) {
        await api('products',{code,name,pym:'BQ'+code,barcode,sort:'耗材',unit:'件',price_in:7,price_sale:12});
      }
      const page=await login('admin');
      try {
        for (const key of ['prod_out','prod_in','misc_in','purchase_order','sale_order','quote','sale_return','transfer']) {
          const f=await open(key,page);
          await f.locator('#be_prod_dl').waitFor({state:'attached'});
          const partner={purchase_order:'#be_partner',sale_order:'#be_partner',quote:'#qo_cust',sale_return:'#xt_partner'}[key];
          if (partner) await f.locator(partner).selectOption(key==='purchase_order'?'试用供应商':'试用客户');
          const input=f.locator('#be_quick'), names=f.locator('#be_items [data-line] .line-name');
          for (const [i,[barcode]] of labels.entries()) {
            await input.fill(barcode);
            await input.press('Enter');
            await names.nth(i).waitFor();
          }
          const selected=await names.allTextContents();
          if (selected.join(',')!==labels.map(([,name])=>name).join(',')) wrong.push([key,selected]);
          if (key==='prod_out') await shot(page,'scan-case-issue');
          if (key==='prod_in') {
            await input.fill('00AB91');
            await input.press('Enter');
            assert.equal(errors.pop(),'未找到产品: 00AB91');
            assert.deepEqual(await names.allTextContents(),selected);
            await input.fill('写标签');
            await input.press('Enter');
            const matches=f.locator('#dlg button[data-pid]');
            await matches.nth(1).waitFor();
            assert.equal(await matches.count(),2);
            assert.deepEqual(await names.allTextContents(),selected);
            await matches.first().click();
            await names.nth(2).waitFor();
            assert.equal(await input.inputValue(),'');
          }
        }
        assert.deepEqual(await api('stock'),before);
        assert.deepEqual(wrong,[],'Incorrect product for a case-sensitive barcode: '+JSON.stringify(wrong));
        console.log('Verified exact barcode case and leading zeros in eight desktop document forms');
      } finally { await page.close(); }
    }
    async function productPrint() {
      const stale=[];
      for (const mode of ['vue','classic']) {
        const username='label-'+mode, classic=mode==='classic';
        await api('users',{username,password,realname:'条码员'+mode});
        const code='LABEL-'+mode, original={code,name:'旧标签'+mode,pym:'BQ',unit:'件',sort:'耗材',barcode:'00002',price_sale:3};
        const id=(await api('products',original)).id;
        const updated={...original,name:'新标签'+mode,barcode:'001&"A'+(classic?'2':'1'),price_sale:12.75,
          color:'红',brand:'示例',memo:'仅限档案'};
        const page=await login(username), f=frame(page,'products'), previews=[];
        try {
          await page.context().route('https://cdn.jsdelivr.net/**',route=>route.abort());
          page.on('popup',popup=>previews.push(popup));
          await f.locator('.vp-row').filter({hasText:code}).first().waitFor();
          if (classic) await f.locator('body').evaluate(()=>classicProductsPage($('bar'),$('grid')));
          // Keep the real preview DOM and script load event, without a CDN or a printer.
          await f.locator('body').evaluate(()=>{
            const open=window.open;
            window.open=(...args)=>{
              const w=open(...args);
              if (!w) return w;
              const proto=w.HTMLScriptElement.prototype;
              const src=Object.getOwnPropertyDescriptor(proto,'src');
              Object.defineProperty(proto,'src',{...src,set(value){
                if (!value.endsWith('/JsBarcode.all.min.js')) throw new Error('Unexpected label script');
                const stub=window.failLabel?'throw new Error("invalid code")':
                  "document.querySelector(sel).setAttribute('data-value',value)";
                src.set.call(this,'data:text/javascript,'+encodeURIComponent(
                  "window.print=()=>document.body.dataset.printed='1';window.JsBarcode=(sel,value)=>{"+stub+"};"));
              }});
              return w;
            };
          });
          const row=text=>f.locator(classic?'#pp_grid tr[data-pid]':'.vp-row').filter({hasText:text}).first();
          const print=f.getByRole('button',{name:'条码打印',exact:true});
          const select=async text=>{
            await row(text).click();
            await f.locator(classic?'#pp_grid tr[aria-current=true]':'.vp-sum').filter({hasText:text}).first().waitFor();
            await f.locator('button:enabled').filter({hasText:'条码打印'}).waitFor();
          };
          await select(code);
          await api('products/'+id,updated,'PUT');
          const changed=Promise.race([
            page.waitForEvent('popup'),
            row(updated.name).waitFor().then(()=>null)
          ]);
          await print.click();
          const previous=await changed;
          if (previous) {
            stale.push(mode);
            await previous.close();
            continue;
          }
          assert.deepEqual(previews,[]);
          if (classic) assert.match(errors.pop(),/产品资料已变化/);
          else await f.getByText(/产品资料已变化/).first().waitFor();
          await shot(page,'label-changed-'+mode);
          if (classic) {
            await f.locator('#pp_kw').fill(updated.barcode);
            await row('RM-001').waitFor({state:'hidden'});
            await row(updated.name).waitFor();
            await f.locator('#pp_kw').clear();
            await row('RM-001').waitFor();
          }
          await select(code);
          const check=url+'/api/products?review=1&kw='+code;
          let release;
          const held=new Promise(resolve=>{release=resolve;});
          await page.route(check,async route=>{
            const response=await route.fetch();
            await held;
            await route.fulfill({response});
          },{times:1});
          const pending=page.waitForRequest(check);
          await print.click();
          await pending;
          assert.ok(await print.isDisabled());
          await row('RM-001').click();
          const reply=page.waitForResponse(check);
          release();
          assert.equal((await reply).status(),200);
          await f.locator(classic?'#pp_grid tr[aria-current=true]':'.vp-sum').filter({hasText:'RM-001'}).first().waitFor();
          await select(code);
          assert.deepEqual(previews,[]);
          const [popup]=await Promise.all([page.waitForEvent('popup'),print.click()]);
          await popup.locator('body[data-printed="1"]').waitFor({timeout:7000});
          assert.equal(await popup.locator('#bc').getAttribute('data-value'),updated.barcode);
          const label=await popup.locator('body').innerText();
          assert.ok(label.includes(updated.name) && label.includes(code) && label.includes('12.75') && !label.includes(original.name));
          await popup.close();
          await f.locator('body').evaluate(()=>{ window.failLabel=true; });
          const [invalid]=await Promise.all([page.waitForEvent('popup'),print.click()]);
          await invalid.getByText(/条码生成失败/).first().waitFor({timeout:7000});
          assert.equal(await invalid.locator('body').getAttribute('data-printed'),null);
          await invalid.close();
          const clerk=(await api('users')).find(r=>r.username===username);
          await api(`users/${clerk.id}/perms`,{perms:{'menu:products':false}},'PUT',clerk.expected);
          const denied=page.waitForResponse(check);
          await print.click();
          assert.equal((await denied).status(),403);
          await row(code).waitFor({state:'hidden'});
          await f.getByText(/没有产品资料.*权限/).first().waitFor();
          assert.equal(errors.pop(),'/api/products 403');
          assert.equal(previews.length,2);
          await shot(page,'label-denied-'+mode);

          // Revoking the catalog menu alone still allows an otherwise authorized sale.
          const bill=await open('sale',page);
          if (classic) {
            await bill.locator('body').evaluate(()=>billEntryPage('sale',$('bar'),$('grid')));
            await bill.locator('#be_quick').fill(updated.barcode);
            await bill.locator('#be_quick').press('Enter');
            const line=await bill.locator('body').evaluate(()=>window.BE.items.find(r=>r.pid));
            assert.ok(line,'Classic entry did not find the printed barcode');
            assert.deepEqual([line.pid,line.pname,line.color,line.brand,line.price],[id,updated.name,'红','示例',12.75]);
          } else {
            const picker=bill.locator('.vb-picker input');
            await bill.locator('.vb-picker').click();
            await picker.fill(updated.barcode);
            await bill.locator('.el-select-dropdown__item:visible').filter({hasText:code}).click();
            const line=bill.locator('.vb-table tr.el-table__row').filter({hasText:updated.name});
            assert.equal(await line.getByLabel('单价').inputValue(),'12.75');
          }
          await shot(page,'label-picker-'+mode);
        } finally { await page.close(); }
      }
      assert.deepEqual(stale,[],'Stale product label printed: '+stale.join(', '));
      console.log('Verified product labels after edits, delayed replies, changed selection, revocation and authorized sales in both layouts');
    }
    async function productReview() {
      const original={code:'RACE-048',name:'原套管',pym:'YTG',sort:'耗材',unit:'件',price_sale:9.75,sortcode:'1'};
      const id=(await api('products',original)).id;
      const other=(await api('products',{...original,code:'OTHER-048',name:'另一件商品',sortcode:'2'})).id;
      const path='products/'+id, target=url+'/api/'+path;
      const read=async()=>(await api('products?kw=RACE-048'))[0];
      const page=await login('maker'), f=frame(page,'products'), dialog=f.locator('.product-dialog');
      const row=code=>f.locator('.vp-row').filter({hasText:code}).first();
      const name=dialog.locator('.el-form-item').filter({hasText:'产品名称'}).locator('input');
      const save=dialog.getByRole('button',{name:'保存',exact:true});
      const close=async()=>{
        await dialog.getByRole('button',{name:'取消',exact:true}).click();
        await dialog.waitFor({state:'hidden'});
        await f.locator('.vp-table .el-loading-mask').waitFor({state:'hidden'});
      };
      const writes=[];
      page.on('request',r=>{
        if (r.url()===target || r.url()===url+'/api/products/'+other) {
          writes.push({method:r.method(),expected:r.headers()['x-jxc-expected'],url:r.url()});
        }
      });
      try {
        await row(original.code).dblclick();
        await name.fill('旧表单草稿');
        await api(path,{...original,name:'已停用套管',price_sale:12.5,stop:1},'PUT');
        const current=await read();
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.ok(await save.isDisabled());
        assert.equal(await name.inputValue(),'旧表单草稿');
        assert.deepEqual(await read(),current);
        assert.deepEqual(await api('products?kw=RACE-048&for_bill=1'),[]);
        await shot(page,'product-conflict');
        await close();
        await row('已停用套管').dblclick();
        await name.fill('新名称');
        await page.route(target,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'保存结果未确认'}).waitFor();
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        assert.equal(writes.length,2);
        assert.notEqual(writes[0].expected,writes[1].expected);
        assert.deepEqual(await read(),{...current,name:'新名称'});
        await shot(page,'product-lost-reply');
        await close();

        const ask=async()=>{
          await row(original.code).click();
          await f.getByRole('button',{name:'删除',exact:true}).click();
          await f.locator('.el-message-box').filter({hasText:original.code}).waitFor();
        };
        const accept=f.locator('.el-message-box .el-button--primary');
        await ask();
        await row('OTHER-048').evaluate(tr=>tr.click());
        await f.locator('.vp-sum').filter({hasText:'OTHER-048'}).waitFor();
        await accept.click();
        await f.locator('.el-message').filter({hasText:'未删除'}).waitFor();
        assert.equal(writes.length,2);
        await ask();
        await api(path,{...current,name:'删除前改名'},'PUT');
        const [rejected]=await Promise.all([page.waitForResponse(target),accept.click()]);
        assert.equal(rejected.status(),409);
        assert.equal(errors.pop(),'/api/'+path+' 409');
        await row('删除前改名').waitFor();
        assert.equal((await read()).name,'删除前改名');
        assert.equal((await api('products?kw=OTHER-048'))[0].id,other);
        await f.locator('body').evaluate((_,id)=>prodDialog(id),id);
        await f.locator('#pf_name').fill('备用草稿');
        await api(path,{...current,name:'最后改名',safeqty:17},'PUT');
        await f.locator('#pf_save_close').click();
        await f.locator('#pf_notice').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.equal(await f.locator('#pf_name').inputValue(),'备用草稿');
        assert.ok(await f.locator('#pf_save_close').isDisabled());
        assert.deepEqual(await read(),{...current,name:'最后改名',safeqty:17});
        await shot(page,'product-legacy-conflict');
        await f.locator('body').evaluate(()=>{
          dlgClose();
          PROD_SORT_MODE=true;
          return classicProductsPage($('bar'),$('grid'));
        });
        const swap=url+'/api/products/swap';
        const [response]=await Promise.all([page.waitForResponse(swap),
          f.locator(`#pp_grid tr[data-pid="${id}"] [data-dn]`).click()]);
        assert.equal(response.status(),200);
        assert.deepEqual(response.request().postDataJSON().map(x=>Object.keys(x).sort()),[['expected','id'],['expected','id']]);
        assert.equal((await read()).sortcode,'2');
        assert.equal((await api('products?kw=OTHER-048'))[0].sortcode,'1');
        assert.deepEqual(writes.map(r=>r.method),['PUT','PUT','DELETE','PUT']);
        for (const r of writes) {
          assert.equal(r.url,target);
          assert.match(r.expected,/^[0-9a-f]{64}$/);
        }
        console.log('Verified product edit conflicts, lost reply, changed selection, stale delete, classic form and paired sort');
      } finally { await page.close(); }
    }
    async function productOpening() {
      await api('users',{username:'catalog',password,realname:'档案员'});
      const clerk=(await api('users')).find(r=>r.username==='catalog');
      await api(`users/${clerk.id}/perms`,{perms:{'menu:stock':false,'menu:dataimport':false}},'PUT');
      const limited=await login('catalog');
      for (const page of [limited,pc]) {
        const opening=page===pc, code=opening?'INIT-01':'PLAIN-01';
        const f=frame(page,'products'), dialog=f.locator('.product-dialog');
        const field=label=>dialog.locator('.el-form-item').filter({has:f.locator('label').filter({hasText:label})});
        await f.getByRole('button',{name:'新增',exact:true}).click();
        await dialog.waitFor();
        assert.equal(await f.getByRole('button',{name:'导入',exact:true}).count(),Number(opening));
        assert.equal(await field('期初仓库').count(),Number(opening));
        await field('产品编号').locator('input').fill(code);
        await field('产品名称').locator('input').fill('保护套管');
        await field('拼音码').locator('input').fill('BHTG');
        await field('计量单位').locator('.el-select').click();
        const unit=field('计量单位').locator('input').first();
        await unit.fill('件');
        await f.locator('.el-select-dropdown__item:visible').filter({hasText:/^件$/}).first().click();
        await field('产品类别').locator('.el-select').click();
        await f.locator('.el-select-dropdown__item:visible').filter({hasText:'耗材'}).first().click();
        if (opening) {
          await field('期初库存').locator('input').fill('3');
          await field('期初成本').locator('input').fill('5');
        }
        await shot(page,opening?'product-opening':'product-no-stock');
        const save=dialog.getByRole('button',{name:'保存',exact:true});
        const route='**/api/products', sent=[];
        let release;
        const gate=new Promise(resolve=>{release=resolve;});
        await page.route(route,async r=>{
          if (r.request().method()==='POST') {
            sent.push(r.request().postDataJSON());
            await gate;
          }
          await r.continue();
        });
        const posted=r=>r.url()===url+'/api/products' && r.request().method()==='POST';
        const done=page.waitForResponse(posted);
        try {
          await Promise.all([page.waitForRequest(r=>r.url()===url+'/api/products' && r.method()==='POST'),save.click()]);
          assert.ok(await save.isDisabled());
          assert.ok(await dialog.getByRole('button',{name:'取消',exact:true}).isDisabled());
          await save.evaluate(b=>b.click());
        } finally { release(); }
        const response=await done;
        assert.equal(response.status(),200);
        await dialog.waitFor({state:'hidden'});
        assert.equal(sent.length,1);
        const initial=Object.keys(sent[0]).filter(k=>k.startsWith('init_')).sort();
        assert.deepEqual(initial,opening?['init_price','init_qty','init_wid']:[]);
        const product=(await response.json()).id;
        const rows=(await api('stock2')).filter(r=>r.pid===product);
        assert.deepEqual(rows.map(r=>[r.wid,r.qty,r.amount]),opening?[[1,3,15]]:[]);
        await f.locator('.vp-row').filter({hasText:code}).first().dblclick();
        await dialog.waitFor();
        assert.equal(await field('期初仓库').count(),0);
        await dialog.getByRole('button',{name:'取消',exact:true}).click();
      }
      await limited.close();
      await pc.evaluate(()=>nav('dataimport'));
      const imports=frame(pc,'dataimport'), kind=imports.locator('#im_kind');
      const file=imports.locator('#im_file'), go=imports.locator('#im_go');
      const csv={name:'products.csv',mimeType:'text/csv',buffer:Buffer.from('编码,名称,进价\nNEW-01,线夹,6.25\nNEW-01,线夹,1')};
      await file.setInputFiles(csv);
      await kind.selectOption('customers');
      assert.equal(await file.inputValue(),'');
      await kind.selectOption('products');
      await file.setInputFiles(csv);
      let resume;
      const pause=new Promise(resolve=>{resume=resolve;});
      await pc.route('**/api/import/csv',async r=>{await pause; await r.continue();},{times:1});
      try {
        const [req]=await Promise.all([pc.waitForRequest('**/api/import/csv'),go.click()]);
        assert.equal(req.postDataJSON().kind,'products');
        assert.ok(await go.isDisabled() && await kind.isDisabled() && await file.isDisabled());
      } finally { resume(); }
      await imports.locator('#im_result').filter({hasText:'新增 1 条, 跳过(重复/无效) 1 条'}).waitFor();
      assert.equal((await api('products?kw=NEW-01'))[0].price_in,6.25);
      console.log('Verified catalog-only creation, opening stock, submission lock and edit restrictions');
    }
    async function stockHistory() {
      const route='**/api/stock_history?*';
      await pc.evaluate(()=>nav('stock_query'));
      assert.equal(await pc.locator('#tabs .jxc-tab[aria-current=true] [data-tab-go]').textContent(),'历史库存');
      const f=frame(pc,'stock_query'), day=f.locator('#sh_date'), wh=f.locator('#sh_wid');
      const row=f.locator('tr').filter({hasText:'RM-001'});
      await day.fill('2099-12-31');
      await wh.selectOption('1');
      await row.filter({hasText:'100'}).waitFor();
      await shot(pc,'history-warehouse');
      let release;
      const gate=new Promise(resolve=>{ release=resolve; });
      await pc.route(route,async r=>{
        const response=await r.fetch();
        await gate;
        await r.fulfill({response});
      },{times:1});
      try {
        await Promise.all([pc.waitForRequest(route),f.locator('#sh_go').click()]);
        assert.equal(await row.count(),0);
        await wh.selectOption('2');
        await f.getByText('无库存记录',{exact:true}).waitFor();
        const done=pc.waitForResponse(route);
        release();
        await (await done).finished();
        await shot(pc,'history-empty');
        assert.equal(await row.count(),0);
        assert.equal(await wh.inputValue(),'2');
      } finally { release(); }
      await wh.selectOption('1');
      await row.filter({hasText:'100'}).waitFor();
      await day.fill('');
      await f.getByText('请填写有效的库存日期',{exact:true}).waitFor();
      assert.equal(await row.count(),0);
      await day.fill('2099-12-31');
      await row.filter({hasText:'100'}).waitFor();
      await pc.route(route,r=>r.fulfill({status:403,json:{detail:'无历史库存查询权限'}}),{times:1});
      await f.locator('#sh_go').click();
      await f.getByText('无历史库存查询权限',{exact:true}).waitFor();
      assert.equal(errors.pop(),'/api/stock_history 403');
      assert.equal(await row.count(),0);
      await f.locator('#sh_go').click();
      await row.filter({hasText:'100'}).waitFor();
      console.log('Verified stock history date, late warehouse response, failed read and fresh retry');
    }
    async function stockRead() {
      const username='count-clerk', before=await stock();
      const spare=(await api('products',{name:'空仓物料',code:'RM-002',pym:'KCWL',sort:'原料',unit:'米'})).id;
      await api('users',{username,password,realname:'盘点员'});
      async function stockAccess(visible) {
        const u=(await api('users')).find(r=>r.username===username);
        await api(`users/${u.id}/perms`,{perms:{'menu:stock':visible}},'PUT',u.expected);
      }
      const page=await login(username);
      const hints=f=>f.locator('#be_prod_dl option').filter({hasText:'RM-001'});
      try {
        const f=await open('misc_out',page);
        await add(f);
        const qty=f.locator('.line-stock');
        assert.equal(await qty.textContent(),String(before));
        await f.locator('#be_wid').selectOption({label:'备用仓库'});
        assert.equal(await qty.textContent(),'不足 · 0');
        await f.locator('#be_wid').selectOption('1');
        assert.equal(await qty.textContent(),String(before));
        await stockAccess(false);
        await btn(f,'保存').click();
        await state(f,'待审核','保存');
        await qty.waitFor({state:'detached'});
        assert.equal(errors.pop(),'/api/stock 403');
        assert.doesNotMatch(await hints(f).textContent(),/库存/);
        assert.equal(await stock(),before);
      } finally { await page.close(); }
      const limited=await login(username);
      const reads=[], counts=[];
      limited.on('request',r=>{
        if (new URL(r.url()).pathname.startsWith('/api/stock')) reads.push(r.url());
        if (r.method()==='POST' && r.url()===url+'/api/check') counts.push(r.postDataJSON());
      });
      try {
        assert.equal(await limited.evaluate(()=>navGuard('stock_query',true)),false);
        for (const key of ['prod_in','misc_in','prod_out']) {
          const f=await open(key,limited);
          await hints(f).waitFor({state:'attached'});
          assert.doesNotMatch(await hints(f).textContent(),/库存/);
          await f.locator('#be_pick').click();
          const choose=f.locator(`#dlg [data-pid="${pid}"]`);
          await choose.waitFor();
          assert.ok(await choose.evaluate(b=>b.closest('tr').textContent.includes('—')));
          await choose.click();
          await f.locator('#be_items [data-line]').waitFor();
          assert.equal(await f.locator('.line-stock').count(),0);
          if (key==='prod_out') {
            await f.locator('#po2_dept').selectOption(String(dept.id));
            await f.locator('#po2_receiver').selectOption('装配一组');
            await btn(f,'保存').click();
            await state(f,'待审核','保存');
            assert.equal(await stock(),before);
            await shot(limited,'stock-hidden-issue');
          }
        }
        const count=await open('check',limited);
        await count.locator('#load_check').click();
        const blank=count.locator(`#bill_items input[data-pid="${pid}"]`);
        assert.equal(await blank.inputValue(),'');
        assert.doesNotMatch(await count.locator('#bill_items').textContent(),/账面数量|差异/);
        await count.locator(`#bill_items input[data-pid="${spare}"]`).fill('0');
        await shot(limited,'stock-hidden-count');
        await count.locator('#save_check').click();
        await count.locator('.entry-state').filter({hasText:'待审核'}).waitFor();
        assert.deepEqual(counts.map(r=>r.items.map(({pid,qty})=>({pid,qty}))),[[{pid:spare,qty:0}]]);
        assert.match(counts[0].items[0].count_version,/^[a-f0-9]{64}$/);
        assert.equal(await stock(),before);
        assert.deepEqual(reads,[]);
      } finally { await limited.close(); }
      const phone=await mobileLogin(username);
      try {
        await phone.locator('.group').getByRole('button',{name:'生产领料',exact:true}).click();
        await phone.getByRole('button',{name:'新建'}).click();
        await phone.locator('.doc-fields select').first().selectOption('1');
        await phone.getByRole('button',{name:'添加商品'}).click();
        const choice=phone.locator('.choices button').filter({hasText:'RM-001'});
        assert.doesNotMatch(await choice.innerText(),/库存/);
        for (const [visible,kw] of [[true,'RM-001'],[false,'JYTG']]) {
          await stockAccess(visible);
          const response=phone.waitForResponse(r=>{
            const u=new URL(r.url());
            return u.pathname==='/api/mobile/options/prod_out/products' && u.searchParams.get('kw')===kw;
          });
          await phone.getByLabel('检索').fill(kw);
          const rows=await (await response).json();
          assert.deepEqual(rows.map(r=>[r.id,r.available]),[[pid,visible?before:null]]);
          if (visible) await choice.getByText('库存 '+before,{exact:true}).waitFor();
          else assert.doesNotMatch(await choice.innerText(),/库存/);
        }
        await shot(phone,'stock-mobile-hidden-picker');
        await choice.click();
        const added=phone.locator('.item-name').filter({hasText:'RM-001'});
        assert.doesNotMatch(await added.innerText(),/库存/);
        await shot(phone,'stock-mobile-hidden-line');
        assert.equal(await stock(),before);
      } finally { await phone.close(); }
      const issue=await open('prod_out');
      await add(issue);
      assert.equal(await issue.locator('.line-stock').textContent(),String(before));
      await issue.locator('#be_wid').selectOption({label:'备用仓库'});
      assert.match(await hints(issue).textContent(),/库存 0$/);
      assert.equal(await issue.locator('.line-stock').textContent(),'不足 · 0');
      await pc.route(url+'/api/stock?for_bill=1',route=>route.abort('connectionreset'),{times:1});
      const failed=await open('misc_in');
      await add(failed);
      assert.equal(await failed.locator('.line-stock').count(),0);
      assert.doesNotMatch(await hints(failed).textContent(),/库存/);
      console.log('Verified warehouse switch, revocation, hidden stock, blind count, zero and unavailable quantities');
    }
    async function planReceipts() {
      const before=await stock(), username='plan-writer';
      const product=(await api('products',{name:'端子线',code:'FG-009',pym:'DZX',sort:'成品',unit:'套'})).id;
      await api('bom',{pid:product,mid:pid,qty:2});
      await api('users',{username,password});
      const user=(await api('users')).find(u=>u.username===username);
      await api(`users/${user.id}/perms`,{perms:{'menu:q_plan':false,'menu:stock':false}},'PUT',user.expected);
      for (const mode of ['mismatch','no-query','legacy','bad-response']) {
        const limited=mode==='no-query', requests=[], bodyIds=new Set();
        const page=await login(limited?username:'admin');
        try {
          const f=await open('matplan',page), save=f.locator('#mp_save'), badge=f.locator('#mp_badge');
          const input=async ()=>{
            await f.locator('#mp_pid').selectOption(String(product));
            await f.locator('#mp_qty').fill('1.5');
            await f.locator('#mp_memo').fill('装配');
          };
          await input();
          let saved;
          await page.route(/\/api\/matplan(?:$|\/receipt\?)/,async route=>{
            const req=route.request(), response=await route.fetch();
            assert.equal(response.status(),200);
            const data=await response.json();
            requests.push(req.method());
            if (req.method()==='POST') {
              const body=req.postDataJSON();
              assert.match(body.request_id,/^[a-f0-9]{32}$/);
              assert.ok(!bodyIds.has(body.request_id));
              bodyIds.add(body.request_id);
              assert.deepEqual(data,{...body,kind:'matplan',num:data.num,materials:1});
              saved=data;
              if (mode==='legacy') return route.fulfill({json:{num:data.num,materials:1}});
              if (mode==='bad-response') return route.fulfill({json:{...data,num:'SCQ20261231001'}});
              return route.abort('connectionreset');
            }
            assert.equal(new URL(req.url()).searchParams.get('request_id'),saved.request_id);
            assert.deepEqual(data,{...saved,replayed:true});
            if (mode==='mismatch') data.qty+=1;
            await route.fulfill({json:data});
          });
          await save.click();
          if (limited || mode==='mismatch') {
            await badge.filter({hasText:'待核对'}).waitFor();
            assert.match(errors.pop(),limited?/联系有查询权限的同事/:/核对计划列表/);
            if (limited) {
              assert.equal(await f.locator('#mpl_list,#mp_query').count(),0);
            } else {
              await f.locator(`#mpl_list [data-view="${saved.num}"]:enabled`).waitFor();
              assert.ok(await f.locator('#mp_query').isEnabled());
            }
          } else {
            await badge.filter({hasText:'已保存'}).waitFor();
            assert.equal(await badge.innerText(),'已保存 '+saved.num);
          }
          await f.locator('#mp_reset:enabled').waitFor();
          assert.ok(await save.isDisabled() && await f.locator('#mp_qty').isDisabled());
          await save.evaluate(b=>b.click());
          assert.deepEqual(requests,limited || mode==='legacy'?['POST']:['POST','GET']);
          assert.equal((await api('matplan')).length,1);
          assert.equal(await stock(),before);
          await shot(page,'plan-'+mode);
          await api('matplan/'+saved.num,null,'DELETE');
          await f.locator('#mp_reset').click();
          if (limited || mode==='mismatch') assert.match(errors.pop(),/上次提交结果未确认/);
          await f.locator('#mp_save:enabled').waitFor();
          assert.equal(await f.locator('#mp_qty').inputValue(),'1');
          if (mode==='bad-response') {
            const old=saved.num;
            await input();
            await save.click();
            await badge.filter({hasText:'已保存'}).waitFor();
            assert.notEqual(saved.num,old);
            assert.equal(bodyIds.size,2);
            assert.deepEqual(requests,['POST','GET','POST','GET']);
            await f.locator(`[data-to="${saved.num}"]`).click();
            await f.locator('#mp_dept').selectOption(String(dept.id));
            await f.locator('#mp_receiver').fill('装配一组');
            await f.locator('#mp_convert').click();
            await f.locator('#mpl_list').getByText('领料待审',{exact:true}).waitFor();
            const plan=await api('matplan/'+saved.num);
            assert.equal(plan.documents.length,1);
            const issue=plan.documents[0].num;
            assert.equal(errors.pop(),`领料单 ${issue} 待审核，审核后扣减原料库存`);
            assert.equal(await stock(),before);
            const path='production/'+issue;
            for (const status of ['已审核','待审核']) {
              await api(path+'/audit',{status},'POST',(await api(path)).head.expected);
              assert.equal(await stock(),status==='已审核'?before-3:before);
            }
            await api(path,null,'DELETE',(await api(path)).head.expected);
            await api('matplan/'+saved.num,null,'DELETE');
          }
          console.log('Verified plan recovery and reset',mode);
        } finally { await page.close(); }
      }
    }
    async function planWorkspace(suite) {
      const before=await stock(), username='plan-checker';
      const product=(await api('products',{name:'装配组件',code:'FG-010',pym:'ZPZJ',sort:'成品',unit:'套'})).id;
      await api('bom',{pid:product,mid:pid,qty:2});
      await api('users',{username,password});
      const grant=async (...keys)=>{
        const user=(await api('users')).find(r=>r.username===username);
        await api(`users/${user.id}/perms`,{perms:Object.fromEntries(keys.map(k=>['menu:'+k,false]))},'PUT',user.expected);
      };
      const body={pid:product,wid:1,mdate:'2026-12-01',qty:2};
      const {num}=await api('matplan',body);
      const page=await login(suite==='plan-scope'?username:'admin');
      const f=frame(page,'matplan'), q=frame(page,'q_plan'), endpoint=url+'/api/matplan';
      const nav=key=>page.evaluate(k=>nav(k),key);
      const view=(pane,id=num)=>pane.locator(`[data-view="${id}"]`);
      const to=f.locator(`[data-to="${num}"]`), save=f.locator('#mp_save');
      const writes=[], queries=[];
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
        if (r.url().startsWith(endpoint+'?') && r.url().includes('kw=')) queries.push(r);
      });
      const select=async ()=>{
        await to.click();
        await f.locator('#mp_dept').selectOption(String(dept.id));
        await f.locator('#mp_receiver').fill('装配一组');
      };
      const twice=locator=>locator.evaluate(b=>{ b.click(); b.click(); });
      const confirm=pane=>pane.locator('.el-message-box').getByRole('button',{name:'确认删除'});
      let release, captured;
      const held=new Promise(resolve=>release=resolve), responseReady=new Promise(resolve=>captured=resolve);
      try {
        await nav('matplan');
        await view(f).waitFor();
        if (suite==='plan-scope') {
          await f.locator('#mp_pid').selectOption(String(product));
          await f.locator('#mp_qty').fill('2.75');
          await f.locator('#mp_memo').fill('装配二批');
          await f.locator('#b_wid').selectOption('2');
          await f.locator('#b_date').fill('2026-12-18');
          await select();
          await nav('products');
          await grant('prod_out','matplan');
          await nav('matplan');
          await f.locator('#mp_convert').waitFor({state:'detached'});
          await view(f).waitFor();
          assert.equal(await to.count(),0);
          assert.ok(await save.isDisabled() && await f.locator('#mp_qty').isDisabled());
          await f.locator('#mp_query').click();
          await view(q).waitFor();
          await q.locator('#bq_kw').fill(num);
          await view(q).click();
          await q.locator('#dlg').getByText('建单库存',{exact:true}).waitFor();
          await nav('products');
          await grant('stock','r2_matplan');
          await nav('q_plan');
          await q.locator('#dlg_bg').waitFor({state:'hidden'});
          await view(q).waitFor();
          assert.equal(await q.locator('#dlg').textContent(),'');
          assert.equal(await q.locator('#bq_kw').inputValue(),num);
          assert.equal(await q.locator('#bq_export').count(),0);
          await view(q).click();
          await q.locator('#dlg').getByText('净领',{exact:true}).waitFor();
          assert.doesNotMatch(await q.locator('#dlg').innerText(),/建单库存|建单缺口/);
          await shot(page,'plan-hidden-stock');
          await nav('products');
          await grant('q_plan');
          await nav('q_plan');
          await q.locator('#grid').getByText(/没有.*权限/).waitFor();
          assert.equal(errors.pop(),'/api/matplan 403');
          assert.equal(await q.locator('#grid td,#dlg td,#bq_export').count(),0);
          await shot(page,'plan-no-history');
          await nav('matplan');
          await f.locator('#mp_save:enabled').waitFor();
          assert.equal(await f.locator('#mpl_list,#mp_query:visible').count(),0);
          assert.deepEqual(await f.locator('#mp_fields input,#mp_fields select').evaluateAll(nodes=>nodes.map(n=>n.value)),
            ['2026-12-18',String(product),'2.75','2','装配二批']);
          await nav('products');
          await grant();
          await nav('matplan');
          await to.waitFor();
          await shot(page,'plan-draft-restored');
          const start=queries.length;
          await f.locator('#mp_query').click();
          await view(q).waitFor();
          await q.locator('#bq_export:enabled').waitFor();
          assert.equal(queries.length,start+1);
          assert.equal(await q.locator('#bq_kw').inputValue(),num);
          assert.equal(writes.length,0);
        } else if (suite==='plan-actions') {
          await f.locator(`[data-del="${num}"]`).click();
          await confirm(f).waitFor();
          await nav('products');
          await nav('matplan');
          await f.locator('.el-message-box').waitFor({state:'hidden'});
          assert.equal(writes.length,0);
          const extra=(await api('matplan',{...body,qty:3})).num;
          await f.locator('#mp_query').click();
          await q.locator(`[data-del="${extra}"]`).click();
          await page.route(endpoint+'/'+extra,route=>route.fulfill({json:{ok:0}}),{times:1});
          await confirm(q).click();
          await q.locator('#grid').getByText(/删除结果未确认/).waitFor();
          await nav('products');
          await nav('q_plan');
          assert.equal(await q.locator('[data-del]').count(),0);
          assert.equal(writes.length,1);
          await q.locator('#bq_refresh').click();
          await view(q,extra).waitFor();
          const issue=(await api('production/out_batch',{mdate:body.mdate,wid:1,dept:String(dept.id),receiver:'同事',
            items:[{pid,qty:2}]})).num;
          const path='production/'+issue;
          await api(path+'/audit',{status:'已审核'},'POST',(await api(path)).head.expected);
          assert.equal(await stock(),before-2);
          await view(q,extra).click();
          await q.locator('#mp_issue').fill(issue);
          await q.locator('#dlg').evaluate(()=>{window.confirm=()=>true;});
          await page.route(endpoint+'/'+extra+'/link',async route=>{
            assert.equal((await route.fetch()).status(),200);
            await route.abort('connectionreset');
          },{times:1});
          await twice(q.locator('#mp_link'));
          await q.locator('#grid').getByText(/关联结果未确认/).waitFor();
          assert.equal(writes.length,2);
          await q.locator('#bq_refresh').click();
          await view(q,extra).click();
          await q.locator('#dlg').getByText(issue,{exact:true}).waitFor();
          assert.equal(await stock(),before-2);
          await shot(page,'plan-linked-once');
          await nav('matplan');
          await select();
          await page.route(endpoint+'/toling',async route=>{
            const response=await route.fetch();
            assert.equal(response.status(),200);
            const data=await response.json();
            assert.equal(data.plan_num,num);
            assert.equal(data.request_id,route.request().postDataJSON().request_id);
            await route.fulfill({response,json:{...data,plan_num:extra}});
          },{times:1});
          await twice(f.locator('#mp_convert'));
          await f.locator('#mpl_list').getByText(/转领料结果未确认/).waitFor();
          await nav('products');
          await nav('matplan');
          assert.equal(await to.count(),0);
          await shot(page,'plan-unconfirmed');
          await f.locator('#mp_refresh').click();
          await f.locator('#mpl_list').getByText('领料待审',{exact:true}).waitFor();
          const plan=await api('matplan/'+num);
          assert.equal(plan.documents.length,1);
          assert.equal(plan.documents[0].audit,'待审核');
          assert.equal(writes.length,3);
          assert.equal(await stock(),before-2);
        } else if (suite==='plan-confirm') {
          await select();
          const mdate=await f.locator('#mp_day').inputValue();
          const other=(await api('production/out_batch',{mdate,wid:1,dept:String(dept.id),receiver:'装配一组',
            items:[{pid,qty:4}]})).num;
          await f.locator('#dlg').evaluate(()=>{window.confirm=message=>{window.lastPrompt=message;return false;};});
          await f.locator('#mp_convert').click();
          await f.locator('#mp_convert:enabled').waitFor();
          assert.equal(errors.pop(),'/api/matplan/toling 409');
          assert.ok((await f.locator('#dlg').evaluate(()=>window.lastPrompt)).includes(other));
          assert.equal(writes.length,1);
          assert.equal((await api('matplan/'+num)).documents.length,0);
          assert.equal(await f.locator('#mp_receiver').inputValue(),'装配一组');
          await shot(page,'plan-duplicate-cancel');
          await f.locator('#dlg').evaluate(()=>{window.confirm=()=>true;});
          await twice(f.locator('#mp_convert'));
          await f.locator('#mpl_list').getByText('领料待审',{exact:true}).waitFor();
          const docs=(await api('matplan/'+num)).documents;
          assert.equal(docs.length,1);
          assert.notEqual(docs[0].num,other);
          assert.equal(errors.pop(),`领料单 ${docs[0].num} 待审核，审核后扣减原料库存`);
          assert.equal(errors.pop(),'/api/matplan/toling 409');
          assert.equal(writes.length,3);
          assert.equal(new Set(writes.map(r=>r.postDataJSON().request_id)).size,1);
          assert.ok(writes[2].postDataJSON().duplicate_confirmation);
          assert.equal(await stock(),before);
        } else {
          await page.route(endpoint+'/'+num,async route=>{
            const response=await route.fetch();
            captured();
            await held;
            await route.fulfill({response});
          },{times:1});
          await view(f).click();
          await responseReady;
          await nav('products');
          const extra=(await api('matplan',{...body,qty:1})).num;
          await nav('matplan');
          await view(f,extra).click();
          await f.locator('#dlg h3').filter({hasText:extra}).waitFor();
          const late=page.waitForResponse(endpoint+'/'+num);
          release();
          await (await late).finished();
          await shot(page,'plan-late-detail');
          assert.ok((await f.locator('#dlg h3').textContent()).includes(extra));
          await f.locator('#dlg').getByRole('button',{name:'关闭'}).click();
          await select();
          let finish, posted;
          const reply=new Promise(resolve=>finish=resolve), saved=new Promise(resolve=>posted=resolve);
          await page.route(endpoint+'/toling',async route=>{
            const response=await route.fetch();
            posted();
            await reply;
            await route.fulfill({response});
          },{times:1});
          try {
            await twice(f.locator('#mp_convert'));
            await saved;
            await nav('products');
            await nav('matplan');
            await f.locator('#mp_convert').waitFor({state:'detached'});
            assert.equal(await to.count(),0);
            assert.equal(writes.length,1);
          } finally { finish(); }
          await f.locator('#mpl_list').getByText('领料待审',{exact:true}).waitFor();
          assert.equal((await api('matplan/'+num)).documents.length,1);
          assert.equal(await stock(),before);
          assert.equal(writes.length,1);
        }
        console.log('Verified',suite,'plan writes',writes.length);
      } finally { release(); await page.close(); }
    }
    async function planReview() {
      const before=await stock(), username='plan-reviewer';
      const product=(await api('products',{name:'线束',code:'FG-008',pym:'XS',sort:'成品',unit:'套'})).id;
      await api('bom',{pid:product,mid:pid,qty:3});
      await api('users',{username,password});
      const operator=async ()=>(await api('users')).find(u=>u.username===username);
      const reader=await operator();
      const setPerms=async perms=>api(`users/${reader.id}/perms`,{perms},'PUT',(await operator()).expected);
      const limitedRights={'menu:stock':false,'menu:q_sc_ret':false,'menu:r2_matplan':false};
      await setPerms(limitedRights);
      const page=await login('admin'), f=frame(page,'matplan'), q=frame(page,'q_plan');
      const endpoint=url+'/api/matplan', writes=[], lookups=[], go=f.locator('#mp_save');
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
        if (r.url().startsWith(endpoint+'/receipt?')) lookups.push(new URL(r.url()).searchParams.get('request_id'));
      });
      const del=(frame,num)=>frame.locator(`[data-del="${num}"]`);
      const view=(frame,num)=>frame.locator(`[data-view="${num}"]`);
      const box=frame=>frame.locator('.el-message-box');
      const confirm=frame=>box(frame).getByRole('button',{name:'确认删除'});
      let release;
      const pause=new Promise(resolve=>release=resolve);
      try {
        await page.evaluate(()=>nav('q_plan'));
        await q.getByText('无单据',{exact:true}).waitFor();
        await page.evaluate(()=>nav('matplan'));
        await f.locator('#mp_pid').selectOption(String(product));
        await f.locator('#b_wid').selectOption('1');
        await f.locator('#mp_qty').fill('0');
        await go.click();
        await f.locator('.el-message--error').filter({hasText:'请核对日期'}).waitFor();
        assert.ok(await go.isEnabled());
        assert.equal(writes.length,0);
        await f.locator('#mp_qty').fill('2.5');
        await page.route(endpoint,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await go.evaluate(b=>{b.click(); b.click();});
        await f.locator('.el-message').filter({hasText:'已核实原计划'}).waitFor();
        await f.locator('#mpl_list [data-del]').waitFor();
        assert.equal(writes.length,1);
        assert.match(writes[0].postDataJSON().request_id,/^[a-f0-9]{32}$/);
        assert.deepEqual(lookups,[writes[0].postDataJSON().request_id]);
        const plans=await api('matplan');
        assert.equal(plans.length,1);
        const {num}=plans[0];
        assert.equal(plans[0].plan_qty,2.5);
        assert.equal(await f.locator('#mp_badge').innerText(),'已保存 '+num);
        assert.ok(await go.isDisabled() && await f.locator('#mp_qty').isDisabled());
        assert.ok(await f.locator(`[data-to="${num}"]`).isEnabled());
        await f.locator('.el-message--error').waitFor({state:'hidden',timeout:1500});
        await shot(page,'plan-recovered');
        await del(q,num).waitFor({state:'attached'});
        await view(f,num).click();
        await f.locator('#dlg').getByText('建单库存',{exact:true}).waitFor();
        await f.locator('#dlg').getByText('7.5',{exact:true}).waitFor();
        await f.locator('#dlg').getByRole('button',{name:'关闭'}).click();
        await del(f,num).click();
        await box(f).getByText(/线束.*2.5.*不影响库存和账款/).waitFor();
        await box(f).getByRole('button',{name:'取消'}).click();
        assert.equal(writes.length,1);
        const limited=await login(username);
        try {
          await limited.evaluate(()=>nav('matplan'));
          const entry=frame(limited,'matplan'), history=frame(limited,'q_plan');
          await view(entry,num).waitFor();
          assert.equal(await del(entry,num).count(),0);
          await entry.locator('#mp_query').click();
          await view(history,num).click();
          assert.equal(await del(history,num).count(),0);
          assert.equal(await history.locator('#bq_export').count(),0);
          await history.locator('#dlg').getByText('7.5',{exact:true}).waitFor();
          assert.doesNotMatch(await history.locator('#dlg').innerText(),/建单库存|建单缺口/);
          await shot(limited,'plan-limited');
          await history.locator('#dlg').getByRole('button',{name:'关闭'}).click();
          await limited.evaluate(()=>nav('matplan'));
          await entry.locator('#mp_pid').selectOption(String(product));
          await entry.locator('#mp_save').click();
          await entry.locator('#mpl_list [data-del]').waitFor();
          const own=(await api('matplan')).find(r=>r.operator===username);
          await del(entry,own.num).click();
          await setPerms({...limitedRights,'menu:matplan':false});
          await confirm(entry).click();
          await del(entry,own.num).waitFor({state:'detached'});
          await view(entry,own.num).waitFor();
          assert.equal(errors.pop(),'/api/matplan/'+own.num+' 403');
          await api('matplan/'+own.num,null,'DELETE');
        } finally { await limited.close(); }
        await page.evaluate(()=>nav('q_plan'));
        const search=q.locator('#bq_kw');
        const delayed=endpoint+'?review=1&workspace=query&kw=old';
        await page.route(delayed,async route=>{
          const response=await route.fetch();
          await pause;
          await route.fulfill({response});
        },{times:1});
        await Promise.all([page.waitForRequest(delayed),search.fill('old')]);
        await search.fill(num);
        await del(q,num).waitFor();
        const late=page.waitForResponse(delayed);
        release();
        await (await late).finished();
        await q.locator('#grid').evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        await del(q,num).click();
        await box(q).getByText(/线束.*2.5.*不影响库存和账款/).waitFor();
        await shot(page,'plan-confirm');
        await confirm(q).click();
        await q.getByText('无单据',{exact:true}).waitFor();
        await view(f,num).waitFor({state:'detached'});
        assert.equal(writes.length,2);
        assert.equal(writes[1].method(),'DELETE');
        assert.equal(writes[1].headers()['x-jxc-expected']?.length,64);
        assert.deepEqual(await api('matplan'),[]);
        assert.equal(await stock(),before);
        await api('users/'+reader.id,null,'DELETE',(await operator()).expected);
        await api('bom/'+(await api('bom/'+product))[0].id,null,'DELETE');
        await api('products/'+product,null,'DELETE');
        console.log('Verified plan roles, hidden stock, lost reply, late search, cross-tab refresh and reviewed deletion');
      } finally { release(); await page.close(); }
    }
    function setMainWarehouse(stop) {
      return api('warehouses/1',{name:'总仓库',stop},'PUT');
    }
    async function bomTreeReview() {
      const before=await stock(), ids=[];
      for (const [code,name] of [['FG-005','装配件'],['CP-006','左组件'],['CP-007','右组件']]) {
        ids.push((await api('products',{code,name,pym:'ZJ',sort:'成品',unit:'套'})).id);
      }
      const [root,left,right]=ids;
      for (const [parent,mid,qty] of [[root,left,1],[root,right,1],[left,pid,60],[right,pid,70]]) {
        await api('bom',{pid:parent,mid,qty});
      }
      const username='component-reader';
      await api('users',{username,password});
      const operator=async ()=>(await api('users')).find(u=>u.username===username);
      const editor=await operator();
      await api(`users/${editor.id}/perms`,{perms:{'menu:stock':false}},'PUT',editor.expected);
      const limited=await login(username);
      try {
        await limited.evaluate(()=>nav('bizcenter'));
        const f=frame(limited,'bizcenter');
        await f.getByRole('tab',{name:'审批待办'}).waitFor();
        assert.equal(await f.getByRole('tab',{name:'BOM树/齐套'}).count(),0);
        await limited.evaluate(()=>nav('bom_query'));
        const b=frame(limited,'bom_query');
        await b.locator(`tr[data-pid="${root}"]`).click();
        await b.locator('#bq_detail').getByText('左组件',{exact:true}).waitFor();
        assert.equal(await b.locator('#bq_qitao').count(),0);
      } finally {
        await limited.close();
        await api('users/'+editor.id,null,'DELETE',(await operator()).expected);
      }
      const page=await login('admin'), f=frame(page,'bizcenter'), pane=f.locator('#pane-bom');
      const qty=pane.getByRole('textbox',{name:'计划数量'}), go=pane.getByRole('button',{name:'齐套分析'});
      const rows=pane.locator('.el-table__row').filter({hasText:'RM-001'});
      const route=n=>url+'/api/bom_tree/'+root+'?qty='+n+'&depth=32';
      let release;
      const pause=new Promise(resolve=>release=resolve);
      try {
        await page.evaluate(()=>nav('bizcenter'));
        await f.getByRole('tab',{name:'BOM树/齐套'}).click();
        await pane.getByText('选择产品',{exact:true}).click();
        await f.getByText('FG-005 装配件',{exact:true}).click();
        await go.click();
        await rows.getByText('130',{exact:true}).waitFor();
        await pane.getByText('在用仓库存',{exact:true}).waitFor();
        assert.equal(await rows.getByText('100',{exact:true}).count(),2);
        assert.equal(await rows.count(),1);
        assert.equal(await rows.getByText('30',{exact:true}).count(),1);
        await shot(page,'bom-tree-summary');
        await pane.getByText('展开明细',{exact:true}).click();
        await rows.filter({hasText:'FG-005/CP-007'}).getByText('30',{exact:true}).waitFor();
        assert.equal(await rows.count(),2);
        assert.equal(await rows.filter({hasText:'FG-005/CP-006'}).getByText('0',{exact:true}).count(),1);
        await shot(page,'bom-tree-paths');
        await setMainWarehouse(1);
        await go.click();
        await pane.getByText('在用仓库存',{exact:true}).waitFor();
        await rows.getByText('100',{exact:true}).waitFor();
        assert.equal(await rows.getByText('0',{exact:true}).count(),1);
        assert.equal(await rows.getByText('130',{exact:true}).count(),2);
        await shot(page,'bom-tree-closed-warehouse');
        await setMainWarehouse(0);
        await qty.fill('0');
        await go.click();
        await pane.locator('.el-alert').filter({hasText:'计划数量必须大于零'}).waitFor();
        assert.equal(await rows.count(),0);
        await page.route(route(2),async r=>{
          const response=await r.fetch();
          await pause;
          await r.fulfill({response});
        },{times:1});
        await qty.fill('2');
        await Promise.all([page.waitForRequest(route(2)),go.click()]);
        await qty.fill('0.5');
        await go.click();
        await rows.getByText('65',{exact:true}).waitFor();
        const late=page.waitForResponse(route(2));
        release();
        await (await late).finished();
        await pane.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await rows.getByText('65',{exact:true}).count(),1);
        await page.route(route(0.5),r=>r.fulfill({status:403,json:{detail:'无权查看齐套结果'}}),{times:1});
        await f.locator('.vp-toolbar').getByRole('button',{name:'刷新'}).click();
        await pane.locator('.el-alert').filter({hasText:'无权查看齐套结果'}).waitFor();
        assert.equal(errors.pop(),'/api/bom_tree/'+root+' 403');
        assert.equal(await rows.count(),0);
        assert.equal(await stock(),before);
        for (const parent of ids) {
          for (const row of await api('bom/'+parent)) await api('bom/'+row.id,null,'DELETE');
          await api('products/'+parent,null,'DELETE');
        }
        console.log('Verified BOM query permissions, shared stock, branch shortage, fractional plan and late reads');
      } finally { release(); await page.close(); }
    }
    async function bomScopes(suite) {
      const username='bom-planner';
      await api('users',{username,password});
      const grant=async (...keys)=>{
        const u=(await api('users')).find(r=>r.username===username);
        await api(`users/${u.id}/perms`,{perms:Object.fromEntries(keys.map(k=>['menu:'+k,false]))},'PUT',u.expected);
      };
      const mid=(await api('products',{name:'复核原料',code:'ZZ-003',pym:'FHYL',sort:'原料',unit:'件',
        price_in:10,init_wid:1,init_qty:20,init_price:10})).id;
      const change=qty=>api('bom',{pid,mid,qty});
      await change(2);
      const page=await login(username);
      const nav=key=>page.evaluate(k=>nav(k),key);
      const writes=[];
      page.on('request',r=>{
        if (r.method()!=='GET' && /\/api\/(bom|mrp)/.test(r.url())) writes.push(r);
      });
      let release;
      const hold=new Promise(resolve=>release=resolve);
      try {
        if (suite==='bom-scope') {
          await nav('bom_query');
          const f=frame(page,'bom_query'), row=f.locator(`tr[data-pid="${pid}"]`), plan=f.locator('#bq_qitao');
          const kw=f.locator('#bq_kw'), detail=f.locator('#bq_detail');
          await row.waitFor();
          await kw.fill('RM-001');
          await row.getByText('20',{exact:true}).waitFor();
          await change(3);
          await row.click();
          await detail.getByText('3',{exact:true}).waitFor();
          await shot(page,'bom-cost');
          assert.equal(await row.locator('td').nth(11).textContent(),'30');
          await plan.click();
          await change(4);
          await f.locator('.el-message-box').getByRole('button',{name:'计算',exact:true}).click();
          await f.locator('#dlg').getByText('40',{exact:true}).waitFor();
          assert.equal(await row.locator('td').nth(11).textContent(),'40');
          await nav('products');
          await grant('stock');
          await nav('bom_query');
          await detail.getByText('4',{exact:true}).waitFor();
          assert.equal(await plan.count(),0);
          assert.equal(await kw.inputValue(),'RM-001');
          assert.equal(await row.getAttribute('aria-current'),'true');
          assert.equal(await f.locator('#dlg').textContent(),'');
          await nav('products');
          await grant();
          await nav('bom_query');
          await f.locator('#bq_qitao:enabled').waitFor();
          await f.locator('body').evaluate(()=>{window.prompt=()=>'ZZ-003';});
          await f.locator('#bq_rev').click();
          await f.locator('#dlg').getByText('复核原料',{exact:true}).waitFor();
          await nav('products');
          await grant('bom_query');
          await nav('bom_query');
          await f.locator('#bq_main').getByText(/没有.*查询权限/).waitFor();
          assert.equal(errors.pop(),'/api/bom_query 403');
          assert.equal(await f.locator('#dlg td,#grid td').count(),0);
          await shot(page,'bom-denied');
          await grant();
          await f.locator('#bq_refresh').click();
          await row.waitFor();
          const cost=url+'/api/bom_cost/'+pid+'*';
          let ready;
          const captured=new Promise(resolve=>ready=resolve);
          await page.route(cost,async route=>{
            const response=await route.fetch();
            ready();
            await hold;
            await route.fulfill({response});
          },{times:1});
          await Promise.all([page.waitForRequest(cost),row.click()]);
          await captured;
          await nav('products');
          await change(5);
          await nav('bom_query');
          await detail.getByText('5',{exact:true}).waitFor();
          const late=page.waitForResponse(cost);
          release();
          await (await late).finished();
          await shot(page,'bom-late-cost');
          assert.equal(await row.locator('td').nth(11).textContent(),'50');
          assert.equal(await detail.getByText('5',{exact:true}).count(),1);
          await page.route(url+'/api/bom_query*',async route=>{
            const response=await route.fetch(), json=await response.json();
            json[0].bomcost=null;
            await route.fulfill({response,json});
          },{times:1});
          await f.locator('#bq_refresh').click();
          await row.getByText('待核对',{exact:true}).waitFor();
          await detail.getByText(/材料缺失/).waitFor();
          assert.equal(await detail.locator('td').count(),0);
          assert.ok(await plan.isDisabled());
          await shot(page,'bom-incomplete');
          await f.locator('#bq_refresh').click();
          await detail.getByText('5',{exact:true}).waitFor();
          assert.deepEqual(await api('mrp/runs'),[]);
        } else if (suite==='bom-draft') {
          const f=frame(page,'bom'), pane=f.locator('#vue-bom-app'), row=pane.locator('.el-table__row');
          const qty=pane.getByRole('textbox',{name:'单件用量'}), btn=name=>pane.getByRole('button',{name,exact:true});
          await nav('bom');
          await row.getByText('2',{exact:true}).waitFor();
          await pane.getByText('选择材料',{exact:true}).click();
          await f.locator('.el-select-dropdown:visible').getByText('ZZ-003 复核原料',{exact:true}).click();
          await qty.fill('3.125');
          await btn('修改用量').click();
          await f.locator('.el-message-box').getByText(/从 2 改为 3.125/).waitFor();
          await nav('products');
          await grant('stock');
          await nav('bom');
          await row.getByText('2',{exact:true}).waitFor();
          await shot(page,'bom-draft-no-stock');
          assert.equal(await pane.locator('th').filter({hasText:'库存'}).count(),0);
          assert.equal(await f.locator('.el-message-box:visible').count(),0);
          assert.equal(await qty.inputValue(),'3.125');
          assert.ok(await btn('修改用量').isEnabled());
          await nav('products');
          await change(4);
          await nav('bom');
          await pane.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
          assert.equal(await row.count(),0);
          await nav('products');
          await nav('bom');
          assert.equal(await row.count(),0);
          await btn('刷新').click();
          await row.getByText('4',{exact:true}).waitFor();
          assert.equal(await qty.inputValue(),'3.125');
          await nav('products');
          await grant('bom');
          await nav('bom');
          await pane.locator('.el-alert').filter({hasText:'权限'}).waitFor();
          assert.equal(errors.pop(),'/api/bom/'+pid+' 403');
          assert.doesNotMatch(await pane.innerText(),/复核原料|绝缘套管/);
          await grant();
          await btn('刷新').click();
          await row.getByText('4',{exact:true}).waitFor();
          assert.equal(await qty.inputValue(),'3.125');
          await shot(page,'bom-draft-restored');
          await f.locator('body').evaluate(()=>bomPage(document.getElementById('bar'),document.getElementById('grid')));
          await f.locator('#bom_mid').selectOption(String(mid));
          await f.locator('#bom_qty').fill('8.75');
          await nav('products');
          await change(5);
          await nav('bom');
          await f.locator('#bom_list').filter({hasText:'已变化'}).waitFor();
          assert.ok(await f.locator('#bom_add').isDisabled());
          await f.locator('#bom_refresh').click();
          await f.locator('#bom_list').getByText('5',{exact:true}).waitFor();
          assert.equal(await f.locator('#bom_qty').inputValue(),'8.75');
          assert.equal(await f.locator('#bom_mid').inputValue(),String(mid));
        } else {
          const order=await api('porder/sale',{partner:'试用客户',wid:1,mdate:'2026-12-08',items:[{pid,qty:6,price:2}]});
          const manual=await api('mrp/run',{pid,qty:3});
          const f=frame(page,'mrp'), h=frame(page,'mrp_log'), save=f.locator('#mrp_save');
          await nav('mrp');
          await f.locator('#mrp_run').click();
          await f.getByText(order.num,{exact:false}).waitFor();
          await nav('products');
          await grant('q_xs_order');
          await nav('mrp');
          await shot(page,'mrp-return');
          assert.ok(await save.isDisabled());
          assert.equal(await f.locator('#grid td').count(),0);
          await grant();
          const run=url+'/api/mrp?review=1';
          let ready;
          const captured=new Promise(resolve=>ready=resolve);
          await page.route(run,async route=>{
            const response=await route.fetch();
            ready();
            await hold;
            await route.fulfill({response});
          },{times:1});
          await Promise.all([page.waitForRequest(run),f.locator('#mrp_run').click()]);
          await captured;
          await nav('products');
          await grant('q_xs_order');
          await nav('mrp');
          const late=page.waitForResponse(run);
          release();
          await (await late).finished();
          await shot(page,'mrp-late-result');
          assert.ok(await save.isDisabled());
          assert.equal(await f.locator('#grid td').count(),0);
          await grant();
          await f.locator('#mrp_run').click();
          await save.click();
          await f.locator('#mrp_state').filter({hasText:'已保存'}).waitFor();
          const saved=(await api('mrp/runs')).find(r=>r.pid===0);
          await nav('mrp_log');
          await h.locator(`[data-view="${saved.num}"]`).click();
          await h.locator('#dlg').getByText(order.num,{exact:false}).waitFor();
          await nav('products');
          await grant('q_xs_order');
          await nav('mrp_log');
          await h.locator('#mrp_scope').filter({hasText:'仅手动计划'}).waitFor();
          assert.equal(await h.locator('#dlg').textContent(),'');
          assert.equal(await h.getByText(saved.num,{exact:true}).count(),0);
          await h.getByText(manual.num,{exact:true}).waitFor();
          await shot(page,'mrp-narrowed');
          await grant();
          await h.locator('#mrp_refresh').click();
          await h.locator(`[data-del="${saved.num}"]`).click();
          await h.locator('.el-message-box').getByText(/删除运算记录/).waitFor();
          await nav('products');
          await grant('mrp');
          await nav('mrp_log');
          await h.getByText(saved.num,{exact:true}).waitFor();
          await h.locator('.el-message-box').waitFor({state:'hidden'});
          assert.equal(await h.locator('[data-del]').count(),0);
          assert.equal((await api('mrp/runs')).length,2);
          assert.equal(writes.shift().method(),'POST');
        }
        assert.equal(writes.length,0);
        console.log('Verified '+suite+' after switching tabs with concurrent edits or permission changes');
      } finally { release(); await page.close(); }
    }
    async function mrpReview() {
      const before=await stock(), product=(await api('products',{name:'套件',code:'FG-004',pym:'TJ',sort:'成品',unit:'套'})).id;
      const bom={pid:product,mid:pid,qty:2};
      await api('bom',bom);
      const order=await api('porder/sale',{partner:'试用客户',wid:1,mdate:'2026-12-08',items:[{pid:product,qty:60,price:2}]});
      const manual=await api('mrp/run',{pid:product,qty:3,note:'手动测算'});
      const page=await login('admin'), f=frame(page,'mrp'), history=frame(page,'mrp_log');
      const run=f.locator('#mrp_run'), save=f.locator('#mrp_save'), writes=[];
      const endpoint=url+'/api/mrp/run';
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
      });
      try {
        await page.evaluate(()=>nav('mrp_log'));
        await history.getByText(manual.num,{exact:true}).waitFor();
        await page.evaluate(()=>nav('mrp'));
        await run.waitFor();
        assert.ok(await save.isDisabled());
        await run.click();
        await f.locator('#grid').getByText('120',{exact:true}).waitFor();
        await api('bom',{...bom,qty:3});
        await save.click();
        await f.locator('#mrp_state').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/mrp/run 409');
        assert.ok(await save.isDisabled());
        assert.equal(await f.locator('#grid').getByText('120',{exact:true}).count(),0);
        assert.equal((await api('mrp/runs')).length,1);
        await run.click();
        await f.locator('#grid').getByText('180',{exact:true}).waitFor();
        await f.locator('#grid').getByText('80',{exact:true}).waitFor();
        const stopMaterial=stop=>api('products/'+pid,{name:'绝缘套管',code:'RM-001',pym:'JYTG',sort:'原料',unit:'米',stop},'PUT');
        await stopMaterial(1);
        await save.click();
        const problem=f.locator('#mrp_state').filter({hasText:order.num}).filter({hasText:'RM-001'}).filter({hasText:'已停用'});
        await problem.waitFor();
        assert.equal(errors.pop(),'/api/mrp/run 409');
        assert.ok(await save.isDisabled());
        assert.equal(await f.locator('#grid td').count(),0);
        await Promise.all([page.waitForResponse(url+'/api/mrp?review=1'),run.click()]);
        await problem.waitFor();
        assert.equal(errors.pop(),'/api/mrp 409');
        assert.ok(await save.isDisabled());
        assert.equal((await api('mrp/runs')).length,1);
        await shot(page,'mrp-stopped-material');
        await stopMaterial(0);
        await run.click();
        await f.locator('#grid').getByText('80',{exact:true}).waitFor();
        await setMainWarehouse(1);
        await save.click();
        await f.locator('#mrp_state').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/mrp/run 409');
        assert.ok(await save.isDisabled());
        assert.equal((await api('mrp/runs')).length,1);
        await run.click();
        await f.locator('#grid').getByText('0',{exact:true}).waitFor();
        const amounts=table=>table.locator('tr').nth(1).locator('td').allTextContents().then(cells=>cells.slice(2,6));
        assert.deepEqual(await amounts(f.locator('#grid')),['180','100','0','180']);
        await shot(page,'mrp-review');
        await page.route(endpoint,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await save.evaluate(b=>{b.click(); b.click();});
        await f.locator('#mrp_state').filter({hasText:'保存结果未确认'}).waitFor();
        assert.equal(writes.length,4);
        assert.ok(await save.isDisabled());
        const saved=(await api('mrp/runs')).find(r=>r.pid===0);
        assert.ok(saved);
        await page.evaluate(()=>nav('products'));
        await page.evaluate(()=>nav('mrp'));
        await f.locator('#mrp_state').filter({hasText:'保存结果未确认'}).waitFor();
        assert.ok(await save.isDisabled());
        assert.equal(writes.length,4);
        await setMainWarehouse(0);
        assert.equal((await api('mrp'))[0].short,80);
        await f.locator('#mrp_history').click();
        await history.locator(`[data-view="${saved.num}"]`).click();
        await history.locator('#dlg').getByText('运算时全仓库存',{exact:true}).waitFor();
        await history.locator('#dlg').getByText('在用仓库存',{exact:true}).waitFor();
        assert.deepEqual(await amounts(history.locator('#dlg')),['180','100','0','180']);
        await shot(page,'mrp-history');
        await history.locator('#dlg').getByRole('button',{name:'关闭'}).click();
        const limited=await login('maker');
        try {
          assert.equal(await limited.evaluate(()=>navGuard('mrp',true)),false);
          await limited.evaluate(()=>nav('mrp_log'));
          const h=frame(limited,'mrp_log');
          await h.locator('#mrp_scope').filter({hasText:'仅手动计划'}).waitFor();
          await h.getByText(manual.num,{exact:true}).waitFor();
          assert.equal(await h.getByText(saved.num,{exact:true}).count(),0);
          assert.equal(await h.locator('[data-del]').count(),0);
          await limited.route(url+'/api/mrp/runs/'+manual.num,async route=>{
            const response=await route.fetch(), json=await response.json();
            for (const item of json.result) delete item.active_stock;
            await route.fulfill({response,json});
          },{times:1});
          await h.locator(`[data-view="${manual.num}"]`).click();
          await h.locator('#dlg').getByText('缺口（全仓）',{exact:true}).waitFor();
          assert.equal(await h.locator('#dlg').getByText('在用仓库存',{exact:true}).count(),0);
          await shot(limited,'mrp-legacy-history');
          await h.locator('#dlg').getByRole('button',{name:'关闭'}).click();
          await limited.evaluate(()=>nav('bom_query'));
          const b=frame(limited,'bom_query'), row=b.locator(`tr[data-pid="${product}"]`), plan=b.locator('#bq_qitao');
          await row.click();
          await b.locator('#bq_qitao:enabled').waitFor();
          await b.locator('#bq_kw').fill('not-a-match');
          assert.ok(await plan.isDisabled());
          await b.locator('#bq_kw').fill('FG-004');
          await row.click();
          await plan.click();
          const dialog=b.locator('.el-message-box'), calculate=dialog.getByRole('button',{name:'计算',exact:true});
          await dialog.locator('input').fill('0');
          await calculate.click();
          await dialog.getByText('计划数量必须大于零').waitFor();
          await dialog.locator('input').fill('2.5');
          await calculate.click();
          await b.locator('#dlg').getByText('7.5',{exact:true}).waitFor();
          assert.deepEqual(await amounts(b.locator('#dlg')),['7.5','100','100','0']);
          await shot(limited,'mrp-manual');
        } finally { await limited.close(); }
        const remove=history.locator(`[data-del="${saved.num}"]`), dialog=history.locator('.el-message-box');
        await remove.click();
        await dialog.getByRole('button',{name:'取消'}).click();
        assert.equal(writes.length,4);
        await remove.click();
        await dialog.getByRole('button',{name:'确认删除'}).click();
        await history.locator('#mrp_notice').filter({hasText:'共 1 条记录'}).waitFor();
        assert.equal(await remove.count(),0);
        assert.equal(writes.length,5);
        assert.ok(writes.every(r=>r.headers()['x-jxc-expected']?.length===64));
        // The restored material gives the same result before the warehouse is closed.
        assert.equal(writes[1].headers()['x-jxc-expected'],writes[2].headers()['x-jxc-expected']);
        assert.equal(new Set(writes.map(r=>r.headers()['x-jxc-expected'])).size,4);
        assert.equal(await stock(),before);
        const removing=url+'/api/mrp/runs/'+manual.num;
        await page.route(removing,async route=>{
          assert.equal(route.request().method(),'DELETE');
          assert.equal((await route.fetch()).status(),200);
          await route.fulfill({json:{}});
        },{times:1});
        await history.locator(`[data-del="${manual.num}"]`).click();
        await dialog.getByRole('button',{name:'确认删除'}).click();
        const unknown=history.locator('#mrp_notice').filter({hasText:'删除结果未确认'});
        await unknown.waitFor();
        await page.evaluate(()=>nav('products'));
        await page.evaluate(()=>nav('mrp_log'));
        await unknown.waitFor();
        assert.equal(await history.locator('#grid td').count(),0);
        await history.locator('#mrp_refresh').click();
        await history.locator('#mrp_notice').filter({hasText:'暂无保存的运算结果'}).waitFor();
        assert.equal(writes.length,6);
        assert.deepEqual(await api('mrp/runs'),[]);
        await api('porder/sale/'+order.num,null,'DELETE');
        await api('bom/'+(await api('bom/'+product))[0].id,null,'DELETE');
        await api('products/'+product,null,'DELETE');
        console.log('Verified MRP scope, stopped material and warehouse, reviewed save, lost reply, history, deletion and manual plan');
      } finally { await page.close(); }
    }
    async function bomReview() {
      const material=(await api('products',{name:'树脂',code:'RA-003',pym:'SZ',sort:'原料',unit:'千克'})).id;
      const data={pid,mid:material,qty:2.5};
      await api('bom',data);
      const before=await stock(), endpoint=url+'/api/bom', detail=endpoint+'/'+pid+'?review=1';
      const username='bom-editor';
      await api('users',{username,password});
      const operator=async ()=>(await api('users')).find(u=>u.username===username);
      const editor=await operator();
      await api(`users/${editor.id}/perms`,{perms:{'menu:stock':false}},'PUT',editor.expected);
      const limited=await login(username);
      try {
        const f=frame(limited,'bom');
        await limited.evaluate(()=>nav('bom'));
        await f.locator('.el-table__row').filter({hasText:'RA-003'}).waitFor();
        assert.equal(await f.locator('th').filter({hasText:'库存'}).count(),0);
      } finally {
        await limited.close();
        await api('users/'+editor.id,null,'DELETE',(await operator()).expected);
      }
      const page=await login('admin'), f=frame(page,'bom'), pane=f.locator('#vue-bom-app');
      const btn=name=>pane.getByRole('button',{name,exact:true});
      const dialog=f.locator('.el-message-box');
      const choose=name=>dialog.getByRole('button',{name,exact:true}).click();
      const row=pane.locator('.el-table__row').filter({hasText:'RA-003'});
      const qty=pane.getByRole('textbox',{name:'单件用量'});
      const writes=[];
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
      });
      try {
        await page.evaluate(()=>nav('bom'));
        await row.getByText('2.5',{exact:true}).waitFor();
        await pane.locator('th').filter({hasText:'总仓库库存'}).waitFor();
        await setMainWarehouse(1);
        await btn('刷新').click();
        await pane.locator('th').filter({hasText:'备用仓库库存'}).waitFor();
        await setMainWarehouse(0);
        await btn('刷新').click();
        await pane.locator('th').filter({hasText:'总仓库库存'}).waitFor();
        await btn('删除').click();
        await dialog.getByText(/树脂.*最后一项材料.*领料计划/).waitFor();
        await shot(page,'bom-last-component');
        await choose('取消');
        assert.equal(writes.length,0);
        await pane.getByText('选择材料',{exact:true}).click();
        await f.locator('.el-select-dropdown:visible').getByText('RA-003 树脂',{exact:true}).click();
        await qty.fill('3.125');
        await api('bom_item',{...data,qty:4,version:'V2',scrap:1});
        await btn('修改用量').click();
        await dialog.getByText(/从 2\.5 改为 3\.125/).waitFor();
        await choose('确认修改');
        await pane.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/bom 409');
        assert.equal(await qty.inputValue(),'3.125');
        assert.ok(await qty.isDisabled());
        assert.equal(await row.count(),0);
        await btn('刷新').click();
        await row.getByText('4',{exact:true}).waitFor();
        assert.equal(await qty.inputValue(),'3.125');
        await page.route(endpoint,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await btn('修改用量').click();
        await dialog.getByText(/从 4 改为 3\.125/).waitFor();
        await choose('确认修改');
        await pane.locator('.el-alert').filter({hasText:'结果未确认'}).waitFor();
        assert.equal(writes.length,2);
        assert.ok(await qty.isDisabled());
        await page.evaluate(()=>nav('products'));
        await page.evaluate(()=>nav('bom'));
        await pane.locator('.el-alert').filter({hasText:'结果未确认'}).waitFor();
        assert.equal(await row.count(),0);
        assert.equal(writes.length,2);
        await btn('刷新').click();
        await row.getByText('3.125',{exact:true}).waitFor();
        const [actual]=(await api('bom/'+pid+'?review=1')).rows;
        assert.equal(actual.qty,3.125);
        assert.equal(actual.version,'V2');
        assert.equal(actual.scrap,1);
        await shot(page,'bom-reviewed');
        await btn('删除').click();
        await choose('确认删除');
        await pane.getByText('该成品暂无BOM',{exact:true}).waitFor();
        assert.equal(writes.length,3);
        await f.locator('body').evaluate(()=>bomPage(document.getElementById('bar'),document.getElementById('grid')));
        assert.match(await f.locator('#bom_list').textContent(),/该成品暂无 BOM/);
        await f.locator('#bom_mid').selectOption(String(material));
        await f.locator('#bom_qty').fill('1.75');
        await Promise.all([page.waitForResponse(detail),f.locator('#bom_add').click()]);
        await f.locator('#bom_list').getByText('1.75',{exact:true}).waitFor();
        assert.equal(writes.length,4);
        assert.ok(writes.every(r=>r.headers()['x-jxc-expected']?.length===64));
        assert.equal(new Set(writes.map(r=>r.headers()['x-jxc-expected'])).size,4);
        assert.equal(await stock(),before);
        const [component]=await api('bom/'+pid);
        await api('bom/'+component.id,null,'DELETE');
        await api('products/'+material,null,'DELETE');
        console.log('Verified BOM stock privacy, last item, stale change, lost reply, deletion and fallback');
      } finally { await page.close(); }
    }
    async function customerItem(key) {
      const price=key==='custprice', field=price?'price':'partno', label=price?'协议价':'客户料号';
      const customer='试用客户', endpoint=url+'/api/'+key;
      const set=value=>api(key,{customer,pid,[field]:value});
      const value=async()=>(await api(key))[0]?.[field];
      const old=price?6:'A', changed=price?9:'C', draft=price?0:'B', final=price?11:'D';
      await set(old);
      const page=await login('admin'), f=frame(page,key);
      const pane=f.locator('.vcfg-wrap'), form=pane.locator('.vcfg-form'), row=pane.locator('.el-table__row');
      const input=form.locator('.el-input__inner').last();
      const button=name=>pane.getByRole('button',{name,exact:true});
      const save=button('保存'), remove=button('删除'), refresh=button('刷新');
      const current=text=>pane.locator('.vcfg-sub').filter({hasText:text}).waitFor();
      const dialog=f.locator('.el-message-box');
      const choose=name=>dialog.getByRole('button',{name,exact:true}).click();
      const pick=async(text,next)=>{
        await form.getByText(text,{exact:true}).click();
        await f.locator('.el-select-dropdown:visible').getByText(next).click();
      };
      const writes=[];
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
      });
      let release;
      const pause=new Promise(resolve=>release=resolve);
      try {
        await page.evaluate(k=>nav(k),key);
        await row.waitFor();
        const late=endpoint+'?review=1&customer='+encodeURIComponent('复核客户')+'&pid='+pid;
        await page.route(late,async route=>{
          const response=await route.fetch();
          await pause;
          await route.fulfill({response});
        },{times:1});
        await pick('选择客户','复核客户');
        await Promise.all([page.waitForRequest(late),pick('选择商品',/RM-001 绝缘套管/)]);
        assert.ok(await save.isDisabled());
        await pick('复核客户',customer);
        await current(price?'6.00':'A');
        const pending=page.waitForResponse(late);
        release();
        await (await pending).finished();
        await input.fill('5');
        await input.fill('');
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        assert.equal(await value(),old);
        await input.fill(String(draft));
        await save.click();
        await dialog.getByText(price?/试用客户.*RM-001.*6\.00 改为 0\.00/:/试用客户.*RM-001.*A 改为 B/).waitFor();
        await choose('取消');
        assert.equal(writes.length,0);
        await set(changed);
        await save.click();
        await choose('确认保存');
        await pane.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+key+' 409');
        assert.ok(await save.isDisabled());
        assert.equal(await value(),changed);
        assert.equal(await input.inputValue(),String(draft));
        await shot(page,key+'-conflict');
        await refresh.click();
        await current(price?'9.00':'C');
        await page.route(endpoint,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await save.click();
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        await choose('确认保存');
        await pane.locator('.el-alert').filter({hasText:'结果未确认'}).waitFor();
        await save.evaluate(b=>b.click());
        assert.equal(writes.length,2);
        assert.equal(await value(),draft);
        await page.evaluate(()=>nav('products'));
        await page.evaluate(k=>nav(k),key);
        await pane.locator('.el-alert').filter({hasText:'结果未确认'}).waitFor();
        assert.equal(await save.count(),0);
        assert.equal(await row.count(),0);
        assert.equal(writes.length,2);
        await refresh.click();
        await current(price?'0.00':'B');
        assert.equal(await input.inputValue(),String(draft));
        const id=(await api(key))[0].id;
        await remove.click();
        await dialog.getByText(new RegExp('试用客户.*RM-001.*确认删除'+label)).waitFor();
        await set(final);
        await choose('确认删除');
        await pane.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+key+'/'+id+' 409');
        assert.equal(await value(),final);
        await refresh.click();
        await current(price?'11.00':'D');
        await shot(page,key+'-reviewed');
        await remove.click();
        await choose('确认删除');
        await current('尚未设置');
        assert.deepEqual(await api(key),[]);
        assert.equal(await input.inputValue(),'');
        if (price) {
          await input.fill('0');
          await save.click();
          await dialog.getByText(/未设置 改为 0\.00/).waitFor();
          await choose('取消');
          assert.deepEqual(await api(key),[]);
        }
        await f.locator('body').evaluate((_,k)=>{
          const open=k==='custprice'?custPricePage:partnoPage;
          return open(document.getElementById('bar'),document.getElementById('grid'));
        },key);
        const fallback=f.locator('#grid');
        await fallback.getByLabel('客户',{exact:true}).selectOption(customer);
        await fallback.getByLabel('商品',{exact:true}).selectOption(String(pid));
        const draftBox=fallback.getByLabel(label,{exact:true});
        await draftBox.fill('   ');
        assert.ok(await fallback.getByRole('button',{name:'保存'}).isDisabled());
        await draftBox.fill(price?'4.25':'A-012');
        await fallback.getByRole('button',{name:'保存'}).click();
        await fallback.locator('.item-list').getByText(price?'4.25':'A-012',{exact:true}).waitFor();
        assert.equal(writes.length,5);
        assert.ok(writes.every(r=>r.headers()['x-jxc-expected']?.length===64));
        assert.equal(await value(),price?4.25:'A-012');
        console.log('Verified empty input, stale save and delete, lost reply, explicit zero, late selection and fallback',key);
      } finally { release(); await page.close(); }
    }
    async function tierPrices() {
      const limited=await login('maker'), hits=[];
      limited.on('request',r=>{ if (r.url().includes('/api/price_tiers')) hits.push(r.url()); });
      try {
        await limited.evaluate(()=>nav('bizcenter'));
        const f=frame(limited,'bizcenter');
        await f.locator('#pane-pending .el-alert').filter({hasText:'当前待审批'}).waitFor();
        assert.equal(await f.getByRole('tab',{name:'阶梯价'}).count(),0);
        assert.deepEqual(hits,[]);
      } finally { await limited.close(); }
      const second=(await api('products',{name:'安装板',code:'PT-002',pym:'AZB',sort:'原料',unit:'块',price_sale:23})).id;
      const original={pid,min_qty:2.5,price:9.1234567891};
      await api('price_tiers',original);
      await api('price_tiers',{pid:second,min_qty:2,price:20});
      const page=await login('admin'), center=frame(page,'bizcenter'), pane=center.locator('#pane-tier');
      const table=pane.locator('.el-table__row');
      const entry=name=>pane.getByRole('textbox',{name,exact:true});
      const qty=entry('起始数量'), price=entry('阶梯单价');
      const save=pane.getByRole('button',{name:'保存阶梯'}), del=pane.getByRole('button',{name:'删除',exact:true});
      const dialog=center.locator('.el-message-box');
      const choose=name=>dialog.getByRole('button',{name,exact:true}).click();
      const refresh=()=>center.locator('.vp-toolbar').getByRole('button',{name:'刷新'}).click();
      const endpoint=url+'/api/price_tiers', review=id=>endpoint+'?pid='+id+'&review=1';
      const writes=[];
      page.on('request',r=>{
        if (r.url().startsWith(endpoint) && r.method()!=='GET') writes.push(r);
      });
      let release;
      const pause=new Promise(resolve=>release=resolve);
      try {
        await page.evaluate(()=>nav('bizcenter'));
        await center.getByRole('tab',{name:'阶梯价'}).click();
        await page.route(review(second),async r=>{
          const response=await r.fetch();
          await pause;
          await r.fulfill({response});
        },{times:1});
        await pane.getByText('选择产品',{exact:true}).click();
        await Promise.all([page.waitForRequest(review(second)),center.getByText('PT-002 安装板',{exact:true}).click()]);
        assert.ok(await save.isDisabled());
        await pane.getByText('PT-002 安装板',{exact:true}).click();
        await center.getByText('RM-001 绝缘套管',{exact:true}).click();
        await table.getByText('9.1234567891',{exact:true}).waitFor();
        const late=page.waitForResponse(review(second));
        release();
        await (await late).finished();
        await pane.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await table.filter({hasText:'RM-001'}).count(),1);
        assert.ok(await save.isDisabled());
        await qty.fill('2.5');
        await price.fill('0');
        await save.click();
        await dialog.getByText(/RM-001 .*9\.1234567891 .*0\.00/).waitFor();
        await choose('取消');
        assert.equal(writes.length,0);
        await price.fill('8.125');
        await api('price_tiers',{...original,price:10});
        await save.click();
        await choose('确认保存');
        await pane.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/price_tiers 409');
        assert.equal(await price.inputValue(),'8.125');
        assert.ok(await save.isDisabled());
        assert.equal(await table.count(),0);
        await shot(page,'tier-conflict');
        await refresh();
        await table.getByText('10.00',{exact:true}).waitFor();
        assert.equal(await qty.inputValue(),'2.5');
        assert.equal(await price.inputValue(),'8.125');
        await page.route(endpoint,async route=>{
          const res=await route.fetch();
          assert.equal(res.status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await save.click();
        await dialog.getByText(/原价 10\.00 .*8\.125/).waitFor();
        await choose('确认保存');
        await pane.locator('.el-alert').filter({hasText:'保存结果未确认'}).waitFor();
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        await refresh();
        await table.getByText('8.125',{exact:true}).waitFor();
        assert.equal(writes.length,2);
        assert.deepEqual(writes[1].postDataJSON(),{...original,price:8.125});
        assert.equal((await api('price_lookup?pid='+pid+'&qty=2.5')).price,8.125);
        await shot(page,'tier-confirmed');
        await del.click();
        await choose('取消');
        assert.equal(writes.length,2);
        await del.click();
        await choose('确认删除');
        await pane.getByText('暂无阶梯价',{exact:true}).waitFor();
        assert.equal((await api('price_lookup?pid='+pid+'&qty=2.5')).price,12);
        assert.equal(writes.length,3);
        assert.ok(writes.every(r=>r.headers()['x-jxc-expected']?.length===64));
        assert.equal(new Set(writes.map(r=>r.headers()['x-jxc-expected'])).size,3);
        const [remaining]=await api('price_tiers');
        assert.equal(remaining.pid,second);
        assert.equal(remaining.price,20);
        await api('price_tiers/'+remaining.id,null,'DELETE');
        await api('products/'+second,null,'DELETE');
        console.log('Verified price permissions, out-of-order products, draft, cancelled overwrite, lost reply and deletion');
      } finally {
        release();
        await page.close();
      }
    }
    async function serialRegistry(afterBom=false) {
      const before=await stock();
      const main='Z-MAIN', entries=['A-SECOND','B-SECOND'];
      if (afterBom) {
        const assembly=(await api('products',{code:'FG-056',name:'装配样品',pym:'ZPYP',sort:'成品',unit:'件'})).id;
        await api('bom',{pid:assembly,mid:pid,qty:2});
      }
      await api('serials/in',{pid,wid:1,sns:[main]});
      const page=await login('admin'), center=frame(page,'bizcenter'), pane=center.locator('#pane-serial');
      const input=pane.getByPlaceholder('序列号',{exact:true});
      const add=pane.getByRole('button',{name:'入库登记'}), issue=pane.getByRole('button',{name:'出库核销'});
      const row=sn=>pane.locator('tr').filter({hasText:sn});
      const refresh=()=>center.locator('.vp-toolbar').getByRole('button',{name:'刷新'}).click();
      const serial=url+'/api/serials', writes=[];
      page.on('request',req=>{
        if (req.method()==='POST' && req.url().startsWith(serial+'/')) writes.push(req.postDataJSON());
      });
      let release;
      const pause=new Promise(resolve=>release=resolve);
      try {
        await page.evaluate(()=>nav('bizcenter'));
        if (afterBom) {
          await center.getByRole('tab',{name:'BOM树/齐套'}).click();
          const bom=center.locator('#pane-bom');
          await bom.getByText('选择产品',{exact:true}).click();
          await center.getByText('FG-056 装配样品',{exact:true}).click();
          await bom.getByRole('button',{name:'齐套分析'}).click();
          await bom.locator('.el-table__row').filter({hasText:'RM-001'}).waitFor();
        }
        await center.getByRole('tab',{name:'序列号'}).click();
        await row(main).getByText('总仓库',{exact:true}).waitFor();
        assert.ok(await add.isDisabled() && await issue.isDisabled());
        await pane.getByText('选择产品',{exact:true}).click();
        await shot(page,'serial-after-bom');
        await center.locator('.el-select-dropdown:visible').getByText('RM-001 绝缘套管',{exact:true}).click();
        await pane.getByText('选择仓库',{exact:true}).click();
        await center.getByRole('option',{name:'备用仓库',exact:true}).click();
        await input.fill(entries.join(','));
        await page.route(serial+'/in',async route=>{ await pause; await route.continue(); },{times:1});
        await Promise.all([page.waitForRequest(serial+'/in'),add.click()]);
        assert.ok(await input.isDisabled() && await issue.isDisabled());
        await add.evaluate(b=>b.click());
        release();
        await row(entries[0]).getByText('备用仓库',{exact:true}).waitFor();
        await row(entries[1]).getByText('在库',{exact:true}).waitFor();
        assert.equal(await row(main).count(),0);
        assert.equal(writes.length,1);
        assert.equal(await input.inputValue(),'');
        await shot(page,'serial-warehouse');
        const mixed=[entries[0],main].join(',');
        await input.fill(mixed);
        await issue.click();
        await pane.locator('.el-alert').filter({hasText:'整批未处理'}).waitFor();
        assert.equal(errors.pop(),'/api/serials/out 409');
        assert.equal(await input.inputValue(),mixed);
        assert.ok(await add.isDisabled() && await issue.isDisabled());
        assert.ok((await api('serials')).every(r=>r.status==='在库'));
        await shot(page,'serial-mismatch');
        await refresh();
        await row(entries[0]).getByText('在库',{exact:true}).waitFor();
        await input.fill(entries.join('，'));
        await page.route(serial+'/out',async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await issue.click();
        await pane.locator('.el-alert').filter({hasText:'处理结果未确认'}).waitFor();
        assert.equal(await input.inputValue(),entries.join('，'));
        assert.ok(await issue.isDisabled());
        await issue.evaluate(b=>b.click());
        await center.getByRole('tab',{name:'审批待办'}).click();
        await center.getByRole('tab',{name:'序列号'}).click();
        await row(entries[0]).getByText('已出',{exact:true}).waitFor();
        await pane.locator('.el-alert').filter({hasText:'处理结果未确认'}).waitFor();
        assert.equal(await input.inputValue(),entries.join('，'));
        assert.ok(await add.isDisabled() && await issue.isDisabled());
        await shot(page,'serial-lost-reply');
        await refresh();
        for (const sn of entries) await row(sn).getByText('已出',{exact:true}).waitFor();
        assert.equal((await api('serials?wid=1')).find(r=>r.sn===main).status,'在库');
        assert.equal(writes.length,3);
        assert.ok(writes.every(r=>r.pid===pid && r.wid===2 && r.expected.length===64));
        assert.deepEqual(writes[2].sns,entries);
        assert.equal(await stock(),before);
        console.log('Verified serial selection, batch rollback, locked submission and lost reply without stock changes');
      } finally {
        release();
        await page.close();
      }
    }
    async function batchScope() {
      const username='batch-reader', numbers=[], groups=[];
      await api('users',{username,password});
      const mdate=await pc.evaluate(()=>jxcUI.today());
      for (const name of ['批次甲组','批次乙组']) {
        await api('departments',{name});
        const group=(await api('departments')).find(d=>d.name===name);
        groups.push(group.id);
        const doc=await api('production/in_batch',{wid:1,mdate,dept:String(group.id),items:[{pid,qty:2,price:10}]});
        await api('production/'+doc.num+'/audit',{status:'已审核'},'POST',doc.expected);
        numbers.push(doc.num);
      }
      const grant=async index=>{
        const operator=(await api('users')).find(r=>r.username===username);
        const perms={production:{prod_in:{scope:'department',department:groups[index],create:false}}};
        await api(`users/${operator.id}/perms`,{perms},'PUT',operator.expected);
      };
      await grant(0);
      const page=await login(username), f=frame(page,'bizcenter'), batch=f.locator('#pane-batch');
      const row=i=>batch.locator('.el-table__row').filter({hasText:numbers[i]});
      const route=url+'/api/batches?only_remain=0';
      let release,ready;
      const hold=new Promise(resolve=>release=resolve), captured=new Promise(resolve=>ready=resolve);
      try {
        await page.evaluate(()=>nav('bizcenter'));
        await f.getByRole('tab',{name:'批次台账'}).click();
        await row(0).waitFor();
        assert.equal(await row(1).count(),0);
        await page.route(route,async r=>{
          const response=await r.fetch();
          ready(await response.json());
          await hold;
          await r.fulfill({response});
        },{times:1});
        await Promise.all([page.waitForRequest(route),batch.getByRole('button',{name:'刷新'}).click()]);
        assert.ok((await captured).some(r=>r.billnum===numbers[0]));
        assert.equal(await row(0).count(),0);
        await page.evaluate(()=>nav('products'));
        await grant(1);
        await page.evaluate(()=>nav('bizcenter'));
        await row(1).waitFor();
        const late=page.waitForResponse(route);
        release();
        await (await late).finished();
        await batch.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await row(0).count(),0);
        assert.equal(await row(1).count(),1);
        const dateCell=row(1).getByText(mdate,{exact:true});
        assert.ok(await dateCell.evaluate(el=>el.scrollHeight <= Math.ceil(parseFloat(getComputedStyle(el).lineHeight))));
        await shot(page,'batch-department');
        await f.getByRole('tab',{name:'成本核算'}).click();
        await f.locator('#pane-cost .vb-amt').filter({hasText:'1040'}).waitFor();
        console.log('Verified delayed old-department batches cannot replace current rows or change company value');
      } finally {
        release();
        await page.close();
      }
    }
    async function businessStock() {
      const username='stock-center-reader', draft='SN-DRAFT-09', sn='SN-STOCK-01';
      await api('users',{username,password});
      const grant=async enabled=>{
        const operator=(await api('users')).find(r=>r.username===username);
        await api(`users/${operator.id}/perms`,{perms:{'menu:stock':enabled}},'PUT',operator.expected);
      };
      const product=(await api('products',{code:'FG-055',name:'装配单元',pym:'ZPDY',sort:'成品',unit:'件'})).id;
      await api('bom',{pid:product,mid:pid,qty:3});
      await api('serials/in',{pid,wid:1,sns:[sn]});
      const page=await login(username), f=frame(page,'bizcenter');
      const tab=name=>f.getByRole('tab',{name,exact:true}).click();
      const pane=key=>f.locator('#pane-'+key);
      const serial=pane('serial'), batch=pane('batch'), bom=pane('bom'), cost=pane('cost');
      const input=serial.getByPlaceholder('序列号',{exact:true});
      const add=serial.getByRole('button',{name:'入库登记'});
      const row=(parent,text)=>parent.locator('.el-table__row').filter({hasText:text}).first();
      const stale=[], writes=[];
      page.on('request',r=>{
        if (r.method()==='POST' && /\/api\/(serials\/|cost_method)/.test(r.url())) writes.push(r.method());
      });
      try {
        await page.evaluate(()=>nav('bizcenter'));
        await tab('成本核算');
        await cost.locator('.vb-amt').filter({hasText:'1000'}).waitFor();
        await tab('批次台账');
        await row(batch,'RM-001').waitFor();
        await batch.locator('.el-switch__core').click();
        await row(batch,'RM-001').waitFor();
        await tab('序列号');
        await row(serial,sn).waitFor();
        await serial.getByText('选择产品',{exact:true}).click();
        await f.getByText('RM-001 绝缘套管',{exact:true}).click();
        await serial.getByText('选择仓库',{exact:true}).click();
        await f.getByRole('option',{name:'总仓库',exact:true}).click();
        await input.fill(draft);
        await serial.locator('button:enabled').filter({hasText:'入库登记'}).waitFor();
        await tab('BOM树/齐套');
        await bom.getByText('选择产品',{exact:true}).click();
        await f.locator('.el-select-dropdown:visible').getByText('FG-055 装配单元',{exact:true}).click();
        await bom.getByRole('textbox',{name:'计划数量'}).fill('2');
        await bom.getByRole('button',{name:'齐套分析'}).click();
        await row(bom,'RM-001').waitFor();
        await tab('审批待办');
        await grant(false);
        for (const [name,key,route] of [['成本核算','cost','cost/valuation'],['批次台账','batch','batches'],
              ['BOM树/齐套','bom','bom_tree/'+product],['序列号','serial','serials']]) {
          await tab(name);
          const view=pane(key);
          await view.waitFor();
          await shot(page,'revoked-'+key);
          if (await view.locator('.el-table__row').count()) {
            stale.push(key);
            continue;
          }
          await view.locator('.el-alert').waitFor();
          assert.equal(errors.pop(),'/api/'+route+' 403');
          assert.equal(await view.locator('.el-table__row').count(),0);
          if (key==='cost') {
            assert.equal(await cost.locator('.vb-amt').textContent(),'待核对');
            assert.equal(await cost.locator('.el-radio-button input:enabled').count(),0);
          }
        }
        assert.deepEqual(stale,[]);
        assert.equal(await input.inputValue(),draft);
        assert.ok(await add.isDisabled() && await serial.getByRole('button',{name:'出库核销'}).isDisabled());
        await grant(true);
        await tab('批次台账');
        await row(batch,'RM-001').waitFor();
        assert.equal(await batch.getByRole('switch').getAttribute('aria-checked'),'true');
        await tab('成本核算');
        await cost.locator('.vb-amt').filter({hasText:'1000'}).waitFor();
        await tab('BOM树/齐套');
        await row(bom,'RM-001').getByText('6',{exact:true}).first().waitFor();
        await tab('序列号');
        await row(serial,sn).waitFor();
        assert.equal(await input.inputValue(),draft);
        assert.ok(await add.isDisabled());
        await serial.locator('.el-alert').filter({hasText:'草稿已保留'}).waitFor();
        await shot(page,'restored-serial');
        await f.locator('.vp-toolbar').getByRole('button',{name:'刷新'}).click();
        await serial.locator('button:enabled').filter({hasText:'入库登记'}).waitFor();
        await page.evaluate(()=>nav('products'));
        await grant(false);
        await page.evaluate(()=>nav('bizcenter'));
        await serial.locator('.el-alert').filter({hasText:'序列号查询失败'}).waitFor();
        assert.equal(errors.pop(),'/api/serials 403');
        assert.equal(await serial.locator('.el-table__row').count(),0);
        assert.equal(await input.inputValue(),draft);
        assert.ok(await add.isDisabled());
        assert.deepEqual(writes,[]);
        console.log('Verified stock tabs after revocation and restoration with an unsaved serial draft');
      } finally { await page.close(); }
    }
    async function businessModes() {
      const username='credit-reader';
      await api('users',{username,password});
      const operator=async ()=>(await api('users')).find(u=>u.username===username);
      const reader=await operator();
      await api(`users/${reader.id}/perms`,{perms:{'menu:stock':false}},'PUT',reader.expected);
      const limited=await login(username);
      const hits=[];
      limited.on('request',req=>{
        if (/\/api\/(cost[\/_]|batches)/.test(req.url())) hits.push(req.url());
      });
      try {
        const center=frame(limited,'bizcenter');
        await limited.evaluate(()=>nav('bizcenter'));
        await center.locator('#pane-pending .el-alert').filter({hasText:'当前待审批'}).waitFor();
        for (const name of ['成本核算','批次台账','序列号']) assert.equal(await center.getByRole('tab',{name}).count(),0);
        await center.getByRole('tab',{name:'信用看板'}).click();
        await center.locator('#pane-credit .el-select').filter({hasText:'仅提示'}).waitFor();
        await center.getByRole('tab',{name:'月结凭证'}).click();
        await center.locator('#pane-gl').getByText('未结账',{exact:true}).waitFor();
        assert.deepEqual(hits,[]);
      } finally {
        await limited.close();
        await api('users/'+reader.id,null,'DELETE',(await operator()).expected);
      }
      const page=await login('admin');
      const f=frame(page,'bizcenter'), cost=f.locator('#pane-cost'), credit=f.locator('#pane-credit');
      const settings=url+'/api/credit_mode', valuation=url+'/api/cost/valuation?review=1';
      const posted=[];
      page.on('request',req=>{
        if (req.method()==='POST' && (req.url()===settings || req.url()===url+'/api/cost_method')) posted.push(req.postDataJSON());
      });
      const choose=async name=>{
        await credit.locator('.el-select').click();
        await f.getByRole('option',{name,exact:true}).click();
      };
      const refresh=()=>f.locator('.vp-toolbar').getByRole('button',{name:'刷新'}).click();
      try {
        await page.evaluate(()=>nav('bizcenter'));
        await f.getByRole('tab',{name:'成本核算'}).click();
        await cost.locator('.el-radio-button.is-active').filter({hasText:'移动加权'}).waitFor();
        await cost.getByText('先进先出(FIFO)',{exact:true}).click();
        await cost.locator('.el-alert').filter({hasText:'未耗尽'}).waitFor();
        assert.equal(errors.pop(),'/api/cost_method 409');
        await cost.locator('.el-radio-button.is-active').filter({hasText:'移动加权'}).waitFor();
        assert.equal((await api('cost_method')).method,'moving');
        await shot(page,'cost-method-rejected');
        await page.route(valuation,route=>route.fulfill({status:403,json:{detail:'无权查询库存'}}),{times:1});
        await refresh();
        await cost.locator('.el-alert').filter({hasText:'未确认'}).waitFor();
        assert.equal(errors.pop(),'/api/cost/valuation 403');
        assert.equal(await cost.locator('.el-radio-button input:enabled').count(),0);
        assert.equal(await cost.locator('.el-table__row').count(),0);
        assert.equal(await cost.locator('.vb-amt').textContent(),'待核对');
        let release;
        const pause=new Promise(resolve=>release=resolve);
        await page.route(valuation,async route=>{
          await pause;
          await route.fulfill({status:200,json:{method:'fifo',total:79,rows:[],layers:[],expected:'f'.repeat(64)}});
        },{times:1});
        try {
          await Promise.all([page.waitForRequest(valuation),refresh()]);
          await Promise.all([page.waitForResponse(valuation),refresh()]);
          await cost.locator('.vb-amt').filter({hasText:'1000'}).waitFor();
          const late=page.waitForResponse(valuation);
          release();
          await (await late).finished();
          await cost.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
          assert.equal(await cost.locator('.vb-amt').textContent(),'1000');
          assert.equal(await cost.locator('.el-radio-button.is-active').textContent(),'移动加权');
        } finally { release(); }
        await f.getByRole('tab',{name:'信用看板'}).click();
        await credit.locator('.el-select').filter({hasText:'仅提示'}).waitFor();
        await api('credit_mode',{mode:'block'});
        await choose('关闭');
        await credit.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/credit_mode 409');
        await credit.locator('.el-select').filter({hasText:'超额拦截'}).waitFor();
        assert.equal((await api('credit_mode')).mode,'block');
        await page.route(settings,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await choose('仅提示');
        await credit.locator('.el-alert').filter({hasText:'保存结果未确认'}).waitFor();
        await credit.locator('.el-select').filter({hasText:'仅提示'}).waitFor();
        assert.equal((await api('credit_mode')).mode,'warn');
        assert.deepEqual(posted.map(r=>r.method || r.mode),['fifo','off','warn']);
        assert.ok(posted.every(r=>r.expected?.length===64));
        await shot(page,'credit-mode-recovery');
      } finally { await page.close(); }
      console.log('Verified inventory isolation, rejected method change, independent credit review and lost reply');
    }
    async function permissionVersion() {
      const username='shift-editor';
      await api('users',{username,realname:'领料员',password});
      const read=async ()=>(await api('users')).find(u=>u.username===username);
      const path='users/'+(await read()).id, target=url+'/api/'+path;
      const original={'menu:sale':true,production:{prod_out:{audit:true,self_audit:true},prod_in:{create:false}}};
      await api(path+'/perms',{perms:original},'PUT',(await read()).expected);
      const page=await login('admin'), f=frame(page,'users');
      const row=f.locator('.vuser-table tr').filter({hasText:username});
      const dialog=f.locator('.el-dialog:visible');
      const action=name=>dialog.getByRole('button',{name,exact:true});
      const check=name=>dialog.locator('.el-tree-node__content').filter({hasText:name}).locator('.el-checkbox');
      const save=action('保存权限');
      const close=async ()=>{
        await Promise.all([page.waitForResponse(url+'/api/users'),action('关闭并刷新').click()]);
        await dialog.waitFor({state:'hidden'});
        await f.locator('.vuser-table .el-loading-mask').waitFor({state:'hidden'});
      };
      const changes=[];
      page.on('request',req=>{
        if (req.url().startsWith(target) && req.method()==='PUT') changes.push(req.headers()['x-jxc-expected']);
      });
      try {
        const first=await read();
        await page.evaluate(()=>nav('users'));
        await row.getByRole('button',{name:'权限',exact:true}).click();
        await check('采购入库单').click();
        const limited={...original,'menu:sale':false,production:{...original.production,prod_out:{audit:true,self_audit:false}}};
        await api(path+'/perms',{perms:limited},'PUT',first.expected);
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+path+'/perms 409');
        assert.deepEqual(changes,[first.expected]);
        assert.ok(await save.isDisabled());
        assert.equal(await check('采购入库单').locator('input').isChecked(),false);
        assert.equal(await check('销售出库单').locator('input').isChecked(),true);
        assert.deepEqual(JSON.parse((await read()).perms),limited);
        await dialog.getByRole('tab',{name:'生产单据'}).click();
        await shot(page,'operator-permissions-conflict');
        await close();
        await row.getByRole('button',{name:'权限',exact:true}).click();
        assert.equal(await check('销售出库单').locator('input').isChecked(),false);
        await check('采购入库单').click();
        const fresh=await read();
        await page.route(target+'/perms',async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await save.click();
        await dialog.locator('.el-alert').filter({hasText:'操作结果未确认'}).waitFor();
        assert.ok(await save.isDisabled());
        await save.evaluate(b=>b.click());
        assert.deepEqual(changes,[first.expected,fresh.expected]);
        const saved=JSON.parse((await read()).perms);
        assert.equal(saved['menu:purchase'],false);
        assert.equal(saved['menu:sale'],false);
        assert.equal(saved.production.prod_out.self_audit,false);
        assert.equal(saved.production.prod_in.edit,'none');
        assert.equal(saved.production.prod_in.delete,'none');
        await close();
        await row.getByRole('button',{name:'修改',exact:true}).click();
        const name=dialog.locator('.el-form-item').filter({hasText:'姓名'}).locator('input');
        await name.fill('旧窗口');
        const beforeStop=await read();
        await api(path,{username,realname:'已停用',stop:1},'PUT',beforeStop.expected);
        await action('保存').click();
        await dialog.locator('.el-alert').filter({hasText:'已变化'}).waitFor();
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.equal(await name.inputValue(),'旧窗口');
        assert.equal((await read()).stop,1);
        assert.ok(await action('保存').isDisabled());
        await shot(page,'operator-profile-conflict');
        await close();
        await row.getByText('已停用',{exact:true}).waitFor();
        await row.getByRole('button',{name:'修改',exact:true}).click();
        await name.fill('仓库领料');
        await Promise.all([page.waitForResponse(url+'/api/users'),action('保存').click()]);
        await row.getByText('仓库领料',{exact:true}).waitFor();
        assert.equal((await read()).stop,1);
        // The module-only fallback must not discard the hidden menu or production rules.
        await f.locator('body').evaluate(()=>usersPage(document.getElementById('bar'),document.getElementById('grid')));
        await f.locator('tr').filter({hasText:username}).locator('[data-perm]').click();
        await f.locator('.permchk[data-k="reports"]').uncheck();
        const [result]=await Promise.all([page.waitForResponse(target+'/perms'),f.locator('#perm_save').click()]);
        assert.equal(result.status(),200);
        const legacy=JSON.parse((await read()).perms);
        assert.equal(legacy.reports,false);
        for (const [key,value] of Object.entries(saved)) assert.deepEqual(legacy[key],value,key);
        assert.ok(changes.every(v=>v && v.length===64));
        console.log('Verified competing operator edits, account suspension, lost permission reply and fallback rules');
      } finally {
        await page.close();
        await api(path,null,'DELETE',(await read()).expected);
      }
    }
    async function download(f,table,filters,page=pc) {
      const [doc,res] = await Promise.all([
        page.waitForEvent('download',{timeout:15000}),
        page.waitForResponse(r=>new URL(r.url()).pathname==='/api/export/'+table,{timeout:15000}),
        f.locator('[data-act="exp"]').click()
      ]);
      const target = new URL(res.url());
      assert.equal(res.status(),200);
      assert.equal(target.searchParams.has('token'),false);
      for (const [key,value] of Object.entries(filters)) assert.equal(target.searchParams.get(key),value);
      assert.match(doc.suggestedFilename(),/\.xlsx$/);
      assert.equal(await doc.failure(),null);
      const bytes = fs.readFileSync(await doc.path());
      assert.equal(bytes.subarray(0,2).toString(),'PK');
      assert.ok(bytes.equals(await res.body()));
    }
    async function inventoryDates() {
      const day = '2026-12-01', initial = await stock();
      const {num} = await api('transfer',{mdate:day,wid_from:1,wid_to:2,items:[{pid,qty:1}]});
      const page = await login('admin',{timezoneId:'Asia/Shanghai'});
      const visit = async (p,key)=>{
        await p.evaluate(k=>nav(k),key);
        return frame(p,key);
      };
      async function range(f,prefix,preset,first,last) {
        assert.equal(await f.locator('#'+prefix+'_days').inputValue(),preset);
        assert.equal(await f.locator('#'+prefix+'_d1').inputValue(),first);
        assert.equal(await f.locator('#'+prefix+'_d2').inputValue(),last);
      }
      // Move just the open query's calendar, leaving timers and other tabs untouched.
      const changeDay = (f,iso)=>f.locator('body').evaluate((_,value)=>{
        const time = Date.parse(value);
        window.Date = class extends Date {
          constructor(...args) { super(...(args.length ? args : [time])); }
          static now() { return time; }
        };
      },iso);
      try {
        await page.clock.setFixedTime(new Date('2026-11-30T16:15:00Z'));
        const fields = {prod_out:'be_mdate',prod_in:'be_mdate',misc_in:'be_mdate',misc_out:'be_mdate',
          baoyi:'be_mdate',baosun:'be_mdate',scrt:'be_mdate',wailiao:'be_mdate',wairu:'be_mdate',watui:'be_mdate',
          transfer:'tr_date',check:'b_date',matplan:'b_date',stock_query:'sh_date',r_sales:'r_d2',r_profit:'r_d2',
          r_rank:'r_d2',r_inventory:'r_d2',r2_baoyi:'mq_d2',r2_baosun:'mq_d2',r2_pandian:'mq_d2',r2_diaobo:'mq_d2',moves:'mv_d2'};
        for (const [key,id] of Object.entries(fields)) {
          const f = await visit(page,key);
          assert.equal(await f.locator('#'+id).inputValue(),day,key);
          if (id==='r_d2') assert.equal(await f.locator('#r_d1').inputValue(),day,key);
          if (id!=='mv_d2' && id!=='mq_d2') continue;
          const prefix=id.slice(0,2), days=f.locator('#'+prefix+'_days');
          await range(f,prefix,'30','2026-11-02',day);
          await days.selectOption('7');
          await range(f,prefix,'7','2026-11-25',day);
          await days.selectOption('0');
          await range(f,prefix,'0',day,day);
          await days.selectOption('all');
          await range(f,prefix,'all','','');
          await days.selectOption('month');
          await range(f,prefix,'month',day,day);
          await f.locator('#'+prefix+'_d1').fill('2026-11-29');
          await range(f,prefix,'','2026-11-29',day);
          await days.selectOption('30');
          await range(f,prefix,'30','2026-11-02',day);
        }

        const mv=frame(page,'moves'), keyword=mv.locator('#mv_kw'), rows=mv.locator('#mv_body tr[data-i]');
        const exp=mv.locator('[data-act="exp"]');
        await mv.locator('#mv_wid').selectOption('2');
        await keyword.fill(num);
        assert.ok(await exp.isDisabled());
        await keyword.press('Enter');
        await rows.filter({hasText:num}).waitFor();
        assert.equal(await rows.count(),1);
        await download(mv,'moves',{kw:num,wid:'2',d1:'2026-11-02',d2:day},page);
        await shot(page,'inventory-moves');
        // Hold the old result until a more recent query has returned.
        let release;
        const gate=new Promise(resolve=>release=resolve);
        const route='**/api/moves?*';
        await page.route(route,async r=>{
          const response=await r.fetch();
          await gate;
          await r.fulfill({response});
        },{times:1});
        try {
          await Promise.all([page.waitForRequest(route),mv.locator('#mv_go').click()]);
          assert.ok(await exp.isDisabled() && await mv.locator('#mv_log').isDisabled());
          await keyword.fill('NO-SUCH-MOVEMENT');
          await keyword.press('Enter');
          await mv.getByText('无记录',{exact:true}).waitFor();
          const finished=page.waitForResponse(route);
          release();
          await (await finished).finished();
          await mv.locator('#mv_log').click();
          assert.match(await mv.locator('#dlg').innerText(),/共 0 条记录/);
          await mv.locator('#dlg button').last().click();
          assert.ok(await exp.isDisabled());
          assert.equal(await rows.count(),0);
        } finally { release(); }
        await page.route(route,r=>r.fulfill({status:403,json:{detail:'无流水查询权限'}}),{times:1});
        await keyword.fill(num);
        await keyword.press('Enter');
        await mv.locator('#mv_body').filter({hasText:'无流水查询权限'}).waitFor();
        assert.equal(errors.pop(),'/api/moves 403');
        assert.ok(await exp.isDisabled() && await mv.locator('#mv_log').isDisabled());
        await page.route(route,async r=>{
          const response=await r.fetch();
          await r.fulfill({json:{...await response.json(),has_more:true}});
        },{times:1});
        await mv.locator('#mv_go').click();
        await mv.locator('#mv_body [role="status"]').filter({hasText:'本页小计'}).waitFor();
        await mv.locator('#mv_go').click();
        await rows.filter({hasText:num}).waitFor();
        assert.equal(await mv.locator('#mv_body [role="status"]').count(),0);
        await changeDay(mv,'2026-12-31T16:15:00Z');
        await mv.locator('#mv_days').selectOption('month');
        await range(mv,'mv','month','2027-01-01','2027-01-01');
        const list=await visit(page,'r2_diaobo');
        const row=list.locator('#mq_master tr[data-i]').filter({hasText:num});
        const actions=list.locator('#mq_del:enabled,#list_audit:enabled,#list_unaudit:enabled');
        const detail='**/api/miscq/'+num;
        await page.route(detail,r=>r.fulfill({status:403,json:{detail:'读取明细失败'}}),{times:1});
        await row.click();
        await list.locator('#mq_detail').filter({hasText:'读取明细失败'}).waitFor();
        assert.equal(errors.pop(),'/api/miscq/'+num+' 403');
        assert.equal(await actions.count(),0);
        await row.click();
        await list.locator('#mq_del:enabled').waitFor();
        await list.locator('#list_audit:enabled').waitFor();
        await shot(page,'inventory-transfer');
        await page.route('**/api/miscq?*',r=>r.fulfill({status:403,json:{detail:'读取列表失败'}}),{times:1});
        await list.locator('#mq_go').click();
        await list.locator('#mq_master').filter({hasText:'读取列表失败'}).waitFor();
        assert.equal(errors.pop(),'/api/miscq 403');
        assert.equal(await actions.count(),0);
        assert.equal(await list.locator('#mq_detail').innerText(),'');
        assert.ok(await list.locator('[data-act="exp"]').isDisabled());
        await changeDay(list,'2026-12-31T16:15:00Z');
        await list.locator('#mq_days').selectOption('month');
        await range(list,'mq','month','2027-01-01','2027-01-01');
        const kw=list.locator('#mq_kw');
        await list.locator('#mq_days').selectOption('30');
        await list.locator('#mq_master').filter({hasText:'无单据'}).waitFor();
        await kw.fill(num.toLowerCase());
        await kw.press('Enter');
        await row.click();
        await list.locator('#list_audit:enabled').waitFor();
        await list.getByText('完整单号 · 不限日期',{exact:true}).waitFor();
        await download(list,'miscq',{kw:num,btype:'调拨',d1:'',d2:''},page);
        await shot(page,'transfer-exact');
        await kw.fill('其他人');
        assert.equal(await actions.count(),0);
        assert.ok(await list.locator('[data-act="exp"]').isDisabled());
        assert.equal(await row.count(),0);
        await range(list,'mq','30','2026-12-03','2027-01-01');
        await kw.press('Enter');
        await list.locator('#mq_master').filter({hasText:'无单据'}).waitFor();
        assert.equal(await stock(),initial-1);
      } catch (e) {
        await shot(page,'inventory-date-failure');
        throw e;
      } finally { await page.close(); }
      const west=await login('admin',{timezoneId:'America/Los_Angeles'});
      try {
        await west.clock.setFixedTime(new Date('2024-03-01T07:15:00Z'));
        const issue=await visit(west,'prod_out');
        assert.equal(await issue.locator('#be_mdate').inputValue(),'2024-02-29');
        const f=await visit(west,'moves');
        await range(f,'mv','30','2024-01-31','2024-02-29');
        await changeDay(f,'2024-03-11T07:15:00Z');
        await f.locator('#mv_days').selectOption('7');
        await range(f,'mv','7','2024-03-05','2024-03-11');
      } finally { await west.close(); }
      await api('miscq/'+num,null,'DELETE');
      assert.equal(await stock(),initial);
      console.log('Verified local dates on 23 pages, leap day, DST, filtered Excel, stale and failed inventory reads');
    }
    async function add(f) {
      await f.locator('.entry-fields').waitFor();
      await f.locator('#be_quick').fill('RM-001');
      await f.locator('#be_quick').press('Enter');
      await f.locator('#be_items [data-line]').first().waitFor();
    }
    async function lineSelection() {
      const other = (await api('products',{name:'绝缘胶带',code:'RM-002',pym:'JYJD',sort:'原料',unit:'卷',price_in:8,lowqty:90,
        price_sale:12,init_wid:1,init_qty:80,init_price:8})).id;
      const selected = async (rows,index)=>{
        await pc.mouse.move(0,0);
        const states=await rows.evaluateAll(list=>list.map(row=>({
          active:row.matches('[aria-current=true],.current-row'),
          backgrounds:[...row.cells].map(cell=>getComputedStyle(cell).backgroundColor),
          edge:getComputedStyle(row.cells[0]).boxShadow
        })));
        assert.deepEqual(states.map(r=>r.active),states.map((_,i)=>i===index));
        if (index<0) return;
        const row=states[index];
        assert.equal(new Set(row.backgrounds).size,1,'include the fixed action cell');
        assert.match(row.edge,/4px.*inset|inset.*4px/);
        for (const other of states.filter(r=>!r.active)) assert.notEqual(row.backgrounds[0],other.backgrounds[0]);
        const cell=rows.nth(index).locator('td').first();
        await cell.hover();
        assert.equal(await cell.evaluate(td=>getComputedStyle(td).backgroundColor),row.backgrounds[0]);
        return row.backgrounds[0];
      };
      const issue=await open('prod_out');
      await add(issue);
      await issue.locator('#be_quick').fill('RM-002');
      await issue.locator('#be_quick').press('Enter');
      const lines=issue.locator('#be_items tr[data-line]');
      await lines.nth(1).locator('.line-name').click();
      await issue.locator('#be_memo').click();
      const tint=await selected(lines,1);
      await shot(pc,'selected-production-line');
      await lines.first().locator('[data-field=qty]').fill('101');
      await selected(lines,0);
      assert.match(await lines.first().locator('.line-stock').innerText(),/不足/);
      await lines.first().locator('[data-field=memo]').focus();
      await pc.keyboard.press('Tab');
      await pc.keyboard.press('Tab');
      await selected(lines,1);
      await issue.locator('body').evaluate(b=>b.classList.add('theme-dark'));
      await selected(lines,1);
      await shot(pc,'selected-production-dark');
      await issue.locator('body').evaluate(b=>b.classList.remove('theme-dark'));
      await add(issue);
      await lines.nth(2).locator('.line-name').click();
      await issue.locator('#be_wid').selectOption({label:'备用仓库'});
      await selected(lines,2);
      await lines.nth(2).locator('.entry-delete').click();
      await selected(lines,-1);
      assert.equal(await issue.locator('#po2_tqty').innerText(),'102');
      for (const kind of ['purchase','sale']) {
        const bill=await open(kind);
        await bill.locator('.vb-table').evaluate((_,ids)=>ids.forEach(id=>window.__BILL_VM.onPick(id)),[pid,other]);
        const rows=bill.locator('.vb-table tr.el-table__row');
        await rows.nth(1).locator('.line-name').click();
        await selected(rows,1);
        await rows.first().locator('[aria-label=单价]').focus();
        await bill.locator('#pick-qty').focus();
        await selected(rows,0);
        await shot(pc,'selected-'+kind);
        await rows.first().locator('.entry-delete').click();
        await selected(rows,-1);
      }
      const count=await open('check');
      await count.locator('#load_check').click();
      const rows=count.locator('#bill_items tr:has(td)');
      await rows.first().locator('td').first().click();
      await selected(rows,0);
      await rows.nth(1).locator('input').focus();
      await selected(rows,1);
      await count.locator('#load_check').click();
      await rows.nth(1).waitFor();
      await selected(rows,-1);
      assert.equal(await stock(),100);
      console.log('Verified single-row selection, focus, redraw, repeated SKU, deletion, themes and count reload');
      await tableSelection(other,selected,tint);
    }
    async function tableSelection(other,selected,tint) {
      const visit=async key=>{
        await pc.evaluate(pg=>nav(pg),key);
        return frame(pc,key);
      };
      const pick=async (list,i=0)=>{
        await list.nth(i).locator('td').first().click();
        assert.equal(await selected(list,i),tint);
      };
      const mdate=await pc.evaluate(()=>jxcUI.today());
      const items=[{pid,qty:1,price:12},{pid:other,qty:2,price:8}];
      const sale=async lines=>(await api('sale',{mdate,customer:'试用客户',wid:1,items:lines})).num;
      const first=await sale(items.slice(0,1));
      const second=await sale(items);
      await api('approval_flow/'+encodeURIComponent('销售单'),{levels:[{level:1,approver:'admin'}]});
      await api(`sale/${second}/audit`,(await api(`sale/${second}`)).review);
      const before=await stock();
      const products=await visit('products');
      await pick(products.locator('.vp-table tr.el-table__row'));
      assert.ok(await products.getByRole('button',{name:'修改',exact:true}).isEnabled());
      const query=await visit('q_xs_out'), rows=query.locator('.vp-table tr.el-table__row');
      await pick(rows);
      await pick(rows,1);
      const order=rows.filter({hasText:second});
      await order.locator('.ref-no').dblclick();
      const dialog=query.getByRole('dialog'), lines=dialog.locator('.el-table').first().locator('tr.el-table__row');
      await pick(lines,1);
      const batches=dialog.locator('.sale-batch-product');
      await batches.first().click();
      await batches.nth(1).focus();
      assert.equal(await batches.nth(1).getAttribute('aria-current'),'true');
      assert.equal(await batches.nth(1).evaluate(el=>getComputedStyle(el).backgroundColor),tint);
      await pick(dialog.locator('.el-table').nth(1).locator('tr.el-table__row'));
      await dialog.locator('.el-descriptions td').first().click();
      assert.equal(await dialog.locator('.el-descriptions tr[aria-current]').count(),0);
      assert.equal(await dialog.locator('tr.current-row').count(),2);
      assert.equal(await query.locator('.vp-table tr.current-row').innerText(),await order.innerText());
      await shot(pc,'selected-query-dialog');
      await dialog.getByRole('button',{name:'关闭',exact:true}).last().click();
      await dialog.waitFor({state:'hidden'});
      await shot(pc,'selected-query');
      const center=await visit('bizcenter');
      await pick(center.locator('#pane-pending tr.el-table__row'));
      await center.getByRole('tab',{name:'审批流程配置'}).click();
      const pane=center.locator('#pane-flow'), levels=pane.locator('tr.el-table__row');
      await levels.first().waitFor();
      await pane.getByRole('button',{name:'添加审批级'}).click();
      await levels.nth(1).locator('input').focus();
      assert.equal(await selected(levels,1),tint);
      await levels.nth(1).getByRole('button',{name:'删除'}).click();
      await selected(levels,-1);
      assert.ok((await api('approvals/pending')).some(s=>s.billnum===second));
      const report=await visit('r2_shoufacun'), reportRows=report.locator('tr.el-table__row');
      await pick(reportRows,1);
      await report.locator('.el-table__footer-wrapper td').first().click();
      assert.equal(await report.locator('.el-table__footer-wrapper tr[aria-current]').count(),0);
      assert.equal(await selected(reportRows,1),tint);
      await shot(pc,'selected-report');
      const popup=pc.waitForEvent('popup');
      await report.getByRole('button',{name:'打印',exact:true}).click();
      const printed=await popup;
      await printed.locator('tbody td').first().waitFor();
      assert.equal(await printed.locator('tr.current-row,tr[aria-current]').count(),0);
      await printed.close();
      await pc.route('**/api/report2/shoufacun?*',route=>route.fulfill({json:{
        cols:['编码','数量'],rows:Array.from({length:52},(_,i)=>({code:`T-${101+i}`,qty:i+1}))
      }}),{times:1});
      await Promise.all([pc.waitForResponse(r=>r.url().includes('/api/report2/shoufacun?')),
        report.getByRole('button',{name:'查询(Q)'}).click()]);
      await report.locator('tr.current-row').waitFor({state:'detached'});
      await reportRows.filter({hasText:'T-101'}).waitFor();
      await pick(reportRows,3);
      await report.locator('th').filter({hasText:'编码'}).click();
      await report.locator('th').filter({hasText:'编码'}).click();
      assert.match(await report.locator('tr.current-row').innerText(),/T-104/);
      await report.locator('.el-pagination .btn-next').click();
      await reportRows.filter({hasText:'T-101'}).waitFor();
      await selected(reportRows,-1);
      await pick(reportRows);
      const stockList=await visit('stock'), low=stockList.locator('.vp-table tr.row-low');
      const warning=low.locator('.below-limit');
      const color=await warning.evaluate(el=>getComputedStyle(el).color);
      await pick(low);
      assert.equal(await warning.evaluate(el=>getComputedStyle(el).color),color);
      assert.ok(await stockList.getByRole('button',{name:'调整库存',exact:true}).isEnabled());
      await stockList.locator('body').evaluate(b=>b.classList.add('theme-dark'));
      await selected(low,0);
      await stockList.getByRole('button',{name:'库存预警'}).click();
      const warn=stockList.getByRole('dialog').locator('tr.el-table__row');
      await warn.first().locator('td').first().click();
      await selected(warn,0);
      assert.equal(await stockList.locator('tr.current-row').count(),2);
      await shot(pc,'selected-stock-dark');
      console.log('Verified product, query, independent detail, batches and log, review, flow input, print, sort, page and low stock');
      const moves=await visit('moves'), movesRows=moves.locator('#mv_body tr[data-i]');
      await pick(movesRows);
      await moves.locator('#mv_body tfoot td').first().click();
      await moves.locator('#mv_body th').first().click();
      assert.equal(await moves.locator('#mv_body tr[aria-current]').count(),1);
      await selected(movesRows,0);
      await moves.locator('#mv_log').click();
      await pick(moves.locator('#dlg tr:has(td)'));
      assert.equal(await moves.locator('#mv_body tr[aria-current]').count(),1);
      await shot(pc,'selected-native-popup');
      assert.equal(await stock(),before);
      const transfer=(await api('transfer',{mdate,wid_from:1,wid_to:2,items})).num;
      const posted=await stock();
      assert.equal(posted,before-1);
      const transfers=await visit('r2_diaobo'), master=transfers.locator('#mq_master tr[data-i]');
      await pick(master);
      await pick(transfers.locator('#mq_detail tr:has(td)'),1);
      assert.ok(await btn(transfers,'审核').isEnabled());
      assert.ok((await master.innerText()).includes(transfer));
      assert.equal(await transfers.locator('tr[aria-current]').count(),2);
      const finance=await visit('c_flow'), bills=finance.locator('#ff_master tr[data-i]');
      const details=finance.locator('#ff_detail tr:has(td)');
      const delayed=url+'/api/finance/bill/'+first;
      let release;
      const pause=new Promise(resolve=>release=resolve);
      await pc.route(delayed,async route=>{await pause;await route.continue();},{times:1});
      try {
        await Promise.all([pc.waitForRequest(delayed),bills.filter({hasText:first}).locator('td').first().click()]);
        await bills.filter({hasText:second}).locator('td').first().click();
        await pick(details,1);
        const late=pc.waitForResponse(delayed);
        release();
        await (await late).finished();
        await details.first().evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await details.count(),2);
        assert.ok((await finance.locator('#ff_dethead').innerText()).includes(second));
        await finance.locator('#ff_master tfoot td').first().click();
        assert.ok((await finance.locator('#ff_master tr[aria-current]').innerText()).includes(second));
        await selected(details,1);
        await shot(pc,'selected-finance');
        await finance.locator('#ff_d1').fill('2099-01-01');
        await finance.locator('#ff_d2').fill('2099-01-02');
        await finance.locator('#ff_go').click();
        await finance.locator('#ff_master').getByText('无单据').waitFor();
        assert.equal(await finance.locator('tr[aria-current],#ff_detail tr').count(),0);
      } finally { release(); }
      console.log('Verified legacy popup, totals, master/detail isolation, out-of-order financial reads and empty filters');
      await mobileSelection(second);
      assert.equal(await stock(),posted);
    }
    async function mobileSelection(num) {
      const page=await mobileLogin();
      try {
        await page.locator('.group').getByRole('button',{name:'销售出库',exact:true}).click();
        const card=page.locator('.rows .record').filter({hasText:num});
        await card.tap();
        const details=page.locator('article.item').filter({hasText:'RM-'});
        await details.nth(1).tap();
        await page.locator('section.panel').filter({hasText:'流转记录'}).locator('article').first().tap();
        assert.equal(await details.nth(1).getAttribute('aria-current'),'true');
        assert.equal(await page.locator('article[aria-current]').count(),2);
        await page.getByRole('button',{name:'返回',exact:true}).click();
        assert.equal(await card.getAttribute('aria-current'),'true');
        assert.equal(await page.locator('.record[aria-current]').count(),1);
        await page.getByRole('button',{name:'新建'}).click();
        await page.locator('.doc-fields select').first().selectOption('1');
        for(const code of ['RM-001','RM-001','RM-002']){
          await page.getByRole('button',{name:'添加商品'}).click();
          await page.locator('.choices button').filter({hasText:code}).tap();
        }
        const lines=page.locator('.doc-items .item');
        await lines.first().locator('.item-name').tap();
        assert.equal(await lines.first().getAttribute('aria-current'),'true');
        await lines.nth(1).locator('input').first().fill('4');
        assert.equal(await lines.nth(1).getAttribute('aria-current'),'true');
        assert.equal(await page.locator('.doc-items [aria-current]').count(),1);
        await lines.first().getByLabel('删除明细').tap();
        assert.equal(await lines.first().getAttribute('aria-current'),'true');
        assert.equal(await lines.first().locator('input').first().inputValue(),'4');
        await page.setViewportSize({width:320,height:740});
        await lines.first().scrollIntoViewIfNeeded();
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        await shot(page,'selected-mobile');
        await lines.first().getByLabel('删除明细').tap();
        assert.equal(await lines.count(),1);
        assert.equal(await page.locator('.doc-items [aria-current]').count(),0);
        console.log('Verified mobile document return, independent log, repeated products, focus, deletion and 320px layout');
      } finally { await page.close(); }
    }
    async function profile(table,kind,label,debt) {
      const name='停用'+label;
      await pc.evaluate(pg=>nav(pg),table);
      const f=frame(pc,table), dlg=f.locator('.vcrud-dlg');
      const input=key=>dlg.locator('.el-form-item').filter({hasText:key}).locator('input').first();
      const save=()=>dlg.getByRole('button',{name:'保存',exact:true}).click();
      await f.locator('.vcrud-toolbar button.el-button--primary').click();
      await input(label+'名称').fill(name);
      await input('期初'+debt).fill('5');
      await save();
      const row=f.locator('.vcrud-table .el-table__row').filter({hasText:name}).first();
      await row.getByRole('button',{name:'修改',exact:true}).click();
      const original=(await api(table)).find(p=>p.name===name);
      const route=table+'/'+original.id;
      assert.equal(original.money,5);
      await dlg.waitFor();
      const amount=input('当前'+debt);
      assert.equal(await amount.isEditable(),false);
      assert.equal(Number(await amount.inputValue()),5);
      if (table==='customers') assert.equal(await input('信用额度').isEditable(),false);
      await shot(pc,'profile-'+table);
      const bill=await api(kind,{[table.slice(0,-1)]:name,mdate:new Date().toISOString().slice(0,10),wid:1,
        items:[{pid,qty:1,price:10}]});
      await api(route,{stop:1,address:'另一个窗口'},'PUT');
      await input('电话').fill('0123');
      const changed=pc.waitForResponse(r=>new URL(r.url()).pathname==='/api/'+route && r.request().method()==='PUT');
      await save();
      const result=await changed;
      assert.deepEqual(result.request().postDataJSON(),{phone:'0123'});
      await dlg.waitFor({state:'hidden'});
      const updated=(await api(table)).find(p=>p.id===original.id);
      assert.deepEqual([updated.phone,updated.stop,updated.address,updated.money],['0123',1,'另一个窗口',15]);
      const path=kind+'/'+bill.num;
      await api(path,null,'DELETE',(await api(path)).changes.delete);
      assert.equal((await api(table)).find(p=>p.name===name).money,5);
      console.log('Verified profile edits and concurrent posting',table);
    }
    async function authorization() {
      await pc.evaluate(()=>nav('custauth'));
      const f=frame(pc,'custauth'), user=f.locator('#ca_user'), save=f.locator('#ca_save');
      await user.waitFor();
      let release, requested;
      const pause=new Promise(resolve=>release=resolve);
      const started=new Promise(resolve=>requested=resolve);
      const url='**/api/custauth?username=maker';
      await pc.route(url,async route=>{
        requested();
        await pause;
        await route.continue();
      },{times:1});
      try {
        await user.selectOption('maker');
        await started;
        assert.ok(await save.isDisabled());
        await user.selectOption('admin');
        await f.locator('#ca_save:enabled').waitFor();
        const loaded=pc.waitForResponse(url);
        release();
        await (await loaded).finished();
        await user.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
        assert.equal(await f.locator('#ca_list input:checked').count(),0);
      } finally { release(); }
      await user.selectOption('maker');
      const current=f.locator('#ca_list input:checked');
      await current.waitFor();
      assert.equal(await current.getAttribute('data-cust'),'试用客户');
      await current.uncheck();
      await save.click();
      assert.equal(scopeWarnings,1);
      assert.deepEqual((await api('custauth?username=maker')).map(r=>r.customer),['试用客户']);
      console.log('Verified out-of-order authorization responses and cancelled access expansion');
    }
    async function print(f,num,page=pc) {
      const popup = page.waitForEvent('popup');
      await btn(f,'打印').click();
      const preview = await popup;
      await preview.getByText(num,{exact:false}).first().waitFor({timeout:5000});
      await preview.getByText('绝缘套管',{exact:false}).first().waitFor({timeout:5000});
      if (num.startsWith('DB')) {
        const name=await f.locator('#tr_keyman').inputValue();
        if (name) await preview.getByText('经手人：'+name,{exact:false}).first().waitFor({timeout:5000});
      }
      if (/^(CT|XT)/.test(num)) {
        const text = await preview.locator('body').innerText();
        assert.match(text,/已退货/);
        assert.doesNotMatch(text,/待审核/);
      }
      await preview.close();
    }
    async function returnDetail(list,num) {
      const row = list.locator('.el-table__row').filter({hasText:num}).first();
      await row.waitFor();
      assert.match(await row.innerText(),/已退货/);
      assert.equal(await list.locator('.filter-status').count(),0);
      await row.getByRole('button',{name:'查看',exact:true}).click();
      const dialog = list.getByRole('dialog');
      await dialog.getByText('绝缘套管',{exact:true}).first().waitFor();
      const text = await dialog.innerText();
      assert.match(text,/已退货/);
      assert.doesNotMatch(text,/待审核|paytype|misc_fee/);
      await dialog.getByText(num.startsWith('XT')?'客户':'供应商',{exact:true}).waitFor();
      return dialog;
    }
    async function tradePermissions() {
      await api('users',{username:'sales',password,realname:'销售录入'});
      const sales = (await api('users')).find(r=>r.username==='sales');
      await api(`users/${sales.id}/perms`,{perms:{purchase:false,export:false,'menu:q_xs_out':false}},'PUT');
      const page = await login('sales');
      const before = await stock();
      const queried = [];
      page.on('request',req=>{
        const url = new URL(req.url());
        if (req.method()==='GET' && /^\/api\/sale(\/|$)/.test(url.pathname)) queried.push(url.pathname);
      });
      const bill = await open('sale',page);
      for (const action of ['打印','单据查询','审核','反审']) assert.equal(await btn(bill,action).count(),0);
      await bill.locator('.vb-wrap').evaluate((_,id)=>{
        window.__BILL_VM.onPick(id);
        window.__BILL_VM.h.partner='试用客户';
      },pid);
      await btn(bill,'保存').click();
      await state(bill,'待审核','重置');
      assert.ok(await btn(bill,'保存').isDisabled());
      await shot(page,'sales-entry-only');
      assert.equal(await stock(),before-1);
      await btn(bill,'重置').click();
      await state(bill,'待保存','保存');
      assert.deepEqual(queried,[]);
      const ret = await open('sale_return',page);
      await ret.locator('#xt_partner').selectOption('试用客户');
      await add(ret);
      await btn(ret,'保存').click();
      await state(ret,'已退货','打印');
      const num = await ret.locator('#xt_num').inputValue();
      assert.ok(num.startsWith('XT'));
      await print(ret,num,page);
      await btn(ret,'单据查询').click();
      const list = frame(page,'q_xs_ret');
      await returnDetail(list,num);
      assert.equal(await list.getByRole('button',{name:'导出',exact:true}).count(),0);
      await shot(page,'sales-return-detail');
      assert.equal(await stock(),before);
      await page.close();
      console.log('Verified write-only sale and sales-only return, print and query');
    }
    async function partnerDrafts() {
      const username='party-review', names=['东区','西区'], mdate=await pc.evaluate(()=>jxcUI.today());
      const contact=i=>api('custauth',{username,customers:[names[i]]});
      const docs=[];
      await api('users',{username,password});
      for (const customer of names) {
        await api('customers',{name:customer,person:'原联系人'});
        await api('partno',{customer,pid,partno:customer+'物料'});
        await api('custprice',{customer,pid,price:customer===names[0]?8:9});
        docs.push((await api('quote',{customer,mdate,wid:1,items:[{pid,qty:1,price:12}]})).num);
      }
      await contact(0);
      const page=await login(username), stale=[];
      const show=key=>page.evaluate(key=>nav(key),key);
      const away=()=>show('products');
      const row=(key,text)=>frame(page,key).locator('.el-table__row').filter({hasText:text}).first();
      const openDraft=async key=>{
        const f=frame(page,key), form=f.getByRole('dialog');
        await show(key);
        await row(key,key==='customers'?names[0]:'试用供应商').getByRole('button',{name:'修改'}).click();
        const person=form.locator('.el-form-item').filter({hasText:'联系人'}).locator('input');
        await person.fill('修改未保存');
        await away();
        await show(key);
        await person.waitFor();
        assert.equal(await person.inputValue(),'修改未保存');
        return form;
      };
      try {
        for (const key of ['custprice','partno']) {
          await show(key);
          const f=frame(page,key), form=f.locator('.vcfg-form');
          const pick=async(label,text)=>{
            await form.getByText(label,{exact:true}).click();
            await f.locator('.el-select-dropdown:visible').getByText(text).click();
          };
          await row(key,names[0]).waitFor();
          await pick('选择客户',names[0]);
          await pick('选择商品',/RM-001 绝缘套管/);
          const input=form.locator('.el-input__inner').last();
          await input.fill('15');
          await away();
          await show(key);
          await form.locator('button:enabled').filter({hasText:'保存'}).waitFor();
          assert.equal(await input.inputValue(),'15');
          await away();
          await api(key,{customer:names[0],pid,[key==='custprice'?'price':'partno']:key==='custprice'?11:'已修改'});
          await show(key);
          await f.getByRole('alert').filter({hasText:'已变化'}).waitFor();
          assert.equal(await form.getByRole('button',{name:'保存'}).count(),0);
          await form.getByRole('button',{name:'刷新'}).click();
          await form.locator('button:enabled').filter({hasText:'保存'}).waitFor();
          assert.equal(await input.inputValue(),'15');
          await away();
          await contact(1);
          await show(key);
          await row(key,names[1]).waitFor({timeout:3500}).catch(()=>{});
          await shot(page,'changed-'+key);
          if (await row(key,names[0]).count() || (await form.innerText()).includes(names[0])) stale.push(key);
          else {
            assert.equal(await row(key,names[1]).count(),1);
            assert.equal(await input.inputValue(),'');
            assert.ok(await form.getByRole('button',{name:'保存'}).isDisabled());
          }
          await contact(0);
        }
        const customer=await openDraft('customers');
        await customer.getByRole('button',{name:'取消'}).click();
        const supplier=await openDraft('suppliers');
        await away();
        const owner=(await api('users')).find(r=>r.username===username);
        await api(`users/${owner.id}/perms`,{perms:{'menu:suppliers':false}},'PUT',owner.expected);
        await show('suppliers');
        await frame(page,'suppliers').getByText(/加载失败/).waitFor({timeout:3500}).catch(()=>{});
        if (await supplier.isVisible() || await row('suppliers','试用供应商').count()) stale.push('suppliers');
        else assert.equal(errors.pop(),'/api/suppliers 403');
        await shot(page,'supplier-denied');
        assert.deepEqual(stale,[]);
        await api(`users/${owner.id}/perms`,{perms:{}},'PUT');
        await away();
        await show('suppliers');
        await supplier.getByRole('button',{name:'取消'}).waitFor();
        assert.equal(await supplier.locator('.el-form-item').filter({hasText:'联系人'}).locator('input').inputValue(),'修改未保存');
        await shot(page,'supplier-restored');
        assert.equal((await api('customers')).find(c=>c.name===names[0]).person,'原联系人');

        for (const key of ['q_xs_quote','customers']) {
          const detail=key==='q_xs_quote', values=detail?docs:names;
          const f=frame(page,key), route=url+'/api/'+(detail?'quote/'+docs[0]:'customers');
          await show(key);
          await row(key,values[0]).waitFor();
          let ready,release;
          const captured=new Promise(resolve=>ready=resolve), hold=new Promise(resolve=>release=resolve);
          await page.route(route,async r=>{
            const response=await r.fetch();
            ready(await response.json());
            await hold;
            await r.fulfill({response});
          },{times:1});
          try {
            const button=detail?row(key,values[0]).getByRole('button',{name:'查看'}):f.getByRole('button',{name:'刷新'});
            await Promise.all([page.waitForRequest(route),button.click()]);
            const older=await captured;
            assert.equal(detail?older.head.num:older[0].name,values[0]);
            await away();
            await contact(1);
            await show(key);
            await row(key,values[1]).waitFor();
            const late=page.waitForResponse(route);
            release();
            await (await late).finished();
            await shot(page,'late-'+key);
            assert.equal(await row(key,values[0]).count(),0);
            assert.equal(await row(key,values[1]).count(),1);
            assert.equal(await f.getByRole('dialog').count(),0);
            await contact(0);
          } finally { release(); }
        }
        console.log('Verified partner drafts, reassignment, denied access, restoration and late responses');
      } finally { await page.close(); }
    }
    async function partnerReads() {
      const username='order-reader', names=['客户甲','客户乙'], orders=[], before=await stock();
      const mdate=await pc.evaluate(()=>jxcUI.today());
      const contact=index=>api('custauth',{username,customers:[names[index]]});
      const grant=async perms=>{
        const operator=(await api('users')).find(r=>r.username===username);
        await api(`users/${operator.id}/perms`,{perms},'PUT',operator.expected);
      };
      await api('users',{username,password});
      const body={wid:1,mdate,items:[{pid,qty:2,price:12}]};
      for (const customer of names) {
        await api('customers',{name:customer});
        orders.push({customers:customer,q_xs_order:(await api('porder/sale',{...body,partner:customer})).num,
          q_xs_quote:(await api('quote',{...body,customer})).num});
      }
      const purchase=(await api('porder/purchase',{...body,partner:'试用供应商'})).num;
      await contact(0);
      const page=await login(username), stale=[], previews=[];
      const show=key=>page.evaluate(key=>nav(key),key);
      const row=(key,text)=>frame(page,key).locator('.el-table__row').filter({hasText:text}).first();
      const query=frame(page,'q_cg_order');
      try {
        for (const key of Object.keys(orders[0])) {
          await show(key);
          if (key==='q_xs_order') {
            const f=frame(page,key);
            await f.locator('.filter-party').click();
            await f.locator('.el-popper:visible').getByText(names[0],{exact:true}).click();
            await f.locator('.filter-party').getByText(names[0],{exact:true}).waitFor();
            await show('products');
            await show(key);
            await f.locator('.filter-party').getByText(names[0],{exact:true}).waitFor();
          }
          await row(key,orders[0][key]).getByRole('button',{name:key==='customers'?'修改':'查看'}).click();
          await frame(page,key).getByRole('dialog').waitFor();
          if (key==='q_xs_order') await frame(page,key).getByRole('dialog').getByText('自定义单号').waitFor();
        }
        await show('q_cg_order');
        await row('q_cg_order',purchase).waitFor();
        await grant({'menu:q_cg_order':false});
        page.on('popup',popup=>previews.push(popup));
        const outcome=Promise.race([query.getByText(/加载失败/).waitFor(),page.waitForEvent('popup')]);
        await query.getByRole('button',{name:'打印',exact:true}).click();
        await outcome;
        if (previews.length) {
          const preview=previews[0];
          await preview.getByText(purchase,{exact:true}).waitFor();
          await shot(preview,'purchase-preview-before');
          stale.push('purchase preview');
          await preview.close();
        } else {
          assert.equal(errors.pop(),'/api/porder/purchase 403');
          assert.equal(await row('q_cg_order',purchase).count(),0);
          assert.ok(await query.getByRole('button',{name:'打印',exact:true}).isDisabled());
          assert.ok(await query.getByRole('button',{name:'导出',exact:true}).isDisabled());
          await query.getByRole('alert').filter({hasText:'加载失败'}).waitFor();
          await shot(page,'purchase-denied');
        }
        await contact(1);
        for (const key of Object.keys(orders[0])) {
          await show(key);
          const f=frame(page,key);
          await row(key,orders[1][key]).waitFor({timeout:3500}).catch(()=>{});
          await shot(page,'reassigned-'+key);
          if (await row(key,orders[0][key]).count() || await f.getByRole('dialog').isVisible()) stale.push(key);
          else assert.equal(await row(key,orders[1][key]).count(),1);
          if (key==='q_xs_order') assert.ok(!(await f.locator('.filter-party').innerText()).includes(names[0]));
        }
        assert.deepEqual(stale,[]);
        await grant({});
        await show('q_cg_order');
        await row('q_cg_order',purchase).waitFor();
        const popup=page.waitForEvent('popup');
        await query.getByRole('button',{name:'打印',exact:true}).click();
        const restored=await popup;
        await restored.getByText(purchase,{exact:true}).waitFor();
        await restored.close();
        assert.equal(await stock(),before);
        console.log('Verified partner reassignment, order details and purchase print permissions');
      } finally { await page.close(); }
    }
    async function salesScope() {
      const username='regional', customers=['华东客户','华南客户'];
      const grant=i=>api('custauth',{username,customers:[customers[i]]});
      const today=new Date(Date.now()-new Date().getTimezoneOffset()*60000).toISOString().slice(0,10);
      const docs=[], before=await stock();
      await api('users',{username,password,realname:'区域销售'});
      for (const customer of customers) {
        await api('customers',{name:customer});
        const data={wid:1,mdate:today,items:[{pid,qty:1,price:12}]};
        const sale=await api('sale',{...data,customer});
        const ret=await api('sale_return',{...data,partner:customer});
        const cash={partner:customer,mdate:today,amount:5,account:'现金账户'};
        const receipt=await api('bank/bill',{...cash,btype:'收款单'});
        const prepaid=await api('fundbill',{...cash,btype:'预收款'});
        const invoice=await api('invoices',{partner:customer,mdate:today,amount:5,itype:'客户发票'});
        docs.push({sale:sale.num,ret:ret.num,receipt:receipt.num,prepaid:prepaid.num,invoice:invoice.num});
      }
      await grant(0);
      const page=await login(username);
      const phone=await mobileLogin(username);
      try {
        const bill=await open('sale',page);
        await btn(bill,'上一单').click();
        await bill.locator('.vb-num').filter({hasText:docs[0].sale}).waitFor();
        await btn(bill,'单据查询').click();
        const list=frame(page,'q_xs_out');
        const record=(f,num)=>f.locator('.el-table__row').filter({hasText:num}).first();
        async function checkPartners(i,f=list) {
          await f.locator('.filter-party').click();
          const menu=f.locator('.el-popper:visible');
          await menu.getByText(customers[i],{exact:true}).waitFor();
          assert.equal(await menu.getByText(customers[1-i],{exact:true}).count(),0);
          await page.keyboard.press('Escape');
        }
        await record(list,docs[0].sale).waitFor();
        assert.equal(await list.locator('.el-table__row').count(),1);
        await checkPartners(0);
        await phone.getByRole('button',{name:'我的待办'}).click();
        const queue=phone.locator('button.record').filter({hasText:'销售出库'});
        await queue.waitFor();
        assert.match(await queue.innerText(),/待审核 · 1$/m);
        await queue.click();
        const cards=phone.locator('.rows button.record');
        await cards.filter({hasText:docs[0].sale}).waitFor();
        assert.equal(await cards.count(),1);
        await grant(1);
        await record(list,docs[0].sale).getByRole('button',{name:'查看'}).click();
        await record(list,docs[1].sale).waitFor();
        assert.equal(errors.pop(),`/api/sale/${docs[0].sale} 404`);
        assert.equal(await list.getByRole('dialog').count(),0);
        assert.equal(await record(list,docs[0].sale).count(),0);
        await checkPartners(1);
        await cards.filter({hasText:docs[0].sale}).click();
        await phone.getByRole('alert').filter({hasText:'单据不存在'}).waitFor();
        assert.equal(await phone.getByRole('button',{name:'提交审核'}).count(),0);
        await phone.getByRole('button',{name:'返回'}).click();
        await cards.filter({hasText:docs[1].sale}).waitFor();
        assert.equal(await cards.count(),1);
        await shot(phone,'contact-sale-mobile');
        await phone.getByRole('button',{name:'返回'}).click();
        await phone.getByRole('button',{name:'工作台',exact:true}).click();
        await phone.locator('.group').getByRole('button',{name:'销售退货',exact:true}).click();
        await cards.filter({hasText:docs[1].ret}).waitFor();
        assert.equal(await cards.count(),1);
        await shot(phone,'contact-return-mobile');

        async function printAfterChange(f,key,visible) {
          const old=docs[1-visible][key], current=docs[visible][key];
          const button=f.getByRole('button',{name:'打印',exact:true});
          await record(f,old).waitFor();
          await grant(visible);
          const stale=[];
          const opened=popup=>stale.push(popup.url());
          page.on('popup',opened);
          try {
            await button.click();
            await f.getByText(/单据列表已变化/).waitFor();
            await record(f,current).waitFor();
            assert.equal(await record(f,old).count(),0);
            assert.deepEqual(stale,[]);
          } finally {
            page.off('popup',opened);
          }
          const popup=page.waitForEvent('popup');
          await button.click();
          const preview=await popup;
          await preview.getByText(current,{exact:true}).waitFor({timeout:5000});
          const text=await preview.locator('body').innerText();
          assert.ok(text.includes(customers[visible]) && !text.includes(customers[1-visible]) && !text.includes(old));
          await preview.close();
          const download=page.waitForEvent('download');
          await f.getByRole('button',{name:'导出',exact:true}).click();
          const csv=fs.readFileSync(await (await download).path(),'utf8');
          assert.ok(csv.includes(current) && !csv.includes(old));
        }
        await printAfterChange(list,'sale',0);
        await page.evaluate(()=>nav('q_xs_ret'));
        await printAfterChange(frame(page,'q_xs_ret'),'ret',1);
        await page.evaluate(()=>nav('r2_sale_out'));
        await printAfterChange(frame(page,'r2_sale_out'),'sale',0);
        await shot(page,'contact-sale-report');
        for (const [route,key] of [['q_c_rec','receipt'],['q_c_inv','invoice']]) {
          await page.evaluate(pg=>nav(pg),route);
          const f=frame(page,route);
          const view=i=>record(f,docs[i][key]).getByRole('button',{name:'查看'});
          await view(0).waitFor();
          await checkPartners(0,f);
          await grant(1);
          await view(0).click();
          await view(1).waitFor();
          assert.equal(await f.getByRole('dialog').count(),0);
          await checkPartners(1,f);
          await view(1).click();
          const dialog=f.getByRole('dialog');
          await dialog.getByText(customers[1],{exact:true}).waitFor();
          assert.ok(!(await dialog.innerText()).includes(customers[0]));
          await dialog.getByRole('button',{name:'关闭',exact:true}).last().click();
          await printAfterChange(f,key,0);
          await shot(page,'contact-'+key);
        }
        await phone.getByRole('button',{name:'返回'}).click();
        await phone.getByRole('button',{name:'我的待办'}).click();
        const pending=phone.locator('button.record').filter({hasText:'客户预收'});
        await pending.waitFor();
        assert.match(await pending.innerText(),/待审核 · 1$/m);
        await pending.click();
        await cards.filter({hasText:docs[0].prepaid}).waitFor();
        assert.equal(await cards.count(),1);
        const pre=await open('c_prepaid',page);
        const row=i=>pre.locator('#fb_body tr[data-i]').filter({hasText:docs[i].prepaid});
        await row(0).click();
        assert.ok(await btn(pre,'审核').isEnabled());
        // A previous query returns last, with exactly the same filters but a different contact.
        let release, captured, timer;
        const pause=new Promise(resolve=>release=resolve);
        const saved=new Promise((resolve,reject)=>{
          captured=resolve;
          timer=setTimeout(()=>reject(new Error('Prepayment query was not captured')),10000);
        });
        const endpoint='**/api/fundbill?*';
        await page.route(endpoint,async route=>{
          const response=await route.fetch();
          captured();
          await pause;
          await route.fulfill({response});
        },{times:1});
        try {
          await pre.locator('#fb_go').click();
          await saved;
          assert.ok(await btn(pre,'审核').isDisabled());
          await grant(1);
          await pre.locator('#fb_go').click();
          await row(1).waitFor();
          const finished=page.waitForResponse(endpoint);
          release();
          await (await finished).finished();
        } finally {
          clearTimeout(timer);
          release();
        }
        await shot(page,'contact-prepaid');
        assert.equal(await row(0).count(),0);
        assert.equal(await row(1).count(),1);
        assert.ok(await btn(pre,'审核').isDisabled() && await btn(pre,'删除').isDisabled());
        assert.deepEqual(await pre.locator('#fb_partner option').allTextContents(),['全部',customers[1]]);
        await cards.filter({hasText:docs[0].prepaid}).click();
        await phone.getByRole('alert').filter({hasText:'单据已不存在'}).waitFor();
        assert.equal(await phone.getByRole('button',{name:'确认审核'}).count(),0);
        await phone.getByRole('button',{name:'返回'}).click();
        await cards.filter({hasText:docs[1].prepaid}).waitFor();
        assert.equal(await cards.count(),1);
        await shot(phone,'contact-prepaid-mobile');
        await pre.locator('#fb_partner').selectOption(customers[1]);
        await row(1).click();
        await grant(0);
        await pre.locator('#fb_go').click();
        await pre.getByText('客户已变更，请重新查询',{exact:true}).first().waitFor();
        assert.equal(await pre.locator('#fb_body tr[data-i]').count(),0);
        assert.ok(await btn(pre,'审核').isDisabled() && await btn(pre,'删除').isDisabled());
        const exports=[];
        page.on('request',r=>{ if (r.url().includes('/api/export/fundbill')) exports.push(r.url()); });
        await btn(pre,'导出').click();
        await pre.getByText('请先重新查询',{exact:true}).first().waitFor();
        assert.deepEqual(exports,[]);
        await pre.locator('#fb_go').click();
        await row(0).waitFor();
        await btn(pre,'新增').click();
        await pre.locator('#fb_n_partner').waitFor();
        assert.deepEqual(await pre.locator('#fb_n_partner option').allTextContents(),[customers[0]]);
        assert.equal(await stock(),before);
        console.log('Verified sales, collections, invoices and prepayments, live revocation, queue, late response, CSV and print');
      } catch (e) {
        await shot(page,'contact-check-failure');
        await shot(phone,'contact-mobile-failure');
        throw e;
      } finally {
        await phone.close();
        await page.close();
      }
    }
    async function miscReply() {
      const mdate=await pc.evaluate(()=>jxcUI.today());
      for(const key of reviewedMisc){
        const path='misc/'+key, before=await stock();
        const {num,expected}=await api(path,{mdate,wid:1,reason:'核对',items:[{pid,qty:2,price:7}]});
        await pc.evaluate(pg=>nav(pg),queries[key]);
        const list=frame(pc,queries[key]), dlg=list.getByRole('dialog');
        const row=list.locator('.el-table__row').filter({hasText:num}).first();
        const item=path+'/'+num;
        await row.getByRole('button',{name:'审核',exact:true}).click();
        await pc.route(url+'/api/'+item+'/audit',r=>r.fulfill({json:{ok:1,expected}}),{times:1});
        await dlg.getByRole('button',{name:'确认审核'}).click();
        await dlg.waitFor({state:'hidden'});
        await list.locator('.el-message--error').filter({hasText:'操作结果未确认'}).waitFor();
        assert.equal((await api(item)).head.expected,expected);
        assert.equal(await stock(),before);
        await shot(pc,'unconfirmed-'+key);
        console.log('Verified unchanged version is not a desktop audit receipt',key);
      }
    }
    async function miscHistory() {
      const username='inventory-checker', mdate=await pc.evaluate(()=>jxcUI.today());
      await api('users',{username,password,realname:'库存复核员'});
      const page=await login(username);
      try{
        for(const key of reviewedMisc){
          const before=await stock(), path='misc/'+key, sign=key==='misc_in'?1:-1;
          const {num}=await api(path,{mdate,wid:1,reason:'装配车间',items:[{pid,qty:2,price:7}]});
          const detail=path+'/'+num, endpoint=url+'/api/'+detail;
          await page.evaluate(pg=>nav(pg),queries[key]);
          const list=frame(page,queries[key]), dlg=list.getByRole('dialog');
          const row=list.locator('.el-table__row').filter({hasText:num}).first();
          const view=()=>row.getByRole('button',{name:'查看',exact:true}).click();
          const close=async()=>{
            await dlg.getByRole('button',{name:'关闭',exact:true}).click();
            await dlg.waitFor({state:'hidden'});
          };
          const head=dlg.locator('.el-descriptions'), roles=head.getByText(/^(审核人|反审人)$/);
          await view();
          await dlg.getByRole('button',{name:'确认审核'}).click();
          await dlg.waitFor({state:'hidden'});
          await row.getByRole('button',{name:'反审',exact:true}).waitFor();
          assert.equal(await stock(),before+sign*2);
          await view();
          await head.getByText('审核人',{exact:true}).waitFor();
          await head.getByText('库存复核员',{exact:true}).waitFor();
          await close();
          await api(detail+'/audit',{status:'待审核'},'POST',(await api(detail)).head.expected);
          await view();
          await head.getByText('待审核',{exact:true}).waitFor();
          await shot(page,'desktop-reversed-'+key);
          assert.deepEqual(await roles.allInnerTexts(),['反审人']);
          await head.getByText('系统管理员',{exact:true}).waitFor();
          await close();
          await page.route(endpoint,async route=>{
            const data=await (await route.fetch()).json();
            delete data.logs;
            await route.fulfill({json:data});
          },{times:1});
          await view();
          await head.getByText('待审核',{exact:true}).waitFor();
          assert.equal(await roles.count(),0);
          await close();
          for(const field of ['items','logs']){
            await page.route(endpoint,async route=>{
              const data=await (await route.fetch()).json();
              data[field][0][field==='items'?'num':'billnum']=num+'1';
              await route.fulfill({json:data});
            },{times:1});
            await view();
            await list.locator('.el-message--error').filter({hasText:field==='items'?'明细不匹配':'流转记录不匹配'}).waitFor();
            assert.equal(await dlg.isVisible(),false);
          }
          assert.equal(await stock(),before);
          assert.deepEqual((await api(detail)).logs.map(r=>r.username),[username,'admin']);
          console.log('Verified desktop audit roles, absent history and mismatched items/logs',key);
        }
      }finally{await page.close();}
    }
    async function directVersion(mode, key='scrt') {
      const before=await stock(), mdate=await pc.evaluate(()=>jxcUI.today());
      const reason=key==='scrt'?'余量核实':'加工厂甲';
      const body=qty=>({mdate,wid:1,reason,keyman:'经办人甲',items:[{pid,qty,price:10,memo:'已核对 '+qty}]});
      const username='stock-operator-'+key;
      await api('users',{username,password,realname:'仓库操作员'});
      const page=await login(username);
      const waitChange=(path,method)=>page.waitForResponse(r=>r.url()===url+'/api/'+path && r.request().method()===method);
      try{
        if(mode==='adjustments'){
          for(const key of ['baoyi','baosun']){
            const sign=miscDeltas[key], route='misc/'+key;
            const {num}=await api(route,body(1)), path=route+'/'+num, read='miscq/'+num;
            await page.evaluate(pg=>nav(pg),queries[key]);
            const list=frame(page,queries[key]), del=list.locator('#mq_del'), detail=list.locator('#mq_detail');
            const row=list.locator('#mq_master tr[data-i]').filter({hasText:num});
            const [opened]=await Promise.all([waitChange(read,'GET'),row.click()]);
            const prior=(await opened.json()).head.expected;
            await detail.getByText('已核对 1',{exact:true}).waitFor();
            await api(path,body(3),'PUT',(await api(path)).head.expected);
            reverseNum=num;
            const [late]=await Promise.all([waitChange(path,'DELETE'),del.click()]);
            assert.equal(late.status(),409);
            assert.equal(late.request().headers()['x-jxc-expected'],prior);
            await detail.getByText('已核对 3',{exact:true}).waitFor();
            assert.match(errors.pop(),/单已变更/);
            assert.equal(errors.pop(),'/api/'+path+' 409');
            assert.equal(await stock(),before+sign*3);
            assert.equal(await list.locator('#list_audit,#list_unaudit').count(),0);
            for(const bad of ['line','total','subtotal','version']){
              await page.route(url+'/api/'+read,async r=>{
                const data=await (await r.fetch()).json();
                if(bad==='line')data.items[0].num='other';
                if(bad==='total')data.head.total=31;
                if(bad==='subtotal')data.items[0].total=29;
                if(bad==='version')delete data.head.expected;
                await r.fulfill({json:data});
              },{times:1});
              await Promise.all([waitChange(read,'GET'),row.click()]);
              if(bad!=='version')await detail.filter({hasText:'不匹配'}).waitFor();
              if(bad==='version')await detail.filter({hasText:'已核对 3'}).waitFor();
              assert.ok(await del.isDisabled());
            }
            const [refreshed]=await Promise.all([waitChange(read,'GET'),row.click()]);
            const current=(await refreshed.json()).head.expected;
            assert.notEqual(current,prior);
            await list.locator('#mq_del:enabled').waitFor();
            await shot(page,'rechecked-'+key);
            const [deleted]=await Promise.all([waitChange(path,'DELETE'),del.click()]);
            reverseNum='';
            assert.equal(deleted.request().headers()['x-jxc-expected'],current);
            assert.equal(deleted.status(),200);
            await row.waitFor({state:'detached'});
            assert.equal(await stock(),before);
          }
          return;
        }
        const route='misc/'+key, sign=miscDeltas[key];
        if (['edit','scope','reply'].includes(mode)) {
          const {num}=await api(route,{...body(2),partner:'独立往来单位'}), path=route+'/'+num;
          const show=async (target,qty)=>{
            await target.evaluate(pg=>nav(pg),queries[key]);
            const list=frame(target,queries[key]), dlg=list.getByRole('dialog');
            const row=list.locator('.el-table__row').filter({hasText:num}).first();
            await row.getByRole('button',{name:'查看',exact:true}).click();
            await dlg.getByText('已核对 '+qty,{exact:true}).waitFor();
            return {list,dlg,row};
          };
          if(mode==='scope'){
            await api(`users/${user.id}/perms`,{perms:{['menu:'+key]:false}},'PUT');
            const viewer=await login('maker');
            try{
              const {dlg}=await show(viewer,2);
              assert.equal(await dlg.getByRole('button',{name:/修改|删除|审核|反审/}).count(),0);
              await shot(viewer,'readonly-'+key);
            }finally{ await viewer.close(); }
            await api(`users/${user.id}/perms`,{perms:{['menu:'+queries[key]]:false}},'PUT');
            const maker=await login('maker');
            try{
              let lookups=0;
              maker.on('request',r=>{if(r.url().includes('/api/'+route+'/') && r.method()==='GET')lookups++;});
              const entry=await open(key,maker);
              await add(entry);
              await btn(entry,'保存').click();
              await state(entry,'已保存','重置');
              assert.ok(await btn(entry,'保存').isDisabled());
              assert.equal(await btn(entry,'单据查询').count(),0);
              assert.equal(lookups,0);
              assert.equal(await stock(),before+sign*3);
            }finally{ await maker.close(); }
            return;
          }
          const {list,dlg}=await show(page,2);
          const edit=dlg.getByRole('button',{name:'修改',exact:true});
          if(mode==='edit'){
            await api(path,{...body(3),partner:'独立往来单位'},'PUT',(await api(path)).head.expected);
            await edit.click();
            await state(list,'载入失败','单据查询');
            assert.match(errors.pop(),/原单已变更/);
            assert.ok(await btn(list,'保存').isDisabled());
            assert.equal(await stock(),before+sign*3);
            await btn(list,'单据查询').click();
            await show(page,3);
          }
          const current=(await api(path)).head;
          await edit.click();
          await state(list,'已保存','保存');
          const qty=list.locator('#be_items [data-field="qty"]').first();
          assert.equal(Number(await qty.inputValue()),mode==='edit'?3:2);
          assert.equal(await list.locator('#be_num').inputValue(),num);
          assert.equal(await list.locator('#be_reason').inputValue(),current.reason);
          assert.equal(await list.locator('#be_keyman').inputValue(),current.keyman);
          await qty.fill('5');
          if(mode==='reply')await page.route(url+'/api/'+path,async r=>{
            const result=await (await r.fetch()).json();
            await r.fulfill({json:{...result,expected:r.request().headers()['x-jxc-expected']}});
          },{times:1});
          const [changed]=await Promise.all([waitChange(path,'PUT'),btn(list,'保存').click()]);
          assert.equal(changed.status(),200);
          if(mode==='edit'){
            await state(list,'已保存','保存');
            assert.notEqual((await changed.json()).expected,changed.request().headers()['x-jxc-expected']);
            assert.equal(Number(await qty.inputValue()),5);
            assert.equal((await api(path)).head.partner,'独立往来单位');
            assert.equal((await api(path)).head.operator,'admin');
            await shot(page,'edited-'+key);
          }else{
            await state(list,'待核对','单据查询');
            assert.match(errors.pop(),/修改结果未确认/);
            assert.ok(await btn(list,'保存').isDisabled());
            await shot(page,'uncertain-update-'+key);
            discardDraft=true;
            await btn(list,'单据查询').click();
            const row=list.locator('.el-table__row').filter({hasText:num}).first();
            await row.getByRole('button',{name:'查看',exact:true}).click();
            await page.route(url+'/api/'+path,async r=>{
              const result=await (await r.fetch()).json();
              await r.fulfill({json:{...result,num:num+'1'}});
            },{times:1});
            reverseNum=num;
            await dlg.getByRole('button',{name:'删除单据',exact:true}).click();
            await list.locator('.el-message--error').filter({hasText:'操作结果未确认'}).waitFor();
            await row.waitFor({state:'detached'});
          }
          assert.equal(await stock(),before+(mode==='edit'?sign*5:0));
          return;
        }
        const f=await open(key,page);
        await add(f);
        await f.locator('#be_reason').fill(reason);
        if(mode==='readback' || mode==='reposted'){
          await page.route(url+'/api/'+route,async r=>{
            const response=await r.fetch(), saved=await response.json();
            const path=route+'/'+saved.num;
            await api(path,mode==='readback'?body(4):r.request().postDataJSON(),'PUT',(await api(path)).head.expected);
            await r.fulfill({response});
          },{times:1});
          await btn(f,'保存').click();
          await state(f,'原单已修改','单据查询');
          assert.ok(await btn(f,'保存').isDisabled());
          assert.equal(await stock(),before+sign*(mode==='readback'?4:1));
          await shot(page,'late-'+key+'-'+mode);
          return;
        }
        const [created]=await Promise.all([waitChange(route,'POST'),btn(f,'保存').click()]);
        const {num,expected}=await created.json(), path=route+'/'+num;
        assert.match(expected,/^[a-f0-9]{64}$/);
        const line=f.locator('#be_items [data-field="qty"]').first();
        await state(f,'已保存','保存');
        await line.fill('2');
        const [changed]=await Promise.all([waitChange(path,'PUT'),btn(f,'保存').click()]);
        assert.equal(changed.status(),200);
        assert.equal(changed.request().headers()['x-jxc-expected'],expected);
        const current=(await changed.json()).expected;
        assert.match(current,/^[a-f0-9]{64}$/);
        await state(f,'已保存','保存');
        assert.equal(await stock(),before+sign*2);
        await line.fill('5');
        const update=async qty=>api(path,body(qty),'PUT',(await api(path)).head.expected);
        await update(3);
        const [late]=await Promise.all([waitChange(path,'PUT'),btn(f,'保存').click()]);
        assert.equal(late.status(),409);
        assert.equal(late.request().headers()['x-jxc-expected'],current);
        await state(f,'原单已修改','单据查询');
        assert.match(errors.pop(),/单已变更/);
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.ok(await btn(f,'保存').isDisabled());
        await f.locator('.entry-feedback').first().waitFor({state:'detached'});
        assert.equal(await f.locator('.entry-feedback').count(),0);
        assert.equal(await line.inputValue(),'5');
        assert.equal(await stock(),before+sign*3);
        await shot(page,'stale-entry-'+key);
        await btn(f,'单据查询').click();
        const list=frame(page,queries[key]), dlg=list.getByRole('dialog');
        const row=list.locator('.el-table__row').filter({hasText:num}).first();
        const view=async qty=>{
          const [r]=await Promise.all([waitChange(path,'GET'),row.getByRole('button',{name:'查看',exact:true}).click()]);
          await dlg.getByText('已核对 '+qty,{exact:true}).waitFor();
          assert.doesNotMatch(await dlg.innerText(),/stock_applied|wid_from|plan_num|expected|[a-f0-9]{64}/);
          assert.equal(await dlg.getByRole('button',{name:/审核|反审/}).count(),0);
          return (await r.json()).head.expected;
        };
        const remove=dlg.getByRole('button',{name:'删除单据',exact:true});
        const old=await view(3);
        await update(4);
        reverseNum=num;
        const [stale]=await Promise.all([waitChange(path,'DELETE'),remove.click()]);
        assert.equal(stale.request().headers()['x-jxc-expected'],old);
        assert.equal(stale.status(),409);
        await dlg.waitFor({state:'hidden'});
        assert.equal(errors.pop(),'/api/'+path+' 409');
        assert.equal(await stock(),before+sign*4);
        const checked=await view(4);
        assert.notEqual(old,checked);
        await shot(page,'rechecked-'+key);
        const [deleted]=await Promise.all([waitChange(path,'DELETE'),remove.click()]);
        assert.equal(deleted.request().headers()['x-jxc-expected'],checked);
        assert.equal(deleted.status(),200);
        await row.waitFor({state:'detached'});
        assert.equal(await stock(),before);
      }finally{
        reverseNum='';
        await page.close();
      }
    }
    async function postedVersion() {
      for(const key of ['transfer','check']){
        const count=key==='check', label=count?'库存盘点':'库存调拨';
        const phone=await mobileLogin('maker'), before=await stock();
        try {
          const mdate=await phone.locator('header time').innerText();
          const stamp=count && (await api('check/options?wid=1')).find(row=>row.id===pid).count_version;
          const body=count?{wid:1,mdate,items:[{pid,qty:before,count_version:stamp}]}:
            {wid_from:1,wid_to:2,mdate,items:[{pid,qty:2}]};
          const {num}=await api(key,body), path='miscq/'+num;
          const urlDetail=url+'/api/'+path, pending=before-(count?0:2);
          const original=()=>api(path), review=async status=>api(path+'/audit',{status},'POST',(await original()).head.expected);
          const version=(await original()).head.expected;
          await pc.evaluate(pg=>nav(pg),queries[key]);
          const list=frame(pc,queries[key]), row=list.locator('#mq_master tr[data-i]').filter({hasText:num});
          const remove=list.locator('#mq_del'), detail=list.locator('#mq_detail');
          await row.click();
          await list.locator('#list_audit:enabled').waitFor();
          if(count)assert.equal(await detail.innerText(),'无差异明细');
          await phone.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          await phone.locator('.rows .record').filter({hasText:num}).tap();
          await phone.locator('.actionbar').getByText('确认审核').tap();
          const dialog=phone.getByRole('dialog');
          await dialog.waitFor();
          await review('已审核');
          await review('待审核');
          assert.equal(await stock(),pending);
          reverseNum=num;
          const [late]=await Promise.all([pc.waitForResponse(r=>r.url()===urlDetail && r.request().method()==='DELETE'),
            remove.click()]);
          reverseNum='';
          assert.equal(late.request().headers()['x-jxc-expected'],version);
          assert.equal(late.status(),409);
          await list.locator('#mq_dethead').filter({hasText:'反审人'}).waitFor();
          assert.match(errors.pop(),/单已变更/);
          assert.equal(errors.pop(),'/api/'+path+' 409');
          const endpoint=url+'/api/mobile/document/'+key+'/'+num+'/audit';
          const [stale]=await Promise.all([phone.waitForResponse(endpoint),dialog.getByRole('button',{name:'确认',exact:true}).tap()]);
          assert.equal(stale.status(),409);
          assert.notEqual(stale.request().headers()['x-jxc-expected'],version);
          await phone.getByRole('alert').filter({hasText:'单已变更'}).waitFor();
          assert.equal((await original()).logs.length,2);
          await shot(phone,'stale-'+key);
          const current=(await original()).head.expected;
          await pc.route(urlDetail+'/audit',r=>r.fulfill({json:{ok:1,num,audit:'已审核',expected:current}}),{times:1});
          const [bad]=await Promise.all([pc.waitForResponse(urlDetail+'/audit'),btn(list,'审核').click()]);
          assert.equal(bad.request().headers()['x-jxc-expected'],current);
          await list.locator('#list_audit:enabled').waitFor();
          assert.match(errors.pop(),/审核结果未确认/);
          assert.equal((await original()).head.audit,'待审核');
          await shot(pc,'rechecked-'+key);
          await pc.route(urlDetail,async r=>{
            const doc=await (await r.fetch()).json();
            doc.items=count?null:[];
            await r.fulfill({json:doc});
          },{times:1});
          await row.click();
          await detail.filter({hasText:'不匹配'}).waitFor();
          assert.equal(await list.locator('#list_audit:enabled,#list_unaudit:enabled,#mq_del:enabled').count(),0);
          await row.click();
          await list.locator('#mq_del:enabled').waitFor();
          reverseNum=num;
          const [deleted]=await Promise.all([pc.waitForResponse(r=>r.url()===urlDetail && r.request().method()==='DELETE'),
            remove.click()]);
          reverseNum='';
          assert.equal(deleted.request().headers()['x-jxc-expected'],current);
          assert.equal(deleted.status(),200);
          await row.waitFor({state:'detached'});
          assert.equal(await stock(),before);
          console.log('Verified stale cross-client confirmations, malformed response, checked deletion',key);
        }finally{
          reverseNum='';
          await phone.close();
        }
      }
    }
    async function miscVersion() {
      const username='inventory-reviewer';
      await api('users',{username,password,realname:'库存复核员'});
      for (const key of ['misc_in','misc_out']) {
        const inbound=key==='misc_in', label=inbound?'其它入库':'其它出库', sign=inbound?1:-1;
        const page=await login('admin'), phone=await mobileLogin(username), before=await stock();
        try {
          const mdate=await phone.locator('header time').innerText();
          const body=qty=>({wid:1,mdate,keyman:'经手人',reason:'装配车间',items:[{pid,qty,price:10,memo:'实收发 '+qty}]});
          const created=await api('misc/'+key,body(2));
          const num=created.num, path='misc/'+key+'/'+num, mobile='mobile/document/'+key+'/'+num;
          const get=()=>api(path), changed=async qty=>api(path,body(qty),'PUT',(await get()).head.expected);
          const review=async status=>api('miscq/'+num+'/audit',{status},'POST',(await get()).head.expected);
          await page.evaluate(pg=>nav(pg),queries[key]);
          const list=frame(page,queries[key]), dlg=list.getByRole('dialog');
          const row=list.locator('.el-table__row').filter({hasText:num}).first();
          const rowAction=name=>row.getByRole('button',{name,exact:true});
          const action=name=>phone.locator('.actionbar').getByRole('button',{name,exact:true});
          const confirm=phone.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
          await rowAction('审核').click();
          await dlg.getByText('实收发 2').first().waitFor();
          assert.doesNotMatch(await dlg.innerText(),/expected|[a-f0-9]{64}|stock_applied|wid_from|plan_num/);
          await shot(page,'inventory-confirm-'+key);
          await phone.locator('.group').getByRole('button',{name:label,exact:true}).click();
          await phone.locator('button.record').filter({hasText:num}).click();
          await action('确认审核').click();
          await confirm.waitFor();
          await changed(4);
          const [desk]=await Promise.all([page.waitForResponse(url+'/api/'+path+'/audit'),
            dlg.getByRole('button',{name:'确认审核'}).click()]);
          assert.equal(desk.status(),409);
          assert.equal(desk.request().headers()['x-jxc-expected'],created.expected);
          await dlg.waitFor({state:'hidden'});
          assert.equal(errors.pop(),'/api/'+path+'/audit 409');
          const [late]=await Promise.all([phone.waitForResponse(url+'/api/'+mobile+'/audit'),confirm.click()]);
          assert.equal(late.status(),409);
          assert.match(late.request().headers()['x-jxc-expected'],/^[a-f0-9]{64}$/);
          await phone.getByRole('alert').filter({hasText:'出入库单已变更'}).waitFor();
          await phone.getByText('实收发 4').waitFor();
          await phone.getByText(inbound?'来源单位':'发往单位',{exact:true}).waitFor();
          assert.equal(await phone.getByText('装配车间',{exact:true}).count(),1);
          assert.equal(await phone.getByText('供应商',{exact:true}).count(),0);
          assert.equal(await stock(),before);
          await shot(phone,'inventory-stale-'+key);
          await action('确认审核').click();
          await confirm.click();
          await phone.locator('.status').filter({hasText:'已审核'}).first().waitFor();
          assert.equal(await stock(),before+4*sign);
          await rowAction('查看').click();
          await dlg.getByText('审核记录').waitFor();
          await review('待审核');
          await review('已审核');
          await dlg.getByRole('button',{name:'确认反审'}).click();
          await dlg.waitFor({state:'hidden'});
          assert.equal(errors.pop(),'/api/'+path+'/audit 409');
          assert.equal(await stock(),before+4*sign);
          await rowAction('反审').click();
          await dlg.getByRole('button',{name:'确认反审'}).click();
          await rowAction('修改').waitFor();
          assert.equal(await stock(),before);
          await rowAction('修改').click();
          await state(list,'待审核','保存');
          const qty=list.locator('#be_items [data-field="qty"]').first();
          assert.equal(await qty.inputValue(),'4');
          await qty.fill('6');
          await changed(7);
          await btn(list,'保存').click();
          await state(list,'原单已修改','单据查询');
          assert.match(errors.pop(),/出入库单已变更/);
          assert.equal(errors.pop(),'/api/'+path+' 409');
          assert.equal(await qty.inputValue(),'6');
          assert.ok(await btn(list,'保存').isDisabled());
          assert.equal((await get()).items[0].qty,7);
          await shot(page,'inventory-draft-'+key);
          discardDraft=true;
          await btn(list,'单据查询').click();
          await rowAction('删除').click();
          await dlg.getByText('实收发 7').first().waitFor();
          reverseNum=num;
          await changed(8);
          await dlg.getByRole('button',{name:'删除单据'}).click();
          await dlg.waitFor({state:'hidden'});
          assert.equal(errors.pop(),'/api/'+path+' 409');
          assert.equal((await get()).items[0].qty,8);
          await rowAction('删除').click();
          await dlg.getByText('实收发 8').first().waitFor();
          await dlg.getByRole('button',{name:'删除单据'}).click();
          await row.waitFor({state:'hidden'});
          assert.equal(await stock(),before);
        } finally {
          reverseNum='';
          discardDraft=null;
          await phone.close();
          await page.close();
        }
      }
      console.log('Verified inventory changes, stale reviews, drafts, review cycles and deletion on desktop and mobile');
    }
    async function productionPrintScope() {
      const username='production-report-reader';
      await api('users',{username,password,realname:'生产报表员'});
      const departments=[];
      for (const name of ['报表甲组','报表乙组']) {
        await api('departments',{name});
        departments.push((await api('departments')).find(d=>d.name===name));
      }
      const grant=async (index,allowed=true)=>{
        const user=(await api('users')).find(r=>r.username===username);
        const rule={scope:'department',department:departments[index].id,create:false};
        const perms={production:{prod_out:rule,prod_in:rule},export:allowed};
        await api(`users/${user.id}/perms`,{perms},'PUT',user.expected);
      };
      await grant(0);
      const page=await login(username);
      const stale=[];
      try {
        const mdate=await page.evaluate(()=>jxcUI.today());
        for (const type of ['out','in']) {
          const numbers=[];
          for (const group of departments) {
            const doc=await api(`production/${type}_batch`,{wid:1,mdate,dept:String(group.id),receiver:'领料员',
              items:[{pid,qty:2,price:10}]});
            numbers.push(doc.num);
          }
          for (const key of ['q_prod_'+type,'r2_production_'+type]) {
            await grant(0);
            await page.evaluate(pg=>nav(pg),key);
            const f=frame(page,key);
            const row=i=>f.locator('.el-table__row').filter({hasText:numbers[i]}).first();
            await row(0).waitFor();
            assert.equal(await row(1).count(),0);
            const print=f.getByRole('button',{name:'打印',exact:true});
            await grant(1);
            const changed=Promise.race([
              page.waitForEvent('popup'),
              f.getByText(/单据列表已变化/).first().waitFor().then(()=>null)
            ]);
            await print.click();
            const unexpected=await changed;
            if (unexpected) {
              await unexpected.getByText(numbers[0],{exact:true}).waitFor();
              stale.push(key);
              await unexpected.close();
              continue;
            }
            await row(1).waitFor();
            assert.equal(await row(0).count(),0);
            await shot(page,'print-updated-'+key);
            const [popup]=await Promise.all([page.waitForEvent('popup'),print.click()]);
            await popup.getByText(numbers[1],{exact:true}).waitFor();
            assert.ok(!(await popup.locator('body').innerText()).includes(numbers[0]));
            await popup.close();
            const csv=f.getByRole('button',{name:'导出',exact:true});
            const [download]=await Promise.all([page.waitForEvent('download'),csv.click()]);
            const text=fs.readFileSync(await download.path(),'utf8');
            assert.ok(text.includes(numbers[1]) && !text.includes(numbers[0]));
            await grant(1,false);
            const path=key.startsWith('q_')?'/api/productions':'/api/report2/production_'+type;
            const denied=page.waitForResponse(r=>new URL(r.url()).pathname===path && r.url().includes('csv_export=1'));
            const files=[];
            const capture=d=>files.push(d.suggestedFilename());
            page.on('download',capture);
            await csv.click();
            assert.equal((await denied).status(),403);
            await f.getByText(/没有导出权限/).first().waitFor();
            assert.equal(errors.pop(),path+' 403');
            await row(1).waitFor({state:'detached'});
            page.off('download',capture);
            assert.deepEqual(files,[]);
          }
        }
        assert.deepEqual(stale,[],'Print opened with a document from the previous department: '+stale.join(', '));
        console.log('Verified production lists and reports recheck department before print and export');
      } finally {
        await page.close();
      }
    }
    async function productionResume(mode) {
      const username='phone-production';
      await api('users',{username,password,realname:'生产值班员'});
      for (const key of ['prod_out','prod_in']) {
        const issue=key==='prod_out', label=issue?'生产领料':'生产入库', sign=issue?-1:1;
        const before=await stock(), writes=[], lists=[];
        const rule={scope:'all',create:true,audit:true,reverse:true,edit:'scope',delete:'scope'};
        const grant=async (changes={},extra={})=>{
          const user=(await api('users')).find(r=>r.username===username);
          await api(`users/${user.id}/perms`,{perms:{production:{[key]:{...rule,...changes}},...extra}},'PUT',user.expected);
        };
        await grant();
        const body=qty=>({mdate:'2025-12-16',wid:1,dept:issue?String(dept.id):dept.name,keyman:'经办人',
          receiver:issue?'领用员'+qty:'',memo:'复核数量 '+qty,items:[{pid,qty,price:10}]});
        const {num}=await api(`production/${issue?'out':'in'}_batch`,body(1));
        const path='production/'+num, mobile=`${url}/api/mobile/document/${key}/${num}`;
        const review=async status=>api(path+'/audit',{status},'POST',(await api(path)).head.expected);
        const page=await mobileLogin(username);
        const trigger=()=>page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
        const button=name=>page.getByRole('button',{name,exact:true});
        const row=page.locator('button.record').filter({hasText:num});
        const modal=page.getByRole('dialog'), alert=page.getByRole('alert');
        const action=name=>page.locator('.actionbar').getByRole('button',{name,exact:true});
        const resume=async()=>{
          await trigger();
          assert.equal(await modal.count(),0,'Previous confirmation still open: '+key);
        };
        try {
          await page.setViewportSize({width:320,height:740});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).waitFor();
          page.on('request',r=>{
            if (r.method()!=='GET') writes.push([r.method(),r.headers()['x-jxc-expected']]);
            if (r.url().startsWith(url+'/api/productions?')) lists.push(new URL(r.url()).searchParams);
          });
          await page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          await row.waitFor();
          if (['--production-drafts','--production-edit-resume','--production-save-resume','--production-draft-result','--production-edit-result'].includes(mode)) {
            const edit=mode.startsWith('--production-edit-');
            const draft=page.locator('form.document'), item=draft.locator('article.item');
            const save=button('确认保存'), choices=url+'/api/mobile/options/'+key;
            const qty=item.locator('input').first(), price=item.locator('input').last();
            const note=draft.locator('textarea'), selects=draft.locator('.doc-fields select');
            const check=async()=>{
              await draft.waitFor();
              assert.equal(await qty.inputValue(),'7.25');
              if (!issue) assert.equal(await price.inputValue(),'8.5');
              assert.equal(await note.inputValue(),'手机草稿');
              assert.equal(await selects.nth(0).inputValue(),'1');
              assert.equal(await selects.nth(2).inputValue(),issue?String(dept.id):dept.name);
              if (issue) assert.equal(await selects.nth(3).inputValue(),edit?'领用员1':'装配一组');
              assert.equal(await item.getAttribute('aria-current'),'true');
              assert.ok(await save.isEnabled());
            };
            const blocked=async pattern=>{
              await resume();
              await alert.filter({hasText:pattern}).first().waitFor();
              assert.equal(await draft.count(),0);
              assert.equal(await save.count(),0);
            };
            const restore=async()=>{
              await grant({create:!edit});
              await button('重试').tap();
              await check();
            };
            if (edit) {
              await grant({create:false});
              await row.tap();
              await action('修改').tap();
            } else {
              await button('新建').tap();
              await selects.nth(0).selectOption('1');
              await selects.nth(2).selectOption({label:dept.name});
              if (issue) await selects.nth(3).selectOption({label:'装配一组'});
              await button('添加商品').tap();
              await modal.locator('.choices button').filter({hasText:'RM-001'}).tap();
              assert.match(await item.innerText(),/库存 100/);
            }
            await qty.fill('7.25');
            if (!issue) await price.fill('8.5');
            await note.fill('手机草稿');
            await check();
            await save.tap();
            await modal.waitFor();
            if (mode.endsWith('-result')) {
              const target=edit?mobile:url+`/api/production/${issue?'out':'in'}_batch`;
              let release, committed;
              const hold=new Promise(resolve=>release=resolve), sent=new Promise(resolve=>committed=resolve);
              await page.route(target,async route=>{
                const response=await route.fetch();
                assert.equal(response.status(),200);
                const data=await response.json();
                committed(data.num);
                await hold;
                if (issue && !edit) await route.fulfill({json:{...data,num:'SCR20270101001'}});
                else await route.abort('connectionreset');
              },{times:1});
              try {
                await button('确认').tap();
                const created=await sent;
                await resume();
                await resume();
                assert.equal(await draft.count(),0);
                release();
                if (edit) {
                  assert.equal(created,num);
                  await alert.filter({hasText:/结果未知.*原单已变更/}).waitFor();
                  await button('重试').tap();
                  await alert.filter({hasText:/结果未知.*原单已变更/}).waitFor();
                  assert.equal(await draft.count(),0);
                  assert.match(writes[0][1],/^[a-f0-9]{64}$/);
                } else if (issue) {
                  await page.locator('main [role=alert],main .panel .status').first().waitFor();
                  assert.equal(await draft.count(),1,'Mismatched receipt discarded the draft');
                  await alert.filter({hasText:'结果未知'}).waitFor();
                  assert.ok(await save.isDisabled());
                } else {
                  await page.locator('main .panel b').filter({hasText:created}).first().waitFor();
                  assert.equal(await draft.count(),0);
                }
                await shot(page,'production-committed-'+key);
                const saved=await api('production/'+created);
                assert.equal(saved.items[0].qty,7.25);
                assert.equal(saved.head.audit,'待审核');
                if (!issue) assert.equal(saved.items[0].price,8.5);
                assert.deepEqual(writes.map(w=>w[0]),[edit?'PUT':'POST']);
              } finally { release(); }
            } else if (mode==='--production-save-resume') {
              const target=url+`/api/production/${issue?'out':'in'}_batch`;
              let release;
              const hold=new Promise(resolve=>release=resolve);
              await page.route(target,async route=>{
                await hold;
                await route.fulfill(issue?
                  {status:409,headers:{'X-JXC-Duplicate':'guard'},json:{detail:'可能重复领料'}}:
                  {status:422,json:{detail:'请核对入库信息'}});
              },{times:1});
              try {
                await Promise.all([page.waitForRequest(target),button('确认').tap()]);
                await resume();
                assert.equal(await draft.count(),0);
                release();
                await check();
                assert.equal(await modal.count(),0);
                assert.match(await page.locator('header .form-note').innerText(),issue?/重复领料/:/入库信息/);
              } finally { release(); }
              if (issue) {
                await page.route(target,r=>r.fulfill({status:409,headers:{'X-JXC-Duplicate':'guard'},
                  json:{detail:'已有相同单据'}}),{times:1});
                await save.tap();
                await button('确认').tap();
                await button('仍要新建').waitFor();
                await resume();
                await check();
              }
              await page.route(target,r=>r.abort('connectionreset'),{times:1});
              await save.tap();
              await button('确认').tap();
              await alert.filter({hasText:'结果未知'}).waitFor();
              await grant({create:false});
              await blocked(/结果未知.*权限/);
              await grant();
              await button('重试').tap();
              await alert.filter({hasText:'结果未知'}).waitFor();
              await resume();
              await alert.filter({hasText:'结果未知'}).waitFor();
              assert.equal(await qty.isEditable(),false);
              assert.equal(await draft.locator('button:enabled,select:enabled').count(),0);
              assert.equal(await writes.length,issue?3:2);
              await shot(page,'production-locked-'+key);
            } else {
              await grant({create:false,edit:edit?'none':'scope'});
              await blocked(/权限|不可修改/);
              await shot(page,'production-denied-'+key);
              await restore();
              await button('添加商品').tap();
              await modal.locator('.choices button').first().waitFor();
              await page.route(choices,r=>r.abort('connectionreset'),{times:1});
              await blocked(/连接失败/);
              await restore();
              await shot(page,'production-restored-'+key);
              await page.route(url+'/api/mobile/workspace',async route=>{
                const data=await (await route.fetch()).json();
                await route.fulfill({json:{...data,username:'different-operator'}});
              },{times:1});
              await blocked(/账号已变化/);
              await restore();
              if (edit) {
                await save.tap();
                await modal.waitFor();
                if (issue) await api(path,body(3),'PUT',(await api(path)).head.expected);
                else await review('已审核');
                await blocked(/原单已变更|不可修改/);
                await shot(page,'production-stale-edit-'+key);
                if (!issue) await review('待审核');
                await button('重试').tap();
                await alert.filter({hasText:/原单已变更|不可修改/}).waitFor();
                assert.equal(await draft.count(),0);
                assert.equal((await api(path)).items[0].qty,issue?3:1);
              } else {
                await api('departments',{name:'新部门'+key});
                const other=(await api('departments')).find(d=>d.name==='新部门'+key);
                await grant({scope:'department',department:other.id});
                await blocked(/部门/);
                await restore();
                if (issue) {
                  await page.route(choices,async route=>{
                    const data=await (await route.fetch()).json();
                    await route.fulfill({json:{...data,staff:[]}});
                  },{times:1});
                  await blocked(/领料人/);
                  await restore();
                  await selects.nth(2).selectOption({label:other.name});
                  const manual=draft.getByPlaceholder('请输入姓名');
                  await manual.fill('手填领料人');
                  await resume();
                  assert.equal(await manual.inputValue(),'手填领料人');
                  await selects.nth(2).selectOption({label:dept.name});
                  await selects.nth(3).selectOption({label:'装配一组'});
                }
                await api('warehouses/1',{name:'总仓库',stop:1},'PUT');
                await blocked(/仓库/);
                await api('warehouses/1',{name:'总仓库',stop:0},'PUT');
                await restore();
                await grant({}, {'menu:stock':false});
                await resume();
                await check();
                assert.doesNotMatch(await item.innerText(),/库存/);
                await shot(page,'production-no-stock-'+key);
              }
              assert.deepEqual(writes,[]);
            }
            assert.equal(await stock(),before);
            continue;
          }
          if (mode==='--production-identity') {
            await row.tap();
            await action('确认审核').waitFor();
            const invalid=[
              data=>({...data,head:{...data.head,ptype:issue?'生产入库':'生产领料'}}),
              data=>({...data,items:[...data.items,{...data.items[0],num:num+'0'}]}),
              data=>({...data,items:[null]}),
            ];
            const respond=change=>page.route(mobile,async route=>{
              const original=await (await route.fetch()).json();
              assert.equal(original.head.ptype,label);
              assert.equal(original.items[0].num,undefined);
              await route.fulfill({json:change(original)});
            },{times:1});
            for (const change of invalid) {
              await respond(change);
              await trigger();
              await page.locator('main .panel,main [role=alert]').first().waitFor();
              assert.equal(await page.locator('.actionbar').count(),0,'Unexpected actions for mismatched '+label);
              assert.equal(await page.locator('main .panel').count(),0);
              assert.match(await alert.innerText(),/原单.*不匹配/);
            }
            await shot(page,'production-mismatch-'+key);
            await respond(data=>{delete data.head.ptype;return data;});
            await button('重试').tap();
            await action('确认审核').waitFor();
            await respond(invalid[0]);
            await action('修改').tap();
            await alert.filter({hasText:'原单明细不匹配'}).waitFor();
            assert.equal(await page.locator('form.document').count(),0);
            await button('重试').tap();
            await button('确认保存').waitFor();
            assert.deepEqual(writes,[]);
            assert.equal(await stock(),before);
            await api(path,undefined,'DELETE',(await api(path)).head.expected);
            continue;
          } else if (mode==='--production-lists') {
            const search=page.getByLabel('搜索',{exact:true}), state=page.getByLabel('状态',{exact:true});
            await row.tap();
            await action('确认审核').waitFor();
            await button('返回').tap();
            await row.waitFor();
            await page.locator('.filters summary').tap();
            await page.getByLabel('开始日期').fill('2026-01-01');
            await button('筛选').tap();
            await page.getByText('暂无记录').waitFor();
            await search.fill(num.toLowerCase());
            await row.waitFor();
            await grant({create:false});
            await trigger();
            await button('新建').waitFor({state:'hidden'});
            await row.waitFor();
            assert.equal(await row.getAttribute('aria-current'),'true');
            assert.equal(await search.inputValue(),num.toLowerCase());
            assert.equal(lists.at(-1).get('num'),num);
            assert.ok(!lists.at(-1).has('d1'));
            await row.tap();
            await action('确认审核').waitFor();
            await button('返回').tap();
            await row.waitFor();
            await search.fill('');
            await page.getByText('暂无记录').waitFor();
            assert.equal(await page.getByLabel('开始日期').inputValue(),'2026-01-01');
            await state.selectOption('待审核');
            await row.waitFor();
            await review('已审核');
            await trigger();
            await page.getByText('暂无记录').waitFor();
            assert.equal(await state.inputValue(),'待审核');
            assert.equal(lists.at(-1).get('awaiting'),'1');
            await review('待审核');
            await trigger();
            await row.waitFor();
            await shot(page,'production-list-'+key);
            const n=lists.length;
            await grant({}, {['menu:'+queries[key]]:false});
            await trigger();
            await alert.filter({hasText:'权限'}).waitFor();
            assert.equal(lists.length,n);
            assert.equal(await row.count()+await button('新建').count(),0);
            await grant();
            await button('重试').tap();
            await row.waitFor();
            await button('新建').waitFor();
            assert.equal(await state.inputValue(),'待审核');
            await button('返回').tap();
            await button('待办').tap();
            await page.locator('.panel').filter({hasText:'待我审核'}).locator('button').filter({hasText:label}).tap();
            await row.waitFor();
            await grant({audit:false});
            await trigger();
            await page.getByText('暂无记录').waitFor();
            assert.equal(lists.at(-1).get('pending'),'1');
            assert.deepEqual(writes,[]);
            const owner=await mobileLogin();
            try {
              await owner.getByRole('button',{name:'我的待办'}).tap();
              await owner.locator('.panel').filter({hasText:'我制单的待审单据'}).locator('button').filter({hasText:label}).tap();
              const mine=owner.locator('button.record').filter({hasText:num});
              await mine.waitFor();
              await review('已审核');
              await owner.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
              await owner.getByText('暂无记录').waitFor();
              assert.equal(await mine.count(),0);
              await review('待审核');
              await owner.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
              await mine.waitFor();
              await owner.getByText('我制单的待审单据 · 不限日期').waitFor();
              await shot(owner,'production-mine-'+key);
            } finally {await owner.close();}
          } else if (mode==='--production-handoff') {
            const peer=await mobileLogin(), peerWrites=[];
            const peerAction=name=>peer.locator('.actionbar').getByRole('button',{name,exact:true});
            const confirm=peer.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
            // Hold the first read after it has captured the old document, not before it reaches the server.
            const delayRead=async (prior,change,latest)=>{
              let release;
              const hold=new Promise(resolve=>release=resolve);
              const read=page.waitForRequest(mobile);
              const captured=new Promise((resolve,reject)=>{
                page.route(mobile,async route=>{
                  try {
                    const response=await route.fetch();
                    resolve((await response.json()).head.audit);
                    await hold;
                    await route.fulfill({response});
                  } catch (error) {reject(error);}
                },{times:1}).then(trigger).catch(reject);
              });
              try {
                const first=await read;
                assert.equal(await captured,prior);
                await change();
                await trigger();
                await latest.waitFor();
                release();
                await (await first.response()).finished();
                await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
                assert.ok(await latest.isVisible(),'Old production read replaced a newer response');
              } finally {release();}
            };
            try {
              await row.tap();
              await action('确认审核').waitFor();
              await peer.locator('.group').getByRole('button',{name:label,exact:true}).tap();
              await peer.locator('button.record').filter({hasText:num}).tap();
              peer.on('request',r=>{if (r.method()!=='GET') peerWrites.push(r.method());});
              await peerAction('确认审核').tap();
              await delayRead('待审核',async()=>{
                await confirm.tap();
                await peerAction('反审核').waitFor();
                assert.equal(await stock(),before+sign);
              },action('反审核'));
              await shot(page,'production-peer-'+key);
              await peerAction('反审核').tap();
              await delayRead('已审核',async()=>{
                await confirm.tap();
                await peerAction('确认审核').waitFor();
                await grant({scope:'self'});
              },alert.filter({hasText:'无权查看'}));
              assert.equal(await page.locator('main .panel,.actionbar').count(),0);
              assert.deepEqual(peerWrites,['POST','POST']);
              assert.deepEqual(writes,[]);
            } finally {await peer.close();}
          } else if (mode==='--production-resume') {
            await row.tap();
            await action('确认审核').tap();
            await modal.waitFor();
            await api(path,body(3),'PUT',(await api(path)).head.expected);
            await resume();
            await page.getByText('复核数量 3').first().waitFor();
            assert.equal(await stock(),before);
            await shot(page,'production-quantity-'+key);
            await action('删除单据').tap();
            await modal.waitFor();
            await review('已审核');
            await resume();
            await action('反审核').tap();
            await modal.waitFor();
            assert.equal(await stock(),before+sign*3);
            await review('待审核');
            await resume();
            await action('确认审核').tap();
            await modal.waitFor();
            await grant({audit:false,edit:'none',delete:'none'});
            await resume();
            await page.getByText('复核数量 3').first().waitFor();
            assert.equal(await page.locator('.actionbar').count()+await alert.count(),0);
            await grant({scope:'self'});
            await trigger();
            await alert.filter({hasText:'无权查看'}).waitFor();
            assert.equal(await page.locator('main .panel').count(),0);
            await shot(page,'production-scope-'+key);
            await grant();
            await button('重试').tap();
            await action('删除单据').tap();
            await modal.waitFor();
            await page.route(url+'/api/mobile/workspace',async route=>{
              const data=await (await route.fetch()).json();
              await route.fulfill({json:{...data,username:'other-user'}});
            },{times:1});
            await resume();
            await alert.filter({hasText:'账号已变化'}).waitFor();
            assert.equal(await page.locator('main .panel').count(),0);
            await button('重试').tap();
            await action('修改').tap();
            const qty=page.locator('.doc-items article input').first();
            await qty.fill('7');
            await trigger();
            assert.equal(await qty.inputValue(),'7');
            assert.equal((await api(path)).items[0].qty,3);
            assert.deepEqual(writes,[]);
          } else {
            await row.tap();
            await action('确认审核').tap();
            await modal.waitFor();
            await page.route(mobile+'/audit',async route=>{
              assert.equal((await route.fetch()).status(),200);
              await route.abort('connectionreset');
            },{times:1});
            await modal.getByRole('button',{name:'确认',exact:true}).tap();
            await alert.filter({hasText:'结果未知'}).waitFor();
            assert.equal(await stock(),before+sign);
            await trigger();
            await page.locator('main .panel .status').filter({hasText:'已审核'}).waitFor();
            assert.equal(await alert.count(),1,'Unconfirmed review was unlocked on resume');
            assert.equal(await page.locator('.actionbar button:enabled').count(),0);
            await button('刷新').tap();
            await alert.filter({hasText:'结果未知'}).waitFor();
            assert.equal(await page.locator('.actionbar button:enabled').count(),0);
            await shot(page,'production-unknown-'+key);
            await button('返回').tap();
            await row.tap();
            await action('反审核').tap();
            await modal.waitFor();
            let release,received;
            const hold=new Promise(resolve=>release=resolve), sent=new Promise(resolve=>received=resolve);
            await page.route(mobile+'/audit',async route=>{
              const response=await route.fetch();
              received(response.status());
              await hold;
              await route.fulfill({response});
            },{times:1});
            try {
              await modal.getByRole('button',{name:'确认',exact:true}).tap();
              assert.equal(await sent,200);
              await trigger();
              assert.equal(await modal.locator('button:enabled').count(),0);
            } finally {release();}
            await action('确认审核').waitFor();
            assert.deepEqual(writes.map(w=>w[0]),['POST','POST']);
            assert.ok(writes.every(([,expected])=>/^[a-f0-9]{64}$/.test(expected)));
            assert.notEqual(writes[0][1],writes[1][1]);
          }
          assert.equal(await stock(),before);
          const result=await api(path);
          const cycle=['审核','反审'];
          assert.deepEqual(result.logs.filter(r=>cycle.includes(r.action)).map(r=>r.action),
            mode==='--production-lists'?[...cycle,...cycle]:cycle);
          if (mode==='--production-uncertain') {
            await action('删除单据').tap();
            await page.route(mobile,async route=>{
              assert.equal(route.request().method(),'DELETE');
              assert.equal((await route.fetch()).status(),200);
              await route.abort('connectionreset');
            },{times:1});
            await modal.getByRole('button',{name:'确认删除'}).tap();
            await button('重试').waitFor();
            assert.match(await alert.innerText(),/结果未知/);
            await trigger();
            await button('重试').waitFor();
            assert.match(await alert.innerText(),/结果未知/);
            assert.equal(await page.locator('.actionbar').count(),0);
            assert.deepEqual(writes.map(w=>w[0]),['POST','POST','DELETE']);
            assert.equal(await stock(),before);
            await shot(page,'production-delete-unknown-'+key);
            await button('返回').tap();
            await page.getByText('暂无记录').waitFor();
          } else await api(path,undefined,'DELETE',result.head.expected);
        } finally {await page.close();}
      }
      console.log('Verified mobile production',mode);
    }
    async function productionVersion() {
      const username='production-reviewer';
      await api('users',{username,password,realname:'生产复核员'});
      const reviewer=(await api('users')).find(r=>r.username===username);
      const rule={scope:'all',audit:true,reverse:true,edit:'scope',delete:'scope'};
      await api(`users/${reviewer.id}/perms`,{perms:{production:{prod_out:rule,prod_in:rule}}},'PUT');
      for (const key of ['prod_out','prod_in']) {
        const issue=key==='prod_out', label=issue?'生产领料':'生产入库', sign=issue?-1:1;
        const page=await login('admin'), phone=await mobileLogin(username);
        const before=await stock(), writes=[];
        try {
          const mdate=await phone.locator('header time').innerText();
          const body=qty=>({mdate,wid:1,dept:issue?String(dept.id):dept.name,keyman:'经办人',receiver:issue?'原领料人':'',
            memo:'复核数量 '+qty,items:[{pid,qty,price:10}]});
          const created=await api(`production/${issue?'out':'in'}_batch`,body(1));
          const num=created.num, path='production/'+num, mobile='mobile/document/'+key+'/'+num;
          const changed=async qty=>api(path,body(qty),'PUT',(await api(path)).head.expected);
          const review=async status=>api(path+'/audit',{status},'POST',(await api(path)).head.expected);
          for (const p of [page,phone]) p.on('request',r=>{
            if (r.url().includes('/'+num) && r.method()!=='GET') writes.push([r.method(),r.headers()['x-jxc-expected']]);
          });
          await page.evaluate(pg=>nav(pg),'q_'+key);
          const list=frame(page,'q_'+key), dlg=list.getByRole('dialog');
          const row=list.locator('.el-table__row').filter({hasText:num}).first();
          const rowAction=name=>row.getByRole('button',{name,exact:true});
          const action=name=>phone.locator('.actionbar').getByRole('button',{name,exact:true});
          const confirm=phone.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
          await rowAction('审核').click();
          await dlg.getByText('复核数量 1').first().waitFor();
          assert.doesNotMatch(await dlg.innerText(),/expected|[a-f0-9]{64}/);
          assert.deepEqual(writes,[]);
          await shot(page,'production-confirm-'+key);
          await phone.locator('.group').getByRole('button',{name:label,exact:true}).click();
          await phone.locator('button.record').filter({hasText:num}).click();
          await action('确认审核').click();
          await confirm.waitFor();
          await changed(3);
          await dlg.getByRole('button',{name:'确认审核'}).click();
          await dlg.waitFor({state:'hidden'});
          assert.equal(errors.pop(),'/api/'+path+'/audit 409');
          assert.deepEqual(writes,[['POST',created.expected]]);
          const [late]=await Promise.all([phone.waitForResponse(url+'/api/'+mobile+'/audit'),confirm.click()]);
          assert.equal(late.status(),409);
          await phone.getByRole('alert').filter({hasText:'生产单已变更'}).waitFor();
          await phone.getByText('复核数量 3').first().waitFor();
          assert.notEqual(writes[1][1],created.expected);
          assert.match(writes[1][1],/^[a-f0-9]{64}$/);
          assert.equal(await stock(),before);
          await shot(phone,'production-stale-'+key);
          await action('确认审核').click();
          await confirm.click();
          await action('反审核').waitFor();
          assert.equal(await stock(),before+sign*3);
          await action('反审核').click();
          await confirm.waitFor();
          await review('待审核');
          await review('已审核');
          const [reverse]=await Promise.all([phone.waitForResponse(url+'/api/'+mobile+'/audit'),confirm.click()]);
          assert.equal(reverse.status(),409);
          await phone.getByRole('alert').filter({hasText:'生产单已变更'}).waitFor();
          assert.equal(await stock(),before+sign*3);
          await action('反审核').click();
          await confirm.click();
          await action('修改').waitFor();
          assert.equal(await stock(),before);
          await action('修改').click();
          const qty=phone.locator('.doc-items article input').first();
          await qty.fill('4');
          if (issue) assert.equal(await phone.getByLabel('领料人',{exact:true}).inputValue(),'原领料人');
          await phone.getByRole('button',{name:'确认保存'}).click();
          await confirm.waitFor();
          await rowAction('删除').click();
          await dlg.getByText('复核数量 3').first().waitFor();
          const seen=await api(path);
          await changed(5);
          reverseNum=num;
          await dlg.getByRole('button',{name:'删除单据'}).click();
          await dlg.waitFor({state:'hidden'});
          reverseNum='';
          assert.equal(errors.pop(),'/api/'+path+' 409');
          assert.deepEqual(writes.at(-1),['DELETE',seen.head.expected]);
          const [edit]=await Promise.all([phone.waitForResponse(url+'/api/'+mobile),confirm.click()]);
          assert.equal(edit.status(),409);
          await phone.getByRole('alert').filter({hasText:'单据已被修改'}).waitFor();
          assert.equal(await qty.inputValue(),'4');
          assert.ok(await phone.getByRole('button',{name:'确认保存'}).isDisabled());
          assert.equal((await api(path)).items[0].qty,5);
          await rowAction('修改').click();
          await state(list,'待审核','保存');
          assert.equal(await list.locator('#be_keyman').inputValue(),'经办人');
          if (issue) assert.equal(await list.locator('#po2_receiver').inputValue(),'原领料人');
          const deskQty=list.locator('#be_items [data-field="qty"]').first();
          assert.equal(await deskQty.inputValue(),'5');
          await deskQty.fill('6');
          const old=await api(path);
          await changed(7);
          await btn(list,'保存').click();
          await list.locator('.entry-state').filter({hasText:'原单已修改'}).waitFor();
          assert.deepEqual(writes.at(-1),['PUT',old.head.expected]);
          assert.match(errors.pop(),/生产单已变更/);
          assert.equal(errors.pop(),'/api/'+path+' 409');
          assert.equal(await deskQty.inputValue(),'6');
          for (const name of ['审核','反审','保存','打印']) assert.ok(await btn(list,name).isDisabled());
          assert.equal((await api(path)).items[0].qty,7);
          assert.equal(await stock(),before);
          await shot(page,'production-draft-'+key);
          discardDraft=true;
          await btn(list,'单据查询').click();
          await rowAction('修改').click();
          await state(list,'待审核','保存');
          assert.equal(discardDraft,null);
          assert.equal(await deskQty.inputValue(),'7');
          await deskQty.fill('8');
          // Another save commits between our successful write and the toolbar's readback.
          await page.route(url+'/api/'+path, async route=>{
            assert.equal(route.request().method(),'PUT');
            const response=await route.fetch();
            assert.equal(response.status(),200);
            await changed(9);
            await route.fulfill({response});
          },{times:1});
          await btn(list,'保存').click();
          await state(list,'原单已修改','单据查询');
          assert.equal(await deskQty.inputValue(),'8');
          assert.equal((await api(path)).items[0].qty,9);
          assert.ok(await btn(list,'审核').isDisabled());
          await btn(list,'单据查询').click();
          await rowAction('修改').click();
          await state(list,'待审核','审核');
          assert.equal(await deskQty.inputValue(),'9');
          await page.route(url+'/api/'+path+'/audit',async route=>{
            assert.equal((await route.fetch()).status(),200);
            await route.abort('connectionreset');
          },{times:1});
          await btn(list,'审核').click();
          await state(list,'待核对','单据查询');
          assert.match(errors.pop(),/审核状态未确认/);
          for (const name of ['审核','反审','保存','打印']) assert.ok(await btn(list,name).isDisabled());
          assert.equal(await stock(),before+sign*9);
          await review('待审核');
          assert.equal(await stock(),before);
          await api(path,undefined,'DELETE',(await api(path)).head.expected);
        } finally {
          reverseNum='';
          await phone.close();
          await page.close();
        }
      }
      console.log('Verified production review cycles, deletion and competing edits on desktop and mobile');
    }
    async function tradeTerms() {
      const actual=[], expected=[];
      const page=await login('admin',{timezoneId:'Asia/Shanghai'});
      try {
        for (const key of ['sale','purchase']) {
          const sale=key==='sale', f=await open(key,page);
          const before=await stock();
          for (const [paytype,pay_date] of [['银行转账',''],['支票','2021-05-20']]) {
            const body={mdate:'2021-05-12',wid:1,[sale?'customer':'supplier']:sale?'试用客户':'试用供应商',
              paid:3,pay_account:'备用金账户',paytype,pay_date,items:[{pid,qty:1,price:10}]};
            const num=(await api(key,body)).num, path=key+'/'+num;
            await f.locator('.vb-wrap').evaluate((_,num)=>window.__BILL_VM.loadBill(num),num);
            await state(f,'待审核','保存');
            const shown=await f.locator('.vb-head .el-form-item').filter({hasText:sale?'收款日期':'付款日期'}).locator('input').inputValue();
            await f.locator('.vb-head .el-form-item').filter({hasText:'备注'}).locator('input').fill('核对完成');
            const [response]=await Promise.all([
              page.waitForResponse(r=>r.url()===url+'/api/'+path && r.request().method()==='PUT'),
              btn(f,'保存').click()
            ]);
            assert.equal(response.status(),200);
            await state(f,'待审核','保存');
            const doc=await api(path);
            const bills=(await api('bank/bills?btype='+encodeURIComponent(sale?'随单收款':'随单付款'))).filter(r=>r.num===num);
            assert.equal(bills.length,1);
            assert.equal(doc.head.memo,'核对完成');
            assert.equal(bills[0].memo,doc.head.memo);
            assert.equal(bills[0].amount,3);
            actual.push([key,shown,doc.head.pay_date,doc.head.paytype,bills[0].way]);
            expected.push([key,pay_date,pay_date,paytype,paytype]);
            let remove=doc.changes.delete;
            if (!pay_date) {
              await shot(page,'terms-'+key);
              const account=f.locator('.vb-head .el-form-item').filter({hasText:sale?'收款账户':'付款账户'}).locator('.el-select');
              await account.hover();
              await account.locator('.el-select__clear').click();
              clearAccount='cancel';
              await btn(f,'保存').click();
              assert.equal(clearAccount,null);
              assert.deepEqual((await api(path)).head,doc.head);
              clearAccount='accept';
              const [cleared]=await Promise.all([
                page.waitForResponse(r=>r.url()===url+'/api/'+path && r.request().method()==='PUT'),
                btn(f,'保存').click()
              ]);
              assert.equal(clearAccount,null);
              assert.equal(cleared.request().postDataJSON().pay_account,'');
              assert.equal(cleared.status(),200);
              await state(f,'待审核','保存');
              const pending=await api(path);
              assert.equal(pending.head.pay_account,'');
              assert.equal(pending.head.paid,3);
              assert.equal((await api('bankflow')).some(r=>r.num===num),false);
              remove=pending.changes.delete;
            }
            await api(path,null,'DELETE',remove);
            assert.equal(await stock(),before);
          }
        }
        assert.deepEqual(actual,expected);
        console.log('Verified settlement dates, payment methods and matching bank entries on trade edits');
        const baseline=await stock();
        const part={pid,qty:1};
        const lot='B-'+randomBytes(4).toString('hex');
        const purchase='purchase/'+(await api('purchase',{mdate:'2021-05-12',wid:1,supplier:'试用供应商',
          items:[{...part,price:10,batchno:lot}]})).num;
        const num=(await api('sale',{mdate:'2021-05-12',wid:1,customer:'试用客户',
          items:[{...part,price:15,batchno:lot,discont:80,memo:'指定批次'}]})).num;
        const path='sale/'+num, initial=await api(path), endpoint=url+'/api/'+path;
        assert.equal(initial.head.total,12);
        assert.equal(initial.batch_moves[0].batchno,lot);
        const sales=await open('sale',page);
        await sales.locator('.vb-wrap').evaluate((_,num)=>window.__BILL_VM.loadBill(num),num);
        await state(sales,'待审核','保存');
        await sales.locator('.vb-head .el-form-item').filter({hasText:'备注'}).locator('input').fill('只改表头');
        // Emulate an older integration dropping optional fields on a header-only edit.
        let submitted;
        const partial=async route=>{
          if (route.request().method()!=='PUT') return route.continue();
          const payload=route.request().postDataJSON();
          submitted=payload.items[0];
          payload.items=[{...part,price:15}];
          return route.continue({postData:JSON.stringify(payload)});
        };
        await page.route(endpoint,partial);
        const [saved]=await Promise.all([
          page.waitForResponse(r=>r.url()===endpoint && r.request().method()==='PUT'),
          btn(sales,'保存').click()
        ]);
        await page.unroute(endpoint,partial);
        assert.equal(saved.status(),200);
        assert.deepEqual([submitted.batchno,submitted.discont,submitted.memo],[lot,80,'指定批次']);
        await state(sales,'待审核','保存');
        const edited=await api(path);
        assert.equal(edited.head.memo,'只改表头');
        assert.equal(edited.head.total,12);
        assert.deepEqual(edited.items,initial.items);
        assert.deepEqual(edited.batch_moves,initial.batch_moves);
        await shot(page,'terms-omitted-lines');
        await api(path,null,'DELETE',edited.changes.delete);
        await api(purchase,null,'DELETE',(await api(purchase)).changes.delete);
        assert.equal(await stock(),baseline);
        console.log('Verified original lot, 80% of 15 and line memo after partial submission');
      } finally {
        await page.close();
      }
    }
    async function tradeEdit() {
      for (const key of ['sale','purchase']) {
        const sale=key==='sale', sign=sale?-1:1, label=sale?'销售出库':'采购入库';
        const queryKey=sale?'q_xs_out':'q_cg_in';
        const page=await login('admin',{timezoneId:'Asia/Shanghai'}), phone=await mobileLogin();
        try {
          const before=await stock();
          await page.clock.setFixedTime(new Date('2021-05-21T05:00:00Z'));
          const body=qty=>({mdate:'2021-05-12',wid:1,[sale?'customer':'supplier']:sale?'试用客户':'试用供应商',
            items:[{pid,qty,price:10}]});
          const num=(await api(key,body(1))).num, path=key+'/'+num, target=url+'/api/'+path;
          const initial=await api(path), writes=[], deletes=[];
          page.on('request',r=>{
            if (r.url()===target && r.method()==='PUT') writes.push(r.headers()['x-jxc-expected']);
          });
          const mobileTarget=url+'/api/mobile/document/'+path;
          phone.on('request',r=>{
            if (r.url()===mobileTarget && r.method()==='DELETE') deletes.push(r.headers()['x-jxc-expected']);
          });
          const f=await open(key,page);
          await f.locator('.vb-wrap').evaluate((_,num)=>window.__BILL_VM.loadBill(num),num);
          await state(f,'待审核','保存');
          const qty=f.locator('.vb-table [aria-label="数量"]').first();
          const alert=f.locator('.el-alert');
          const retry=f.getByRole('button',{name:'重新读取'});
          await qty.fill('2');
          await phone.locator('.group').getByRole('button',{name:label,exact:true}).click();
          await phone.locator('button.record').filter({hasText:num}).click();
          const remove=phone.getByRole('button',{name:'删除单据',exact:true});
          const accept=phone.getByRole('dialog').getByRole('button',{name:'确认删除'});
          await remove.click();
          await accept.waitFor();
          await api(path,{...body(3),memo:'另一位操作员已核对'},'PUT',initial.changes.edit);
          const updated=await api(path);
          await btn(f,'保存').click();
          await alert.filter({hasText:'保留草稿'}).waitFor();
          assert.equal(errors.pop(),'/api/'+path+' 409');
          assert.equal(await qty.inputValue(),'2');
          assert.deepEqual(writes,[initial.changes.edit]);
          for (const name of ['保存','打印','审核']) assert.ok(await btn(f,name).isDisabled());
          await shot(page,'edit-conflict-'+key);
          const [response]=await Promise.all([phone.waitForResponse(mobileTarget),accept.click()]);
          assert.equal(response.status(),409);
          await phone.getByRole('alert').filter({hasText:'单据已变更'}).waitFor();
          await phone.getByText('另一位操作员已核对').waitFor();
          assert.equal(await phone.locator('.toast').count(),0);
          assert.deepEqual(deletes,[initial.changes.delete]);
          assert.deepEqual(await api(path),updated);
          assert.equal(await stock(),before+sign*3);
          await shot(phone,'delete-conflict-'+key);
          discardDraft=false;
          await retry.click();
          assert.equal(discardDraft,null);
          assert.equal(await qty.inputValue(),'2');
          discardDraft=true;
          await retry.click();
          await state(f,'待审核','保存');
          assert.equal(await qty.inputValue(),'3');
          await qty.fill('4');
          await page.route(target,async route=>{
            assert.equal(route.request().method(),'PUT');
            assert.equal((await route.fetch()).status(),200);
            await route.abort('connectionreset');
          },{times:1});
          await btn(f,'保存').click();
          await alert.filter({hasText:'修改结果未确认'}).waitFor();
          assert.equal(await qty.inputValue(),'4');
          assert.ok(await btn(f,'保存').isDisabled());
          await shot(page,'edit-lost-'+key);
          discardDraft=true;
          await retry.click();
          await state(f,'待审核','保存');
          assert.equal(await qty.inputValue(),'4');
          assert.deepEqual(writes,[initial.changes.edit,updated.changes.edit]);
          const current=await api(path);
          assert.equal(current.head.total,40);
          assert.equal(await stock(),before+4*sign);
          if (sale) {
            await remove.click();
            await accept.click();
            await phone.getByRole('alert').filter({hasText:'单据已变更'}).waitFor();
            await phone.locator('.panel .balance').filter({hasText:'40'}).waitFor();
            await remove.click();
            await phone.route(mobileTarget,async route=>{
              assert.equal((await route.fetch()).status(),200);
              await route.abort('connectionreset');
            },{times:1});
            await accept.click();
            await phone.locator('.panel [role=alert]').filter({hasText:'提交结果未知'}).waitFor();
            assert.equal(await phone.getByText(/本次操作未执行/).count(),0);
            assert.equal(await phone.getByText(/提交结果未知/).count(),1);
            assert.ok(await phone.getByRole('button',{name:'登记发票'}).isDisabled());
            assert.ok(await remove.isDisabled());
            assert.deepEqual(deletes,[initial.changes.delete,updated.changes.delete,current.changes.delete]);
            await shot(phone,'delete-lost-'+key);
          } else {
            await btn(f,'单据查询').click();
            const query=frame(page,queryKey);
            const view=query.locator('.el-table__row').filter({hasText:num}).first().getByRole('button',{name:'查看'});
            await view.click();
            const del=query.getByRole('dialog').getByRole('button',{name:'删除单据'});
            await del.waitFor();
            await shot(page,'delete-detail-'+key);
            await api(path,body(5),'PUT',current.changes.edit);
            reverseNum=num;
            const drop=()=>Promise.all([page.waitForResponse(r=>r.url()===target && r.request().method()==='DELETE'),del.click()]);
            const [blocked]=await drop();
            assert.equal(blocked.status(),409);
            assert.equal(errors.pop(),'/api/'+path+' 409');
            assert.equal(blocked.request().headers()['x-jxc-expected'],current.changes.delete);
            await del.waitFor({state:'hidden'});
            const latest=await api(path);
            assert.equal(latest.head.total,50);
            await view.click();
            const [ok]=await drop();
            assert.equal(ok.status(),200);
            assert.equal(ok.request().headers()['x-jxc-expected'],latest.changes.delete);
            await view.waitFor({state:'hidden'});
          }
          assert.equal(await stock(),before);
          assert.equal((await api(key)).some(row=>row.num===num),false);
          console.log('Verified stale edits, original draft, lost reply and explicit delete',key);
        } catch(e) {
          await shot(page,'edit-failure-'+key);
          await shot(phone,'delete-failure-'+key);
          console.error(errors);
          throw e;
        } finally {
          discardDraft=null; reverseNum='';
          await Promise.all([page.close(),phone.close()]);
        }
      }
    }
    async function approvalConflict() {
      const page=await login('admin',{timezoneId:'Asia/Shanghai'});
      await api('users',{username:'other-entry',password,realname:'另一位录入员'});
      const phone=await mobileLogin(), colleague=await mobileLogin('other-entry');
      const mobileAction=name=>phone.locator('.actionbar').getByRole('button',{name,exact:true});
      const mobileConfirm=phone.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
      const show=async (p,num)=>{
        await p.locator('.group').getByRole('button',{name:'销售出库',exact:true}).click();
        await p.locator('button.record').filter({hasText:num}).click();
        await p.locator('.panel b').filter({hasText:num}).first().waitFor();
      };
      const flow='approval_flow/'+encodeURIComponent('销售单');
      const previous=await api(flow);
      try {
        await page.clock.setFixedTime(new Date('2022-02-20T05:00:00Z'));
        await api(flow,{levels:[{level:1,approver:'admin'}]});
        const mdate='2022-02-09';
        const num=(await api('sale',{mdate,customer:'试用客户',wid:1,items:[{pid,qty:1,price:12}]})).num;
        const path='sale/'+num, audit=path+'/audit', target=url+'/api/'+audit;
        const initial=await api(path), before=await stock(), written=[];
        for (const p of [page,phone]) p.on('request',r=>{
          if (r.url()===target && r.method()==='POST') written.push(r.postDataJSON());
        });
        await show(phone,num);
        await mobileAction('提交审核').click();
        await mobileConfirm.click();
        await mobileAction('撤回审批').waitFor();
        assert.deepEqual(written,[initial.review]);
        const first=await api(path);
        await show(colleague,num);
        await colleague.getByText('审批中',{exact:true}).waitFor();
        assert.equal(await colleague.getByRole('button',{name:'撤回审批'}).count(),0);
        await shot(colleague,'recall-other');
        const f=await open('sale',page);
        await f.locator('.vb-wrap').evaluate((_,num)=>window.__BILL_VM.loadBill(num),num);
        await state(f,'审批中','撤回审批');
        await mobileAction('撤回审批').click();
        await phone.getByText(/当前审批步骤将失效/).waitFor();
        await shot(phone,'recall-confirm');
        const step=(await api('approvals/pending')).find(s=>s.billnum===num);
        const approve=await api('approve/'+num,step);
        assert.equal(approve.audit,'已审核');
        const approved=await api(path);
        const [late]=await Promise.all([phone.waitForResponse(target),mobileConfirm.click()]);
        assert.equal(late.status(),409);
        await phone.locator('.panel .status').filter({hasText:'已审核'}).first().waitFor();
        await phone.getByRole('alert').filter({hasText:'审批流程已变更'}).waitFor();
        assert.equal(await phone.locator('.toast').count(),0);
        assert.equal(await mobileAction('撤回审批').count(),0);
        assert.deepEqual(written,[initial.review,first.review]);
        assert.deepEqual(await api(path),approved);
        await shot(phone,'recall-conflict');
        await btn(f,'撤回审批').click();
        await state(f,'已审核','反审');
        await f.locator('.el-alert').filter({hasText:'审批流程已变更'}).waitFor();
        assert.equal(errors.pop(),'/api/'+audit+' 409');
        assert.deepEqual(written.at(-1),first.review);
        assert.deepEqual(await api(path),approved);
        await shot(page,'recall-refresh');
        // The reversal commits, but both its reply and the next read are lost.
        await page.route(target,async route=>{
          assert.equal((await route.fetch()).status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await page.route(url+'/api/'+path,route=>route.abort('connectionreset'),{times:1});
        await btn(f,'反审').click();
        const retry=f.getByRole('button',{name:'重新读取'});
        await retry.waitFor();
        await f.locator('.entry-state').filter({hasText:'待核对'}).waitFor();
        assert.equal(await f.getByText(/Failed to fetch/).count(),0);
        for (const name of ['反审','审核','保存','打印']) assert.ok(await btn(f,name).isDisabled());
        assert.deepEqual(written.at(-1),approved.review);
        await shot(page,'recall-lost-reply');
        await retry.click();
        await state(f,'待审核','审核');
        assert.equal(written.length,4);
        await btn(f,'审核').click();
        await state(f,'审批中','撤回审批');
        const round=await api(path);
        assert.notEqual(round.review.expected,first.review.expected);
        await btn(f,'撤回审批').click();
        await state(f,'待审核','审核');
        const current=await api(path);
        assert.deepEqual(written.at(-1),round.review);
        assert.equal(written.length,6);
        assert.deepEqual(current.logs.map(log=>log.action),['提交审批','审批通过 L1','反审','提交审批','撤回审批']);
        await btn(f,'单据查询').click();
        const query=frame(page,'q_xs_out');
        await query.locator('.el-table__row').filter({hasText:num}).first().getByRole('button',{name:'查看'}).click();
        const dialog=query.getByRole('dialog');
        await dialog.getByText('撤回审批',{exact:true}).waitFor();
        await dialog.getByText('反审',{exact:true}).waitFor();
        assert.doesNotMatch(await dialog.innerText(),/expected|review|[a-f0-9]{64}/);
        await dialog.getByText('撤回审批',{exact:true}).scrollIntoViewIfNeeded();
        await shot(page,'recall-history');
        assert.equal(await stock(),before);
        console.log('Verified mobile and desktop stale recalls, explicit reversal, lost reply and single-round history');
      } catch(e) {
        await shot(page,'recall-failure');
        await shot(phone,'recall-phone-failure');
        console.error(errors);
        throw e;
      } finally {
        await api(flow,{levels:previous});
        await Promise.all([phone.close(),colleague.close(),page.close()]);
      }
    }
    async function closedQueue() {
      const period='2023-04', mdate=period+'-10', items=[{pid,qty:1,price:12}];
      const page=await login('admin',{timezoneId:'Asia/Shanghai'});
      const phone=await mobileLogin();
      const center=frame(page,'bizcenter'), pending=center.locator('#pane-pending');
      const change=async path=>api(path+'/'+period,{expected:(await api('periods/'+period)).expected});
      const rows=(f,num)=>f.locator('.el-table__row').filter({hasText:num});
      const tab=name=>center.getByRole('tab',{name,exact:true});
      const cards=phone.locator('.rows button.record');
      const back=()=>phone.getByRole('button',{name:'返回',exact:true}).click();
      const tasks=()=>phone.getByRole('button',{name:/^我的待办/}).click();
      const pendingURL=url+'/api/approvals/pending';
      let release;
      const delayed=new Promise(resolve=>release=resolve);
      try {
        await page.clock.setFixedTime(new Date('2023-04-20T05:00:00Z'));
        const issue=(await api('production/out_batch',{wid:1,dept:String(dept.id),receiver:'四月领料',mdate,items})).num;
        const misc=(await api('misc/misc_in',{mdate,wid:1,items})).num;
        const returned=(await api('sale_return',{mdate,wid:1,partner:'试用客户',items})).num;
        const transfer=(await api('transfer',{mdate,wid_from:1,wid_to:2,items})).num;
        const income=day=>api('income_expense',{ietype:'收入',account:'备用金账户',amount:1.25,mdate:day});
        const closed=(await income(mdate)).num, openNum=(await income('2023-05-10')).num;
        await api('approval_flow/'+encodeURIComponent('销售单'),{levels:[{level:1,approver:'admin'}]});
        const sale=(await api('sale',{mdate,customer:'试用客户',wid:1,items})).num;
        await api('sale/'+sale+'/audit',(await api('sale/'+sale)).review);
        const before=await stock();
        await page.evaluate(()=>nav('bizcenter'));
        await rows(pending,sale).first().waitFor();
        const step=(await api('approvals/pending')).find(r=>r.billnum===sale);
        await page.route(pendingURL,async route=>{
          const response=await route.fetch();
          await delayed;
          await route.fulfill({response});
        },{times:1});
        const refresh=center.getByRole('button',{name:'刷新',exact:true});
        await Promise.all([page.waitForRequest(pendingURL),refresh.click()]);
        await tab('月结凭证').click();
        await center.locator('#pane-gl').getByText('未结账',{exact:true}).waitFor();
        await change('month_close');
        await Promise.all([page.waitForResponse(pendingURL),tab('审批待办').click()]);
        await pending.getByText(/当前待审批/).waitFor();
        const late=page.waitForResponse(pendingURL);
        release();
        await (await late).finished();
        await pending.evaluate(el=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))));
        assert.equal(await rows(pending,sale).count(),0);
        await page.route(pendingURL,route=>route.abort('connectionreset'),{times:1});
        await refresh.click();
        await pending.getByText(/审批待办查询失败/).waitFor();
        assert.equal(await pending.getByText(/当前待审批/).count(),0);
        const bill=await open('sale',page);
        await btn(bill,'上一单').click();
        await bill.locator('.vb-num').filter({hasText:sale}).waitFor();
        await bill.getByText('审批中 · 已结账').waitFor();
        for (const label of ['审核','撤回审批','保存']) assert.ok(await btn(bill,label).isDisabled());
        assert.ok(await btn(bill,'打印').isEnabled());
        await shot(page,'closed-bill');
        let resumeWarehouse;
        const held=new Promise(resolve=>resumeWarehouse=resolve);
        const lookup=url+'/api/warehouses';
        await page.route(lookup,async route=>{ await held; await route.continue(); },{times:1});
        try {
          await Promise.all([page.waitForRequest(lookup),btn(bill,'重置').click()]);
          await bill.getByText('待保存').waitFor();
          assert.ok(await btn(bill,'保存').isDisabled());
          assert.equal(await bill.locator('.vb-wrap').evaluate(()=>window.__BILL_VM.h.wid),null);
        } finally { resumeWarehouse(); }
        await state(bill,'待保存','保存');
        assert.equal(await bill.locator('.vb-wrap').evaluate(()=>window.__BILL_VM.h.wid),1);
        for (const [key,num] of [['q_qt_in',misc],['q_xs_ret',returned],['q_prod_out',issue]]) {
          await page.evaluate(pg=>nav(pg),key);
          const f=frame(page,key), row=rows(f,num).first();
          await row.getByText('已结账').waitFor();
          if (key==='q_xs_ret') await row.getByText('已退货').waitFor();
          assert.equal(await row.getByRole('button').count(),1);
          await row.getByRole('button',{name:'查看'}).click();
          const detail=f.getByRole('dialog');
          await detail.getByText('已结账 · 原单只读').waitFor();
          assert.doesNotMatch(await detail.innerText(),/period_closed/);
          await detail.getByRole('button',{name:'关闭',exact:true}).last().click();
          if (key==='q_prod_out') {
            await f.getByText(/我制单的待审单据/).click();
            await row.getByText('已结账').waitFor();
            await shot(page,'closed-mine');
            await Promise.all([page.waitForResponse(r=>r.url().includes('/api/productions?') && r.url().includes('pending=1')),
              f.getByText(/待我审核/).click()]);
            await row.waitFor({state:'hidden'});
          }
        }
        const transfers=await open('r2_diaobo',page);
        const selected=transfers.locator('#mq_master tr[data-i]').filter({hasText:transfer});
        await selected.getByText(/待审核 · 已结账/).click();
        await transfers.locator('#mq_dethead').filter({hasText:'已结账'}).waitFor();
        for (const label of ['删除','审核','反审']) assert.ok(await btn(transfers,label).isDisabled());
        const funds=await open('income',page);
        const record=funds.locator('tr[data-i]').filter({hasText:closed});
        await record.getByText(/待审核 · 已结账/).click();
        for (const label of ['删除','审核','反审']) assert.ok(await btn(funds,label).isDisabled());
        await tasks();
        const mine=phone.locator('.panel').filter({hasText:'我制单的待审单据'});
        await mine.getByRole('button',{name:/生产领料/}).click();
        const own=cards.filter({hasText:issue});
        await own.getByText('已结账').waitFor();
        await shot(phone,'closed-mobile-mine');
        await own.click();
        await phone.getByText('已结账 · 原单只读').waitFor();
        assert.equal(await phone.locator('.actionbar button').count(),0);
        await shot(phone,'closed-mobile-detail');
        await back();
        await own.waitFor();
        await back();
        const incomeQueue=phone.locator('button.record').filter({hasText:'收入单'});
        await incomeQueue.waitFor();
        assert.equal(await cards.filter({hasText:sale}).count(),0);
        await Promise.all([phone.waitForRequest(r=>r.url().includes('income_expense?') && r.url().includes('pending=1')),
          incomeQueue.click()]);
        await cards.filter({hasText:openNum}).waitFor();
        assert.equal(await cards.filter({hasText:closed}).count(),0);
        assert.equal(await phone.getByLabel('状态').count(),0);
        await change('period_reopen');
        await back();
        await cards.filter({hasText:sale}).waitFor();
        await incomeQueue.click();
        await cards.filter({hasText:closed}).click();
        await phone.getByRole('button',{name:'确认审核'}).waitFor();
        assert.equal(await phone.getByText('已结账 · 原单只读').count(),0);
        await page.evaluate(()=>nav('q_prod_out'));
        const review=frame(page,'q_prod_out');
        await review.getByRole('button',{name:'查询(Q)'}).click();
        await rows(review,issue).first().getByRole('button',{name:'审核',exact:true}).waitFor();
        await page.evaluate(()=>nav('bizcenter'));
        await tab('月结凭证').click();
        await tab('审批待办').click();
        const approve=rows(pending,sale).first().getByRole('button',{name:'审批通过'});
        await approve.waitFor();
        const [request]=await Promise.all([page.waitForRequest(url+'/api/approve/'+sale),approve.click()]);
        assert.equal(request.postDataJSON().id,step.id);
        await approve.waitFor({state:'hidden'});
        await pending.getByText(/当前待审批/).waitFor();
        assert.equal((await api('sale/'+sale)).head.audit,'已审核');
        assert.equal(await stock(),before);
        console.log('Verified closed history, paused reviews, stale responses and same-step reopening across desktop and mobile');
      } catch(e) {
        await shot(page,'closed-queue-failure');
        await shot(phone,'closed-mobile-failure');
        throw e;
      } finally {
        release();
        await phone.close();
        await page.close();
      }
    }
    async function periodEditor() {
      const page = await login('admin',{timezoneId:'Asia/Shanghai'});
      const period = '2024-11', later = '2024-12', review = 'periods/'+period;
      const close = 'month_close/'+period, reopen = 'period_reopen/'+period;
      const pathFor = name=>url+'/api/'+name;
      const income = amount=>api('income_expense',{mdate:period+'-20',account:'备用金账户',ietype:'收入',amount,category:'利息'});
      const center = frame(page,'bizcenter'), pane = center.locator('#pane-gl');
      const button = text=>pane.getByRole('button',{name:text,exact:true});
      const confirm = text=>center.locator('.el-message-box').getByRole('button',{name:text,exact:true});
      const periodInput = pane.locator('.el-date-editor input');
      const writes = [];
      page.on('request',req=>{
        if ([pathFor(close),pathFor(reopen)].includes(req.url()) && req.method()==='POST') {
          writes.push({path:req.url(), body:req.postDataJSON()});
        }
      });
      let release;
      const pause = new Promise(resolve=>release=resolve);
      try {
        await income(12.34);
        await page.clock.setFixedTime(new Date('2024-11-30T16:15:00Z'));
        await page.evaluate(()=>nav('bizcenter'));
        const lateURL = pathFor('periods/'+later);
        await page.route(lateURL,async route=>{
          const response = await route.fetch();
          await pause;
          await route.fulfill({response});
        },{times:1});
        await Promise.all([page.waitForRequest(lateURL),center.getByRole('tab',{name:'月结凭证'}).click()]);
        assert.equal(await periodInput.inputValue(),later);
        assert.ok(await button('期末结账').isDisabled() && await button('反结账').isDisabled());
        await periodInput.click();
        await center.locator('.el-month-table:visible td').nth(10).click();
        await pane.getByText('未结账',{exact:true}).waitFor();
        const received = page.waitForResponse(lateURL);
        release();
        await (await received).finished();
        await periodInput.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))));
        assert.equal(await periodInput.inputValue(),period);
        assert.ok(await button('期末结账').isEnabled() && await button('反结账').isDisabled());
        await button('期末结账').click();
        await center.locator('.el-message-box').getByText(/2024-11 .*生成凭证/).waitFor();
        await confirm('取消').click();
        assert.deepEqual(writes,[]);
        const first = await api(review);
        await page.route(pathFor(close),async route=>{
          const response = await route.fetch();
          assert.equal(response.status(),200);
          await route.abort('connectionreset');
        },{times:1});
        await button('期末结账').click();
        await confirm('确认期末结账').click();
        await center.getByText(/未收到有效回执/).waitFor();
        await pane.getByText('已结账',{exact:true}).waitFor();
        assert.deepEqual(writes,[{path:pathFor(close),body:{expected:first.expected}}]);
        assert.ok(await button('期末结账').isDisabled() && await button('反结账').isEnabled());
        const old = await api(review);
        assert.equal(old.ledger.total_debit,12.34);
        await pane.getByText(/凭证 1 张/).waitFor();
        await button('反结账').click();
        await center.locator('.el-message-box').getByText(/2024-11 .*撤销本期 1 张凭证/).waitFor();
        await shot(page,'period-confirm');
        await api(reopen,{expected:old.expected});
        await income(4);
        await api(close,{expected:(await api(review)).expected});
        const newer = await api(review);
        const [blocked] = await Promise.all([page.waitForResponse(pathFor(reopen)),confirm('确认反结账').click()]);
        assert.equal(blocked.status(),409);
        assert.equal(errors.pop(),'/api/'+reopen+' 409');
        assert.deepEqual(writes[1],{path:pathFor(reopen),body:{expected:old.expected}});
        await pane.getByText(/凭证 2 张/).waitFor();
        assert.deepEqual(await api(review),newer);
        await pane.getByText(/借 16.34 .*贷 16.34/).waitFor();
        await pane.getByText(/期间、账套或操作员已变更/).waitFor();
        await shot(page,'period-refreshed');
        await page.setViewportSize({width:1024,height:768});
        await shot(page,'period-compact');
        assert.ok(await pane.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await page.setViewportSize({width:1440,height:860});
        await button('反结账').click();
        await center.locator('.el-message-box').getByText(/2024-11 .*撤销本期 2 张凭证/).waitFor();
        await confirm('确认反结账').click();
        await pane.getByText('未结账',{exact:true}).waitFor();
        assert.equal(writes.length,3);
        assert.deepEqual(writes[2],{path:pathFor(reopen),body:{expected:newer.expected}});
        assert.deepEqual((await api(review)).vouchers,[]);
        await page.route(pathFor(review),route=>route.abort('connectionreset'),{times:1});
        await button('查询').click();
        await pane.getByText(/月结查询失败/).waitFor();
        assert.ok(await button('期末结账').isDisabled() && await button('反结账').isDisabled());
        await center.getByRole('button',{name:'刷新',exact:true}).click();
        await pane.getByText('未结账',{exact:true}).waitFor();
        for (let i=0; i<3; i++) {
          await Promise.all([page.waitForResponse(pathFor(review)),button('查询').click()]);
          await pane.getByText('未结账',{exact:true}).waitFor();
          assert.equal(await pane.locator('.el-tag').count(),1);
          assert.ok(await button('期末结账').isEnabled() && await button('反结账').isDisabled());
        }
        console.log('Verified local month, stale responses, cancellation, lost receipt, guarded reopening and query failure');
      } catch(e) {
        await shot(page,'period-failure');
        throw e;
      } finally {
        release();
        await page.close();
      }
    }
    async function flowEditor() {
      const pathFor = kind=>'approval_flow/'+encodeURIComponent(kind);
      const purchase = [{level:1,approver:'maker'}];
      await api(pathFor('销售单'),{levels:[{level:1,approver:'admin'}]});
      await api(pathFor('采购单'),{levels:purchase});
      await pc.evaluate(()=>nav('bizcenter'));
      const center = frame(pc,'bizcenter');
      await center.getByRole('tab',{name:'审批流程配置'}).click();
      const pane = center.locator('#pane-flow');
      const save = pane.getByRole('button',{name:'保存流程'});
      const editor = pane.locator('input[placeholder="留空=任意管理员"]');
      await center.getByRole('button',{name:'刷新',exact:true}).click();
      await editor.waitFor();
      assert.equal(await editor.inputValue(),'admin');
      let release;
      const pause = new Promise(resolve=>release=resolve);
      const saleURL = '**/api/'+pathFor('销售单');
      await pc.route(saleURL,async route=>{await pause; await route.continue();},{times:1});
      try {
        const requested = pc.waitForRequest(saleURL,{timeout:7000});
        await center.getByRole('button',{name:'刷新',exact:true}).click();
        await requested;
        assert.ok(await save.isDisabled());
        await pane.locator('.el-select').click();
        await center.getByRole('option',{name:'采购单'}).click();
        await editor.waitFor();
        assert.equal(await editor.inputValue(),'maker');
        const loaded = pc.waitForResponse(saleURL,{timeout:7000});
        release();
        await (await loaded).finished();
        await editor.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))));
        assert.equal(await editor.inputValue(),'maker');
        await shot(pc,'approval-flow');
      } finally { release(); }
      await editor.fill('admin');
      const changed = pc.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith(pathFor('采购单')),{timeout:7000});
      await save.click();
      const response = await changed;
      assert.equal(response.status(),200);
      assert.deepEqual(response.request().postDataJSON().expected,purchase);
      await pane.getByRole('button',{name:'删除',exact:true}).click();
      await save.click();
      assert.equal(flowWarnings,1);
      assert.deepEqual(await api(pathFor('采购单')),[{level:1,approver:'admin'}]);
      console.log('Verified late approval configuration response, guarded save and cancelled removal');
    }
    async function loseReply(page,key,save,kind,wrongSource=false) {
      const target = `${url}/api/${key}`;
      const conversion = key.endsWith('/tobill') || key.endsWith('/tosale');
      const field = conversion?'billnum':'num';
      const lookup = conversion ? `/api/order-receipt/${kind}` :
        key.startsWith('misc/') ? `/api/${key}/receipt` :
        key==='transfer' ? '/api/transfer/receipt' :
        key==='production/in_batch' ? '/api/production/in-receipt' :
        key==='invoices' ? '/api/invoices/receipt' : kind ? '/api/bank/receipt' : `/api/trade-receipt/${key}`;
      const attempts = [];
      const reads = [];
      const observe = req=>{
        if (new URL(req.url()).pathname===lookup) reads.push(req.method());
      };
      const discard = async route=>{
        if (route.request().method()!=='POST') return route.continue();
        const response = await route.fetch();
        const body = route.request().postDataJSON();
        const data=await response.json();
        if (key==='transfer') assert.equal(data.keyman,body.keyman);
        attempts.push({id:body.request_id, num:data[field], amount:body.amount});
        if (wrongSource) return route.fulfill({json:{...data,billnum:data.billnum+'9',kind,order_num:'other',
          request_id:body.request_id,mdate:body.mdate,replayed:true}});
        await route.abort('connectionreset');
      };
      page.on('request',observe);
      await page.route(target,discard);
      try {
        const [response] = await Promise.all([
          page.waitForResponse(r=>new URL(r.url()).pathname===lookup),
          save.click()
        ]);
        assert.deepEqual(reads,['GET']);
        assert.equal(response.status(),200);
        const receipt = await response.json();
        assert.match(receipt.request_id,/^[a-f0-9]{32}$/);
        assert.equal(receipt.replayed,true);
        assert.equal(conversion?receipt.kind:key==='invoices'?receipt.itype:receipt.btype,kind);
        if (key.startsWith('misc/')) {
          assert.equal(receipt.kind,key.split('/')[1]);
          const reviewed=reviewedMisc.includes(receipt.kind);
          assert.equal(receipt.audit,reviewed?'待审核':'已审核');
          if (reviewed) assert.match(receipt.expected,/^[0-9a-f]{64}$/);
          assert.equal(receipt.wid,1);
          assert.equal(receipt.total,receipt.items[0].price);
          assert.deepEqual(receipt.items,[{pid,qty:1,price:receipt.total,memo:''}]);
        }
        if (key==='transfer') {
          assert.equal(receipt.kind,'transfer');
          assert.ok(receipt.keyman);
          assert.equal(receipt.audit,'待审核');
          assert.equal(receipt.wid_from,1);
          assert.notEqual(receipt.wid_to,1);
          assert.deepEqual(receipt.items,[{pid,qty:1,memo:''}]);
        }
        if (key==='production/in_batch') {
          assert.equal(receipt.kind,'prod_in');
          assert.equal(receipt.audit,'待审核');
          assert.deepEqual(receipt.items,[{pid,qty:1,price:10}]);
        }
        if (key.endsWith('_return')) {
          assert.equal(receipt.kind,key);
          assert.equal(receipt.total,(await api('purchase/'+receipt.num)).head.total);
        }
        assert.deepEqual(attempts,[{id:receipt.request_id,num:receipt[field],amount:receipt.amount}]);
        return receipt[field];
      } finally {
        page.off('request',observe);
        await page.unroute(target,discard);
      }
    }
    async function holdOrderResponse(page,path,trigger,check) {
      let resume,capture;
      const paused=new Promise(resolve=>resume=resolve), ready=new Promise(resolve=>capture=resolve);
      await page.route(path,async route=>{
        const response=await route.fetch();
        capture(await response.json());
        await paused;
        await route.fulfill({response});
      },{times:1});
      try {
        const [,,reply]=await Promise.all([page.waitForRequest(path),trigger(),Promise.race([
          ready,new Promise((_,fail)=>setTimeout(()=>fail(new Error('Missing order response: '+path)),10000).unref())
        ])]);
        await check(reply);
        const late=page.waitForResponse(path);
        resume();
        await (await late).finished();
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))));
      } finally { resume(); }
    }
    async function quotePricing() {
      const a='East', b='试用客户', page=pc;
      const stopped=(await api('products',{name:'停用商品',code:'RM-002',pym:'TYSP',unit:'米',sort:'原料',stop:1})).id;
      await api('customers',{name:a});
      const price=value=>api('custprice',{customer:a,pid,price:value});
      await price(7);
      const f=await open('quote'), customer=f.locator('#qo_cust'), quick=f.locator('#be_quick');
      const prices=f.locator('#be_items [data-field="price"]');
      const values=()=>prices.evaluateAll(rows=>rows.map(row=>Number(row.value)));
      const lookup=url+'/api/custprice/get?customer='+a+'&pid='+pid;
      const request=async()=>{
        await quick.fill('RM-001');
        await quick.press('Enter');
      };
      const posts=[];
      page.on('request',r=>{ if (r.method()==='POST' && r.url()===url+'/api/quote') posts.push(r.postDataJSON()); });
      await customer.selectOption(a);
      await f.locator('#be_pick').click();
      assert.equal(await f.locator(`#dlg [data-pid="${stopped}"]`).count(),0);
      assert.equal(await f.locator('#be_prod_dl option').filter({hasText:'RM-002'}).count(),0);
      await f.locator('#dlg').getByRole('button',{name:'取消'}).click();
      await holdOrderResponse(page,lookup,request,async reply=>{
        assert.equal(reply.price,7);
        await customer.selectOption(b);
        await price(11);
        await customer.selectOption(a);
        await quick.fill('新搜索词');
      });
      assert.deepEqual(await values(),[]);
      assert.equal(await quick.inputValue(),'新搜索词');
      await holdOrderResponse(page,lookup,request,async reply=>{
        assert.equal(reply.price,11);
        await quick.fill('下一项');
      });
      await prices.waitFor();
      assert.equal(await quick.inputValue(),'下一项');
      assert.deepEqual(await values(),[11]);
      await f.locator('#qo_memo').fill('本次报价');
      changeParty=false;
      await customer.selectOption(b);
      assert.equal(changeParty,null);
      assert.equal(await customer.inputValue(),a);
      assert.deepEqual(await values(),[11]);
      assert.equal(await f.locator('#qo_memo').inputValue(),'本次报价');
      await holdOrderResponse(page,lookup,request,async()=>{
        await f.locator('#qo_save').click();
        assert.match(errors.pop(),/正在核对报价/);
        assert.equal(posts.length,0);
        await page.evaluate(()=>nav('products'));
        await open('quote');
        await f.locator('#qo_save:enabled').waitFor();
      });
      assert.deepEqual(await values(),[11]);
      await holdOrderResponse(page,lookup,request,async()=>{
        changeParty=true;
        await customer.selectOption(b);
        assert.equal(changeParty,null);
        assert.equal(await f.locator('#qo_memo').inputValue(),'');
        await add(f);
        assert.deepEqual(await values(),[0]);
        await f.locator('#qo_save').click();
        await state(f,'已保存','打印');
      });
      assert.deepEqual(await values(),[0]);
      assert.equal(posts.length,1);
      assert.equal(posts[0].customer,b);
      assert.deepEqual(posts[0].items,[{pid,qty:1,price:0}]);
      assert.ok(await f.locator('#qo_save').isDisabled());
      await shot(page,'quote-zero-price');
      console.log('Verified obsolete quotes, repeated customer, newer search, cancellation, tab return and new zero-price save');
    }
    async function orderDrafts() {
      const username='order-draft', a='东区', b='西区', supplier='试用供应商';
      await api('users',{username,password,realname:'订单员'});
      for (const name of [a,b]) await api('customers',{name});
      const allow=customers=>api('custauth',{username,customers});
      await allow([a,b]);
      const page=await login(username), posts=[];
      const show=key=>page.evaluate(pg=>nav(pg),key);
      const path=url+'/api/customers?for_bill=1';
      const orderKeys=['quote','sale_order','purchase_order'];
      const forms=orderKeys.map(key=>{
        const f=frame(page,key), quote=key==='quote';
        return {key,f,party:f.locator(quote?'#qo_cust':'#be_partner'),save:f.locator(quote?'#qo_save':'#po_save'),
          memo:f.locator(quote?'#qo_memo':'#be_memo'),price:f.locator('#be_items [data-field="price"]'),
          grid:f.locator('#grid'),retry:f.locator('#order_retry')};
      });
      const [quote,sale,purchase]=forms;
      page.on('request',r=>{
        if (r.method()!=='GET' && /\/api\/(quote|porder)/.test(r.url())) posts.push(r.method());
      });
      const verify=async d=>{
        await d.grid.waitFor();
        assert.equal(await d.party.inputValue(),d===purchase?supplier:a);
        assert.equal(await d.memo.inputValue(),'手工备注');
        assert.equal(await d.price.inputValue(),'8.25');
        assert.ok(await d.save.isEnabled());
        assert.equal(await d.f.locator('#dlg [data-pid]').count(),0);
      };
      const hidden=async d=>{
        await d.retry.waitFor();
        assert.equal(await d.party.inputValue(),'');
        assert.equal(await d.party.locator('option').count(),0);
        assert.ok(await d.grid.isHidden());
        assert.ok(await d.save.isDisabled());
        assert.ok(await btn(d.f,'重置').isEnabled());
        assert.equal(await d.f.locator('#dlg [data-pid]').count(),0);
        await d.save.evaluate(b=>b.click());
      };
      try {
        for (const d of forms) {
          await open(d.key,page);
          await d.party.selectOption(d===purchase?supplier:a);
          await add(d.f);
          await d.memo.fill('手工备注');
          await d.price.fill('8.25');
          await d.f.locator('#be_pick').click();
          await d.f.locator(`#dlg [data-pid="${pid}"]`).waitFor();
        }
        await show('products');
        for (const d of forms) {
          await show(d.key);
          await verify(d);
        }
        await page.route(path,r=>r.abort('connectionreset'),{times:1});
        await show('quote');
        await hidden(quote);
        await quote.retry.click();
        await verify(quote);
        await show('products');
        await holdOrderResponse(page,path,()=>show('sale_order'),async rows=>{
          assert.ok(rows.some(r=>r.name===a));
          assert.ok(await sale.save.isDisabled());
          assert.ok(await sale.grid.isHidden());
          await show('products');
          await allow([b]);
          await show('sale_order');
          await hidden(sale);
        });
        await hidden(sale);
        await show('quote');
        await hidden(quote);
        await shot(page,'quote-reassigned');
        await show('purchase_order');
        await verify(purchase);
        await show('products');
        const original=(await api('suppliers')).find(r=>r.name===supplier);
        await api('suppliers/'+original.id,{name:supplier,stop:1},'PUT');
        await show('purchase_order');
        await hidden(purchase);
        await show('sale_order');
        await hidden(sale);
        await allow([a,b]);
        await sale.retry.click();
        await verify(sale);
        changeParty=false;
        await sale.party.selectOption(b);
        assert.equal(changeParty,null);
        await verify(sale);
        changeParty=true;
        await sale.party.selectOption(b);
        assert.equal(changeParty,null);
        assert.equal(await sale.price.count(),0);
        assert.equal(await sale.memo.inputValue(),'');
        await show('quote');
        await verify(quote);
        await shot(page,'quote-restored');
        await show('products');
        await api('products/'+pid,{name:'绝缘套管',code:'RM-001',pym:'JYTG',unit:'米',sort:'原料',stop:1},'PUT');
        await show('quote');
        await verify(quote);
        await quote.save.click();
        assert.match(errors.pop(),/RM-001 已不可用/);
        assert.equal(await quote.f.locator('#be_prod_dl option').count(),0);
        await show('products');
        await allow([b]);
        await show('quote');
        await hidden(quote);
        await btn(quote.f,'重置').click();
        await quote.grid.waitFor();
        await quote.party.selectOption(b);
        assert.equal(await quote.party.locator('option').filter({hasText:a}).count(),0);
        assert.equal(await quote.price.count(),0);
        assert.equal(await quote.memo.inputValue(),'');
        assert.deepEqual(posts,[]);
        for (const endpoint of ['quote','porder/sale','porder/purchase']) assert.deepEqual(await api(endpoint),[]);
        console.log('Verified partner refresh, failed and stale reads, revocation, restoration, stopped supplier and item, no business posts');
      } catch (e) {
        await shot(page,'order-drafts-failure');
        throw e;
      } finally { await page.close(); }
    }
    async function mobileMisc(mode,group) {
      const username='misc-reviewer';
      await api('users',{username,password,realname:'库存员'});
      const posted=group==='posted', direct=group==='direct';
      const draft=['drafts','save','write'].includes(mode) || direct && ['plan','reply','uncertain'].includes(mode);
      const second=draft && (await api('products',{name:'导线',code:'RM-002',pym:'DX',sort:'原料',unit:'米',
        price_in:9,init_wid:1,init_qty:30,init_price:9})).id;
      const grant=async (perms={})=>{
        const user=(await api('users')).find(r=>r.username===username);
        await api('users/'+user.id+'/perms',{perms},'PUT',user.expected);
      };
      const directKeys=mode==='plan'?['scrt']:['scrt','baoyi','baosun'];
      for(const key of posted?['transfer','check']:direct?directKeys:reviewedMisc){
        await grant();
        const inbound=key==='misc_in', transfer=key==='transfer', count=key==='check', sign=direct?miscDeltas[key]:inbound?1:-1;
        const kind={transfer:'调拨',check:'盘点',scrt:'生产退料',baoyi:'报溢',baosun:'报损',misc_in:'其它入库',misc_out:'其它出库'}[key];
        const label=posted || direct && key!=='scrt'?'库存'+kind:kind;
        const initial=direct?'已审核':'待审核';
        const path=posted?key:'misc/'+key, query='menu:'+queries[key], write='menu:'+key;
        const details=posted?'miscq':path, list=posted?'miscq?bname='+kind:path;
        const before=await stock(), page=await mobileLogin(username), writes=[], receipts=[];
        const button=name=>page.getByRole('button',{name,exact:true}), modal=page.getByRole('dialog');
        const alert=page.getByRole('alert'), form=page.locator('form.document'), panel=page.locator('main .panel');
        const bar=page.locator('.actionbar'), action=name=>bar.getByRole('button',{name,exact:true});
        const confirm=button('确认'), retry=button('重试'), search=page.getByLabel('搜索',{exact:true});
        const resume=async()=>{
          await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
          assert.equal(await modal.count(),0,'未关闭旧的出入库确认');
        };
        const blocked=async reason=>{
          await resume();
          await alert.filter({hasText:reason}).waitFor({timeout:4000});
          assert.equal(await page.locator('.record,.panel,.actionbar,form.document').count(),0);
          assert.equal(await button('新建').count(),0);
        };
        const locked=async()=>{
          await alert.filter({hasText:/结果未知|结果未确认/}).waitFor({timeout:4000});
          assert.equal(await page.locator('.actionbar button:enabled,.panel button:enabled').count(),0);
        };
        const switchUser=()=>page.route(url+'/api/mobile/workspace',async r=>{
          const data=await (await r.fetch()).json();
          await r.fulfill({json:{...data,username:'another'}});
        },{times:1});
        async function loseDuringResume(target,submit){
          let committed, release;
          const done=new Promise(r=>committed=r), hold=new Promise(r=>release=r);
          await page.route(target,async route=>{
            const response=await route.fetch();
            committed(response.status());
            await hold;
            await route.abort('connectionreset');
          },{times:1});
          try{
            await submit.tap();
            assert.equal(await done,200);
            await resume();
            await resume();
            assert.equal(await page.locator('.panel,.actionbar,form.document').count(),0);
          }finally{release();}
        }
        try{
          await page.setViewportSize({width:320,height:740});
          const body=qty=>({mdate:'2026-12-15',wid:1,reason:'装配车间',keyman:'库存员',items:[
            {pid,qty,price:7,memo:'第一行'},{pid,qty:2,price:9,memo:'第二行'}]});
          const input=body(1);
          if(transfer)Object.assign(input,{wid_from:1,wid_to:2});
          if(count && !draft){
            const {count_version}=(await api('check/options?wid=1')).find(p=>p.id===pid);
            input.items=[{pid,qty:before,count_version}];
          }
          const num=draft?'':(await api(path,input)).num;
          const original=()=>api(details+'/'+num);
          const desktop=async status=>api(details+'/'+num+'/audit',{status},'POST',(await original()).head.expected);
          const savedStock=transfer?before-3:direct?before+3*sign:before;
          let finalStock=mode==='deletion'||draft?before:savedStock;
          const endpoint=url+'/api/mobile/document/'+key+'/'+num;
          const menu=page.locator('.group').getByRole('button',{name:label,exact:true});
          const record=page.locator('button.record').filter({hasText:num});
          const show=async state=>{
            await panel.first().locator('.status').filter({hasText:state}).waitFor();
            assert.equal(await panel.first().locator('b').first().innerText(),num);
            assert.equal(await action('反审核').count(),0);
          };
          page.on('request',r=>{
            if(r.method()!=='GET')writes.push(r);
            if(r.url().startsWith(url+'/api/'+path+'/receipt?'))receipts.push(new URL(r.url()).searchParams.get('request_id'));
          });
          if(mode==='pending'){
            await page.locator('button.pending').tap();
            await page.locator('.panel .record').filter({hasText:label}).tap();
          }else await menu.tap();
          if(draft && posted){
            await button('新建').tap();
            const lines=form.locator('article.item'), save=button('确认保存');
            const warehouses=form.locator('.doc-fields select'), qty=lines.first().getByLabel(count?'实盘数量':'数量',{exact:true});
            await warehouses.first().selectOption('1');
            const handler=form.getByLabel('经手人',{exact:true});
            if(transfer){
              await warehouses.last().selectOption('2');
              assert.equal(await handler.inputValue(),'库存员');
              await handler.fill('二仓小林');
            }
            await form.locator('textarea').fill('复核库存');
            const [choice]=await Promise.all([page.waitForResponse(r=>r.url().includes('/products?')),button('添加商品').tap()]);
            const stamp=(await choice.json()).find(p=>p.id===pid).count_version;
            await modal.locator('.choices button').filter({hasText:'RM-001'}).tap();
            await qty.fill(count?'0':'2');
            const intact=async()=>{
              await form.waitFor();
              assert.equal(await warehouses.first().inputValue(),'1');
              if(transfer)assert.equal(await warehouses.last().inputValue(),'2');
              if(transfer)assert.equal(await handler.inputValue(),'二仓小林');
              assert.equal(await qty.inputValue(),count?'0':'2');
              assert.equal(await lines.first().getAttribute('aria-current'),'true');
              assert.equal(await form.locator('textarea').inputValue(),'复核库存');
            };
            await save.tap();
            await modal.waitFor();
            if(transfer)assert.match(await modal.innerText(),/经手人：二仓小林/);
            if(mode==='drafts'){
              if(transfer){
                await page.route(url+'/api/mobile/options/transfer',async route=>{
                  const data=await (await route.fetch()).json();
                  delete data.transfer_keyman;
                  await route.fulfill({json:data});
                },{times:1});
                await blocked(/不支持调拨经手人/);
                await retry.tap();
                await intact();
              }
              await grant({[write]:false});
              await blocked(/权限/);
              await grant();
              await retry.tap();
              await intact();
              await switchUser();
              await blocked(/账号已变化/);
              await retry.tap();
              await intact();
              const id=transfer?2:1,name=transfer?'备用仓库':'总仓库';
              await api('warehouses/'+id,{name,stop:1},'PUT');
              await blocked(/仓/);
              await api('warehouses/'+id,{name,stop:0},'PUT');
              await grant({'menu:stock':false});
              await retry.tap();
              await intact();
              assert.doesNotMatch((await lines.allInnerTexts()).join(''),/库存/);
              assert.equal(writes.length,0);
              if(count){
                await save.tap();
                await confirm.tap();
                await page.getByText(/整单未保存/).first().waitFor();
                assert.equal(writes[0].postDataJSON().items[0].count_version,stamp);
                await intact();
              }
            }else{
              if(mode==='save'){
                await loseDuringResume(url+'/api/'+path,confirm);
                await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
                await panel.first().getByText('待审核',{exact:true}).waitFor();
                assert.deepEqual(receipts,[writes[0].postDataJSON().request_id]);
              }else{
                await grant({[query]:false});
                await resume();
                await intact();
                await save.tap();
                await confirm.tap();
                await page.locator('.toast').filter({hasText:transfer?'DB':'PD'}).waitFor();
                await page.locator('nav').waitFor();
                assert.deepEqual(receipts,[]);
              }
              assert.equal(writes.length,1);
              if(count)assert.equal(writes[0].postDataJSON().items[0].count_version,stamp);
              assert.equal((await api(list)).length,1);
              if(transfer){
                assert.equal(writes[0].postDataJSON().keyman,'二仓小林');
                assert.equal((await api(list))[0].keyman,'二仓小林');
              }
              finalStock=count?0:before-2;
            }
          }else if(mode==='plan'){
            const product=(await api('products',{name:'装配件',code:'FG-009',pym:'ZPJ',sort:'成品',unit:'套'})).id;
            await api('bom',{pid:product,mid:pid,qty:2});
            const plan=(await api('matplan',{mdate:'2026-12-15',pid:product,wid:1,qty:2})).num;
            const issue=(await api('production/out',{mdate:'2026-12-15',plan_num:plan,pid,wid:1,qty:4})).num;
            const source='production/'+issue;
            await api(source+'/audit',{status:'已审核'},'POST',(await api(source)).head.expected);
            assert.equal(await stock(),before-4);
            await button('新建').tap();
            const wh=form.locator('.doc-fields select').first(), plans=form.locator('.doc-fields select').last();
            await wh.selectOption('2');
            await plans.selectOption(plan);
            await button('添加商品').tap();
            await modal.locator('.choices button').filter({hasText:'RM-001'}).tap();
            await button('确认保存').tap();
            await page.locator('header .form-note').filter({hasText:'领料仓库'}).waitFor();
            assert.equal(await modal.count(),0);
            await wh.selectOption('1');
            await button('确认保存').tap();
            await modal.getByText(new RegExp(plan)).waitFor();
            for(const change of ['missing','gone','wid','pid']){
              await page.route(url+'/api/mobile/options/scrt',async route=>{
                const data=await (await route.fetch()).json();
                if(change==='missing')delete data.plans;
                else if(change==='gone')data.plans=[];
                else data.plans[0][change]=99;
                await route.fulfill({json:data});
              },{times:1});
              await blocked(change==='missing'?/开单资料/:/领用计划/);
              await retry.tap();
              await form.waitFor();
              assert.equal(await plans.inputValue(),plan);
              assert.equal(await form.locator('article.item').count(),1);
            }
            assert.equal(writes.length,0);
            await form.getByLabel('单价',{exact:true}).fill('99');
            await button('确认保存').tap();
            await confirm.tap();
            await panel.first().getByText(plan,{exact:true}).waitFor();
            await panel.first().getByText('¥99.00',{exact:true}).waitFor();
            assert.equal(await bar.count(),0);
            assert.equal(writes.length,1);
            assert.equal(writes[0].postDataJSON().plan_num,plan);
            const stats=(await api('matplan/'+plan)).items[0];
            assert.deepEqual([stats.returned,stats.net],[1,3]);
            finalStock=before-3;
          }else if(draft){
            const extraStock=async()=>(await api('stock')).find(r=>r.pid===second && r.wid===1).qty;
            const originalExtra=await extraStock();
            await button('新建').tap();
            const lines=form.locator('article.item'), field=(i,name)=>lines.nth(i).getByLabel(name,{exact:true});
            const save=button('确认保存'), warehouse=form.locator('.doc-fields select').first();
            await warehouse.selectOption('1');
            await form.getByLabel('经办人').fill('经手甲');
            await form.locator('textarea').fill('装配车间');
            for(const i of [0,1]){
              await button('添加商品').tap();
              await modal.locator('.choices button').filter({hasText:i?'RM-002':'RM-001'}).tap();
              await field(i,'数量').fill(String(i+1));
              await field(i,'单价').fill(i?'9':'7');
              await field(i,'行备注').fill(i?'第二行':'第一行');
            }
            const intact=async()=>{
              await form.waitFor();
              assert.equal(await warehouse.inputValue(),'1');
              assert.equal(await form.getByLabel('经办人').inputValue(),'经手甲');
              assert.equal(await form.locator('textarea').inputValue(),'装配车间');
              assert.equal(await lines.count(),2);
              assert.equal(await lines.last().getAttribute('aria-current'),'true');
              assert.equal(await form.locator('.doc-total strong').innerText(),'¥25.00');
              assert.equal(await field(0,'行备注').inputValue(),'第一行');
              assert.equal(await field(1,'行备注').inputValue(),'第二行');
            };
            await intact();
            await save.tap();
            await modal.getByText(direct?/立即更新库存/:/保存为待审核/).waitFor();
            if(mode==='drafts'){
              await grant({[write]:false});
              await blocked(/权限/);
              await grant();
              await retry.tap();
              await intact();
              await switchUser();
              await blocked(/账号已变化/);
              await retry.tap();
              await intact();
              await button('添加商品').tap();
              await modal.locator('.choices button').first().waitFor();
              await api('warehouses/1',{name:'总仓库',stop:1},'PUT');
              await blocked(/仓库/);
              await api('warehouses/1',{name:'总仓库',stop:0},'PUT');
              await grant({'menu:stock':false});
              await retry.tap();
              await intact();
              assert.doesNotMatch((await lines.allInnerTexts()).join(''),/库存/);
              assert.equal(writes.length,0);
            }else if(mode==='save'){
              await loseDuringResume(url+'/api/'+path,confirm);
              await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
              await panel.first().getByText(initial,{exact:true}).waitFor();
              assert.deepEqual(receipts,[writes[0].postDataJSON().request_id]);
              assert.equal(writes.length,1);
              assert.equal((await api(path)).length,1);
            }else if(direct && ['uncertain','reply'].includes(mode)){
              await page.route(url+'/api/'+path+'/receipt?*',async r=>{
                const data=await (await r.fetch()).json();
                await r.fulfill({json:{...data,billnum:'OTHER'}});
              });
              if(mode==='uncertain')await loseDuringResume(url+'/api/'+path,confirm);
              else{
                await page.route(url+'/api/'+path,async r=>{
                  const {num,ok,total,audit}=await (await r.fetch()).json();
                  await r.fulfill({json:{num,ok,total,audit,wid:2}});
                },{times:1});
                await confirm.tap();
              }
              const readOnly=async()=>{
                await intact();
                await alert.filter({hasText:/结果未知|未确认/}).waitFor();
                assert.ok(await save.isDisabled());
                assert.ok(await warehouse.isDisabled());
                assert.equal(await field(0,'数量').isEditable(),false);
              };
              await readOnly();
              await resume();
              await readOnly();
              await grant({[write]:false});
              await blocked(/结果未知.*权限/);
              await grant();
              await retry.tap();
              await readOnly();
              assert.equal(writes.length,1);
              assert.deepEqual(receipts,[writes[0].postDataJSON().request_id]);
              assert.equal((await api(path)).length,1);
            }else{
              await grant({[query]:false});
              await resume();
              await intact();
              await save.tap();
              await confirm.tap();
              await page.locator('.toast').filter({hasText:direct?{scrt:'TL',baoyi:'BY',baosun:'BS'}[key]:inbound?'QTR':'QTC'}).waitFor();
              await page.locator('nav').waitFor();
              assert.equal(await alert.count(),0);
              assert.deepEqual(receipts,[]);
              assert.equal(writes.length,1);
              assert.equal((await api(path))[0].stock_applied,direct?1:0);
            }
            const delta=direct && mode!=='drafts'?sign:0;
            finalStock=before+delta;
            assert.equal(await extraStock(),originalExtra+2*delta);
          }else if(direct && mode==='detail'){
            await record.tap();
            await show(initial);
            const head=panel.first();
            await head.getByText('业务原因',{exact:true}).waitFor();
            assert.equal(await head.getByText('装配车间',{exact:true}).count(),1);
            assert.equal(await bar.count(),0);
            await grant({[query]:false});
            await blocked(/权限/);
            await grant();
            await switchUser();
            await blocked(/账号已变化/);
            await retry.tap();
            await show(initial);
            for(const bad of ['line','empty','wid','type','posting','audit','total','subtotal',...(key==='scrt'?['plan']:[])]){
              await page.route(endpoint,async route=>{
                const data=await (await route.fetch()).json();
                if(bad==='line')data.items[0].num='OTHER';
                if(bad==='empty')data.items=[];
                if(bad==='wid')data.head.wid=2;
                if(bad==='type')data.head.btype='调拨';
                if(bad==='posting')data.head.stock_applied=0;
                if(bad==='audit')data.head.audit='待审核';
                if(bad==='total')data.head.total=26;
                if(bad==='subtotal')data.items[0].total=8;
                if(bad==='plan')data.head.plan_num='OTHER';
                await route.fulfill({json:data});
              },{times:1});
              await blocked(/不匹配/);
              await retry.tap();
              await show(initial);
            }
            await api(details+'/'+num,body(3),'PUT',(await original()).head.expected);
            await resume();
            await head.getByText('¥39.00',{exact:true}).waitFor();
            assert.equal(await bar.count(),0);
            finalStock=before+5*sign;
            assert.equal(writes.length,0);
          }else if(mode==='lists' || mode==='pending'){
            await record.waitFor();
            const status=page.getByLabel('状态',{exact:true});
            if(transfer){
              await search.fill('库存员');
              assert.match(await record.innerText(),/经手人：库存员/);
            }
            await search.fill(num.toLowerCase());
            if(mode==='lists')await status.selectOption(initial);
            await record.tap();
            await show(initial);
            await button('返回').tap();
            await record.waitFor();
            assert.equal(await record.getAttribute('aria-current'),'true');
            await grant({[query]:false});
            await blocked(/权限/);
            await grant();
            await retry.tap();
            await record.waitFor();
            if(mode==='pending'){
              await grant({[write]:false});
              await resume();
              await page.getByText('共 0 条',{exact:true}).waitFor();
              assert.equal(await button('新建').count(),0);
              await grant();
              await resume();
              await record.waitFor();
            }
            await switchUser();
            await blocked(/账号已变化/);
            await retry.tap();
            await record.waitFor();
            if(direct){
              await api(details+'/'+num,null,'DELETE',(await original()).head.expected);
              await resume();
              await page.getByText('共 0 条',{exact:true}).waitFor();
              assert.equal(await search.inputValue(),num.toLowerCase());
              assert.equal(await status.inputValue(),initial);
              assert.equal(await stock(),before);
              assert.equal(writes.length,0);
              await shot(page,'direct-list-'+key);
              continue;
            }
            await desktop('已审核');
            await resume();
            await page.getByText('共 0 条',{exact:true}).waitFor();
            assert.equal(await search.inputValue(),num.toLowerCase());
            if(mode==='lists'){
              assert.equal(await status.inputValue(),'待审核');
              await status.selectOption('');
              await record.filter({hasText:'已审核'}).waitFor();
            }
            assert.equal(await stock(),posted?savedStock:before+3*sign);
            await desktop('待审核');
            await resume();
            await record.filter({hasText:'待审核'}).waitFor();
            assert.equal(writes.length,0);
          }else{
            const [opened]=await Promise.all([page.waitForResponse(endpoint),record.tap()]);
            const first=(await opened.json()).head.expected;
            await show('待审核');
            if(posted && mode==='review'){
              assert.match(first,/^[a-f0-9]{64}$/);
              if(count)await page.getByText('无差异明细').waitFor();
              else {
                await api('warehouses/2',{name:'新调入仓',stop:0},'PUT');
                await resume();
                await panel.first().getByText('新调入仓',{exact:true}).waitFor();
              }
              await action('删除单据').tap();
              await desktop('已审核');
              await resume();
              await show('已审核');
              assert.equal(await bar.count(),0);
              await desktop('待审核');
              const [fresh]=await Promise.all([page.waitForResponse(endpoint),resume()]);
              const expected=(await fresh.json()).head.expected;
              assert.notEqual(expected,first);
              await show('待审核');
              assert.equal(await panel.first().getByText('反审人',{exact:true}).count(),1);
              await action('确认审核').tap();
              await confirm.tap();
              await show('已审核');
              assert.equal(writes[0].headers()['x-jxc-expected'],expected);
              assert.deepEqual((await original()).logs.map(x=>x.action),['审核','反审核','审核']);
              assert.equal(await stock(),savedStock);
              await desktop('待审核');
              await resume();
              await show('待审核');
            }else if(mode==='review'){
              await action('删除单据').tap();
              await api(path+'/'+num,body(3),'PUT',(await original()).head.expected);
              await resume();
              await show('待审核');
              await panel.first().getByText('¥39.00',{exact:true}).waitFor();
              await action('确认审核').tap();
              await desktop('已审核');
              await resume();
              await show('已审核');
              assert.equal(await panel.first().getByText('审核人',{exact:true}).count(),1);
              assert.equal(await bar.count(),0);
              assert.equal(await stock(),before+5*sign);
              await desktop('待审核');
              const [fresh]=await Promise.all([page.waitForResponse(endpoint),resume()]);
              const current=(await fresh.json()).head.expected;
              assert.notEqual(first,current);
              await show('待审核');
              assert.equal(await panel.first().getByText('审核人',{exact:true}).count(),0);
              assert.equal(await panel.first().getByText('反审人',{exact:true}).count(),1);
              assert.equal(await stock(),before);
              await action('确认审核').tap();
              await confirm.tap();
              await show('已审核');
              assert.equal(writes.length,1);
              assert.equal(writes[0].headers()['x-jxc-expected'],current);
              assert.deepEqual((await original()).logs.map(x=>x.action),['审核','反审核','审核']);
              assert.equal(await stock(),before+5*sign);
              await desktop('待审核');
              await resume();
              await show('待审核');
              assert.equal(await panel.first().getByText('反审人',{exact:true}).count(),1);
            }else if(mode==='history'){
              await desktop('已审核');
              await desktop('待审核');
              for(const logs of [[{billnum:num+'1',action:'反审核'}],[{btype:'销售单'}],[null],{}]){
                await page.route(endpoint,async r=>{
                  const data=await (await r.fetch()).json();
                  await r.fulfill({json:{...data,logs}});
                },{times:1});
                await blocked(/不匹配/);
                await retry.tap();
                await show('待审核');
                assert.equal(await panel.first().getByText('反审人',{exact:true}).count(),1);
              }
              await page.route(endpoint,async r=>{
                const data=await (await r.fetch()).json();
                delete data.logs;
                await r.fulfill({json:data});
              },{times:1});
              await resume();
              await show('待审核');
              assert.equal(await panel.first().getByText(/^(反审人|审核人)$/).count(),0);
              assert.equal(writes.length,0);
            }else if(mode==='detail'){
              if(transfer){
                for(const name of [null,'另一人']){
                  await page.route(endpoint,async r=>{
                    const data=await (await r.fetch()).json();
                    data.head.keyman=name;
                    await r.fulfill({json:data});
                  },{times:1});
                  await blocked(/经手人不匹配/);
                  await retry.tap();
                  await show('待审核');
                }
              }
              for(const bad of [{num:num+'1'},{},null,...(posted?[undefined,[]]:[])]){
                await page.route(endpoint,async r=>{
                  const data=await (await r.fetch()).json();
                  if(bad===undefined)delete data.items;
                  else if(Array.isArray(bad)){
                    if(count)data.head.btype='调拨';
                    else data.items=[];
                  }else data.items.push(bad);
                  await r.fulfill({json:data});
                },{times:1});
                await blocked(/不匹配/);
                await retry.tap();
                await show('待审核');
              }
              if(posted){
                await page.route(endpoint,async r=>{
                  const data=await (await r.fetch()).json();
                  if(transfer)data.head.wid_to=data.head.wid_from;
                  else data.head.wid=0;
                  await r.fulfill({json:data});
                },{times:1});
                await blocked(/不匹配/);
                await retry.tap();
                await show('待审核');
                await page.route(endpoint,async r=>{
                  const data=await (await r.fetch()).json();
                  delete data.head.expected;
                  delete data.head.actions;
                  await r.fulfill({json:data});
                },{times:1});
                await resume();
                await alert.filter({hasText:'升级服务器'}).waitFor();
                assert.equal(await bar.count(),0);
                await resume();
                await show('待审核');
              }
              await action('确认审核').tap();
              await grant({[write]:false});
              await resume();
              await show('待审核');
              assert.equal(await bar.count(),0);
              await grant();
              await switchUser();
              await blocked(/账号已变化/);
              await retry.tap();
              await show('待审核');
              assert.equal(writes.length,0);
            }else{
              const deleting=mode==='deletion' || mode==='delete-reply', target=deleting?endpoint:endpoint+'/audit';
              await action(deleting?'删除单据':'确认审核').tap();
              if(mode==='delete-reply'){
                await page.route(target,r=>r.fulfill({json:{ok:1,num:num+'1'}}),{times:1});
                await button('确认删除').tap();
              }else if(mode==='reply'){
                await page.route(target,r=>r.fulfill({json:{ok:1,expected:first}}),{times:1});
                await confirm.tap();
              }else await loseDuringResume(target,deleting?button('确认删除'):confirm);
              await locked();
              if(mode==='uncertain'){
                await show('已审核');
                assert.equal(await stock(),posted?savedStock:before+3*sign);
                await desktop('待审核');
              }
              await resume();
              await locked();
              await grant({[query]:false});
              await blocked(/结果未知.*权限|结果未确认.*权限/);
              await grant();
              await retry.tap();
              await locked();
              if(mode==='deletion'){
                assert.equal((await api(list)).length,0);
                assert.equal(await panel.count(),0);
              }else await show('待审核');
              assert.equal(writes.length,1);
              assert.equal(writes[0].url(),target);
              assert.equal(writes[0].headers()['x-jxc-expected'],first);
            }
          }
          assert.equal(await stock(),finalStock);
          if(transfer)assert.equal((await api('stock')).find(r=>r.pid===pid && r.wid===2)?.qty || 0,before-finalStock);
          await shot(page,'misc-'+mode+'-'+key);
          console.log('Verified mobile misc',mode,key);
        }catch(e){
          await shot(page,'failure-'+mode+'-'+key);
          throw e;
        }finally{await page.close();}
      }
    }
    async function mobileTradeRecords(mode) {
      const username='trade-checker';
      await api('users',{username,password,realname:'购销复核员'});
      await api('customers',{name:'其他客户'});
      const party='试用客户', other='其他客户';
      const assign=(name,expected)=>api('custauth',{username,customers:[name],expected});
      await assign(party,[]);
      const grant=async (perms={})=>{
        const entry=(await api('users')).find(r=>r.username===username);
        await api('users/'+entry.id+'/perms',{perms},'PUT',entry.expected);
      };
      for(const key of ['sale','purchase']){
        const sale=key==='sale', label=sale?'销售出库':'采购入库', type=sale?'销售单':'采购单';
        const contact=sale?party:'试用供应商', query='menu:'+queries[key];
        const levels=mode==='--mobile-trade-steps' || mode==='--mobile-trade-reply';
        const admin=mode==='--mobile-trade-review';
        await grant(levels?{['menu:'+key]:false}:{});
        if(levels || admin)await api('approval_flow/'+encodeURIComponent(type),{levels:levels?
          [{level:1,approver:username},{level:2,approver:'admin'}]:[{level:1,approver:'admin'}]});
        const initial=await stock();
        const balance=async()=>(await api(sale?'customers':'suppliers')).find(r=>r.name===contact).money;
        const prior=await balance();
        const {num}=await api(key,{mdate:'2026-12-08',wid:1,[sale?'customer':'supplier']:contact,
          items:[{pid,qty:2,price:12,memo:'原单第一行'},{pid,qty:1,price:10,memo:'原单第二行'}]});
        const path=key+'/'+num, endpoint=url+'/api/'+path, workspace=url+'/api/mobile/workspace';
        const doc=()=>api(path), transition=async()=>api(path+'/audit',(await doc()).review);
        const checkLedger=async(deleted=false)=>{
          assert.equal(await stock(),initial+(deleted?0:sale?-3:3));
          assert.equal(await balance(),prior+(deleted?0:34));
        };
        if(levels)assert.equal((await transition()).status,'审批中');
        const page=await mobileLogin(admin?'admin':username), writes=[];
        const button=name=>page.getByRole('button',{name,exact:true}), bar=page.locator('.actionbar');
        const action=name=>bar.getByRole('button',{name,exact:true}), modal=page.getByRole('dialog');
        const confirm=modal.getByRole('button',{name:'确认',exact:true}), alert=page.getByRole('alert');
        const record=page.locator('.rows .record').filter({hasText:num});
        const panel=page.locator('main .panel').first(), status=panel.locator('.status').first();
        const show=async state=>{
          await status.filter({hasText:state}).waitFor();
          assert.equal(await panel.locator('b').first().innerText(),num);
          assert.equal(await action('反审核').count(),0);
        };
        const resume=async()=>{
          await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
          assert.equal(await modal.count(),0,'旧购销确认仍存在');
        };
        const hidden=async reason=>{
          await resume();
          await alert.filter({hasText:reason}).waitFor();
          assert.equal(await bar.count(),0);
          assert.equal(await page.locator('.panel,.rows .record').count(),0);
          assert.equal(await button('新建').count(),0);
        };
        const viewOnly=async()=>{
          await alert.filter({hasText:/提交结果未知|结果未确认/}).waitFor();
          assert.equal(await page.locator('.actionbar button:enabled,.panel button:enabled').count(),0);
          assert.equal(await page.locator('.toast').count(),0);
        };
        const staleUser=()=>page.route(workspace,async r=>{
          const data=await (await r.fetch()).json();
          await r.fulfill({json:{...data,username:'new-user'}});
        },{times:1});
        try{
          await page.setViewportSize({width:320,height:740});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          await record.waitFor();
          page.on('request',r=>{if(r.method()!=='GET')writes.push([r.method(),new URL(r.url()).pathname]);});
          if(mode==='--mobile-trade-lists'){
            const search=page.getByLabel('搜索',{exact:true}), state=page.getByLabel('状态',{exact:true});
            await search.fill(num.toLowerCase());
            await state.selectOption('待审核');
            await grant({[query]:false});
            await hidden(/权限/);
            await shot(page,'revoked-'+key);
            await grant();
            await button('重试').tap();
            await record.waitFor();
            assert.equal(await search.inputValue(),num.toLowerCase());
            assert.equal(await state.inputValue(),'待审核');
            await staleUser();
            await hidden(/账号已变化/);
            await button('重试').tap();
            await record.waitFor();
            if(sale){
              await assign(other,[party]);
              await resume();
              await page.getByText('共 0 条',{exact:true}).waitFor();
              assert.equal(await record.count(),0);
              assert.equal(await state.inputValue(),'待审核');
              await assign(party,[other]);
              await resume();
              await record.waitFor();
            }
            await record.tap();
            await show('待审核');
            await button('返回').tap();
            await record.waitFor();
            assert.equal(await record.getAttribute('aria-current'),'true');
            await transition();
            await resume();
            await page.getByText('共 0 条',{exact:true}).waitFor();
            assert.equal(await state.inputValue(),'待审核');
            await state.selectOption('');
            await record.filter({hasText:'已审核'}).waitFor();
            assert.equal(await search.inputValue(),num.toLowerCase());
            assert.deepEqual(writes,[]);
          }else{
            await record.tap();
            await show(levels?'审批中':'待审核');
            const approve='第 1 级审批通过';
            if(mode==='--mobile-trade-review'){
              await action('删除单据').tap();
              await transition();
              await resume();
              await show('审批中');
              await action('撤回审批').tap();
              const step=(await api('approvals/pending')).find(r=>r.billnum===num);
              assert.equal((await api('approve/'+num,step)).audit,'已审核');
              await resume();
              await show('已审核');
              assert.equal(await action('撤回审批').count(),0);
              assert.deepEqual(writes,[]);
              assert.equal((await transition()).status,'待审核');
              await resume();
              await action('提交审核').tap();
              await confirm.tap();
              await show('审批中');
              await action('撤回审批').tap();
              await confirm.tap();
              await show('待审核');
              assert.equal(writes.length,2);
              assert.deepEqual((await doc()).logs.map(r=>r.action),['提交审批','审批通过 L1','反审','提交审批','撤回审批']);
            }else if(levels){
              assert.equal(await action('撤回审批').count(),0);
              await action(approve).tap();
              const old=(await doc()).steps[0];
              if(mode==='--mobile-trade-steps'){
                await transition();
                await transition();
                await resume();
                await show('审批中');
                const fresh=(await doc()).steps[0];
                assert.notEqual(fresh.id,old.id);
                await action(approve).tap();
                const [req]=await Promise.all([page.waitForRequest(url+'/api/approve/'+num),confirm.tap()]);
                assert.deepEqual(req.postDataJSON(),{id:fresh.id,btype:type,level:1});
                await page.getByText('已审批',{exact:true}).waitFor();
                assert.equal(await action(approve).count(),0);
                const step=(await api('approvals/pending')).find(r=>r.billnum===num);
                assert.equal(step.level,2);
                assert.equal((await api('approve/'+num,step)).audit,'已审核');
                await resume();
                await show('已审核');
              }else{
                // Even a well-formed final reply cannot close a two-step flow at level one.
                await page.route(url+'/api/approve/'+num,r=>r.fulfill({json:{ok:1,remain:0,audit:sale?'已审核':null}}),{times:1});
                await confirm.tap();
                await viewOnly();
                await resume();
                await viewOnly();
                assert.equal((await doc()).steps[0].status,'待审批');
              }
              assert.equal(writes.length,1);
            }else if(mode==='--mobile-trade-identity'){
              await action('提交审核').tap();
              await grant({['menu:'+key]:false});
              await resume();
              await show('待审核');
              assert.equal(await action('提交审核').count(),0);
              assert.equal(await action('删除单据').count(),0);
              await grant();
              await staleUser();
              await hidden(/账号已变化/);
              await button('重试').tap();
              await show('待审核');
              if(sale){
                await assign(other,[party]);
                await hidden(/不存在|权限/);
                await assign(party,[other]);
                await button('重试').tap();
                await show('待审核');
              }
              for(const field of ['items','steps','logs']){
                await page.route(endpoint,async r=>{
                  const data=await (await r.fetch()).json();
                  data[field]=[{...(data[field][0]||{}),[field==='items'?'num':'billnum']:num+'1'}];
                  await r.fulfill({json:data});
                },{times:1});
                await hidden(/不匹配/);
                await button('重试').tap();
                await show('待审核');
              }
              assert.deepEqual(writes,[]);
            }else{
              const deleted=mode==='--mobile-trade-deletion';
              const target=deleted?url+'/api/mobile/document/'+path:endpoint+'/audit';
              await action(deleted?'删除单据':'提交审核').tap();
              let commit, release;
              const done=new Promise(r=>commit=r), hold=new Promise(r=>release=r);
              await page.route(target,async route=>{
                const response=await route.fetch();
                commit(response.status());
                await hold;
                await route.abort('connectionreset');
              },{times:1});
              try{
                await (deleted?button('确认删除'):confirm).tap();
                assert.equal(await done,200);
                await resume();
                await resume();
                assert.equal(await panel.count(),0,'在途切回未隐藏旧单');
              }finally{release();}
              await viewOnly();
              if(!deleted)await show('已审核');
              await resume();
              await viewOnly();
              await grant({[query]:false});
              await hidden(/结果未知.*权限|结果未确认.*权限/);
              await grant();
              await button('重试').tap();
              await viewOnly();
              if(deleted){
                assert.equal(await panel.count(),0);
                assert.ok(!(await api(key)).some(r=>r.num===num));
              }else{
                await transition();
                await button('刷新').tap();
                await show('待审核');
                await viewOnly();
                assert.deepEqual((await doc()).logs.map(r=>r.action),['已审核','反审']);
              }
              assert.deepEqual(writes,[[deleted?'DELETE':'POST',new URL(target).pathname]]);
            }
          }
          await shot(page,mode.slice(2)+'-'+key);
          await checkLedger(mode==='--mobile-trade-deletion');
          console.log('Verified',mode,key);
        }catch(e){
          await shot(page,'trade-failure-'+key);
          throw e;
        }finally{await page.close();}
      }
    }
    async function mobileBillDrafts(mode) {
      const username='trade-phone';
      await api('users',{username,password,realname:'购销制单员'});
      await api('customers',{name:'第二客户'});
      const supplier=(await api('suppliers')).find(r=>r.name==='试用供应商');
      const contact=(from,to)=>api('custauth',{username,customers:[to],expected:from?[from]:[]});
      await contact('','试用客户');
      const grant=async (perms={})=>{
        const user=(await api('users')).find(r=>r.username===username);
        await api('users/'+user.id+'/perms',{perms},'PUT',user.expected);
      };
      await api('purchase',{mdate:'2026-12-20',wid:1,supplier:supplier.name,
        items:['sale-1','sale-2'].map(batchno=>({pid,qty:5,price:6,batchno}))});
      for (const key of ['sale','purchase']) {
        await grant();
        const sale=key==='sale', label=sale?'销售出库':'采购入库', party=sale?'试用客户':supplier.name;
        const gross=sale?38.4:45.5, net=sale?39.4:46.5;
        const before=await stock(), balance=async()=>(await api(sale?'customers':'suppliers')).find(r=>r.name===party).money;
        const debt=await balance(), writes=[], lookups=[];
        const page=await mobileLogin(username);
        const form=page.locator('form.document'), modal=page.getByRole('dialog');
        const button=name=>page.getByRole('button',{name,exact:true});
        const save=button('确认保存'), confirm=button('确认');
        const lines=form.locator('article.item'), charges=form.locator('details');
        const field=(i,name)=>lines.nth(i).getByLabel(name,{exact:true});
        const fees=[['运费','1.2'],['杂费','0.3'],['优惠','0.5']];
        const opts=url+'/api/mobile/options/'+key, target=url+'/api/'+key;
        const receipt=url+'/api/trade-receipt/'+key+'?*';
        const resume=async()=>{
          await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
          assert.equal(await modal.count(),0,'Stale bill dialog: '+key);
        };
        const hidden=async pattern=>{
          await resume();
          await page.getByRole('alert').filter({hasText:pattern}).waitFor();
          assert.equal(await form.count(),0);
          assert.equal(await save.count(),0);
        };
        const check=async(locked=false)=>{
          await form.waitFor();
          assert.equal(await form.locator('.party .choice').innerText(),party);
          assert.equal(await form.locator('.doc-fields select').inputValue(),'1');
          assert.equal(await form.locator('textarea').inputValue(),'整单备注');
          assert.equal(await lines.count(),2);
          assert.equal(await lines.nth(0).getAttribute('aria-current'),null);
          assert.equal(await lines.nth(1).getAttribute('aria-current'),'true');
          for (const i of [0,1]) {
            assert.equal(await field(i,'数量').inputValue(),i?'3':'2');
            assert.equal(await field(i,'单价').inputValue(),i?'8.5':'10');
            if (sale) assert.equal(await field(i,'折扣 %').inputValue(),i?'80':'90');
            assert.equal(await field(i,'批号').inputValue(),key+'-'+(i+1));
            assert.equal(await field(i,'行备注').inputValue(),'批次备注'+i);
          }
          for (const [name,value] of fees) assert.equal(await charges.getByLabel(name,{exact:true}).inputValue(),value);
          assert.ok(await charges.evaluate(e=>e.open),'费用展开状态丢失');
          assert.equal(await form.locator('.doc-total strong').innerText(),'¥'+net.toFixed(2));
          assert.equal(await save.isDisabled(),locked);
          if (locked) {
            await page.getByRole('alert').filter({hasText:'结果未知'}).waitFor();
            assert.equal(await form.locator('input:read-write,textarea:read-write,select:enabled,button:enabled').count(),0);
          }
        };
        const retry=async(locked=false)=>{await button('重试').tap();await check(locked);};
        try {
          await page.setViewportSize({width:320,height:740});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          await button('新建').tap();
          await form.locator('.party .choice').tap();
          await modal.locator('.choices button').filter({hasText:party}).tap();
          await form.locator('.doc-fields select').selectOption('1');
          for (const i of [0,1]) {
            await button('添加商品').tap();
            await modal.locator('.choices button').filter({hasText:'RM-001'}).tap();
            await field(i,'数量').fill(i?'3':'2');
            await field(i,'单价').fill(i?'8.5':'10');
            if (sale) await field(i,'折扣 %').fill(i?'80':'90');
            await field(i,'批号').fill(key+'-'+(i+1));
            await field(i,'行备注').fill('批次备注'+i);
          }
          await charges.locator('summary').tap();
          for (const [name,value] of fees) await charges.getByLabel(name,{exact:true}).fill(value);
          await form.locator('textarea').fill('整单备注');
          await check();
          assert.match(await lines.first().innerText(),/库存/);
          page.on('request',r=>{
            if (r.method()!=='GET') writes.push(r.postDataJSON());
            if (r.url().startsWith(url+'/api/trade-receipt/')) lookups.push(new URL(r.url()).searchParams.get('request_id'));
          });
          await save.tap();
          await modal.waitFor();
          if (mode==='--mobile-bill-drafts') {
            await grant({['menu:'+key]:false});
            await hidden(/权限/);
            await shot(page,'bill-denied-'+key);
            await grant();
            await retry();
            const change=stop=>sale?contact(stop?party:'第二客户',stop?'第二客户':party):
              api('suppliers/'+supplier.id,{name:party,stop:stop?1:0},'PUT');
            await form.locator('.party .choice').tap();
            await modal.waitFor();
            await change(true);
            await hidden(sale?/客户/:/供应商/);
            await change(false);
            await retry();
            await api('warehouses/1',{name:'总仓库',stop:1},'PUT');
            await hidden(/仓库/);
            await api('warehouses/1',{name:'总仓库',stop:0},'PUT');
            await retry();
            await page.route(url+'/api/mobile/workspace',async route=>{
              const data=await (await route.fetch()).json();
              await route.fulfill({json:{...data,username:'someone-else'}});
            },{times:1});
            await hidden(/账号已变化/);
            await retry();
            await button('添加商品').tap();
            await modal.locator('.choices button').first().waitFor();
            await page.route(opts,r=>r.abort('connectionreset'),{times:1});
            await hidden(/连接失败/);
            await grant({'menu:stock':false,['menu:'+queries[key]]:false});
            await retry();
            assert.doesNotMatch((await lines.allInnerTexts()).join(''),/库存/);
            await field(1,'批号').scrollIntoViewIfNeeded();
            await shot(page,'bill-restored-'+key);
            assert.deepEqual(writes,[]);
            assert.equal(await stock(),before);
            assert.equal(await balance(),debt);
          } else if (mode==='--mobile-bill-write') {
            await grant({['menu:'+queries[key]]:false});
            await resume();
            await check();
            await save.tap();
            const [response]=await Promise.all([page.waitForResponse(r=>r.url()===target && r.request().method()==='POST'),confirm.tap()]);
            const result=await response.json();
            assert.equal(response.status(),200,JSON.stringify(result));
            assert.equal(result.total,gross);
            await page.locator('.toast').filter({hasText:result.num}).waitFor();
            await page.locator('nav,main [role=alert]').first().waitFor();
            assert.equal(await page.locator('main [role=alert]').count(),0,'保存成功不应回到无查询权的列表');
            await page.locator('nav').waitFor();
            await shot(page,'bill-write-'+key);
            assert.equal(writes.length,1);
            assert.deepEqual(lookups,[]);
            assert.equal(await stock(),before+(sale?-5:5));
            assert.equal(await balance(),debt+net);
          } else if (mode==='--mobile-bill-save') {
            let release;
            const hold=new Promise(resolve=>release=resolve);
            await page.route(target,async route=>{
              await hold;
              await route.fulfill({status:422,json:{detail:'未保存，请检查批号'}});
            },{times:1});
            try {
              await Promise.all([page.waitForRequest(target),confirm.tap()]);
              await resume();
              assert.equal(await form.count(),0);
              release();
              await check();
              assert.match(await page.locator('header .form-note').innerText(),/检查批号/);
            } finally { release(); }
            await grant({['menu:'+queries[key]]:false});
            await resume();
            await check();
            await page.route(target,r=>r.abort('connectionreset'),{times:1});
            await save.tap();
            await confirm.tap();
            await check(true);
            await grant({['menu:'+key]:false});
            await hidden(/结果未知.*权限/);
            await grant();
            await retry(true);
            await shot(page,'bill-unconfirmed-'+key);
            assert.equal(writes.length,2);
            assert.notEqual(writes[0].request_id,writes[1].request_id);
            assert.deepEqual(lookups,[]);
            assert.equal(await stock(),before);
            assert.equal(await balance(),debt);
          } else {
            const mismatch=mode==='--mobile-bill-mismatch';
            let commit, release;
            const submitted=new Promise(resolve=>commit=resolve), hold=new Promise(resolve=>release=resolve);
            await page.route(target,async route=>{
              const response=await route.fetch(), result=await response.json();
              commit({status:response.status(),result});
              await hold;
              if (mismatch) await route.fulfill({json:{...result,num:(sale?'CG':'XS')+result.num.slice(2)}});
              else await route.abort('connectionreset');
            },{times:1});
            if (mismatch) await page.route(receipt,async route=>{
              const original=await (await route.fetch()).json();
              await route.fulfill({json:{...original,total:net}});
            },{times:1});
            try {
              await confirm.tap();
              const {status,result}=await submitted;
              assert.equal(status,200,JSON.stringify(result));
              assert.equal(result.total,gross);
              if (!mismatch) {
                await resume();
                await resume();
                assert.equal(await form.count(),0);
              }
              release();
              if (mismatch) {
                await page.locator('main [role=alert],main .panel .status').first().waitFor();
                assert.equal(await form.count(),1,'错单号或错金额不得离开草稿');
                await check(true);
                await resume();
                await check(true);
              } else {
                await page.locator('main .panel b').filter({hasText:result.num}).first().waitFor();
                await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
              }
              await shot(page,'bill-'+(mismatch?'mismatch-':'recovered-')+key);
              assert.equal(writes.length,1);
              assert.deepEqual(lookups,[writes[0].request_id]);
              const saved=await api(key+'/'+result.num);
              assert.deepEqual(saved.items.map(r=>[r.qty,r.price,r.batchno,r.memo]),[
                [2,10,key+'-1','批次备注0'],[3,8.5,key+'-2','批次备注1']]);
              if (sale) assert.deepEqual(saved.items.map(r=>r.discont),[90,80]);
              assert.equal(saved.head.total,gross);
              assert.equal(await stock(),before+(sale?-5:5));
              assert.equal(await balance(),debt+net);
            } finally { release(); }
          }
          console.log('Verified',mode,key);
        } catch (e) {
          await shot(page,'bill-failure-'+key);
          throw e;
        } finally {await page.close();}
      }
    }
    async function mobileOrderDrafts() {
      await api('customers',{name:'新客户'});
      await api('suppliers',{name:'新供应商'});
      const before=await api('stock');
      for (const label of ['销售报价','销售订单','采购订单']) {
        const page=await mobileLogin(), dialogs=[], writes=[];
        const party=label==='采购订单'?'供应商':'客户', previous='试用'+party, next='新'+party;
        let accept=false;
        page.on('dialog',d=>{dialogs.push([d.type(),d.message()]);return accept?d.accept():d.dismiss();});
        page.on('request',r=>{if (r.method()!=='GET' && /\/api\/(quote|porder)/.test(r.url())) writes.push(r.method());});
        try {
          await page.setViewportSize({width:320,height:740});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          await page.getByRole('button',{name:'新建'}).tap();
          const field=page.locator('.party .choice'), memo=page.locator('.document textarea');
          const choose=async name=>{
            await field.tap();
            await page.locator('.choices button').filter({hasText:name}).tap();
            await page.getByRole('dialog').waitFor({state:'hidden'});
          };
          await choose(previous);
          await page.locator('.doc-fields select').first().selectOption('1');
          await page.getByRole('button',{name:'添加商品'}).tap();
          await page.locator('.choices button').filter({hasText:'RM-001'}).tap();
          const price=page.getByLabel('单价');
          await price.fill('6.25');
          await memo.fill('原单位专用');
          await choose(previous);
          assert.equal(dialogs.length,0);
          await choose(next);
          const confirmation=['confirm',`更换${party}会清空当前明细和备注，确认更换？`];
          assert.deepEqual(dialogs,[confirmation]);
          assert.equal(await field.innerText(),previous);
          assert.equal(await price.inputValue(),'6.25');
          assert.equal(await memo.inputValue(),'原单位专用');
          accept=true;
          await choose(next);
          assert.deepEqual(dialogs,[confirmation,confirmation]);
          assert.equal(await field.innerText(),next);
          assert.equal(await page.locator('.doc-items .item').count(),0);
          assert.equal(await memo.inputValue(),'');
          assert.equal(await page.locator('.doc-fields select').first().inputValue(),'1');
          await page.getByRole('button',{name:'确认保存'}).tap();
          await page.locator('header .form-note').filter({hasText:'请添加商品'}).waitFor();
          await shot(page,'mobile-order-switch-'+label);
          await memo.fill('只有备注');
          await choose(previous);
          assert.deepEqual(dialogs,[confirmation,confirmation,confirmation]);
          assert.equal(await memo.inputValue(),'');
          assert.deepEqual(writes,[]);
        } finally { await page.close(); }
      }
      assert.deepEqual(await api('stock'),before);
      console.log('Verified mobile quote, sale and purchase order draft partner changes, same partner, cancellation, confirmation and memo-only drafts');
    }
    async function mobileOrderResume(lists) {
      const username='mobile-orders', before=await stock();
      await api('users',{username,password,realname:'手机制单员'});
      await api('customers',{name:'另一客户'});
      const supplier=(await api('suppliers')).find(r=>r.name==='试用供应商');
      const grant=async perms=>{
        const account=(await api('users')).find(r=>r.username===username);
        await api(`users/${account.id}/perms`,{perms},'PUT',account.expected);
      };
      const contact=(from,to)=>api('custauth',{username,customers:[to],expected:from?[from]:[]});
      await contact('','试用客户');
      for (const [key,label,waiting,done] of [['quote','销售报价','待下单','已下单'],
          ['sale_order','销售订单','待出库','已出库'],['purchase_order','采购订单','待入库','已入库']]) {
        const page=await mobileLogin(username), writes=[];
        const purchase=key==='purchase_order', quote=key==='quote', party=purchase?'试用供应商':'试用客户';
        const endpoint=quote?'quote':purchase?'porder/purchase':'porder/sale';
        const trigger=()=>page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
        const refresh=async path=>{
          const response=page.waitForResponse(`${url}/api/${path}`);
          await trigger();
          await (await response).finished();
        };
        const add=page.getByRole('button',{name:'新建',exact:true});
        const retry=page.getByRole('button',{name:'重试',exact:true});
        const form=page.locator('form.document'), modal=page.getByRole('dialog');
        const save=page.getByRole('button',{name:'确认保存'});
        const alert=page.locator('main [role=alert]').first();
        const opts='mobile/options/'+key;
        const workspace=`${url}/api/mobile/workspace`;
        const wrongUser=async()=>{
          await page.route(workspace,async route=>{
            const user=await (await route.fetch()).json();
            await route.fulfill({json:{...user,username:'other-user'}});
          },{times:1});
          await trigger();
          await blocked(/账号已变化/);
          await retry.tap();
        };
        const blocked=async pattern=>{
          await alert.waitFor();
          assert.match(await alert.innerText(),pattern);
          assert.equal(await modal.count(),0);
          assert.equal(await form.count(),0);
          assert.equal(await add.count(),0);
          assert.equal(await page.locator('.record').count(),0);
          assert.equal(await page.locator('main .panel').count(),0);
        };
        try {
          await page.setViewportSize({width:320,height:740});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).waitFor();
          page.on('request',r=>{if (r.method()!=='GET') writes.push(r.method());});
          const open=()=>page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          if (lists) {
            const day='2026-12-29';
            const source={wid:1,mdate:day,[quote?'customer':'partner']:party,items:[{pid,qty:2,price:6.25}]};
            const {num}=await api(endpoint,source);
            await open();
            const row=page.locator('.rows .record').filter({hasText:num});
            const search=page.getByLabel('搜索',{exact:true}), status=page.getByLabel('状态',{exact:true});
            await row.tap();
            await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
            if (key==='sale_order') {
              const detail=`${url}/api/${endpoint}/${num}`, reads=[];
              page.on('request',r=>{if(r.url()===detail)reads.push(r.method());});
              await page.getByRole('button',{name:'转销售出库'}).tap();
              await modal.waitFor();
              await wrongUser();
              await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
              assert.deepEqual(reads,['GET']);
            }
            await page.getByRole('button',{name:'返回',exact:true}).tap();
            await row.waitFor();
            await page.locator('.filters summary').tap();
            await page.getByLabel('开始日期').fill(day);
            await page.getByRole('button',{name:'筛选',exact:true}).tap();
            await row.waitFor();
            await search.fill(num);
            await status.selectOption({label:waiting});
            await grant({['menu:'+key]:false});
            await trigger();
            await add.waitFor({state:'hidden'});
            await row.waitFor();
            assert.equal(await search.inputValue(),num);
            assert.equal(await status.inputValue(),waiting);
            assert.equal(await page.getByLabel('开始日期').inputValue(),day);
            assert.equal(await row.getAttribute('aria-current'),'true');
            await grant({['menu:'+queries[key]]:false});
            await trigger();
            await blocked(/权限/);
            await shot(page,'mobile-list-denied-'+key);
            await grant({});
            await retry.tap();
            await row.waitFor();
            assert.equal(await search.inputValue(),num);
            await add.waitFor();
            if (key==='sale_order') {
              await wrongUser();
              await row.waitFor();
              assert.equal(await search.inputValue(),num);
            }
            if (!purchase) {
              await contact(party,'另一客户');
              await refresh(endpoint);
              await page.getByText('暂无记录').waitFor();
              assert.equal(await row.count(),0);
              await contact('另一客户',party);
              await refresh(endpoint);
              await row.waitFor();
            }
            const amount=await stock();
            await api(endpoint+(quote?'/tosale':'/tobill'),{num,mdate:day});
            await refresh(endpoint);
            await page.getByText('暂无记录').waitFor();
            assert.equal(await status.inputValue(),waiting);
            await status.selectOption('');
            await row.locator('.status').filter({hasText:done}).waitFor();
            assert.equal(await search.inputValue(),num);
            assert.equal(await row.getAttribute('aria-current'),'true');
            assert.equal(await stock(),amount+(purchase?2:-2));
            await shot(page,'mobile-list-converted-'+key);
          } else {
            await open();
            await add.tap();
            const field=form.locator('.party .choice'), warehouse=form.locator('.doc-fields select').first();
            const qty=page.getByLabel('数量',{exact:true}), price=page.getByLabel('单价',{exact:true});
            const memo=form.locator('textarea'), item=form.locator('.doc-items article');
            const original=async()=>{
              await form.waitFor();
              assert.equal(await field.innerText(),party);
              assert.equal(await warehouse.inputValue(),'1');
              assert.equal(await qty.inputValue(),'4');
              assert.equal(await price.inputValue(),'6.25');
              assert.equal(await memo.inputValue(),'本单专用');
              assert.equal(await item.getAttribute('aria-current'),'true');
              assert.equal(await form.locator('.doc-total strong').innerText(),'¥25.00');
              assert.ok(await save.isEnabled());
            };
            await field.tap();
            await modal.locator('.choices button').filter({hasText:party}).tap();
            await warehouse.selectOption('1');
            await page.getByRole('button',{name:'添加商品'}).tap();
            await modal.locator('.choices button').filter({hasText:'RM-001'}).tap();
            await qty.fill('4');
            await price.fill('6.25');
            await memo.fill('本单专用');
            await original();
            assert.match(await item.innerText(),/库存 100/);
            await save.tap();
            await modal.waitFor();
            await grant({['menu:'+key]:false});
            await trigger();
            await blocked(/权限/);
            await shot(page,'mobile-draft-denied-'+key);
            await grant({});
            await retry.tap();
            await original();
            await field.tap();
            await modal.waitFor();
            const change=unavailable=>purchase?
              api('suppliers/'+supplier.id,{name:party,stop:unavailable?1:0},'PUT'):
              contact(unavailable?party:'另一客户',unavailable?'另一客户':party);
            await change(true);
            await trigger();
            await blocked(purchase?/供应商/:/客户/);
            await change(false);
            await retry.tap();
            await original();
            await api('warehouses/1',{name:'总仓库',stop:1},'PUT');
            await trigger();
            await blocked(/仓库/);
            await api('warehouses/1',{name:'总仓库',stop:0},'PUT');
            await retry.tap();
            await original();
            if (key==='sale_order') {
              await wrongUser();
              await original();
              const choices=`${url}/api/${opts}`;
              await page.route(choices,r=>r.abort('connectionreset'),{times:1});
              await trigger();
              await blocked(/连接失败/);
              await retry.tap();
              await original();
              await page.route(choices,r=>r.fulfill({json:{warehouses:[]}}),{times:1});
              await trigger();
              await blocked(/资料不完整/);
              await retry.tap();
              await original();
              for (const picking of [true,false]) {
                const path=picking?choices+'/products?*':choices;
                let release;
                const hold=new Promise(resolve=>release=resolve);
                await page.route(path,async route=>{
                  await hold;
                  await route.fulfill({json:picking?[{id:99,name:'过期商品',price:0}]:{partners:[],warehouses:[]}});
                },{times:1});
                try {
                  const [first]=await Promise.all([page.waitForRequest(path),
                    picking?page.getByRole('button',{name:'添加商品'}).tap():trigger()]);
                  await refresh(opts);
                  await original();
                  assert.equal(await modal.count(),0);
                  if (picking) {
                    await page.getByRole('button',{name:'添加商品'}).tap();
                    await modal.locator('.choices button').filter({hasText:'RM-001'}).waitFor();
                  }
                  release();
                  await (await first.response()).finished();
                  await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
                  if (picking) {
                    assert.equal(await modal.getByText('过期商品').count(),0);
                    await modal.getByRole('button',{name:'关闭'}).tap();
                  }
                  await original();
                } finally { release(); }
              }
            }
            await grant({'menu:stock':false});
            await refresh(opts);
            await original();
            assert.doesNotMatch(await item.innerText(),/库存/);
            await shot(page,'mobile-draft-restored-'+key);
            await grant({});
            if (key==='sale_order') {
              const path=`${url}/api/${endpoint}`;
              const message='单据未保存，请核对商品后重试';
              let release;
              const hold=new Promise(resolve=>release=resolve);
              await page.route(path,async route=>{
                await hold;
                await route.fulfill({status:422,json:{detail:message}});
              },{times:1});
              try {
                await save.tap();
                await Promise.all([page.waitForRequest(path),modal.getByRole('button',{name:'确认',exact:true}).tap()]);
                await trigger();
                await modal.waitFor({state:'hidden'});
                assert.equal(await save.count(),0);
                release();
                await original();
                assert.equal(await page.locator('header .form-note').textContent({timeout:1600}),message);
                await shot(page,'mobile-draft-save-rejected');
              } finally { release(); }
            }
          }
          assert.deepEqual(writes,!lists && key==='sale_order'?['POST']:[]);
          console.log('Verified mobile order',lists?'list':'draft',key);
        } catch (e) {
          await shot(page,'mobile-resume-failure-'+key);
          throw e;
        } finally { await page.close(); }
      }
      assert.equal(await stock(),before-(lists?2:0));
    }
    async function mobileOrderDetails() {
      const before=await stock();
      for (const kind of ['quote','sale','purchase']) {
        const quote=kind==='quote', purchase=kind==='purchase';
        const path=quote?'quote':'porder/'+kind;
        const label=quote?'销售报价':purchase?'采购订单':'销售订单';
        const body={wid:1,mdate:'2026-12-29',[quote?'customer':'partner']:purchase?'试用供应商':'试用客户',
          items:[{pid,qty:4,price:6.25}]};
        const {num}=await api(path,body), other=await api(path,body);
        const detail=await api(path+'/'+num), different=await api(path+'/'+other.num);
        assert.equal(detail.items[0].num,num);
        const replies=[different,{...detail,items:[...detail.items,...different.items]},
          {...detail,items:[null]},{...detail,items:[]},detail];
        const page=await mobileLogin(), writes=[];
        try {
          const target=`${url}/api/${path}/${num}`;
          await page.route(target,r=>r.fulfill({json:replies.shift()}));
          page.on('request',r=>{if (r.method()!=='GET') writes.push(r.method());});
          await page.locator('.group').getByRole('button',{name:label,exact:true}).tap();
          const convert=page.getByRole('button',{name:purchase?'转采购入库':'转销售出库'});
          for (let i=0;i<5;i++) {
            const trigger=i?page.getByRole('button',{name:'重试'}):page.locator('.rows .record').filter({hasText:num});
            await Promise.all([page.waitForResponse(target),trigger.tap()]);
            await page.locator('main .panel, main [role=alert]').first().waitFor();
            if (i===4) break;
            assert.equal(await convert.count(),0,`${label}: unexpected conversion for response ${i}`);
            assert.equal(await page.locator('main .panel').count(),0);
            assert.equal(await page.getByRole('alert').innerText(),'原单明细不匹配，请重新查询');
            if (i===0) await shot(page,'mobile-detail-blocked-'+kind);
          }
          await convert.waitFor();
          await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
          assert.deepEqual(replies,[]);
          await shot(page,'mobile-detail-verified-'+kind);
          await page.unroute(target);
          await convert.tap();
          const dialog=page.getByRole('dialog');
          await dialog.waitFor();
          await page.route(`${url}/api/mobile/workspace`,async route=>{
            const response=await route.fetch(), workspace=await response.json();
            workspace.rights[quote?'quote':kind+'_order'].write=false;
            await route.fulfill({json:workspace});
          },{times:1});
          await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
          await dialog.waitFor({state:'hidden'});
          await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
          assert.equal(await convert.count(),0);
          await page.getByRole('button',{name:'刷新'}).tap();
          await convert.waitFor();
          assert.deepEqual(writes,[]);
        } finally { await page.close(); }
      }
      assert.equal(await stock(),before);
      console.log('Verified mobile order detail numbers, mixed, null and empty rows, read-only retry and conversion rights on resume');
    }
    async function orderReceipts() {
      const username='order-writer', ids=new Set();
      await api('users',{username,password,realname:'订单制单员'});
      const user=(await api('users')).find(u=>u.username===username);
      await api(`users/${user.id}/perms`,{perms:{'menu:q_xs_order':false}},'PUT',user.expected);
      const cases=[['purchase','recover'],['sale','recover'],['quote','recover'],['purchase','legacy'],
        ['sale','no-query'],['quote','mismatch'],['sale','bad-response']];
      for (const mobile of [false,true]) for (const [kind,mode] of cases) {
        const limited=mode==='no-query', purchase=kind==='purchase', quote=kind==='quote';
        const key=quote?'quote':kind+'_order', endpoint=quote?'quote':'porder/'+kind;
        const label=quote?'销售报价':purchase?'采购订单':'销售订单', prefix=quote?'qo':'po';
        const party=purchase?'试用供应商':'试用客户', before=await stock();
        const name=limited?username:'admin', page=mobile?await mobileLogin(name):await login(name);
        const requests=[];
        const testBusy=quote && (mode==='recover' || mobile && mode==='mismatch');
        let release,received;
        const hold=new Promise(resolve=>release=resolve), posted=new Promise(resolve=>received=resolve);
        let form,submit,save,saved;
        try {
          if (mobile) {
            await page.locator('.group').getByRole('button',{name:label,exact:true}).click();
            if (!limited) await page.getByRole('button',{name:'新建'}).click();
            await page.locator('.party .choice').click();
            await page.locator('.choices button').filter({hasText:party}).click();
            await page.locator('.doc-fields select').first().selectOption('1');
            await page.getByRole('button',{name:'添加商品'}).click();
            await page.locator('.choices button').filter({hasText:'RM-001'}).click();
            await page.getByLabel('单价').fill('9');
            save=page.getByRole('button',{name:'确认保存'});
            await save.click();
            submit=page.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
          } else {
            form=await open(key,page);
            await form.locator(quote?'#qo_cust':'#be_partner').selectOption(party);
            await add(form);
            submit=save=form.locator(`#${prefix}_save`);
          }
          await page.route(new RegExp(`/api/${endpoint}(?:$|/receipt\\?)`),async route=>{
            const req=route.request(), response=await route.fetch(), data=await response.json();
            requests.push(req.method());
            assert.equal(response.status(),200);
            if (req.method()==='POST') {
              const body=req.postDataJSON();
              assert.match(body.request_id,/^[a-f0-9]{32}$/);
              assert.ok(!ids.has(body.request_id));
              ids.add(body.request_id);
              assert.equal(data.request_id,body.request_id);
              assert.equal(data.kind,key);
              assert.equal(data[quote?'customer':'partner'],party);
              assert.deepEqual(data.items,[{pid,qty:1,price:mobile?9:quote?0:purchase?10:12}]);
              saved=data;
              if (testBusy) {
                received();
                await hold;
              }
              if (mode==='legacy') return route.fulfill({json:{num:data.num,total:data.total}});
              if (mode==='bad-response') return route.fulfill({json:{...data,billnum:'XS20261231001'}});
              return route.abort('connectionreset');
            }
            assert.equal(new URL(req.url()).searchParams.get('request_id'),saved.request_id);
            assert.deepEqual(data,{...saved,replayed:true});
            if (mode==='mismatch') data.items[0].pid+=1;
            await route.fulfill({json:data});
          });
          await submit.click();
          if (testBusy) {
            await Promise.race([posted,new Promise((_,fail)=>setTimeout(()=>fail(new Error('Missing quote POST')),10000).unref())]);
            if (mobile) {
              await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
              await page.getByRole('dialog').waitFor({state:'hidden'});
              assert.equal(await save.count(),0);
              await page.getByRole('button',{name:'返回',exact:true}).tap();
              assert.equal(await page.locator('header h1').innerText(),'新建'+label);
            } else {
              await page.evaluate(()=>nav('products'));
              await open(key,page);
              await form.locator('#grid').waitFor();
              assert.ok(await save.isDisabled());
              assert.ok(await btn(form,'重置').isDisabled());
              assert.ok(await form.locator('#qo_cust').isDisabled());
              assert.ok(await form.locator('#be_items [data-field="price"]').isDisabled());
              await save.evaluate(b=>b.click());
            }
            assert.deepEqual(requests,['POST']);
            release();
          }
          if (limited || mode==='mismatch') {
            if (mobile) {
              await page.locator('header [role=status]').filter({hasText:'待核对'}).waitFor();
              const warning=page.getByRole('alert').filter({hasText:'提交结果未知'});
              await warning.waitFor();
              assert.match(await warning.innerText(),limited?/联系有查询权限的同事/:/先查询单据/);
              await page.route(`${url}/api/mobile/options/${key}`,r=>r.abort('connectionreset'),{times:1});
              await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
              await page.locator('main .empty [role=alert]').waitFor();
              assert.equal(await save.count(),0);
              await page.getByRole('button',{name:'重试',exact:true}).tap();
              await warning.waitFor();
              await page.locator('header [role=status]').filter({hasText:'待核对'}).waitFor();
              assert.equal(await page.locator('.toast').count(),0);
              assert.equal(await page.locator('.document :is(input,textarea):read-write,.document :is(button,select):enabled').count(),0);
              assert.equal(await page.getByLabel('单价').inputValue(),'9');
            } else {
              await form.locator('.entry-state').filter({hasText:'待核对'}).waitFor();
              assert.match(errors.pop(),limited?/联系有查询权限的同事/:/核对原单/);
              assert.equal(await btn(form,'单据查询').count(),limited?0:1);
              assert.equal(await form.locator(`#${prefix}_num`).inputValue(),'');
            }
            assert.ok(await save.isDisabled());
            await save.evaluate(b=>b.click());
          } else {
            const message=mode==='legacy'?'已保存':'已核实原单';
            if (mobile) {
              await page.locator('header [role=status]').filter({hasText:message}).waitFor();
              await page.locator('main .panel b').filter({hasText:saved.num}).first().waitFor();
              assert.equal(await page.locator('.toast').count(),0);
            } else {
              await form.locator('.entry-feedback').filter({hasText:message}).waitFor();
              await state(form,'已保存','打印');
              assert.equal(await form.locator(`#${prefix}_num`).inputValue(),saved.num);
              assert.ok(await save.isDisabled());
            }
          }
          if (!mobile) {
            await page.evaluate(()=>nav('products'));
            await open(key,page);
            await form.locator('#grid').waitFor();
            assert.equal(await form.locator(quote?'#qo_cust':'#be_partner').inputValue(),party);
            assert.ok(await save.isDisabled());
            assert.ok(await form.locator('#be_quick').isDisabled());
            assert.equal(await form.locator('.entry-state').innerText(),limited || mode==='mismatch'?'待核对':'已保存');
            await save.evaluate(b=>b.click());
          }
          assert.deepEqual(requests,limited || mode==='legacy'?['POST']:['POST','GET']);
          const rows=await api(endpoint);
          assert.deepEqual(rows.map(r=>r.num),[saved.num]);
          assert.equal(rows[0].status,quote?'待下单':purchase?'待入库':'待出库');
          assert.equal(await stock(),before);
          await shot(page,`source-${mobile?'mobile':'desktop'}-${kind}-${mode}`);
          await api(endpoint+'/'+saved.num,null,'DELETE');
          console.log('Verified order creation',kind,mobile?'mobile':'desktop',mode);
        } catch (e) {
          await shot(page,'source-check-failure');
          throw e;
        } finally { release(); await page.close(); }
      }
    }
    async function orderConversions() {
      for (const kind of ['purchase','sale','quote']) await checkConversion(kind);
      await checkConversion('quote',true);
      await checkConversion('sale',false,'wrong-lookup');
      await checkConversion('quote',true,'wrong-lookup');
    }
    async function checkConversion(kind,mobile=false,mode='lost') {
      const mismatch=mode.startsWith('wrong-');
      const purchase=kind==='purchase', quote=kind==='quote';
      const key=quote?'quote':kind+'_order', path=quote?'quote':'porder/'+kind;
      const query=queries[key], route=path+(quote?'/tosale':'/tobill');
      const party=purchase?'试用供应商':'试用客户', label=purchase?'转采购入库':'转销售出库';
      const data={mdate:'2026-11-30',wid:1,[quote?'customer':'partner']:party,items:[{pid,qty:2,price:5}]};
      const {num}=await api(path,data), before=await stock();
      const page=mobile?await mobileLogin():await login('admin',{timezoneId:'Asia/Shanghai'});
      try {
        let submit,row;
        if (mobile) {
          const entry=quote?'销售报价':purchase?'采购订单':'销售订单';
          await page.locator('.group').getByRole('button',{name:entry,exact:true}).click();
          await page.locator('.rows .record').filter({hasText:num}).click();
          await page.getByRole('button',{name:label}).click();
          const dialog=page.getByRole('dialog');
          assert.match(await dialog.innerText(),purchase?/增加库存并记应付/:/扣减库存并记应收/);
          submit=dialog.getByRole('button',{name:'确认',exact:true});
          if (!mismatch) await shot(page,'order-mobile-confirm-'+kind);
        } else {
          await page.clock.setFixedTime(new Date('2026-11-30T16:15:00Z'));
          const editor=await open(key,page);
          assert.equal(await editor.locator('#be_mdate').inputValue(),'2026-12-01');
          await btn(editor,'单据查询').click();
          const f=frame(page,query);
          await f.getByLabel('搜索单据').fill(num);
          row=f.locator('.el-table__row').filter({hasText:num}).first();
          submit=row.getByRole('button',{name:label});
          await submit.waitFor();
          const checkLayout=async compact=>{
            await row.locator(compact?'.ref-no + br + .state-label':'.cell > .state-label:first-child').waitFor();
            await row.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
            assert.equal(await row.locator('.state-label').innerText(),purchase?'待入库':quote?'待下单':'待出库');
            assert.ok(await row.evaluate(el=>{
              const actions=el.querySelector('.query-actions').getBoundingClientRect();
              const fields=[...el.querySelectorAll('.ref-no,.state-label')].map(e=>e.getBoundingClientRect());
              const rects=[...el.querySelectorAll('.query-actions button')].map(b=>b.getBoundingClientRect());
              return fields.length===2 && fields.every(r=>r.left>=0 && r.right<=actions.left) &&
                rects.length===3 && rects.every((r,i)=>r.top===rects[0].top && r.left>=actions.left &&
                  r.right<=innerWidth && (!i || rects[i-1].right<=r.left));
            }));
          };
          await checkLayout(false);
          if (!mismatch) await shot(page,'order-desktop-'+kind);
          if (!mismatch) {
            for (const width of [390,320]) {
              await page.setViewportSize({width,height:850});
              await checkLayout(true);
              if (purchase) await shot(page,'order-small-purchase-'+width);
            }
            await page.setViewportSize({width:1440,height:860});
            await checkLayout(false);
          }
        }
        if (mismatch) {
          const calls=[];
          let body;
          const wrong=()=>({kind,order_num:'other',request_id:body.request_id,billnum:'XS20261201001',
            total:10,mdate:body.mdate,replayed:true});
          await page.route(`${url}/api/${route}`,async r=>{
            body=r.request().postDataJSON();
            calls.push(r.request().method());
            if (mode==='wrong-source') return r.fulfill({json:wrong()});
            return r.abort('connectionreset');
          });
          await page.route(`${url}/api/order-receipt/${kind}?*`,r=>{
            calls.push(r.request().method());
            return r.fulfill({json:wrong()});
          });
          await submit.click();
          const locked=mobile?page.getByRole('button',{name:label}):row.getByRole('button',{name:'待核对'});
          await locked.waitFor();
          if (mobile) {
            await page.getByRole('alert').filter({hasText:'转单结果未确认'}).waitFor();
            assert.equal(await page.locator('.toast').count(),0);
            const detail=page.waitForResponse(`${url}/api/${path}/${num}`);
            await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
            await (await detail).finished();
            await page.getByRole('alert').filter({hasText:'转单结果未确认'}).waitFor();
          }
          assert.ok(await locked.isDisabled());
          await locked.evaluate(b=>b.click());
          assert.deepEqual(calls,['POST','GET']);
          assert.equal(await stock(),before);
          await shot(page,'order-mismatch-'+(mobile?'mobile':'desktop'));
        } else {
          const dest=await loseReply(page,route,submit,kind,mode==='recover-source');
          assert.match(dest,purchase?/^CG\d{11,}$/:/^XS\d{11,}$/);
          const {head}=await api((purchase?'purchase/':'sale/')+dest);
          if (mobile) {
            await page.locator('main .panel b').filter({hasText:dest}).first().waitFor();
            await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
          } else {
            assert.equal(head.mdate,'2026-12-01');
            await row.locator('.state-label.complete').waitFor();
            assert.equal(await row.locator('.query-actions button').count(),1);
          }
          assert.equal(head.total,10);
          assert.equal(await stock(),before+(purchase?2:-2));
          await shot(page,'order-recovered-'+(mobile?'mobile-':'desktop-')+kind);
        }
        console.log('Verified conversion',kind,mobile?'mobile':'desktop',mode);
      } catch (e) {
        await shot(page,'order-check-failure');
        throw e;
      } finally {
        await page.close();
      }
    }
    async function invoiceDesktop() {
      const page=await login('admin',{timezoneId:'Asia/Shanghai'});
      await page.clock.setFixedTime(new Date('2026-11-30T16:15:00Z'));
      const before=await stock(), balance=await cash();
      const f=await open('c_inv',page);
      const input=label=>f.locator('.vinv-form .el-form-item').filter({hasText:label}).locator('input').first();
      try {
        assert.equal(await input('开票日期').inputValue(),'2026-12-01');
        await f.locator('.vinv-form .el-select').click();
        await f.getByRole('option',{name:'试用客户',exact:true}).click();
        await input('发票金额').fill('0.1234567891');
        await input('发票号码').fill('DESK-01');
        const saved=await loseReply(page,'invoices',btn(f,'保存'),'客户发票');
        const row=f.locator('.vinv-table .el-table__row').filter({hasText:saved}).first();
        await row.waitFor();
        assert.match(await row.innerText(),/0\.1234567891/);
        assert.equal(await input('发票号码').inputValue(),'');
        const records=await api('invoices');
        assert.equal(records.filter(r=>r.invoicenum==='DESK-01').length,1);
        await shot(page,'invoice-desktop');
        const attempts=[];
        let request;
        await page.route(/\/api\/invoices(?:$|\/receipt\?)/,async route=>{
          attempts.push(route.request().method());
          if (route.request().method()==='POST') {
            request=route.request().postDataJSON();
            return route.abort('connectionreset');
          }
          return route.fulfill({json:{...request,num:saved,billnum:'XS-other',replayed:true}});
        });
        await input('发票金额').fill('5');
        await input('发票号码').fill('DESK-02');
        await btn(f,'保存').click();
        await btn(f,'待核对').waitFor();
        assert.ok(await btn(f,'待核对').isDisabled());
        assert.ok(await input('发票金额').isDisabled());
        await f.locator('.vinv-wrap .el-alert').filter({hasText:'发票登记结果未确认'}).waitFor();
        await f.locator('.entry-feedback').waitFor({state:'hidden'});
        await btn(f,'待核对').evaluate(el=>el.click());
        assert.equal(await input('发票号码').inputValue(),'DESK-02');
        assert.deepEqual(attempts,['POST','GET']);
        assert.deepEqual(await api('invoices'),records);
        assert.equal(await cash(),balance);
        assert.equal(await stock(),before);
        await shot(page,'invoice-mismatch');
        console.log('Verified desktop invoice, local month boundary and wrong linked bill rejection');
      } finally {
        await page.close();
      }
    }
    async function invoiceFallback() {
      const page=await login('admin');
      await page.route(/\/static\/vue_invoice\.js/,r=>r.fulfill({contentType:'application/javascript',body:''}));
      try {
        const f=await open('s_inv',page);
        await f.locator('#iv_partner').selectOption('试用供应商');
        assert.equal(await f.locator('.paired-fields label[for="iv_amount"] + input').count(),1);
        await f.locator('#iv_amount').fill('9.25');
        await f.locator('#iv_invoicenum').fill('FALLBACK-01');
        const saved=await loseReply(page,'invoices',btn(f,'保存'),'供应商发票');
        await f.locator('#iv_list tr').filter({hasText:saved}).waitFor();
        assert.equal(await f.locator('#iv_invoicenum').inputValue(),'');
        assert.equal((await api('invoices')).filter(r=>r.invoicenum==='FALLBACK-01').length,1);
        await shot(page,'invoice-fallback');
        console.log('Verified fallback supplier invoice after lost response');
      } finally {
        await page.close();
      }
    }
    async function invoiceMobile(side) {
      const page=await mobileLogin();
      const sale=side==='sale', kind=sale?'客户发票':'供应商发票';
      const now=new Date(), mdate=new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
      const source=await api(side,{wid:1,mdate,items:[{pid,qty:1,price:15}],
        [sale?'customer':'supplier']:sale?'试用客户':'试用供应商'});
      const before=await stock(), balance=await cash();
      try {
        await page.locator('.group').getByRole('button',{name:sale?'销售出库':'采购入库',exact:true}).click();
        await page.locator('button.record').filter({hasText:source.num}).first().click();
        await page.getByRole('button',{name:'登记发票'}).click();
        assert.equal(await page.getByLabel('关联单号').inputValue(),source.num);
        const number='PHONE-'+side;
        await page.getByLabel('发票号码').fill(number);
        await page.getByPlaceholder('最多 10 位小数').fill('0.1234567891');
        await page.getByRole('button',{name:'确认保存'}).click();
        const saved=await loseReply(page,'invoices',page.getByRole('dialog').getByRole('button',{name:'确认',exact:true}),kind);
        await page.locator('main .panel b').filter({hasText:saved}).first().waitFor();
        await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
        await page.locator('dd').filter({hasText:source.num}).waitFor();
        const rows=(await api('invoices')).filter(r=>r.invoicenum===number);
        assert.equal(rows.length,1);
        assert.deepEqual([rows[0].num,rows[0].billnum,rows[0].amount],[saved,source.num,0.1234567891]);
        assert.equal(await stock(),before);
        assert.equal(await cash(),balance);
        await shot(page,'invoice-mobile-'+side);
        console.log('Verified mobile invoice after lost reply',kind);
      } finally {
        await page.close();
      }
    }
    async function mobileInvoiceSummary() {
      const page=await mobileLogin();
      try {
        const partner='本期补票单位';
        await api('customers',{name:partner});
        await api('invoices',{itype:'客户发票',partner,amount:12.34,invoicenum:'FP-034',mdate:'2026-12-01'});
        await page.locator('.group').getByRole('button',{name:'应收对账',exact:true}).click();
        const row=page.locator('button.record').filter({hasText:partner});
        await row.getByText('已开票 ¥12.34',{exact:true}).waitFor();
        assert.equal(await row.locator('strong').innerText(),'¥0.00');
        await shot(page,'invoice-mobile-summary');
        console.log('Verified mobile invoice-only summary with zero balance');
      } finally {
        await page.close();
      }
    }
    async function wrongMobileInvoice() {
      const page=await mobileLogin(), attempts=[];
      let request;
      try {
        await page.locator('.group').getByRole('button',{name:'客户发票',exact:true}).click();
        await page.getByRole('button',{name:'新建'}).click();
        await page.locator('.party .choice').click();
        await page.locator('.choices button').filter({hasText:'试用客户'}).click();
        await page.getByLabel('发票号码').fill('PHONE-03');
        await page.getByPlaceholder('最多 10 位小数').fill('1.25');
        await page.route(/\/api\/invoices(?:$|\/receipt\?)/,async route=>{
          attempts.push(route.request().method());
          if (route.request().method()==='POST') {
            request=route.request().postDataJSON();
            return route.fulfill({status:502,body:'{}'});
          }
          return route.fulfill({json:{...request,num:'KP20261229001',invoicenum:'PHONE-04',replayed:true}});
        });
        const save=page.getByRole('button',{name:'确认保存'});
        await save.click();
        await page.getByRole('dialog').getByRole('button',{name:'确认',exact:true}).click();
        await page.locator('main .warning').filter({hasText:'提交结果未知'}).waitFor();
        await page.locator('.toast').waitFor({state:'hidden'});
        assert.ok(await save.isDisabled());
        assert.ok(!await page.getByLabel('发票号码').isEditable());
        assert.equal(await page.getByLabel('发票号码').inputValue(),'PHONE-03');
        await save.evaluate(el=>el.click());
        assert.deepEqual(attempts,['POST','GET']);
        await shot(page,'invoice-mobile-mismatch');
        console.log('Verified mobile invoice locks on mismatched invoice number');
      } finally {
        await page.close();
      }
    }
    async function returnDateAndMismatch() {
      const page = await login('admin',{timezoneId:'Asia/Shanghai'});
      await page.clock.setFixedTime(new Date('2026-11-30T16:15:00Z'));
      const before = await stock();
      const attempts = [];
      await page.route(/\/api\/(?:purchase_return$|trade-receipt\/purchase_return\?)/,async route=>{
        const req = route.request();
        attempts.push(req.method());
        if (req.method()==='POST') return route.abort('connectionreset');
        const id = new URL(req.url()).searchParams.get('request_id');
        await route.fulfill({json:{num:'CT20261201001',total:99,kind:'purchase_return',request_id:id,replayed:true}});
      });
      try {
        const sale = await open('sale_return',page);
        assert.equal(await sale.locator('#be_mdate').inputValue(),'2026-12-01');
        const f = await open('purchase_return',page);
        assert.equal(await f.locator('#b_date').inputValue(),'2026-12-01');
        await f.locator('#b_partner').fill('试用供应商');
        await add(f);
        await btn(f,'保存').click();
        await state(f,'待核对','单据查询');
        assert.equal(returnWarnings,1);
        assert.ok(await f.locator('#ret_save').isDisabled());
        await f.locator('#ret_save').evaluate(el=>el.click());
        assert.deepEqual(attempts,['POST','GET']);
        assert.equal(await f.locator('#ret_num').inputValue(),'');
        assert.equal(await f.locator('#b_partner').inputValue(),'试用供应商');
        assert.equal(await stock(),before);
        await shot(page,'return-unconfirmed');
        console.log('Verified local month boundary and mismatched return receipt lock');
      } finally {
        await page.close();
      }
    }
    async function financePicker() {
      const username='account-picker';
      await api('users',{username,password,realname:'收款员'});
      const page=await login(username);
      const permissions=async visible=>{
        const actor=(await api('users')).find(r=>r.username===username);
        await api(`users/${actor.id}/perms`,{perms:{'menu:bank_accounts':visible}},'PUT',actor.expected);
      };
      try {
        const before=await cash(), account='备用金账户';
        const f=await open('shoukuan',page);
        await f.locator('#b_account').selectOption(account);
        const selected=f.locator('#b_account option:checked');
        const label=`${account} (余额${before.toFixed(2)})`;
        assert.equal(await selected.innerText(),label);
        await f.locator('#b_partner').selectOption('试用客户');
        await f.locator('#b_amount').fill('2.50');
        await permissions(false);
        const [save,choices]=await Promise.all([
          page.waitForResponse(r=>r.url()===url+'/api/bank/bill' && r.request().method()==='POST'),
          page.waitForResponse(r=>r.url()===url+'/api/bank/accounts'),
          btn(f,'保存').click()
        ]);
        const {num}=await save.json();
        assert.ok(num);
        const remove=f.locator(`#bblist button[data-del="${num}"]`);
        await remove.waitFor();
        const rows=await choices.json();
        assert.ok(rows.length && rows.every(r=>Object.keys(r).sort().join(',')==='name,stop'));
        assert.equal(await f.locator('#b_account').inputValue(),account);
        assert.equal(await selected.innerText(),account);
        assert.equal(await cash(),before+2.5);
        await shot(page,'receipt-picker-restricted');
        await permissions(true);
        reverseNum=num;
        await remove.click();
        await remove.waitFor({state:'detached'});
        assert.equal(await selected.innerText(),label);
        assert.equal(await cash(),before);
        assert.ok(!(await cashEntries()).some(r=>r.num===num));
        console.log('Verified live bank account picker redaction, collection and reversal');
      } finally {
        reverseNum='';
        await page.close();
      }
    }
    async function bankLostReply(key,kind,sign) {
      const f = await open(key);
      const before = await cash(), count = (await cashEntries()).length;
      await f.locator('#b_account').selectOption('备用金账户');
      if (key==='bankaccess') await f.locator('#ba_type').selectOption(kind);
      if (key==='zhuanzhang') await f.locator('#b_ato').selectOption('现金账户');
      if (key==='shoukuan' || key==='fukuan') await f.locator('#b_partner').selectOption(key==='shoukuan'?'试用客户':'试用供应商');
      await f.locator('#b_amount').fill('15.25');
      const num = await loseReply(pc,'bank/bill',btn(f,'保存'),kind);
      await f.locator('#ba_list tr,#bblist tr').filter({hasText:num}).waitFor();
      assert.equal(await f.locator('#b_amount').inputValue(),'0');
      assert.equal(await f.locator('#b_account').inputValue(),'备用金账户');
      if (key==='bankaccess') assert.equal(await f.locator('#ba_type').inputValue(),kind);
      if (key==='zhuanzhang') assert.equal(await f.locator('#b_ato').inputValue(),'现金账户');
      if (key==='shoukuan' || key==='fukuan') assert.equal(await f.locator('#b_partner').inputValue(),'');
      assert.equal(await cash(),before+sign*15.25);
      assert.equal(await f.locator('#b_account option:checked').innerText(),`备用金账户 (余额${(before+sign*15.25).toFixed(2)})`);
      const rows = await cashEntries();
      assert.equal(rows.length,count+1);
      assert.equal(rows.filter(r=>r.num===num).length,1);
      if (key==='bankaccess' && sign===1) await shot(pc,'bank-access-recovered');
      if (key==='bankaccess' || key==='zhuanzhang') {
        reverseNum=num;
        const del=f.locator(`button[data-del="${num}"]`);
        await del.click();
        await del.waitFor({state:'detached'});
        reverseNum='';
        assert.equal(await cash(),before);
        assert.equal(await f.locator('#b_account option:checked').innerText(),`备用金账户 (余额${before.toFixed(2)})`);
        assert.equal((await cashEntries()).length,count);
      }
      console.log('Verified desktop funds after lost reply',kind);
    }
    async function wrongBankReceipt() {
      const f = await open('shoukuan');
      await f.locator('#b_partner').selectOption('试用客户');
      await f.locator('#b_amount').fill('15');
      const attempts = [];
      const reject = async route=>{
        attempts.push(route.request().method());
        if (route.request().method()==='POST') return route.abort('connectionreset');
        const id = new URL(route.request().url()).searchParams.get('request_id');
        await route.fulfill({json:{num:'SK-wrong',amount:16,request_id:id,btype:'收款单',replayed:true}});
      };
      const intercept = /\/api\/bank\/(?:bill$|receipt\?)/;
      await pc.route(intercept,reject);
      try {
        await btn(f,'保存').click();
        await btn(f,'待核对').waitFor();
        assert.equal(fundsWarnings,1);
        assert.ok(await f.locator('#bb_save').isDisabled());
        await f.locator('#bb_save').evaluate(el=>el.click());
        assert.deepEqual(attempts,['POST','GET']);
        assert.equal(await f.locator('#b_amount').inputValue(),'15');
        console.log('Verified mismatched bank receipt blocks second save');
      } finally {
        await pc.unroute(intercept,reject);
      }
    }
    async function mobileLogin(username='admin') {
      const page = await browser.newPage({viewport:{width:390,height:850},hasTouch:true});
      page.setDefaultTimeout(9000);
      page.on('pageerror',e=>errors.push(e.message));
      await page.goto(url+'/m');
      await page.getByPlaceholder('请输入账号').fill(username);
      await page.getByPlaceholder('请输入密码').fill(password);
      await page.getByRole('button',{name:'登录',exact:true}).click();
      return page;
    }
    async function mobileBankReply(label,key,kind,sign) {
      const page = await mobileLogin();
      await page.locator('.group').getByRole('button',{name:label,exact:true}).click();
      await page.getByRole('button',{name:'新建'}).click();
      if (kind==='收入') {
        await page.getByLabel('收支类别').fill('运费');
      } else {
        await page.locator('.party .choice').click();
        await page.locator('.choices button').filter({hasText:sign>0?'试用客户':'试用供应商'}).click();
      }
      const before = await cash(), count = (await cashEntries()).length;
      await page.locator('.doc-fields select').first().selectOption({label:'备用金账户'});
      await page.getByPlaceholder('最多 10 位小数').fill('15.25');
      await page.getByRole('button',{name:'确认保存'}).click();
      const num = await loseReply(page,key,page.getByRole('dialog').getByRole('button',{name:'确认',exact:true}),kind);
      await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
      await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
      assert.equal(await page.locator('.toast').count(),0);
      assert.equal(await cash(),before+sign*15.25);
      const rows = await cashEntries();
      assert.equal(rows.length,count+1);
      assert.equal(rows.filter(r=>r.num===num).length,1);
      await shot(page,'mobile-funds-'+key.replace('/','-'));
      await page.close();
      console.log('Verified mobile funds after lost reply',kind);
    }
    async function stockReportScope() {
      const username='stock-writer', labels={check:'库存盘点',transfer:'库存调拨',baoyi:'库存报溢',baosun:'库存报损'};
      await api('users',{username,password,realname:'库存制单员'});
      const operator=async ()=>(await api('users')).find(u=>u.username===username);
      const reports=async enabled=>{
        const u=await operator();
        await api(`users/${u.id}/perms`,{perms:{reports:enabled}},'PUT',u.expected);
      };
      await reports(false);
      const before=await stock();
      const {num}=await api('transfer',{mdate:'2026-12-01',wid_from:1,wid_to:2,items:[{pid,qty:1}]});
      const page=await login(username), phone=await mobileLogin(username);
      const menu=key=>phone.locator('.group').getByRole('button',{name:labels[key],exact:true});
      const refresh=phone.getByRole('button',{name:'刷新',exact:true});
      const reads=[];
      phone.on('dialog',d=>d.accept());
      phone.on('request',r=>{
        const path=new URL(r.url()).pathname;
        if (/^\/api\/(miscq|misc\/baoyi|misc\/baosun|mobile\/document\/)/.test(path)) reads.push(path);
      });
      try {
        for (const key of Object.keys(labels)) {
          assert.equal(await page.evaluate(k=>navGuard(k,true),queries[key]),false);
          const f=await open(key,page);
          await btn(f,'保存').waitFor();
          for (const name of ['单据查询','审核','反审','打印']) assert.equal(await btn(f,name).count(),0,key+' '+name);
          await menu(key).click();
          await phone.locator('form.document').waitFor();
          assert.equal(await phone.locator('header h1').innerText(),'新建'+labels[key]);
          if (key==='transfer') {
            await shot(page,'desktop-stock-entry-only');
            await shot(phone,'mobile-stock-entry-only');
          }
          await phone.getByRole('button',{name:'返回',exact:true}).click();
          await menu(key).waitFor();
        }
        assert.deepEqual(reads,[]);
        await reports(true);
        await Promise.all([phone.waitForResponse(url+'/api/mobile/workspace'),refresh.click()]);
        await menu('transfer').click();
        await phone.locator('.rows .record').filter({hasText:num}).click();
        await phone.getByRole('button',{name:'确认审核',exact:true}).waitFor();
        assert.deepEqual(reads,['/api/miscq','/api/mobile/document/transfer/'+num]);
        await reports(false);
        await refresh.click();
        await phone.getByRole('alert').filter({hasText:'当前账号没有该操作权限'}).waitFor();
        assert.equal(await phone.getByText(num,{exact:true}).count(),0);
        assert.equal(await phone.getByRole('button',{name:'确认审核'}).count(),0);
        assert.equal(reads.length,2);
        assert.equal((await api('miscq/'+num)).head.audit,'待审核');
        await shot(phone,'mobile-stock-revoked');
        console.log('Verified four stock entry-only forms, restored query and live revocation');
      } finally {
        await page.close();
        await phone.close();
        await api('miscq/'+num,null,'DELETE');
        assert.equal(await stock(),before);
      }
    }
    async function miscReceipts() {
      for (const [key,delta] of Object.entries(miscDeltas)) {
        const page=await login('admin'), before=await stock(), route='misc/'+key;
        try {
          const f=await open(key,page);
          await add(f);
          const reason=key.startsWith('w')?'加工厂甲':'原料核对';
          await f.locator('#be_reason').fill(reason);
          const num=await loseReply(page,route,btn(f,'保存'));
          await state(f,'已保存','单据查询');
          assert.equal(await f.locator('#be_num').inputValue(),num);
          assert.equal(await stock(),before+delta);
          const {head}=await api(route+'/'+num);
          assert.equal(head.reason,reason);
          assert.equal(head.partner,reason);
          await shot(page,'desktop-receipt-'+key);
          await api(route+'/'+num,null,'DELETE');
          assert.equal(await stock(),before);
          console.log('Verified immediate posting after lost reply',key);
        } finally {
          await page.close();
        }
        if (['scrt','baoyi','baosun'].includes(key)) await mobileLostReply(key);
        await wrongStockReceipt(key);
      }
      await miscWithoutQuery('wailiao');
      await mobileLostReply('scrt',true);
    }
    async function deleteStockTestDoc(key,num) {
      const path=(key==='transfer'?'miscq':'misc/'+key)+'/'+num;
      const head=reviewedMisc.includes(key)?(await api(path)).head:null;
      if (head) assert.equal(head.audit,'待审核');
      await api(path,null,'DELETE',head?.expected);
    }
    async function reviewBeforeReceipt(key,reopen) {
      const page=await login('admin'), before=await stock(), requests=[];
      let saved,approved;
      try {
        const f=await open(key,page);
        await add(f);
        const audit=(status,expected)=>api(`misc/${key}/${saved.num}/audit`,{status},'POST',expected);
        await page.route(new RegExp(`/api/misc/${key}(?:$|/receipt\\?)`),async route=>{
          requests.push(route.request().method());
          if (route.request().method()==='GET') return route.continue();
          saved=await (await route.fetch()).json();
          approved=await audit('已审核',saved.expected);
          if (reopen) await audit('待审核',approved.expected);
          await route.abort('connectionreset');
        });
        await btn(f,'保存').click();
        await state(f,'原单已修改','单据查询');
        assert.deepEqual(requests,['POST','GET']);
        assert.equal(await f.locator('#be_num').inputValue(),saved.num);
        for (const action of ['审核','反审','保存']) assert.ok(await btn(f,action).isDisabled());
        assert.equal(await stock(),before+(reopen?0:key==='misc_in'?1:-1));
        if (!reopen) await audit('待审核',approved.expected);
        await deleteStockTestDoc(key,saved.num);
        assert.equal(await stock(),before);
        console.log('Verified stale confirmation after review before receipt',key,{reopen});
      } finally {
        await page.close();
      }
    }
    async function miscWithoutQuery(key) {
      const username='maker-'+key;
      await api('users',{username,password,realname:'库存制单员'});
      const id=(await api('users')).find(r=>r.username===username).id;
      await api(`users/${id}/perms`,{perms:{['menu:'+queries[key]]:false}},'PUT');
      const page=await login(username), before=await stock(), requests=[];
      let num;
      try {
        const f=await open(key,page);
        await add(f);
        assert.equal(await btn(f,'单据查询').count(),0);
        await page.route(new RegExp(`/api/misc/${key}(?:$|/receipt\\?)`),async route=>{
          requests.push(route.request().method());
          if (route.request().method()!=='POST') return route.abort();
          const result=await (await route.fetch()).json();
          assert.equal(result.expected,undefined);
          num=result.num;
          await route.abort('connectionreset');
        });
        await btn(f,'保存').click();
        await f.locator('.entry-state').filter({hasText:'待核对'}).waitFor();
        assert.match(errors.pop(),/保存结果未确认/);
        assert.ok(await f.locator('#ms_save').isDisabled());
        assert.deepEqual(requests,['POST']);
        assert.equal(await stock(),before+(miscDeltas[key]??0));
        await deleteStockTestDoc(key,num);
        assert.equal(await stock(),before);
        console.log('Verified no lookup or resubmit without query permission',key);
      } finally {
        await page.close();
      }
    }
    async function transferKeyman() {
      const before=await stock(), name='二仓小林';
      for(const mode of ['mismatch','readback','lookup']){
        const page=await login('admin'), f=await open('transfer',page);
        try{
          await f.locator('#tr_to').selectOption({label:'备用仓库'});
          await f.locator('#tr_keyman').fill(name);
          await add(f);
          const methods=[];
          let num;
          await page.route(/\/api\/transfer(?:$|\/receipt\?)/,async route=>{
            methods.push(route.request().method());
            const data=await (await route.fetch()).json();
            num=data.num;
            assert.equal(data.keyman,name);
            if(mode==='mismatch'){
              if(methods.length===1)delete data.keyman;
              else data.keyman='另一人';
            }
            await route.fulfill({json:data});
          });
          const mismatch=()=>page.route(/\/api\/miscq\/DB\d+$/,async route=>{
            const data=await (await route.fetch()).json();
            data.head.keyman='另一人';
            await route.fulfill({json:data});
          },{times:1});
          if(mode==='readback')await mismatch();
          await btn(f,'保存').click();
          if(mode==='lookup'){
            await state(f,'待审核','审核');
            await print(f,num,page);
            await btn(f,'单据查询').click();
            const list=frame(page,queries.transfer), keyword=list.locator('#mq_kw');
            const row=list.locator('#mq_master tr[data-i]').filter({hasText:num});
            await row.waitFor();
            await keyword.fill('其他人');
            await list.locator('#mq_go').click();
            await list.getByText('无单据',{exact:true}).waitFor();
            await keyword.fill('小林');
            await keyword.press('Enter');
            assert.match(await row.innerText(),/二仓小林/);
            await mismatch();
            await row.click();
            await list.locator('#mq_detail').filter({hasText:'经手人不匹配'}).waitFor();
            assert.ok(await btn(list,'审核').isDisabled());
            assert.ok(await list.locator('#mq_del').isDisabled());
            await row.click();
            await list.locator('#mq_detail table').waitFor();
            assert.ok(await btn(list,'审核').isEnabled());
            await download(list,'miscq',{kw:'小林',btype:'调拨'},page);
          }else{
            await state(f,mode==='mismatch'?'待核对':'载入失败','单据查询');
            if(mode==='mismatch')assert.match(errors.pop(),/调拨结果未确认/);
            for(const id of ['tr_save','tr_audit','tr_print'])assert.ok(await f.locator('#'+id).isDisabled());
          }
          assert.deepEqual(methods,mode==='mismatch'?['POST','GET']:['POST']);
          assert.equal((await api('miscq/'+num)).head.keyman,name);
          assert.equal(await stock(),before-1);
          await shot(page,'transfer-'+mode);
          if(mode==='lookup'){
            const list=frame(page,queries.transfer);
            await list.locator('#mq_kw').fill('调拨员乙');
            assert.equal(await list.locator('#mq_master tr[data-i],#mq_detail table').count(),0);
            assert.ok(await btn(list,'审核').isDisabled());
            assert.ok(await list.locator('#mq_del').isDisabled());
            assert.ok(await list.locator('[data-act="exp"]').isDisabled());
          }
          await deleteStockTestDoc('transfer',num);
          assert.equal(await stock(),before);
        }finally{await page.close();}
      }
      for(const legacy of [true,false]){
        const page=await mobileLogin();
        try{
          if(legacy)await page.route(url+'/api/mobile/options/transfer',async route=>{
            const data=await (await route.fetch()).json();
            delete data.transfer_keyman;
            await route.fulfill({json:data});
          });
          await page.locator('.group').getByRole('button',{name:'库存调拨',exact:true}).click();
          await page.getByRole('button',{name:'新建'}).click();
          const fields=page.locator('.doc-fields'), handler=fields.getByLabel('经手人',{exact:true});
          await fields.locator('select').first().selectOption('1');
          await fields.locator('select').nth(1).selectOption('2');
          if(legacy)assert.equal(await handler.count(),0);
          else await handler.fill('');
          await page.getByRole('button',{name:'添加商品'}).click();
          await page.locator('.choices button').filter({hasText:'RM-001'}).click();
          await page.getByRole('button',{name:'确认保存'}).click();
          const dialog=page.getByRole('dialog');
          assert.doesNotMatch(await dialog.innerText(),/经手人/);
          const [post]=await Promise.all([
            page.waitForResponse(url+'/api/transfer'),
            dialog.getByRole('button',{name:'确认',exact:true}).click()
          ]);
          assert.equal(post.request().postDataJSON().keyman,legacy?undefined:'');
          const {num}=await post.json();
          await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
          assert.equal((await api('miscq/'+num)).head.keyman,null);
          await deleteStockTestDoc('transfer',num);
          assert.equal(await stock(),before);
        }finally{await page.close();}
      }
      console.log('Verified transfer keyman print, export, readback, mismatches, legacy and empty name');
    }
    async function mobileLostReply(key,mismatch=false) {
      const page = await mobileLogin();
      const sale = key.startsWith('sale');
      const incoming = key==='prod_in', transfer=key==='transfer', reviewed=reviewedMisc.includes(key);
      const misc=reviewed || ['scrt','baoyi','baosun'].includes(key);
      const labels = {sale:'销售出库',purchase:'采购入库',sale_return:'销售退货',purchase_return:'采购退货',prod_in:'生产入库',
        transfer:'库存调拨',scrt:'生产退料',baoyi:'库存报溢',baosun:'库存报损',misc_in:'其它入库',misc_out:'其它出库'};
      await page.locator('.group').getByRole('button',{name:labels[key],exact:true}).click();
      await page.getByRole('button',{name:'新建'}).click();
      if (incoming) {
        await page.locator('.doc-fields label').filter({hasText:'部门'}).locator('select').selectOption(dept.name);
      } else if (!transfer && !misc) {
        await page.locator('.party .choice').click();
        await page.locator('.choices button').filter({hasText:sale?'试用客户':'试用供应商'}).click();
      }
      await page.locator('.doc-fields select').first().selectOption('1');
      if (transfer) {
        await page.locator('.doc-fields select').nth(1).selectOption({label:'备用仓库'});
        await page.locator('.doc-fields').getByLabel('经手人',{exact:true}).fill('二仓小林');
      }
      await page.getByRole('button',{name:'添加商品'}).click();
      await page.locator('.choices button').filter({hasText:'RM-001'}).click();
      await page.getByRole('button',{name:'确认保存'}).click();
      const before = await stock();
      const path=incoming?'production/in_batch':misc?'misc/'+key:key;
      const confirm=page.getByRole('dialog').getByRole('button',{name:'确认',exact:true});
      if (mismatch) {
        const requests=[];
        let num;
        await page.route(new RegExp(`/api/${path}(?:$|/receipt\\?)`),async route=>{
          requests.push(route.request().method());
          const response=await route.fetch();
          if (route.request().method()==='POST') return route.abort('connectionreset');
          const receipt=await response.json();
          num=receipt.num;
          await route.fulfill({json:transfer?{...receipt,keyman:'别人'}:reviewed?{...receipt,expected:'invalid'}:{...receipt,plan_num:'other'}});
        });
        await confirm.click();
        await page.locator('.warning').filter({hasText:'提交结果未知'}).waitFor();
        assert.ok(await page.getByRole('button',{name:'确认保存'}).isDisabled());
        assert.deepEqual(requests,['POST','GET']);
        assert.equal(await stock(),before+(transfer?-1:miscDeltas[key]??0));
        await shot(page,'mobile-unconfirmed-'+key);
        await page.close();
        await deleteStockTestDoc(key,num);
        assert.equal(await stock(),before);
        console.log('Verified mobile mismatch locks save',key);
        return;
      }
      const num = await loseReply(page,path,confirm);
      await page.locator('main .panel b').filter({hasText:num}).first().waitFor();
      if(transfer)await page.locator('main .panel').first().getByText('二仓小林',{exact:true}).waitFor();
      if (reviewed) await page.locator('.status').filter({hasText:'待审核'}).first().waitFor();
      assert.equal(await stock(),incoming || reviewed?before:before+(['sale','purchase_return','transfer','baosun'].includes(key)?-1:1));
      await page.locator('header [role=status]').filter({hasText:'已核实原单'}).waitFor();
      await shot(page,'mobile-receipt-'+key);
      await page.close();
      if (transfer || misc) {
        await deleteStockTestDoc(key,num);
        assert.equal(await stock(),before);
      }
      console.log('Verified mobile receipt after lost reply',key);
    }
    async function wrongStockReceipt(key) {
      const page=await login('admin'), f=await open(key,page), transfer=key==='transfer';
      const reviewed=reviewedMisc.includes(key), misc=reviewed || key in miscDeltas;
      const requests=[], before=await stock();
      let num;
      try {
        if (transfer) await f.locator('#tr_to').selectOption({label:'备用仓库'});
        else if (!misc) {
          await f.locator('#pi_dept').selectOption(dept.name);
          await f.locator('#be_keyman').selectOption('装配一组');
        }
        await add(f);
        const intercept=misc?new RegExp(`/api/misc/${key}(?:$|/receipt\\?)`):
          transfer?/\/api\/transfer(?:$|\/receipt\?)/:/\/api\/production\/(?:in_batch$|in-receipt\?)/;
        await page.route(intercept,async route=>{
          requests.push(route.request().method());
          const response=await route.fetch();
          if (route.request().method()==='POST') return route.abort('connectionreset');
          const receipt=await response.json();
          num=receipt.num;
          if (transfer) [receipt.wid_from,receipt.wid_to]=[receipt.wid_to,receipt.wid_from];
          else if (key==='wailiao') receipt.partner='加工厂乙';
          else if (key==='watui') receipt.num='WR'+num.slice(2);
          else if (key==='wairu') receipt.kind='watui';
          else if (key==='misc_in') receipt.kind='misc_out';
          else if (key==='misc_out') receipt.audit='未知';
          else if (misc) receipt.total+=1;
          else {
            receipt.items[0].qty=3;
            receipt.total=30;
          }
          await route.fulfill({json:receipt});
        });
        await btn(f,'保存').click();
        await state(f,'待核对','单据查询');
        assert.match(errors.pop(),misc?/保存结果未确认/:transfer?/调拨结果未确认/:/生产入库结果未确认/);
        const save=f.locator(misc?'#ms_save':transfer?'#tr_save':'#pi_save');
        assert.ok(await save.isDisabled());
        if (!misc || reviewed) assert.ok(await btn(f,'审核').isDisabled());
        await save.evaluate(el=>el.click());
        assert.deepEqual(requests,['POST','GET']);
        assert.equal(await stock(),before+(transfer?-1:miscDeltas[key]??0));
        if (transfer || misc) {
          await deleteStockTestDoc(key,num);
          assert.equal(await stock(),before);
        }
        console.log('Verified mismatched receipt locks save',key);
      } finally {
        await page.close();
      }
    }
    async function cycle(key) {
      const f = await open(key);
      const before = await stock();
      assert.equal(await btn(f,'审核').isDisabled(),true);
      assert.equal(await btn(f,'反审').isDisabled(),true);
      if (key==='prod_out') await shot(pc,'prod-out-new');
      if (key==='check') {
        await f.locator('#load_check').click();
        await f.locator('#bill_items input').first().fill(String(before+1));
      } else if (['purchase','sale'].includes(key)) {
        await f.locator('.vb-wrap').evaluate((_,pid)=>{
          window.__BILL_VM.onPick(pid);
          window.__BILL_VM.h.pay_account='备用金账户';
          window.__BILL_VM.h.partner=window.__BILL_VM.kind==='sale'?'试用客户':'试用供应商';
        },pid);
        if (key==='sale') {
          const price = f.locator('.vb-table [aria-label="单价"]').first();
          const original = await price.inputValue();
          const funds = await cash();
          await price.fill('0');
          await btn(f,'保存').click();
          await f.locator('.el-message').filter({hasText:'第 1 行单价为 0，系统取价为 12'}).waitFor();
          assert.equal(errors.pop(),'/api/sale 409');
          assert.equal(await stock(),before);
          assert.equal(await cash(),funds);
          await state(f,'待保存','保存');
          await price.fill(original);
          console.log('Verified sale price conflict before posting');
        }
        await f.locator('.vb-foot [aria-label="'+(key==='sale'?'已收':'已付')+'"]').fill('5');
      } else {
        if (key==='prod_out') {
          await f.locator('#po2_dept').selectOption(String(dept.id));
          await f.locator('#po2_receiver').selectOption('装配一组');
        }
        if (key==='prod_in') {
          await f.locator('#pi_dept').selectOption(dept.name);
          await f.locator('#be_keyman').selectOption('装配一组');
        }
        if (key==='transfer') {
          await f.locator('#tr_to').selectOption({label:'备用仓库'});
          await f.locator('#tr_keyman').fill('调拨员甲');
        }
        await add(f);
        if (key==='prod_in') await f.locator('#be_items [data-field="price"]').first().fill('0');
      }
      const trade = ['purchase','sale'].includes(key);
      const recovered = key==='prod_in' ? await loseReply(pc,'production/in_batch',btn(f,'保存')) :
        reviewedMisc.includes(key) ? await loseReply(pc,'misc/'+key,btn(f,'保存')) :
        trade || key==='transfer' ? await loseReply(pc,key,btn(f,'保存')) : await btn(f,'保存').click();
      await state(f,'待审核','审核');
      if (key==='prod_in') assert.equal(await f.locator('#be_items [data-field="price"]').first().inputValue(),'10');
      if (['prod_out','prod_in','misc_out','misc_in','purchase','sale','transfer'].includes(key)) {
        const name=f.locator('tbody td.line-name').first();
        await name.click();
        assert.ok(await name.evaluate(td=>td.closest('tr').matches('[aria-current=true],.current-row')));
        assert.ok(await btn(f,'审核').isEnabled());
      }
      const number = async ()=>f.locator('.entry-heading').evaluate(()=>document.querySelector('.vb-num')?.textContent || document.querySelector('#grid [id$="_num"]')?.value);
      const num = await number();
      assert.ok(num);
      if (key==='transfer') {
        assert.equal(num,recovered);
        assert.equal(await stock(),before-1);
      }
      if (key==='prod_in' || reviewedMisc.includes(key)) {
        assert.equal(num,recovered);
        assert.equal(await stock(),before);
      }
      if (trade) {
        assert.equal(num,recovered);
        assert.equal(await stock(),before+(key==='sale'?-1:1));
        console.log('Verified desktop receipt after lost reply',key);
      }
      if (['prod_out','prod_in','misc_out','misc_in','purchase','sale'].includes(key)) {
        const qty = f.locator('#be_items [data-field="qty"],.vb-table [aria-label="数量"]').first();
        await qty.fill('2');
        await f.locator('.entry-state').filter({hasText:'未保存修改'}).waitFor();
        assert.ok(await btn(f,'审核').isDisabled());
        assert.ok(await btn(f,'打印').isDisabled());
        await btn(f,'保存').click();
        await state(f,'待审核','审核');
        assert.equal(await number(),num);
      }
      if (['prod_out','prod_in','misc_out','misc_in','transfer','check'].includes(key)) await print(f,num);
      const pending = await stock();
      if (['prod_out','prod_in','misc_out','misc_in'].includes(key)) assert.equal(pending,before);
      await shot(pc,key+'-pending');
      await btn(f,'审核').evaluate(b=>{b.click();b.click();});
      await state(f,'已审核','反审');
      if (key==='prod_out') {
        const qty=f.locator('#be_items [data-field=qty]').first();
        assert.ok(await qty.isDisabled());
        await qty.locator('..').click();
        assert.ok(await qty.evaluate(input=>input.closest('tr').getAttribute('aria-current')==='true'));
        assert.ok(await btn(f,'反审').isEnabled());
      }
      assert.ok(await btn(f,'保存').isDisabled());
      assert.ok(await btn(f,'审核').isDisabled());
      const delta = ({prod_out:-2,prod_in:2,misc_out:-2,misc_in:2})[key] || 0;
      assert.equal(await stock(),pending+delta);
      if (delta) {
        const hint=f.locator('#be_prod_dl option').filter({hasText:'RM-001'});
        assert.ok((await hint.textContent()).endsWith('库存 '+(pending+delta)));
      }
      if (key==='prod_out') await shot(pc,'prod-out-approved');
      await btn(f,'反审').click();
      await state(f,'待审核','审核');
      if (['purchase','sale'].includes(key)) assert.equal(await cash(),key==='purchase'?995:1000);
      assert.equal(await stock(),pending);
      if (delta) {
        const hint=f.locator('#be_prod_dl option').filter({hasText:'RM-001'});
        assert.ok((await hint.textContent()).endsWith('库存 '+pending));
      }
      assert.equal(await number(),num);
      if (key==='purchase') {
        const flow = 'approval_flow/' + encodeURIComponent('采购单');
        await api(flow,{levels:[{level:1,approver:'admin'},{level:2,approver:'maker'}]});
        await btn(f,'审核').click();
        await f.locator('.el-alert').filter({hasText:'审批流程已变更'}).waitFor();
        assert.equal(errors.pop(),'/api/purchase/'+num+'/audit 409');
        await state(f,'待审核','审核');
        await btn(f,'审核').click();
        await state(f,'审批中','撤回审批');
        assert.ok(await btn(f,'保存').isDisabled());
        await btn(f,'撤回审批').click();
        await state(f,'待审核','审核');
        await api(flow,{levels:[]});
      }
      if (key==='prod_out') {
        const qty = f.locator('#be_items [data-field="qty"]').first();
        await qty.fill('3');
        await btn(f,'单据查询').click();
        const row = frame(pc,'q_prod_out').locator('.el-table__row').filter({hasText:num}).first();
        await row.getByRole('button',{name:'审核',exact:true}).click();
        const detail=frame(pc,'q_prod_out').getByRole('dialog');
        await detail.getByRole('button',{name:'确认审核'}).click();
        await row.getByRole('button',{name:'反审',exact:true}).waitFor();
        await open(key);
        await state(f,'原单已修改','单据查询');
        assert.equal(await stock(),pending-2);
        assert.ok(await qty.isDisabled());
        assert.ok(await btn(f,'反审').isDisabled());
        await btn(f,'单据查询').click();
        await row.getByRole('button',{name:'反审',exact:true}).click();
        await detail.getByRole('button',{name:'确认反审'}).click();
        await row.getByRole('button',{name:'审核',exact:true}).waitFor();
        await open(key);
        await state(f,'原单已修改','单据查询');
        assert.equal(await stock(),pending);
        assert.equal(await qty.inputValue(),'3');
        assert.ok(await btn(f,'审核').isDisabled());
        assert.ok(await btn(f,'保存').isDisabled());
        assert.equal(await number(),num);
      }
      if (key==='misc_out') {
        await btn(f,'单据查询').click();
        const row = frame(pc,'q_qt_out').locator('.el-table__row').filter({hasText:num}).first();
        const detail=frame(pc,'q_qt_out').getByRole('dialog');
        await row.getByRole('button',{name:'审核',exact:true}).click();
        await detail.getByRole('button',{name:'确认审核'}).click();
        await row.getByRole('button',{name:'反审',exact:true}).waitFor();
        await open(key);
        await state(f,'原单已修改','单据查询');
        assert.ok(await btn(f,'反审').isDisabled());
        assert.ok(await btn(f,'保存').isDisabled());
        await btn(f,'单据查询').click();
        assert.equal(await stock(),pending-2);
        await row.getByRole('button',{name:'反审',exact:true}).click();
        await detail.getByRole('button',{name:'确认反审'}).click();
        await row.getByRole('button',{name:'审核',exact:true}).waitFor();
        assert.equal(await stock(),pending);
        await open(key);
        await state(f,'原单已修改','单据查询');
        assert.ok(await btn(f,'审核').isDisabled());
        await btn(f,'单据查询').click();
        await row.getByRole('button',{name:'修改',exact:true}).click();
        const edit = frame(pc,'q_qt_out');
        await state(edit,'待审核','审核');
        assert.equal(await edit.locator('#be_num').inputValue(),num);
        await btn(edit,'单据查询').click();
        await row.waitFor();
        await open(key);
      }
      if (key==='check' || key==='transfer') {
        const query = queries[key], list = frame(pc,query);
        await btn(f,'单据查询').click();
        await list.locator('tr[data-i]').filter({hasText:num}).click();
        await btn(list,'审核').click();
        await list.locator('tr[data-i]').filter({hasText:'已审核'}).waitFor();
        assert.ok(await list.locator('#mq_del').isDisabled());
        await download(list,'miscq',{btype:key==='check'?'盘点':'调拨',audit:''});
        await open(key);
        await state(f,'已审核','反审');
        await btn(f,'单据查询').click();
        await btn(list,'反审').click();
        await list.locator('tr[data-i]').filter({hasText:'待审核'}).waitFor();
        assert.equal(await stock(),pending);
        await btn(list,'关闭').click();
        await pc.locator(`iframe[src*="pg=${query}&"]`).waitFor({state:'detached'});
        await open(key);
        await state(f,'待审核','审核');
      }
      await btn(f,'重置').click();
      if (key==='transfer') {
        await state(f,'待保存','重置');
        assert.equal(await f.locator('#tr_to').inputValue(),'');
        assert.ok(await btn(f,'保存').isDisabled());
        await f.locator('#tr_to').selectOption({label:'备用仓库'});
      }
      await state(f,'待保存','保存');
      console.log('Verified document',key);
    }
    try {
      await profile('customers','sale','客户','应收款');
      await profile('suppliers','purchase','供应商','应付款');
      await authorization();
      for (const key of Object.keys(queries).slice(0,8)) await cycle(key);
      const maker = await login('maker');
      let f = await open('prod_out',maker);
      assert.equal(await btn(f,'反审').count(),0);
      await f.locator('#po2_dept').selectOption(String(dept.id));
      await f.locator('#po2_receiver').selectOption('装配一组');
      await add(f);
      await btn(f,'保存').click();
      await state(f,'待审核','保存');
      assert.ok(await btn(f,'审核').isDisabled());
      f = await open('prod_in',maker);
      assert.equal(await btn(f,'审核').count(),0);
      f = await open('misc_out',maker);
      assert.equal(await btn(f,'单据查询').count(),0);
      assert.equal(await btn(f,'审核').count(),0);
      assert.equal(await btn(f,'反审').count(),0);
      for (const page of [maker, pc]) {
        await page.evaluate(()=>nav('bizcenter'));
        const center = frame(page,'bizcenter');
        await center.getByRole('tab',{name:'审批待办'}).waitFor();
        for (const name of ['信用看板','月结凭证','审批流程配置']) {
          const tab = center.getByRole('tab',{name});
          if (page === maker) assert.equal(await tab.count(),0);
          else await tab.click();
        }
      }
      await maker.close();
      console.log('Verified restricted accounts');
      const layout = async (f,key,width)=>{
        const result = await f.locator('.entry-actions').first().evaluate(group=>{
          const box=group.getBoundingClientRect(), header=group.parentElement.getBoundingClientRect();
          const buttons=Array.from(group.querySelectorAll('button'));
          const bounds=buttons.map(b=>b.getBoundingClientRect());
          return {
            names:buttons.map(b=>b.innerText.trim()).filter(Boolean),
            valid:buttons.every((b,i)=>b.querySelector('svg') && bounds[i].height===34 &&
              bounds[i].left>=0 && bounds[i].right<=innerWidth && b.scrollWidth<=b.clientWidth+1 &&
              bounds.every((r,j)=>i===j || r.right<=bounds[i].left || r.left>=bounds[i].right ||
                r.bottom<=bounds[i].top || r.top>=bounds[i].bottom)),
            inset:Math.round(header.right-box.right)
          };
        });
        assert.ok(result.valid && result.inset>=8 && result.inset<=24,JSON.stringify({key,width,result}));
        if (Object.keys(queries).slice(0,8).includes(key)) assert.deepEqual(result.names,actions);
      };
      for (const [key,query] of Object.entries(queries)) {
        const f = await open(key);
        let returnNum;
        await layout(f,key,1440);
        if (['purchase_order','sale_order','quote','purchase_return','sale_return','baoyi','baosun','scrt','wailiao','watui','wairu'].includes(key)) {
          assert.equal(await btn(f,'审核').count(),0);
          assert.equal(await btn(f,'反审').count(),0);
          const partner={purchase_order:'#be_partner',sale_order:'#be_partner',quote:'#qo_cust',sale_return:'#xt_partner'}[key];
          if (partner) {
            assert.equal(await f.locator(partner+' option[value^="停用"]').count(),0);
            await f.locator(partner).selectOption(key==='purchase_order'?'试用供应商':'试用客户');
          }
          if (key==='purchase_return') {
            assert.equal(await f.locator('#retlist option[value^="停用"]').count(),0);
            await f.locator('#b_partner').fill('试用供应商');
          }
          await add(f);
          if (key==='quote') {
            await f.locator('#be_pick').click();
            await f.locator(`#dlg button[data-pid="${pid}"]`).click();
            const prices=f.locator('#be_items input[data-field="price"]');
            await prices.nth(1).waitFor();
            assert.deepEqual(await prices.evaluateAll(inputs=>inputs.map(i=>i.valueAsNumber)),[0,0]);
            console.log('Verified zero agreement price from both product selectors');
          }
          if (key.endsWith('_return')) {
            const before = await stock();
            await f.locator(key==='sale_return'?'#be_memo':'#b_memo').fill('退货核对');
            if (key==='sale_return') await f.locator('#be_keyman').fill('退货经手人');
            returnNum = await loseReply(pc,key,btn(f,'保存'));
            assert.equal(await stock(),before+(key==='sale_return'?1:-1));
            const {head} = await api('purchase/'+returnNum);
            assert.equal(head.memo,'退货核对');
            if (key==='sale_return') assert.equal(head.keyman,'退货经手人');
          } else await btn(f,'保存').click();
          await state(f,key.endsWith('_return')?'已退货':'已保存','打印');
          const num = await f.locator('#grid [id$="_num"]').first().inputValue();
          assert.ok(num,key);
          if (key.endsWith('_return')) assert.equal(num,returnNum);
          assert.equal(await btn(f,'保存').isEnabled(),key==='scrt');
          await print(f,num);
          console.log('Verified save and print',key);
        }
        if (['prod_in','prod_out','purchase','misc_out'].includes(key)) {
          for (const width of [2560,1024,620,390]) {
            await pc.setViewportSize({width,height:850});
            await pc.waitForTimeout(100);
            await layout(f,key,width);
            if (width===390) {
              assert.ok(await pc.locator('#menu').isHidden());
              await pc.locator('#fold-menu').click();
              await pc.locator('#menu').waitFor();
              await pc.locator('#fold-menu').click();
            }
            if (key==='purchase' || key==='prod_out') await shot(pc,key+'-'+width);
          }
          await pc.setViewportSize({width:1440,height:860});
          if (key==='prod_out') {
            await f.locator('body').evaluate(b=>b.classList.add('theme-dark'));
            await layout(f,key,'dark');
            await shot(pc,'prod-out-dark');
            await f.locator('body').evaluate(b=>b.classList.remove('theme-dark'));
          }
        }
        await btn(f,'单据查询').click();
        const target = frame(pc,query);
        await target.locator('.vp-wrap,.vpage-card').first().waitFor();
        assert.equal(await target.locator('body').evaluate(()=>window.__JXC_CUR_PG),query);
        if (returnNum) {
          if (key==='purchase_return') await pc.setViewportSize({width:390,height:850});
          const dialog = await returnDetail(target,returnNum);
          assert.ok(await dialog.evaluate(el=>el.getBoundingClientRect().right<=innerWidth));
          await shot(pc,key+'-detail');
          await dialog.getByRole('button',{name:'关闭',exact:true}).last().click();
          await pc.setViewportSize({width:1440,height:860});
        }
      }
      for (const key of ['income','expense','s_prepaid','c_prepaid']) {
        const f=await open(key);
        await layout(f,key,1440);
        assert.ok(await btn(f,'审核').isDisabled());
        await btn(f,'新增').click();
        if (key.endsWith('prepaid')) {
          assert.equal(await f.locator('#fb_n_partner option[value^="停用"]').count(),0);
          assert.equal(await f.locator('#fb_partner option[value^="停用"]').count(),1);
        }
        await f.locator('#dlg select[id$="_acct"]').selectOption('备用金账户');
        await f.locator('#dlg input[id$="_amt"]').fill('10');
        const pre = key.endsWith('prepaid');
        const kind = {income:'收入',expense:'支出',s_prepaid:'预付款',c_prepaid:'预收款'}[key];
        const before = await cash();
        const num = await loseReply(pc,pre?'fundbill':'income_expense',f.locator('#dlg .entry-actions .el-button--primary'),kind);
        await f.locator('tr[data-i]').filter({hasText:num}).filter({hasText:'待审核'}).waitFor();
        assert.equal(await cash(),before+(['收入','预收款'].includes(kind)?10:-10));
        await btn(f,'审核').click();
        await f.locator('tr[data-i]').filter({hasText:'已审核'}).first().waitFor();
        assert.ok(await btn(f,'删除').isDisabled());
        const prefix = pre?'fb':'ie';
        await f.locator(`#${prefix}_days`).selectOption('all');
        assert.equal(await f.locator(`#${prefix}_d1`).inputValue(),'');
        await f.locator(`#${prefix}_audit`).selectOption('已审核');
        await download(f,pre?'fundbill':key,{audit:'已审核',d1:'',...(pre?{btype:key==='s_prepaid'?'预付款':'预收款'}:{})});
        await f.locator(`#${prefix}_audit`).selectOption('');
        await f.locator('tr[data-i]').first().click();
        await btn(f,'反审').click();
        await f.locator('tr[data-i]').filter({hasText:'待审核'}).first().waitFor();
        assert.ok(await btn(f,'删除').isEnabled());
        if (key==='income') await shot(pc,'income');
        await btn(f,'关闭').click();
        await pc.locator(`iframe[src*="pg=${key}&"]`).waitFor({state:'detached'});
      }
      assert.equal(await cash(),1000);
      await pc.evaluate(()=>nav('bank_flow'));
      const bank = frame(pc,'bank_flow');
      const refreshed = pc.waitForResponse(r=>{
        const u=new URL(r.url());
        return u.pathname==='/api/bankflow' && u.searchParams.get('account')==='备用金账户';
      });
      await bank.locator('#bf_acct').selectOption('备用金账户');
      await refreshed;
      const flows = bank.locator('#bf_body tr');
      await flows.nth(6).waitFor();
      assert.equal(await flows.count(),8);
      assert.equal(await flows.nth(6).locator('td').nth(8).innerText(),'1000.00');
      await download(bank,'bankflow',{account:'备用金账户'});
      await shot(pc,'bank-flow');
      console.log('Verified inline payments, bank flow and five filtered downloads');
      console.log('Verified',Object.keys(queries).length,'query routes and four finance lists');
      await tradePermissions();
      await flowEditor();
      await verifyReportExport();
      await stockReportScope();
      await returnDateAndMismatch();
      await miscReceipts();
      for (const key of ['purchase','sale','purchase_return','sale_return','prod_in','transfer']) await mobileLostReply(key);
      for (const key of ['prod_in','transfer']) await wrongStockReceipt(key);
      for (const args of [['shoukuan','收款单',1],['fukuan','付款单',-1],['zhuanzhang','银行转账',-1],
                          ['bankaccess','银行存款',1],['bankaccess','银行取款',-1]]) await bankLostReply(...args);
      await wrongBankReceipt();
      await mobileBankReply('客户收款','bank/bill','收款单',1);
      await mobileBankReply('供应商预付','fundbill','预付款',-1);
      await mobileBankReply('收入单','income_expense','收入',1);
      await invoiceDesktop();
      await invoiceFallback();
      await invoiceMobile('sale');
      await invoiceMobile('purchase');
      await wrongMobileInvoice();
      await mobileInvoiceSummary();
      await financePicker();
      await orderConversions();
      await salesScope();
      await periodEditor();
      await closedQueue();
      await approvalConflict();
      await tradeEdit();
      await tradeTerms();
      await productionVersion();
      await miscVersion();
      await inventoryDates();
      await productionPrintScope();
      await productPrint();
      await barcodeEntry();
      assert.deepEqual(errors,[]);
    } catch (e) {
      await shot(pc,'failure');
      console.error(errors);
      throw e;
    }
    async function verifyReportExport() {
      await api('users',{username:'reader',password,realname:'报表员'});
      const reader = (await api('users')).find(r=>r.username==='reader');
      const reports = await login('reader');
      await reports.evaluate(()=>nav('r2_shoufacun'));
      const report = frame(reports,'r2_shoufacun');
      await report.locator('.el-table__row').first().waitFor();
      const csv = report.getByRole('button',{name:'导出',exact:true});
      const refreshed = r=>r.url().includes('/api/report2/shoufacun?') && r.url().includes('csv_export=1');
      const [file,ok] = await Promise.all([reports.waitForEvent('download'),reports.waitForResponse(refreshed),csv.click()]);
      assert.equal(ok.status(),200);
      assert.ok(fs.readFileSync(await file.path(),'utf8').includes('RM-001'));
      await api(`users/${reader.id}/perms`,{perms:{export:false}},'PUT');
      const unexpected = [];
      reports.on('download',d=>unexpected.push(d.suggestedFilename()));
      const [denied] = await Promise.all([reports.waitForResponse(refreshed),csv.click()]);
      assert.equal(denied.status(),403);
      await report.getByText(/没有导出权限/).first().waitFor();
      assert.equal(errors.pop(),'/api/report2/shoufacun 403');
      assert.deepEqual(unexpected,[]);
      await reports.close();
      console.log('Verified filtered inventory downloads and live CSV revocation');
    }
  } finally {
    if (browser) await browser.close();
    if (server.pid && server.exitCode===null) {
      const done = once(server,'exit');
      server.kill();
      await done;
    }
    if (path.dirname(temp)===path.resolve(os.tmpdir()) && path.basename(temp).startsWith('psi-entry-')) {
      fs.rmSync(temp,{recursive:true,force:true,maxRetries:3});
    }
  }
}
main().catch(e=>{console.error(e.stack.replaceAll(password,'***'));process.exitCode=1;});
