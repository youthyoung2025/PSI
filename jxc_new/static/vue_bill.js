/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 开单页 Element Plus 组件化 (采购入库单/销售出库单) ================= */

// 同一商品可能分多行开单。批次流水属于整张已保存的单据，不能回填到明细行。
const SaleBatchList = {
  props: { moves: Array },
  computed: {
    groups() {
      const products = new Map();
      for (const m of this.moves || []) {
        if (!products.has(m.pid)) products.set(m.pid, { ...m, batches: [] });
        products.get(m.pid).batches.push(m);
      }
      return [...products.values()];
    }
  },
  template: `
    <section class="sale-batches" aria-label="实际出库批次">
      <strong>实际出库批次</strong> <small>按已保存单据显示 · 只读</small>
      <div v-if="!moves">暂时无法读取批次记录</div>
      <div v-else-if="!groups.length">该单没有批次流水</div>
      <div v-for="p in groups" :key="p.pid" class="sale-batch-product">
        <span>{{p.pname || '商品 '+p.pid}} <small>{{p.pcode}}</small></span>
        <div>
          <div v-for="m in p.batches" :key="m.batchno" class="sale-batch-qty">
            <span>批号 {{m.batchno || '未记录'}}</span>
            <b>{{Number(Number(m.qty).toFixed(6))}} {{p.unit}}</b>
          </div>
        </div>
      </div>
    </section>`
};

const __VUE_BILL_TPL = `
<div class="vb-wrap" v-loading="loading">
  <div class="vb-toolbar">
    <strong>{{cfg.title}}</strong>
    <el-tag :type="auditType">{{ audit }}</el-tag>
    <span class="vb-num">{{ num }}</span>
    <div class="entry-actions">
      <el-button icon="ArrowLeft" title="上一单" aria-label="上一单" :disabled="!bills.length" @click="navBill(-1)"/>
      <el-button icon="ArrowRight" title="下一单" aria-label="下一单" :disabled="!bills.length" @click="navBill(1)"/>
      <el-button icon="Printer" title="打印已保存单据" aria-label="打印" :disabled="!num" @click="doPrint"/>
      <el-button icon="Refresh" title="重置" aria-label="重置" @click="reset"/>
      <el-button icon="Search" @click="goQuery">单据查询</el-button>
      <el-button :disabled="!num || audit==='待审核'" @click="setAudit('待审核')">{{ audit==='审批中' ? '撤回审批' : '反审' }}</el-button>
      <el-button :disabled="!num || audit!=='待审核'" @click="setAudit('已审核')">审核</el-button>
      <el-button type="primary" icon="Check" :disabled="locked" @click="save">保存</el-button>
    </div>
  </div>

  <div class="vb-head">
    <el-form :model="h" :disabled="locked" label-width="78px" class="vb-form">
      <el-form-item :label="cfg.partnerLabel"><el-select v-model="h.partner" filterable clearable :placeholder="'选择'+cfg.partnerLabel" @change="onPartner">
        <el-option v-for="p in partners" :key="p.name" :label="p.name" :value="p.name"/></el-select></el-form-item>
      <el-form-item label="业务日期" required><el-date-picker v-model="h.mdate" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="仓库" required><el-select v-model="h.wid" placeholder="选择仓库"><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/></el-select></el-form-item>
      <el-form-item label="经手人"><el-input v-model="h.keyman"/></el-form-item>
      <el-form-item label="联系人"><el-input v-model="h.contact"/></el-form-item>
      <el-form-item label="手机"><el-input v-model="h.mobile" type="tel"/></el-form-item>
      <el-form-item label="自定义单号"><el-input v-model="h.custom_num" placeholder="选填"/></el-form-item>
      <el-form-item label="开票状态"><el-select v-model="h.invoice_type"><el-option label="未开票" value="未开票"/><el-option label="已开票" value="已开票"/></el-select></el-form-item>
      <el-form-item :label="payment+'账户'"><el-select v-model="h.pay_account" clearable placeholder="选择账户"><el-option v-for="a in accounts" :key="a.name" :label="a.name" :value="a.name"/></el-select></el-form-item>
      <el-form-item :label="payment+'日期'"><el-date-picker v-model="h.pay_date" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="交易类型"><el-select v-model="h.deal_type"><el-option label="现结" value="现结"/><el-option label="赊账" value="赊账"/></el-select></el-form-item>
      <el-form-item label="备注"><el-input v-model="h.memo" placeholder="选填"/></el-form-item>
    </el-form>
  </div>

  <div class="vb-quick">
    <strong class="entry-subtitle">商品明细 <small>{{items.length}} 项</small></strong>
    <template v-if="!locked">
    <el-select ref="picker" class="vb-picker" v-model="pickPid" filterable remote default-first-option clearable placeholder="名称、编号、条码或拼音码" :remote-method="searchProd" :loading="psearch" no-data-text="暂无商品" no-match-text="未找到商品" @change="onPick" @visible-change="openPicker">
      <template #prefix><el-icon><Search/></el-icon></template>
      <el-option v-for="p in prodOpts" :key="p.id" :label="[p.code,p.name,p.spec].filter(Boolean).join(' · ')" :value="p.id"/>
    </el-select>
    <label for="pick-qty">数量</label><input id="pick-qty" type="number" v-model.number="pickQty" step="any" @keydown.enter.prevent="$refs.picker.focus()">
    </template>
    <span class="vb-sum">数量 <b>{{ sumQty }}</b>商品金额 <b>¥ {{ money(sumAmt) }}</b></span>
  </div>

  <div class="vb-table">
    <el-table :data="items" height="100%">
      <template #empty><div class="entry-empty"><el-icon><Box/></el-icon>暂无商品明细</div></template>
      <el-table-column type="index" label="序号" width="48" align="center"/>
      <el-table-column prop="pcode" label="商品编号" min-width="80" show-overflow-tooltip/>
      <el-table-column prop="pname" label="商品名称" min-width="112" class-name="line-name" show-overflow-tooltip/>
      <el-table-column prop="unit" label="单位" width="54" show-overflow-tooltip/>
      <el-table-column prop="spec" label="规格" min-width="60" show-overflow-tooltip/>
      <el-table-column label="数量" min-width="92" align="right"><template #default="s"><input v-model.number="s.row.qty" type="number" step="any" aria-label="数量" :readonly="locked"/></template></el-table-column>
      <el-table-column label="单价" min-width="92" align="right"><template #default="s"><input v-model.number="s.row.price" type="number" min="0" step="any" aria-label="单价" :readonly="locked"/></template></el-table-column>
      <el-table-column label="金额" min-width="94" align="right"><template #default="s"><b>{{ money(lineAmount(s.row)) }}</b></template></el-table-column>
      <el-table-column :label="kind==='sale'?'指定批号':'批号'" min-width="126"><template #default="s">
        <input v-model.trim="s.row.batchno" aria-label="批号" :readonly="locked"
          :placeholder="kind==='sale'?'留空自动分配':'留空自动生成'"
          :title="kind==='sale'?'填写后仅扣指定批号，数量不足时请分行出库':'留空时系统自动生成批号'">
      </template></el-table-column>
      <el-table-column label="备注" min-width="92"><template #default="s"><input v-model="s.row.memo" aria-label="备注" placeholder="选填" :readonly="locked"/></template></el-table-column>
      <el-table-column v-if="!locked" label="操作" width="56" align="center" fixed="right"><template #default="s"><button class="entry-delete" title="删除明细" :aria-label="'删除第'+(s.$index+1)+'行'" @click="items.splice(s.$index,1)"><el-icon><Delete/></el-icon></button></template></el-table-column>
    </el-table>
  </div>

  <sale-batch-list v-if="kind==='sale' && num" :moves="batchMoves"/>
  <div class="vb-foot">
    <span>制单人　{{h.operator}}</span>
    <label v-for="(label,key) in {freight:'运费',misc_fee:'杂费',discount:'优惠',paid:'已'+direction}" :key="key">{{label}}
      <input type="number" step="any" v-model.number="h[key]" :readonly="locked" @blur="h[key] ||= 0">
    </label>
    <div class="vb-balance">应{{direction}}金额 <b class="entry-money">¥ {{money(payable)}}</b></div>
  </div>
</div>`;

const __VB_CFG = {
  purchase: { title: '采购入库单', api: '/api/purchase', partnerLabel: '供应商', partnerSrc: 'suppliers', priceKey: 'price_in', queryPage: 'q_cg_in', listPage: 'purchase_order', prefix: 'CG' },
  sale: { title: '销售出库单', api: '/api/sale', partnerLabel: '客户', partnerSrc: 'customers', priceKey: 'price_sale', queryPage: 'q_xs_out', listPage: 'sale_order', prefix: 'XS' }
};

function mountBillVue(kind, bar, grid) {
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-bill-app" style="height:100%"></div>';
  const cfg = __VB_CFG[kind];
  const app = Vue.createApp({
    template: __VUE_BILL_TPL,
    components: { SaleBatchList },
    data() {
      return {
        cfg, kind, loading: true, initialHead: {}, num: '', audit: '待保存', partners: [], whs: [], accounts: [],
        prodOpts: [], psearch: false, pickPid: null, pickQty: 1, allProds: [], bills: [], idx: -1,
        h: { mdate: new Date().toISOString().slice(0,10), pay_date: new Date().toISOString().slice(0,10), custom_num: '',
             partner: '', contact: '', mobile: '', invoice_type: '未开票', wid: 1, keyman: (window.ME&&ME.realname)||'',
             pay_account: '', deal_type: '现结', memo: '', paid: 0, freight: 0, misc_fee: 0, discount: 0,
             operator: (window.ME&&ME.realname)||'' },
        items: [], batchMoves: null
      };
    },
    computed: {
      direction() { return this.kind==='sale' ? '收' : '付'; },
      payment() { return this.direction+'款'; },
      locked() { return !!this.num && this.audit!=='待审核'; },
      sumQty() { return Number(this.items.reduce((s,r)=>s+(Number(r.qty)||0),0).toFixed(6)); },
      sumAmt() { return this.items.reduce((s,r)=>s+this.lineAmount(r),0); },
      payable() { return (this.sumAmt + (Number(this.h.freight)||0) + (Number(this.h.misc_fee)||0) - (Number(this.h.discount)||0)).toFixed(2); },
      auditType() { return this.audit === '已审核' ? 'success' : (this.audit === '待审核' ? 'warning' : 'info'); }
    },
    methods: {
      money(n) { return Number(n).toLocaleString('zh-CN',{minimumFractionDigits:2, maximumFractionDigits:2}); },
      openPicker(open) { if (open) this.searchProd(''); },
      lineAmount(r) { return Number(((Number(r.qty)||0)*(Number(r.price)||0)*(r.discont ?? 100)/100).toFixed(2)); },
      async searchProd(kw) {
        if (!kw) { this.prodOpts = this.allProds.slice(0, 50); return; }
        this.psearch = true;
        const k = kw.toLowerCase();
        this.prodOpts = this.allProds.filter(p =>
          (p.code||'').toLowerCase().includes(k) || (p.name||'').toLowerCase().includes(k) ||
          (p.pym||'').toLowerCase().includes(k) || (p.barcode||'')===kw
        ).slice(0, 50);
        this.psearch = false;
      },
      onPick(pid) {
        const p = this.allProds.find(x => x.id === pid);
        if (!p) return;
        this.pickPid = null;
        if (!(this.pickQty>0)) { ElementPlus.ElMessage.warning('数量必须大于零'); $('pick-qty').focus(); return; }
        const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit||'', spec: p.spec||'',
          qty: Number(this.pickQty)||1, price: Number(p[cfg.priceKey])||0, memo: '' };
        this.items.push(data);
      },
      onPartner(v) { const p = this.partners.find(x => x.name === v); this.h.contact = p?.person||''; this.h.mobile = p?.mobile||''; },
      reset() { this.num=''; this.audit='待保存'; this.items=[]; this.batchMoves=null; this.pickQty=1; this.pickPid=null; this.h={...this.initialHead}; },
      async save() {
        if (this.loading || this.locked) return;
        const invalid = this.items.findIndex(x=>!(x.qty>0) || x.price==='' || !(x.price>=0));
        if (invalid!==-1) { ElementPlus.ElMessage.warning('请检查第'+(invalid+1)+'行的数量和单价'); return; }
        const its = this.items.filter(x => x.pid && Number(x.qty) > 0).map(x => ({ pid: x.pid, qty: Number(x.qty), price: Number(x.price), memo: x.memo||'', batchno: x.batchno||'', discont: x.discont ?? 100 }));
        if (!its.length) { ElementPlus.ElMessage.warning('请先选择商品'); this.$refs.picker.focus(); return; }
        const body = Object.assign({}, this.h, { items: its });
        body[cfg.partnerLabel === '供应商' ? 'supplier' : 'customer'] = this.h.partner;
        try {
          this.loading = true;
          let r;
          if (this.num) { r = await api(cfg.api + '/' + this.num, 'PUT', body); }
          else { r = await api(cfg.api, 'POST', body); }
          this.num = r.num || this.num; this.audit='待审核';
          ElementPlus.ElMessage.success('保存成功: ' + this.num);
          await Promise.all([
            this.loadBills().catch(()=>ElementPlus.ElMessage.warning('单据已保存，列表刷新失败')),
            this.refreshBatchMoves()
          ]);
        } catch(e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        this.loading = false;
      },
      async refreshBatchMoves() {
        if (kind !== 'sale') return;
        const num = this.num;
        this.batchMoves = null;
        const d = await api(cfg.api + '/' + encodeURIComponent(num)).catch(()=>null);
        if (this.num === num) this.batchMoves = d?.batch_moves || null;
      },
      async setAudit(st) {
        if (!this.num || this.loading) return;
        this.loading = true;
        try {
          const result = await api(cfg.api + '/' + this.num + '/audit', 'POST', { status: st });
          this.audit = result.status;
          ElementPlus.ElMessage.success('单据状态为' + result.status);
        }
        catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { this.loading = false; }
      },
      async doPrint() {
        try { await printBill(kind, this.num); }
        catch(e) { ElementPlus.ElMessage.error('打印失败: '+e.message); }
      },
      goQuery() { nav(cfg.queryPage); },
      async loadBills() { this.bills = (await api(cfg.api)).map(x => x.num); this.idx=this.bills.indexOf(this.num); },
      async navBill(dir) {
        if (!this.bills.length) return;
        if (!this.num) this.idx = 0; else { this.idx += dir; if (this.idx < 0) this.idx = 0; if (this.idx >= this.bills.length) this.idx = this.bills.length - 1; }
        await this.loadBill(this.bills[this.idx]);
      },
      async loadBill(num) {
        try {
          const d = await api(cfg.api + '/' + num);
          const hd = d.head || {};
          this.num = num; this.audit = hd.audit || '待审核';
          this.batchMoves = d.batch_moves || null;
          this.h = Object.assign({}, this.h, {
            mdate: hd.mdate, pay_date: hd.pay_date || hd.mdate, custom_num: hd.custom_num || '',
            partner: hd.supplier || hd.customer || '', contact: hd.contact||'', mobile: hd.mobile||'',
            invoice_type: hd.invoice_type || '未开票', wid: hd.wid, keyman: hd.keyman||'',
            pay_account: hd.pay_account||'', deal_type: hd.deal_type||'现结', memo: hd.memo||'',
            paid: hd.paid||0, freight: hd.freight||0, misc_fee: hd.misc_fee||0, discount: hd.discount||0, operator: hd.operator||''
          });
          this.items = (d.items||[]).map(it => ({ pid: it.pid, pcode: it.pcode, pname: it.pname, unit: it.unit||'', spec: it.spec||'', qty: it.qty, price: it.price, memo: it.memo||'', batchno: it.batchno||'', discont: it.discont ?? 100 }));
        } catch(e) { ElementPlus.ElMessage.error('载入失败: ' + e.message); }
      }
    },
    async mounted() {
      this.partners = await api('/api/' + cfg.partnerSrc).catch(()=>[]);
      this.whs = await api('/api/warehouses').catch(()=>[]);
      this.accounts = await api('/api/bank/accounts').catch(()=>[]);
      this.allProds = await api('/api/products').catch(()=>[]);
      this.prodOpts = this.allProds.slice(0, 50);
      if (this.whs[0]) this.h.wid = this.whs[0].id;
      this.initialHead = {...this.h};
      try { await this.loadBills(); }
      catch(e) { ElementPlus.ElMessage.error(e.message); }
      finally { this.loading=false; }
    }
  });
  app.use(ElementPlus);
  for (const name of ['Check','ArrowLeft','ArrowRight','Printer','Refresh','Search','Delete','Box']) app.component(name,ElementPlusIconsVue[name]);
  const __vm = app.mount('#vue-bill-app');
  window.__BILL_VM = __vm;
  status(cfg.title);
}

async function purchasePage(bar, grid) { return mountBillVue('purchase', bar, grid); }
async function salePage(bar, grid) { return mountBillVue('sale', bar, grid); }
