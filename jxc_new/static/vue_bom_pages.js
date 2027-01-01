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
    <el-table ref="listTable" :data="pageRows" highlight-current-row border stripe size="small" height="100%" :empty-text="notice ? '待核对' : pid ? '该成品暂无BOM' : '未选择成品'">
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

  var ITEM_TPL = `
<div class="vcfg-wrap">
  <div class="vcfg-head">
    <span class="vcfg-title">{{ editor.title }}</span>
    <span class="vcfg-sub" role="status">{{ editor.current }}</span>
  </div>
  <div class="vcfg-form" v-if="!editor.masked">
    <span class="vcfg-label">客户</span>
    <el-select-v2 v-model="editor.customer" filterable clearable placeholder="选择客户" style="width:200px"
      :disabled="editor.locked" @change="editor.load('select')" :options="editor.customers"/>
    <span class="vcfg-label">商品</span>
    <el-select-v2 v-model="editor.pid" filterable clearable placeholder="选择商品" style="width:270px"
      :disabled="editor.locked" @change="editor.load('select')" :options="editor.products"/>
    <span class="vcfg-label">{{ editor.label }}</span>
    <el-input v-model="editor.draft" :aria-label="editor.label" :inputmode="editor.price?'decimal':'text'"
      :disabled="editor.locked || !editor.pair" :class="{'decimal-field':editor.price}" style="width:150px"/>
    <el-button type="primary" :icon="Check" :disabled="!editor.ready" @click="change(null)">保存</el-button>
    <el-button :icon="Refresh" :disabled="editor.saving || editor.loading" @click="editor.load()">刷新</el-button>
    <span class="vcfg-label" style="margin-left:auto">查看客户</span>
    <el-select-v2 v-model="editor.viewCust" clearable placeholder="全部" style="width:170px" filterable
      :disabled="editor.locked || editor.selecting" @change="pageNo=1; editor.load('filter')" :options="editor.customers"/>
  </div>
  <div class="vcfg-form" v-else>
    <el-button :icon="Refresh" :disabled="editor.saving || editor.loading" @click="editor.load()">刷新</el-button>
  </div>
  <el-alert v-if="editor.notice" :title="editor.notice" type="warning" :closable="false" show-icon/>
  <div class="vcfg-table" v-loading="editor.loading">
    <el-table ref="listTable" :data="pageRows" highlight-current-row border stripe size="small" height="100%" :empty-text="editor.notice?'待核对':'暂无记录'">
      <el-table-column prop="customer" label="客户" min-width="180"/>
      <el-table-column prop="code" label="商品编码" width="140"/>
      <el-table-column prop="name" label="商品名称" min-width="220"/>
      <el-table-column :prop="editor.field" :label="editor.label" width="180" :align="editor.price?'right':'left'">
        <template #default="s">{{ editor.display(s.row[editor.field]) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="90" align="center">
        <template #default="s"><el-button link type="danger" :icon="Delete"
          :disabled="editor.locked || editor.selecting" @click="change(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

  // 保留可搜索的完整选项，按可见区域渲染；不跨页面或用户共享数据。
  async function productOptions() {
    const products = await apiGet('/api/products?for_bill=1');
    return Vue.markRaw(products.map(p => Object.freeze({
      value: p.id, label: p.code + ' ' + p.name
    })));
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
              const options = await productOptions();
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

  function mountCustomerItem(bar, grid, key, id) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="'+id+'" style="height:100%"></div>';
    var app = Vue.createApp({
      mixins: [jxcPagedList('rows')],
      template: ITEM_TPL,
      data() { return { editor:customerItemEditor(key) }; },
      computed: { rows() { return this.editor.rows; } },
      methods: {
        resume() {
          if (this.editor.saving) ElementPlus.ElMessageBox.close();
          this.editor.resume();
        },
        async change(row) {
          const ask = (note, action)=>ElementPlus.ElMessageBox.confirm(note, this.editor.title, {
            type:'warning', confirmButtonText:action, cancelButtonText:'取消'
          }).then(()=>true, ()=>false);
          try {
            if (await this.editor.change(row, ask)) ElementPlus.ElMessage.success(row ? '已删除' : '已保存');
          } catch (e) { ElementPlus.ElMessage.error(e.message); }
        }
      },
      mounted() {
        document.addEventListener('jxc-pane-show',this.resume);
        this.editor.load();
      },
      beforeUnmount() { document.removeEventListener('jxc-pane-show',this.resume); }
    });
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#'+id);
    return true;
  }

  window.mountBomVue = mountBomVue;
  window.mountCustPriceVue = (bar, grid)=>mountCustomerItem(bar, grid, 'custprice', 'vue-cp-app');
  window.mountPartnoVue = (bar, grid)=>mountCustomerItem(bar, grid, 'partno', 'vue-pn-app');
})();
