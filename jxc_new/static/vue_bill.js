/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 开单页 Element Plus 组件化 (采购入库单/销售出库单) ================= */

// 同一商品可能分多行开单。批次流水属于整张已保存的单据，不能回填到明细行。
const SaleBatchList = {
  props: { moves: Array },
  data() { return { currentPid: null }; },
  watch: { moves() { this.currentPid = null; } },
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
      <div v-for="p in groups" :key="p.pid" class="sale-batch-product" tabindex="0"
           :aria-current="currentPid===p.pid?'true':null" @focus="currentPid=p.pid" @click="currentPid=p.pid">
        <span>{{p.pname || '商品 '+p.pid}} <small>{{p.pcode}}</small></span>
        <div>
          <div v-for="m in p.batches" :key="m.batchno" class="sale-batch-qty">
            <span>批号 {{m.batchno || '未记录'}}</span>
            <b>{{$decimal.num(m.qty)}} {{p.unit}}</b>
          </div>
        </div>
      </div>
    </section>`
};

const __VUE_BILL_TPL = `
<div class="vb-wrap" v-loading="loading">
  <div class="vb-toolbar">
    <div class="entry-heading">
      <strong>{{cfg.title}}</strong>
      <span class="entry-state" role="status" :class="{approved:!stale && audit==='已审核'}">{{ stale ? '待核对' : dirty ? '未保存修改' : audit }}{{!stale && periodClosed?' · 已结账':''}}</span>
      <span v-if="num" class="vb-num">{{ num }}</span>
    </div>
    <div class="entry-actions">
      <div v-if="canQuery" class="entry-pager">
        <el-button icon="ArrowLeft" title="上一单" aria-label="上一单" :disabled="loading || !bills.length" @click="navBill(-1)"/>
        <el-button icon="ArrowRight" title="下一单" aria-label="下一单" :disabled="loading || !bills.length" @click="navBill(1)"/>
      </div>
      <el-button v-if="canQuery && canPrint" icon="Printer" :disabled="loading || stale || !num || dirty" @click="doPrint">打印</el-button>
      <el-button icon="Refresh" :disabled="loading" @click="reset">重置</el-button>
      <el-button v-if="canQuery" icon="Search" @click="goQuery">单据查询</el-button>
      <div class="entry-commit">
        <el-button v-if="canQuery" icon="CircleCheck" :disabled="loading || dirty || !num || locked || review?.action!=='audit'" @click="setAudit('audit')">审核</el-button>
        <el-button v-if="canQuery" icon="RefreshLeft" :disabled="loading || dirty || !num || periodClosed || review?.action!==undo" @click="setAudit(undo)">{{ undo==='recall' ? '撤回审批' : '反审' }}</el-button>
        <el-button type="primary" icon="Check" :disabled="loading || locked || !!warehouseNotice" @click="save">保存</el-button>
      </div>
    </div>
  </div>

  <el-alert v-if="uncertain" type="warning" show-icon :closable="false" role="alert"
            title="上次保存结果待核对。请按日期、往来单位和金额查询原单，确认未入账后再保存。"/>
  <el-alert v-else-if="stale" type="warning" show-icon :closable="false" role="alert" :title="reviewNotice || '原单状态未确认，暂不可操作'">
    <el-button link type="primary" icon="Refresh" :disabled="loading" @click="loadBill(num)">重新读取</el-button>
  </el-alert>
  <el-alert v-else-if="reviewNotice" type="warning" show-icon role="alert" :title="reviewNotice" @close="reviewNotice=''"/>
  <el-alert v-if="!loading && warehouseNotice" type="warning" show-icon :closable="false" role="alert" :title="warehouseNotice">
    <el-button link type="primary" icon="Refresh" @click="refreshWarehouses()">重新读取仓库</el-button>
  </el-alert>
  <div class="vb-head">
    <el-form :model="h" :disabled="locked" label-width="78px" class="vb-form">
      <el-form-item :label="cfg.partnerLabel">
        <el-select-v2 v-model="h.partner" filterable clearable :placeholder="'选择'+cfg.partnerLabel"
          :options="partnerOpts" :filter-method="keepOptions" @input="searchPartner($event.target.value)"
          @visible-change="open => !open && searchPartner('')" @change="onPartner"/>
      </el-form-item>
      <el-form-item label="业务日期" required><el-date-picker v-model="h.mdate" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="仓库" required>
        <el-select v-model="h.wid" placeholder="选择仓库" :disabled="!activeWarehouses.length">
          <el-option v-if="h.wid && !validWarehouse" :value="h.wid" :label="unavailableWarehouse" disabled/>
          <el-option v-for="w in activeWarehouses" :key="w.id" :label="w.name" :value="w.id"/>
        </el-select>
      </el-form-item>
      <el-form-item label="经手人"><el-input v-model="h.keyman"/></el-form-item>
      <el-form-item label="联系人"><el-input v-model="h.contact"/></el-form-item>
      <el-form-item label="手机"><el-input v-model="h.mobile" type="tel"/></el-form-item>
      <el-form-item label="自定义单号"><el-input v-model="h.custom_num" placeholder="选填"/></el-form-item>
      <el-form-item label="开票状态"><el-select v-model="h.invoice_type"><el-option label="未开票" value="未开票"/><el-option label="已开票" value="已开票"/></el-select></el-form-item>
      <el-form-item :label="payment+'账户'"><el-select v-model="h.pay_account" clearable :disabled="!canPay" placeholder="未指定账户"><el-option v-for="a in accounts" :key="a.name" :label="a.name" :value="a.name" :disabled="!!a.stop"/></el-select></el-form-item>
      <el-form-item :label="payment+'日期'"><el-date-picker v-model="h.pay_date" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
      <el-form-item label="交易类型"><el-select v-model="h.deal_type"><el-option label="现结" value="现结"/><el-option label="赊账" value="赊账"/></el-select></el-form-item>
      <el-form-item label="备注"><el-input v-model="h.memo" placeholder="选填"/></el-form-item>
    </el-form>
  </div>

  <div class="vb-quick">
    <strong class="entry-subtitle">商品明细 <small>{{items.length}} 项</small></strong>
    <template v-if="!locked">
    <el-select-v2 ref="picker" class="vb-picker" v-model="pickPid" filterable default-first-option clearable
      placeholder="名称、编号、条码或拼音码" :filter-method="keepOptions" :options="prodOpts"
      @input="searchProd($event.target.value)" @visible-change="open => !open && searchProd('')"
      :no-data-text="hasProducts ? '未找到商品' : '暂无商品'" no-match-text="未找到商品" @change="onPick">
      <template #prefix><el-icon><Search/></el-icon></template>
    </el-select-v2>
    <label for="pick-qty">数量</label><input id="pick-qty" type="number" :value="pickQty" @input="pickQty=$event.target.value" step="any" @keydown.enter.prevent="$refs.picker.focus()">
    </template>
    <span class="vb-sum">数量 <b>{{ sumQty }}</b>商品金额 <b>¥ {{ money(sumAmt) }}</b></span>
  </div>

  <div class="vb-table" @focusin="focusLine">
    <el-table ref="lineTable" :data="items" height="100%" highlight-current-row>
      <template #empty><div class="entry-empty"><el-icon><Box/></el-icon>暂无商品明细</div></template>
      <el-table-column type="index" label="序号" width="48" align="center"/>
      <el-table-column prop="pcode" label="商品编号" min-width="80" show-overflow-tooltip/>
      <el-table-column prop="pname" label="商品名称" min-width="112" class-name="line-name" show-overflow-tooltip/>
      <el-table-column prop="unit" label="单位" width="54" show-overflow-tooltip/>
      <el-table-column prop="spec" label="规格" min-width="60" show-overflow-tooltip/>
      <el-table-column label="数量" min-width="132" align="right"><template #default="s"><input :value="$decimal.cell(s.row.qty)" @input="s.row.qty=$event.target.value" type="number" step="any" aria-label="数量" :readonly="locked"/></template></el-table-column>
      <el-table-column label="单价" min-width="132" align="right"><template #default="s"><input :value="$decimal.cell(s.row.price)" @input="s.row.price=$event.target.value" type="number" min="0" step="any" aria-label="单价" :readonly="locked"/></template></el-table-column>
      <el-table-column label="金额" min-width="122" align="right"><template #default="s"><b>{{ money(lineAmount(s.row)) }}</b></template></el-table-column>
      <el-table-column :label="kind==='sale'?'指定批号':'批号'" min-width="126"><template #default="s">
        <input v-model.trim="s.row.batchno" aria-label="批号" :readonly="locked"
          :placeholder="kind==='sale'?'留空自动分配':'留空自动生成'"
          :title="kind==='sale'?'填写后仅扣指定批号，数量不足时请分行出库':'留空时系统自动生成批号'">
      </template></el-table-column>
      <el-table-column label="备注" min-width="92"><template #default="s"><input v-model="s.row.memo" aria-label="备注" placeholder="选填" :readonly="locked"/></template></el-table-column>
      <el-table-column v-if="!locked" label="操作" width="56" align="center" fixed="right"><template #default="s"><button class="entry-delete" title="删除明细" :aria-label="'删除第'+(s.$index+1)+'行'" @click.stop="removeLine(s.$index)"><el-icon><Delete/></el-icon></button></template></el-table-column>
    </el-table>
  </div>

  <sale-batch-list v-if="kind==='sale' && num && canQuery" :moves="batchMoves"/>
  <div class="vb-foot">
    <span>制单人　{{h.operator}}</span>
    <label v-for="(label,key) in {freight:'运费',misc_fee:'杂费',discount:'优惠',paid:'已'+direction}" :key="key">{{label}}
      <input type="number" min="0" step="any" :aria-label="label" :value="$decimal.cell(h[key])" @input="h[key]=$event.target.value" :readonly="locked || (key==='paid' && !canPay)" @blur="!$event.target.validity.badInput && (h[key] ||= 0)">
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
  // 选项只读，避免为整个商品和往来单位档案创建响应式代理。
  // 每个开单页独立持有索引，不跨用户、权限或页面复用。
  const products = new Map(), partners = new Map();
  let productOptions = [], partnerOptions = [];
  const app = Vue.createApp({
    template: __VUE_BILL_TPL,
    components: { SaleBatchList },
    data() {
      return {
        cfg, kind, loading: true, uncertain: false, periodClosed: false, attempt: null, initialHead: {}, num: '', audit: '待保存', partnerOpts: [], whs: null, accounts: [],
        canQuery:navGuard(cfg.queryPage,true), canPrint:!!ME?.is_admin || ME?.perms?.templates!==false, savedFields:'',
        canPay:navGuard(kind==='sale'?'shoukuan':'fukuan',true),
        prodOpts: [], hasProducts: false, pickPid: null, pickQty: 1, bills: [], idx: -1,
        h: { mdate: jxcUI.today(), pay_date: jxcUI.today(), paytype: '现金', custom_num: '',
             partner: '', contact: '', mobile: '', invoice_type: '未开票', wid: null, keyman: (window.ME&&ME.realname)||'',
             pay_account: '', deal_type: '现结', memo: '', paid: 0, freight: 0, misc_fee: 0, discount: 0,
             operator: (window.ME&&ME.realname)||'' },
        items: [], batchMoves: null, review:null, editExpected:'', reviewNotice:'', stale:false
      };
    },
    computed: {
      direction() { return this.kind==='sale' ? '收' : '付'; },
      payment() { return this.direction+'款'; },
      activeWarehouses() { return (this.whs || []).filter(w=>!w.stop); },
      defaultWarehouse() { return billWarehouses.preferred(this.activeWarehouses); },
      validWarehouse() { return this.activeWarehouses.some(w=>w.id===this.h.wid); },
      unavailableWarehouse() {
        const row = this.whs?.find(w=>w.id===this.h.wid);
        return row ? row.name+'（已停用）' : '仓库 '+this.h.wid+'（待核对）';
      },
      warehouseNotice() {
        if (!this.whs) return '仓库列表读取失败，暂不能保存';
        if (!this.activeWarehouses.length) return '没有在用仓库，暂不能保存';
        if (this.validWarehouse) return '';
        if (this.h.wid || this.num) return '原仓库不可用，当前单据未换仓';
        return this.defaultWarehouse ? '请选择在用仓库' : '默认仓库不可用，请选择在用仓库';
      },
      locked() { return !!this.num && (this.stale || this.periodClosed || !this.canQuery || !this.editExpected || this.audit!=='待审核'); },
      undo() { return this.audit==='审批中' ? 'recall' : 'reverse'; },
      sumQty() { return jxcUI.preview(() => jxcUI.sumText(this.items, r => jxcAmount.check(r.qty))); },
      sumAmt() { try { return jxcUI.sum(this.items,r=>this.lineAmount(r)); } catch { return NaN; } },
      payable() { try { return jxcAmount.net(this.sumAmt,this.h.freight,this.h.misc_fee,this.h.discount); } catch { return NaN; } },
      fields() { return JSON.stringify([this.h,this.items]); },
      dirty() { return !!this.num && this.fields!==this.savedFields; }
    },
    methods: {
      focusLine(event) {
        const row = event.target.closest('tr.el-table__row');
        if (row) this.$refs.lineTable.setCurrentRow(this.items[row.sectionRowIndex]);
      },
      removeLine(index) {
        this.$refs.lineTable.setCurrentRow();
        this.items.splice(index,1);
      },
      money(n) { return Number.isFinite(Number(n)) ? jxcUI.money(n) : '请核对金额'; },
      lineAmount(r) { try { return jxcAmount.line(jxcAmount.check(r.qty), jxcAmount.check(r.price), r.discont ?? 100); } catch { return NaN; } },
      // Select V2 在键盘直接输入而展开时会额外请求空串，可能覆盖扫码首个结果。
      // 仅按真实输入筛选，收起后恢复全量；禁用内置的标签二次过滤。
      keepOptions() {},
      searchPartner(kw) {
        const key = kw.toLowerCase();
        this.partnerOpts = key ? Vue.markRaw(partnerOptions.filter(p => p.search.includes(key))) : partnerOptions;
      },
      searchProd(kw) {
        const key = kw.toLowerCase();
        this.prodOpts = key ? Vue.markRaw(productOptions.filter(p => p.search.includes(key) || p.barcode === kw)) : productOptions;
        // 条码仅全码匹配。由零项变为有结果时，2.8.8 的默认首项会漏选。
        if (key && this.prodOpts.length) this.$nextTick(() => {
          const picker = this.$refs.picker;
          if (picker?.expanded && picker.states?.hoveringIndex === -1) picker.onKeyboardNavigate?.('forward');
        });
      },
      onPick(pid) {
        const p = products.get(pid);
        if (!p) return;
        this.pickPid = null;
        let qty;
        try { qty = jxcAmount.check(this.pickQty); }
        catch (e) { ElementPlus.ElMessage.warning(e.message); $('pick-qty').focus(); return; }
        if (!(qty>0)) { ElementPlus.ElMessage.warning('数量必须大于零'); $('pick-qty').focus(); return; }
        const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit||'', spec: p.spec||'',
          qty, price: p[cfg.priceKey] ?? 0, memo: '' };
        this.items.push(data);
      },
      onPartner(v) { const p = partners.get(v); this.h.contact = p?.person||''; this.h.mobile = p?.mobile||''; },
      discardDraft() {
        return !this.dirty || window.confirm('放弃当前单据未保存的修改？');
      },
      invalidate(message) {
        this.review=null; this.editExpected=''; this.stale=true; this.batchMoves=null;
        this.reviewNotice=message + (this.dirty?'。本页已保留草稿。':'');
      },
      async readWarehouses(useDefault) {
        const rows = await api('/api/warehouses').catch(()=>null);
        this.whs = billWarehouses.checked(rows);
        // 只有新开和重置时才选默认仓。重试读取不能替换原单或草稿的仓库。
        if (useDefault) this.h.wid = this.defaultWarehouse;
      },
      async refreshWarehouses(useDefault=false) {
        if (this.loading) return;
        this.loading = true;
        try { await this.readWarehouses(useDefault); }
        finally { this.loading = false; }
      },
      async reset() {
        if (this.loading || !this.discardDraft()) return;
        if (this.uncertain && !window.confirm('保存结果尚未确认。已核对原单，仍要重置吗？')) return;
        this.review=null; this.editExpected=''; this.stale=false; this.reviewNotice='';
        this.periodClosed=false; this.uncertain=false; this.attempt=null; this.num=''; this.audit='待保存'; this.items=[]; this.batchMoves=null; this.pickQty=1; this.pickPid=null; this.h={...this.initialHead};
        await this.refreshWarehouses(true);
      },
      async createBill(body) {
        const payload = JSON.stringify(body);
        if (this.uncertain && this.attempt?.payload !== payload) throw new Error('内容已改变，请核对原单后重置。');
        if (!this.attempt || this.attempt.payload!==payload) {
          this.attempt = {payload, id:Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('')};
        }
        body.request_id = this.attempt.id;
        try {
          const result = await api(cfg.api, 'POST', body);
          if (!result?.num) throw Object.assign(new Error('保存结果待核对，请查询原单。'), {uncertain:true});
          return result;
        } catch(e) {
          if (!e.uncertain || !this.canQuery) throw e;
          const receipt = await api('/api/trade-receipt/'+kind+'?request_id='+body.request_id).catch(()=>null);
          if (receipt?.request_id!==body.request_id || !receipt.num || !receipt.replayed) throw e;
          return receipt;
        }
      },
      async save() {
        if (this.loading || this.locked || !this.validWarehouse) return;
        if (!partners.has(this.h.partner)) { ElementPlus.ElMessage.warning('请选择在用' + cfg.partnerLabel); return; }
        if (this.uncertain && !window.confirm('请先查原单。已确认上次没有入账，要再次保存吗？')) return;
        const badFee = this.$el.querySelector('.vb-foot input:invalid');
        if (badFee) { badFee.reportValidity(); return; }
        const invalid = this.items.findIndex(x=>!(x.qty>0) || x.price==='' || !(x.price>=0));
        if (invalid!==-1) { ElementPlus.ElMessage.warning('请检查第'+(invalid+1)+'行的数量和单价'); return; }
        if (!this.items.length) { ElementPlus.ElMessage.warning('请先选择商品'); this.$refs.picker.focus(); return; }
        let body;
        try {
          const items = this.items.map(x => ({ pid:x.pid, qty:jxcAmount.check(x.qty), price:jxcAmount.check(x.price),
            memo:x.memo||'', batchno:x.batchno||'', discont:jxcAmount.check(x.discont ?? 100) }));
          // 下拉框清空时可能给出 undefined；漏传账户在改单接口中表示保留原值。
          body = {...this.h, pay_account:this.h.pay_account ?? '',
            ...jxcUI.checkedFields(this.h,['freight','misc_fee','discount','paid']), items};
        } catch (e) { ElementPlus.ElMessage.error(e.message); return; }
        if (!Number.isFinite(this.payable)) { ElementPlus.ElMessage.error('请核对数量、单价和费用，合计无法无损表示'); return; }
        if (this.payable<0) { ElementPlus.ElMessage.error('优惠不能超过本单金额'); return; }
        if (body.paid>0 && !body.pay_account && !window.confirm('未指定'+this.payment+'账户，'+this.money(body.paid)+' 元将记为随单收付待核。继续保存吗？')) return;
        body[cfg.partnerLabel === '供应商' ? 'supplier' : 'customer'] = this.h.partner;
        try {
          this.loading = true;
          const submitted = this.fields;
          let r;
          if (this.num) {
            r = await api(cfg.api + '/' + encodeURIComponent(this.num), 'PUT', body, this.editExpected);
            if (r?.num!==this.num || !Number.isFinite(r.total)) throw Object.assign(new Error(),{uncertain:true});
          }
          else { r = await this.createBill(body); }
          this.uncertain = false; this.attempt=null; this.num = r.num || this.num; this.audit=r.audit || '待审核'; this.savedFields=submitted;
          entryForms.success((r.replayed ? '已核实原单 ' : '已保存 ') + this.num);
          if (this.canQuery) await Promise.all([
            this.loadBills().catch(()=>ElementPlus.ElMessage.warning('单据已保存，列表刷新失败')),
            this.readBill(this.num)
          ]);
        } catch(e) {
          if (this.num && (e.stale || e.uncertain)) {
            this.invalidate(e.uncertain ? '修改结果未确认，请先查询原单' : e.message);
          } else if (e.uncertain) {
            this.uncertain = true;
            ElementPlus.ElMessage.warning(e.message);
          } else {
            ElementPlus.ElMessage.error('未能保存，' + e.message);
            if (e.message==='仓库不存在或已停用') await this.readWarehouses(false);
          }
        } finally {
          this.loading = false;
        }
      },
      async setAudit(action) {
        if (!this.canQuery || !this.num || this.loading || this.dirty || this.periodClosed || this.stale || this.review?.action!==action) return;
        const num=this.num, body=this.review;
        if (action!=='audit' && !window.confirm((action==='recall'?'撤回当前审批':'反审已审核单据')+' '+num+'？单据将恢复待审核，库存和往来不变。')) return;
        this.loading = true;
        this.review = null;
        this.reviewNotice = '';
        let notice='', status='';
        try {
          const result = await api(cfg.api + '/' + encodeURIComponent(num) + '/audit', 'POST', body);
          if (result?.ok!==1 || !(action==='audit'?['审批中','已审核']:['待审核']).includes(result.status)) throw new Error('操作结果未确认，请核对原单');
          status = result.status;
        }
        catch(e) {
          notice = e.uncertain || e instanceof TypeError || e instanceof SyntaxError ?
            '未收到明确结果，请核对当前状态和审核记录' : e.message;
        }
        finally {
          if (this.num===num) {
            await this.readBill(num);
            if (!this.stale && status===this.audit) entryForms.success('单据状态为' + status);
            else if (!this.stale) this.reviewNotice=notice || '单据又有变更，请核对最新状态';
          }
          this.loading = false;
        }
      },
      async doPrint() {
        try { await printBill(kind, this.num); }
        catch(e) { ElementPlus.ElMessage.error('打印失败: '+e.message); }
      },
      goQuery() { entryForms.openQuery(cfg.queryPage); },
      async loadBills() {
        if (!this.canQuery) return;
        this.bills = Vue.markRaw((await api(cfg.api + '?for_bill=1')).map(x => x.num));
        this.idx=this.bills.indexOf(this.num);
      },
      async navBill(dir) {
        if (this.loading || !this.bills.length) return;
        const i = this.num ? Math.max(0,Math.min(this.idx+dir,this.bills.length-1)) : 0;
        await this.loadBill(this.bills[i]);
      },
      async loadBill(num) {
        if (this.loading || !this.canQuery || !this.discardDraft()) return;
        this.loading = true;
        try { await this.readBill(num); this.idx=this.bills.indexOf(this.num); }
        finally { this.loading=false; }
      },
      async readBill(num) {
        try {
          const d = await api(cfg.api + '/' + encodeURIComponent(num));
          const hd = d.head || {};
          if (hd.num!==num || !Array.isArray(d.items) || !('review' in d)) throw new Error('请核对原单及服务器版本');
          this.stale=false; this.review=d.review; this.reviewNotice='';
          this.editExpected=/^[0-9a-f]{64}$/.test(d.changes?.edit) ? d.changes.edit : '';
          if (!this.editExpected && d.review?.action==='audit') this.reviewNotice='此版本暂不支持改单，请核对服务器版本';
          this.periodClosed = !!hd.period_closed;
          this.uncertain = false; this.attempt=null; this.num = num; this.audit = hd.audit || '待审核';
          this.batchMoves = d.batch_moves || null;
          this.h = Object.assign({}, this.h, {
            mdate: hd.mdate, pay_date: hd.pay_date ?? '', paytype: hd.paytype ?? '', custom_num: hd.custom_num || '',
            partner: hd.supplier || hd.customer || '', contact: hd.contact||'', mobile: hd.mobile||'',
            invoice_type: hd.invoice_type || '未开票', wid: hd.wid, keyman: hd.keyman||'',
            pay_account: hd.pay_account||'', deal_type: hd.deal_type||'现结', memo: hd.memo||'',
            paid: hd.paid||0, freight: hd.freight||0, misc_fee: hd.misc_fee||0, discount: hd.discount||0, operator: hd.operator||''
          });
          this.items = (d.items||[]).map(it => ({ pid: it.pid, pcode: it.pcode, pname: it.pname, unit: it.unit||'', spec: it.spec||'', qty: it.qty, price: it.price, memo: it.memo||'', batchno: it.batchno||'', discont: it.discont ?? 100 }));
          this.savedFields = this.fields;
        } catch(e) {
          if (this.num===num) this.invalidate(this.dirty?'读取失败，请先查询原单':'原单状态未确认，暂不可操作');
          else ElementPlus.ElMessage.error(e instanceof TypeError?'网络连接失败，请重新读取原单':'载入失败: ' + e.message);
          this.idx=this.bills.indexOf(this.num);
        }
      }
    },
    async mounted() {
      try {
        this.initialHead = {...this.h};
        const [rows, contacts, accounts] = await Promise.all([
          api('/api/products?for_bill=1').catch(()=>[]),
          api('/api/' + cfg.partnerSrc + '?for_bill=1').catch(()=>[]),
          this.canPay ? api('/api/bank/accounts').catch(()=>[]) : [],
          this.readWarehouses(true),
          this.loadBills().catch(e=>ElementPlus.ElMessage.error(e.message))
        ]);
        productOptions = Vue.markRaw(rows.map(p => {
          products.set(p.id, p);
          return Object.freeze({
            value: p.id, label: [p.code,p.name,p.spec].filter(Boolean).join(' · '),
            search: [p.code,p.name,p.pym].join('\0').toLowerCase(), barcode: p.barcode
          });
        }));
        partnerOptions = Vue.markRaw(contacts.map(p => {
          if (!partners.has(p.name)) partners.set(p.name, p);
          return Object.freeze({value:p.name, label:p.name, search:(p.name || '').toLowerCase()});
        }));
        this.hasProducts = productOptions.length > 0;
        this.prodOpts = productOptions;
        this.partnerOpts = partnerOptions;
        this.accounts = accounts;
      } finally { this.loading=false; }
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  for (const name of ['Check','CircleCheck','RefreshLeft','ArrowLeft','ArrowRight','Printer','Refresh','Search','Delete','Box']) app.component(name,ElementPlusIconsVue[name]);
  const __vm = app.mount('#vue-bill-app');
  window.__BILL_VM = __vm;
  grid.canLeaveEntry = () => !__vm.loading && __vm.discardDraft();
  grid.onDocumentChange = (path,num,change) => {
    if (path===cfg.api+'/' && num===__vm.num && change==='delete') __vm.invalidate('原单已删除');
  };
  status(cfg.title);
}

async function purchasePage(bar, grid) { return mountBillVue('purchase', bar, grid); }
async function salePage(bar, grid) { return mountBillVue('sale', bar, grid); }
