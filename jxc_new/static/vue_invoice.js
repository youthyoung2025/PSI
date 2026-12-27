/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* ================= 客户/供应商发票: Vue3 + Element Plus 单行录入 ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var TPL = `
<div class="vinv-wrap">
  <div class="vinv-head">
    <div class="entry-heading"><span class="vinv-title">{{ title }}</span></div>
    <div class="entry-actions">
      <el-button v-if="canQuery" icon="RefreshRight" @click="loadRows">刷新</el-button>
      <el-button icon="Refresh" :disabled="saving" @click="reset">重置</el-button>
      <el-button v-if="canQuery" icon="Search" @click="goQuery">单据查询</el-button>
      <el-button type="primary" icon="Check" :loading="saving" @click="save">保存</el-button>
    </div>
  </div>
  <el-form class="vinv-form" :model="form" label-width="80px" @submit.prevent="save">
    <el-form-item label="开票日期"><el-date-picker v-model="form.mdate" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
    <el-form-item :label="partnerLabel" required>
    <el-select v-model="form.partner" filterable clearable :placeholder="'选择'+partnerLabel">
      <el-option v-for="p in partners" :key="p.name" :label="p.name" :value="p.name"/>
    </el-select></el-form-item>
    <el-form-item label="发票金额"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.amount)" @update:model-value="form.amount=$event"/></el-form-item>
    <el-form-item label="发票号码"><el-input v-model="form.invoicenum" placeholder="选填"/></el-form-item>
    <el-form-item label="关联单号"><el-input v-model="form.billnum" placeholder="选填"/></el-form-item>
    <el-form-item label="备注"><el-input v-model="form.memo" placeholder="选填"/></el-form-item>
  </el-form>
  <div v-if="canQuery" class="vinv-table" v-loading="loading">
    <el-table :data="rows" border stripe size="small" height="100%" empty-text="暂无发票记录">
      <el-table-column prop="num" label="单号" width="150"/>
      <el-table-column prop="mdate" label="日期" width="120"/>
      <el-table-column prop="partner" :label="partnerLabel" min-width="180"/>
      <el-table-column prop="amount" label="金额" width="120" align="right"><template #default="s">{{$decimal.money(s.row.amount)}}</template></el-table-column>
      <el-table-column prop="billnum" label="关联单号" width="150"/>
      <el-table-column prop="invoicenum" label="发票号码" width="150"/>
      <el-table-column prop="memo" label="备注" min-width="160"/>
      <el-table-column label="操作" width="90" align="center" fixed="right">
        <template #default="s"><el-button link type="danger" icon="Delete" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
</div>`;

  function mountInvoiceVue(itype, title, bar, grid) {
    const query = itype === '客户发票' ? 'q_c_inv' : 'q_s_inv';
    const emptyForm = () => ({mdate:new Date().toISOString().slice(0,10),partner:'',amount:0,billnum:'',invoicenum:'',memo:''});
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-inv-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: TPL,
      data: function () {
        return {
          title: title, itype: itype,
          partnerLabel: itype === '客户发票' ? '客户' : '供应商',
          partners: [], rows: [], loading: false, saving: false,
          form:emptyForm(), canQuery:navGuard(query,true)
        };
      },
      methods: {
        reset() { this.form=emptyForm(); },
        goQuery() { entryForms.openQuery(query); },
        async loadPartners() {
          try {
            this.partners = await apiGet((itype === '客户发票' ? '/api/customers' : '/api/suppliers') + '?for_bill=1');
          } catch (e) { ElementPlus.ElMessage.error('加载往来单位失败: ' + e.message); }
        },
        async loadRows() {
          if (!this.canQuery) return;
          this.loading = true;
          try { this.rows = await apiGet('/api/invoices?itype=' + encodeURIComponent(this.itype)); }
          catch (e) { ElementPlus.ElMessage.error('加载发票失败: ' + e.message); }
          this.loading = false;
        },
        async save() {
          if (this.saving) return;
          if (!this.form.partner) { ElementPlus.ElMessage.warning('请选择' + this.partnerLabel); return; }
          this.saving = true;
          try {
            var r = await api('/api/invoices', 'POST', {
              mdate: this.form.mdate, itype: this.itype, partner: this.form.partner,
              amount: jxcAmount.check(this.form.amount), billnum: this.form.billnum || '',
              invoicenum: this.form.invoicenum || '', memo: this.form.memo || ''
            });
            entryForms.success('已保存 ' + r.num);
            this.form.amount = 0; this.form.billnum = ''; this.form.invoicenum = ''; this.form.memo = '';
            await this.loadRows();
          } catch (e) { ElementPlus.ElMessage.error('登记失败: ' + e.message); }
          finally { this.saving=false; }
        },
        async del(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除发票 ' + r.num + ' ?', '提示', { type: 'warning' });
            await api('/api/invoices/' + r.num, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            await this.loadRows();
          } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
        }
      },
      async mounted() { await this.loadPartners(); await this.loadRows(); }
    });
    app.config.globalProperties.$decimal = jxcUI;
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-inv-app');
    return true;
  }

  window.mountInvoiceVue = mountInvoiceVue;
})();
