/* ================= BOM / 客户协议价 / 客户料号: Vue3 + Element Plus 组件页 ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var BOM_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">产品BOM管理</span><span class="vcfg-sub">设置成品的材料组成，供生产入库 / MRP 使用</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">成品</span>
    <el-select v-model="pid" filterable clearable placeholder="选择成品" style="width:260px" @change="loadList">
      <el-option v-for="p in products" :key="p.id" :label="p.code + ' ' + p.name" :value="p.id"/>
    </el-select>
    <span class="vcfg-label">材料</span>
    <el-select v-model="mid" filterable clearable placeholder="选择材料" style="width:260px">
      <el-option v-for="p in products" :key="p.id" :label="p.code + ' ' + p.name" :value="p.id"/>
    </el-select>
    <span class="vcfg-label">用量</span>
    <el-input-number v-model="qty" :min="0.0001" :controls="false" style="width:110px"/>
    <el-button type="primary" :icon="Plus" @click="add">添加材料</el-button>
    <el-button :icon="Refresh" @click="loadAll">刷新</el-button>
  </div>
  <div class="vcfg-table" v-loading="loading">
    <el-table :data="rows" border stripe size="small" height="100%" empty-text="该成品暂无BOM">
      <el-table-column prop="mcode" label="材料编码" width="140"/>
      <el-table-column prop="mname" label="材料名称" min-width="220"/>
      <el-table-column prop="unit" label="单位" width="90"/>
      <el-table-column prop="qty" label="单件用量" width="110" align="right"/>
      <el-table-column prop="stock_qty" label="当前库存" width="110" align="right"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
</div>`;

  var CP_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">客户协议价</span><span class="vcfg-sub">客户专用价，报价单选商品时自动带出</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">客户</span>
    <el-select v-model="customer" filterable clearable placeholder="选择客户" style="width:220px">
      <el-option v-for="c in customers" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
    <span class="vcfg-label">商品</span>
    <el-select v-model="pid" filterable clearable placeholder="选择商品" style="width:280px">
      <el-option v-for="p in products" :key="p.id" :label="p.code + ' ' + p.name + ' (售价' + p.price_sale + ')'" :value="p.id"/>
    </el-select>
    <span class="vcfg-label">协议价</span>
    <el-input-number v-model="price" :controls="false" style="width:120px"/>
    <el-button type="primary" :icon="Check" @click="save">保存</el-button>
    <el-button :icon="Refresh" @click="loadRows">刷新</el-button>
    <span class="vcfg-label" style="margin-left:auto">查看客户</span>
    <el-select v-model="viewCust" clearable placeholder="全部" style="width:180px" @change="loadRows">
      <el-option v-for="c in customers" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
  </div>
  <div class="vcfg-table" v-loading="loading">
    <el-table :data="rows" border stripe size="small" height="100%" empty-text="暂无协议价">
      <el-table-column prop="customer" label="客户" min-width="180"/>
      <el-table-column prop="code" label="商品编码" width="140"/>
      <el-table-column prop="name" label="商品名称" min-width="220"/>
      <el-table-column prop="price" label="协议价" width="120" align="right"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
</div>`;

  var PN_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head"><span class="vcfg-title">客户料号维护</span><span class="vcfg-sub">维护客户自编料号与本系统商品编码的对应关系</span></div>
  <div class="vcfg-form">
    <span class="vcfg-label">客户</span>
    <el-select v-model="customer" filterable clearable placeholder="选择客户" style="width:220px">
      <el-option v-for="c in customers" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
    <span class="vcfg-label">商品</span>
    <el-select v-model="pid" filterable clearable placeholder="选择商品" style="width:280px">
      <el-option v-for="p in products" :key="p.id" :label="p.code + ' ' + p.name" :value="p.id"/>
    </el-select>
    <span class="vcfg-label">客户料号</span>
    <el-input v-model="partno" placeholder="客户自编料号" style="width:200px"/>
    <el-button type="primary" :icon="Check" @click="save">保存</el-button>
    <el-button :icon="Refresh" @click="loadRows">刷新</el-button>
    <span class="vcfg-label" style="margin-left:auto">查看客户</span>
    <el-select v-model="viewCust" clearable placeholder="全部" style="width:180px" @change="loadRows">
      <el-option v-for="c in customers" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
  </div>
  <div class="vcfg-table" v-loading="loading">
    <el-table :data="rows" border stripe size="small" height="100%" empty-text="暂无料号记录">
      <el-table-column prop="customer" label="客户" min-width="180"/>
      <el-table-column prop="code" label="商品编码" width="140"/>
      <el-table-column prop="name" label="商品名称" min-width="220"/>
      <el-table-column prop="partno" label="客户料号" width="180"/>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
</div>`;

  function baseMethods(apiBase) {
    return {
      async loadRows() {
        this.loading = true;
        try {
          var url = apiBase;
          if (this.viewCust) url += '?customer=' + encodeURIComponent(this.viewCust);
          this.rows = await apiGet(url);
        } catch (e) { ElementPlus.ElMessage.error('加载失败: ' + e.message); }
        this.loading = false;
      }
    };
  }

  function mountBomVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-bom-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: BOM_TPL,
      data: function () { return { products: [], pid: null, mid: null, qty: 1, rows: [], loading: false }; },
      methods: {
        async loadAll() {
          try { this.products = await apiGet('/api/products'); } catch (e) { ElementPlus.ElMessage.error(e.message); }
          if (!this.pid && this.products.length) this.pid = this.products[0].id;
          await this.loadList();
        },
        async loadList() {
          if (!this.pid) { this.rows = []; return; }
          this.loading = true;
          try { this.rows = await apiGet('/api/bom/' + this.pid); }
          catch (e) { ElementPlus.ElMessage.error('加载BOM失败: ' + e.message); }
          this.loading = false;
        },
        async add() {
          if (!this.pid || !this.mid) { ElementPlus.ElMessage.warning('请选择成品和材料'); return; }
          try {
            await api('/api/bom', 'POST', { pid: this.pid, mid: this.mid, qty: this.qty || 1 });
            ElementPlus.ElMessage.success('已保存');
            this.mid = null; this.qty = 1;
            await this.loadList();
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        },
        async del(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除材料「' + r.mname + '」?', '提示', { type: 'warning' });
            await api('/api/bom/' + r.id, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            await this.loadList();
          } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
        }
      },
      mounted() { this.loadAll(); }
    });
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-bom-app');
    return true;
  }

  function mountCustPriceVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-cp-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: CP_TPL,
      data: function () { return { customers: [], products: [], customer: '', pid: null, price: 0, viewCust: '', rows: [], loading: false }; },
      methods: Object.assign(baseMethods('/api/custprice'), {
        async init() {
          try {
            var rs = await Promise.all([apiGet('/api/customers'), apiGet('/api/products')]);
            this.customers = rs[0]; this.products = rs[1];
          } catch (e) { ElementPlus.ElMessage.error(e.message); }
          await this.loadRows();
        },
        async save() {
          if (!this.customer || !this.pid) { ElementPlus.ElMessage.warning('请选择客户和商品'); return; }
          try {
            await api('/api/custprice', 'POST', { customer: this.customer, pid: this.pid, price: this.price || 0 });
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
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-cp-app');
    return true;
  }

  function mountPartnoVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-pn-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: PN_TPL,
      data: function () { return { customers: [], products: [], customer: '', pid: null, partno: '', viewCust: '', rows: [], loading: false }; },
      methods: Object.assign(baseMethods('/api/partno'), {
        async init() {
          try {
            var rs = await Promise.all([apiGet('/api/customers'), apiGet('/api/products')]);
            this.customers = rs[0]; this.products = rs[1];
          } catch (e) { ElementPlus.ElMessage.error(e.message); }
          await this.loadRows();
        },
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
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-pn-app');
    return true;
  }

  window.mountBomVue = mountBomVue;
  window.mountCustPriceVue = mountCustPriceVue;
  window.mountPartnoVue = mountPartnoVue;
})();
