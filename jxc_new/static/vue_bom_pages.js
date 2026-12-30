/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.3-local. See CHANGELOG.md. */
/* ================= BOM / 客户协议价 / 客户料号: Vue3 + Element Plus 组件页 ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var BOM_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">产品BOM管理</span><span class="vcfg-sub" v-if="review">{{ rows.length }} 项材料</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">成品</span>
    <el-select-v2 v-model="pid" filterable clearable placeholder="选择成品" style="width:240px" :disabled="saving" @change="selectParent" :options="products"/>
    <span class="vcfg-label">材料</span>
    <el-select-v2 v-model="mid" filterable clearable placeholder="选择材料" style="width:240px" :disabled="!ready" :options="products"/>
    <span class="vcfg-label">用量</span>
    <el-input inputmode="decimal" aria-label="单件用量" class="decimal-field" :disabled="!ready" v-model="qty" style="width:128px"/>
    <el-button type="primary" :icon="existing ? Check : Plus" :disabled="!ready || !mid || mid===pid || !qty.trim()" @click="change()">{{ existing ? '修改用量' : '添加材料' }}</el-button>
    <el-button :icon="Refresh" :disabled="saving" @click="loadList(true)">刷新</el-button>
  </div>
  <el-alert v-if="notice" :title="notice" type="warning" show-icon :closable="false"/>
  <div class="vcfg-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" border stripe size="small" height="100%" :empty-text="notice ? '待核对' : pid ? '该成品暂无BOM' : '未选择成品'">
      <el-table-column prop="mcode" label="材料编码" width="140"/>
      <el-table-column prop="mname" label="材料名称" min-width="220"/>
      <el-table-column prop="unit" label="单位" width="90"/>
      <el-table-column prop="qty" label="单件用量" width="155" align="right" :formatter="$decimal.column"/>
      <el-table-column v-if="review?.warehouse" prop="stock_qty" :label="review.warehouse+'库存'" width="165" align="right" :formatter="$decimal.column"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" :disabled="!ready" @click="change(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

  var CP_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">客户协议价</span><span class="vcfg-sub">客户专用价，报价单选商品时自动带出</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">客户</span>
    <el-select-v2 v-model="customer" filterable clearable placeholder="选择客户" style="width:220px" :options="customers"/>
    <span class="vcfg-label">商品</span>
    <el-select-v2 v-model="pid" filterable clearable placeholder="选择商品" style="width:280px" :options="products"/>
    <span class="vcfg-label">协议价</span>
    <el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(price)" @update:model-value="price=$event" style="width:120px"/>
    <el-button type="primary" :icon="Check" @click="save">保存</el-button>
    <el-button :icon="Refresh" @click="loadRows">刷新</el-button>
    <span class="vcfg-label" style="margin-left:auto">查看客户</span>
    <el-select-v2 v-model="viewCust" clearable placeholder="全部" style="width:180px" filterable @change="pageNo=1; loadRows()" :options="customers"/>
  </div>
  <div class="vcfg-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" border stripe size="small" height="100%" empty-text="暂无协议价">
      <el-table-column prop="customer" label="客户" min-width="180"/>
      <el-table-column prop="code" label="商品编码" width="140"/>
      <el-table-column prop="name" label="商品名称" min-width="220"/>
      <el-table-column prop="price" label="协议价" width="120" align="right" :formatter="$decimal.column"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

  var PN_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">客户料号维护</span><span class="vcfg-sub">维护客户自编料号与本系统商品编码的对应关系</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">客户</span>
    <el-select-v2 v-model="customer" filterable clearable placeholder="选择客户" style="width:220px" :options="customers"/>
    <span class="vcfg-label">商品</span>
    <el-select-v2 v-model="pid" filterable clearable placeholder="选择商品" style="width:280px" :options="products"/>
    <span class="vcfg-label">客户料号</span>
    <el-input v-model="partno" placeholder="客户自编料号" style="width:200px"/>
    <el-button type="primary" :icon="Check" @click="save">保存</el-button>
    <el-button :icon="Refresh" @click="loadRows">刷新</el-button>
    <span class="vcfg-label" style="margin-left:auto">查看客户</span>
    <el-select-v2 v-model="viewCust" clearable placeholder="全部" style="width:180px" filterable @change="pageNo=1; loadRows()" :options="customers"/>
  </div>
  <div class="vcfg-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" border stripe size="small" height="100%" empty-text="暂无料号记录">
      <el-table-column prop="customer" label="客户" min-width="180"/>
      <el-table-column prop="code" label="商品编码" width="140"/>
      <el-table-column prop="name" label="商品名称" min-width="220"/>
      <el-table-column prop="partno" label="客户料号" width="180"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

  // 保留可搜索的完整选项，按可见区域渲染；不跨页面或用户共享数据。
  async function productOptions(showPrice) {
    const products = await apiGet('/api/products?for_bill=1');
    return Vue.markRaw(products.map(p => Object.freeze({
      value: p.id, label: p.code + ' ' + p.name + (showPrice ? ' (售价' + jxcUI.num(p.price_sale) + ')' : '')
    })));
  }

  // 快速切换客户、成品时，迟到的响应不能覆盖当前选择的明细。
  async function loadDetails(vm, url) {
    const request = ++vm.rowRequest;
    vm.loading = !!url;
    if (!url) { vm.rows = []; return; }
    try {
      const rows = await apiGet(url);
      if (request === vm.rowRequest) vm.rows = Vue.markRaw(rows);
    } catch (e) {
      if (request === vm.rowRequest) {
        vm.rows = [];
        ElementPlus.ElMessage.error('加载失败: ' + e.message);
      }
    } finally {
      if (request === vm.rowRequest) vm.loading = false;
    }
  }

  function baseMethods(apiBase) {
    return {
      async init() {
        try {
          const [customers, products] = await Promise.all([
            apiGet('/api/customers?for_bill=1'),
            productOptions(apiBase === '/api/custprice'),
            this.loadRows()
          ]);
          this.customers = Vue.markRaw(customers.map(c => Object.freeze({value:c.name, label:c.name})));
          this.products = products;
        } catch (e) { ElementPlus.ElMessage.error(e.message); }
      },
      loadRows() {
        const query = this.viewCust ? '?customer=' + encodeURIComponent(this.viewCust) : '';
        return loadDetails(this, apiBase + query);
      }
    };
  }

  function mountBomVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-bom-app" style="height:100%"></div>';
    var app = Vue.createApp({
      mixins: [jxcPagedList('rows')],
      template: BOM_TPL,
      data: function () { return { products: [], pid: null, mid: null, qty: '1', review: null, rowRequest: 0, loading: false, saving: false, notice: '' }; },
      computed: {
        rows() { return this.review?.rows || []; },
        existing() { return this.rows.find(r=>r.mid===this.mid); },
        ready() { return !!this.review?.expected && this.review.pid===this.pid && !this.loading && !this.saving; }
      },
      methods: {
        selectParent() {
          this.pageNo = 1;
          this.mid = null;
          this.qty = '1';
          this.loadList();
        },
        async loadList(refresh=false) {
          if (this.saving) return;
          const id = ++this.rowRequest;
          this.loading = true;
          this.review = null;
          this.notice = '';
          try {
            if (refresh) {
              const options = await productOptions(false);
              if (id!==this.rowRequest) return;
              this.products = options;
              if (!this.pid && options.length) this.pid = options[0].value;
              if (this.mid && !options.some(p=>p.value===this.mid)) this.mid = null;
            }
            if (!this.pid) return;
            const data = await reviewBom(this.pid);
            if (id!==this.rowRequest || this.pid!==data.pid) return;
            if (!this.products.some(p=>p.value===data.pid && p.label===data.code+' '+data.name)) {
              throw new Error('成品已变化，请刷新核对');
            }
            this.review = Vue.markRaw(data);
          } catch(e) {
            if (id===this.rowRequest) this.notice = '材料清单未确认：'+e.message;
          } finally {
            if (id===this.rowRequest) this.loading = false;
          }
        },
        async change(row) {
          if (!this.ready || (row && !this.rows.includes(row))) return;
          if (!row && (!this.mid || this.mid===this.pid || !this.qty.trim())) return;
          const review = this.review;
          let sent = false;
          this.saving = true;
          try {
            const body = row ? null : {pid:this.pid,mid:this.mid,qty:jxcUI.atLeast(this.qty,0.0000000001)};
            if (row || this.existing) {
              const text = bomChangeNote(review,row || this.existing,body?.qty);
              await ElementPlus.ElMessageBox.confirm(text, row ? '删除材料' : '修改用量', {
                type:'warning', confirmButtonText:row ? '确认删除' : '确认修改', cancelButtonText:'取消'
              });
            }
            if (this.review!==review || review.pid!==this.pid) return;
            sent = true;
            await writeBom(review,row,body);
            if (!row) { this.mid = null; this.qty = '1'; }
            ElementPlus.ElMessage.success(row ? '已删除' : '已保存');
          } catch(e) {
            if (sent) {
              this.review = null;
              this.notice = e.uncertain ? '处理结果未确认，请刷新并核对材料清单。' : e.message;
            } else if (e instanceof Error) ElementPlus.ElMessage.error(e.message);
            return;
          } finally { this.saving = false; }
          await this.loadList();
        }
      },
      mounted() { this.loadList(true); }
    });
    app.config.globalProperties.$decimal = jxcUI;
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-bom-app');
    return true;
  }

  function mountCustPriceVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-cp-app" style="height:100%"></div>';
    var app = Vue.createApp({
      mixins: [jxcPagedList('rows')],
      template: CP_TPL,
      data: function () { return { customers: [], products: [], customer: '', pid: null, price: 0, viewCust: '', rows: [], rowRequest: 0, loading: false }; },
      methods: Object.assign(baseMethods('/api/custprice'), {
        async save() {
          if (!this.customer || !this.pid) { ElementPlus.ElMessage.warning('请选择客户和商品'); return; }
          try {
            await api('/api/custprice', 'POST', { customer: this.customer, pid: this.pid, price: jxcAmount.check(this.price) });
            ElementPlus.ElMessage.success('协议价已保存');
            this.price = 0;
            await this.loadRows();
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        },
        async del(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除该协议价?', '提示', { type: 'warning' });
            await api('/api/custprice/' + r.id, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            await this.loadRows();
          } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
        }
      }),
      mounted() { this.init(); }
    });
    app.config.globalProperties.$decimal = jxcUI;
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-cp-app');
    return true;
  }

  function mountPartnoVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-pn-app" style="height:100%"></div>';
    var app = Vue.createApp({
      mixins: [jxcPagedList('rows')],
      template: PN_TPL,
      data: function () { return { customers: [], products: [], customer: '', pid: null, partno: '', viewCust: '', rows: [], rowRequest: 0, loading: false }; },
      methods: Object.assign(baseMethods('/api/partno'), {
        async save() {
          if (!this.customer || !this.pid) { ElementPlus.ElMessage.warning('请选择客户和商品'); return; }
          try {
            await api('/api/partno', 'POST', { customer: this.customer, pid: this.pid, partno: this.partno || '' });
            ElementPlus.ElMessage.success('客户料号已保存');
            this.partno = '';
            await this.loadRows();
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        },
        async del(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除该客户料号?', '提示', { type: 'warning' });
            await api('/api/partno/' + r.id, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            await this.loadRows();
          } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
        }
      }),
      mounted() { this.init(); }
    });
    app.config.globalProperties.$decimal = jxcUI;
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-pn-app');
    return true;
  }

  window.mountBomVue = mountBomVue;
  window.mountCustPriceVue = mountCustPriceVue;
  window.mountPartnoVue = mountPartnoVue;
})();
