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
      <el-button type="primary" icon="Check" :loading="saving" :disabled="uncertain || deleting" @click="save">{{uncertain?'待核对':'保存'}}</el-button>
    </div>
  </div>
  <el-form class="vinv-form" :model="form" :disabled="saving || uncertain" label-width="80px" @submit.prevent="save">
    <el-form-item label="开票日期"><el-date-picker v-model="form.mdate" type="date" :clearable="false" value-format="YYYY-MM-DD"/></el-form-item>
    <el-form-item :label="partnerLabel" required>
    <el-select v-model="form.partner" filterable clearable :placeholder="'选择'+partnerLabel">
      <el-option v-for="p in partners" :key="p.name" :label="p.name" :value="p.name"/>
    </el-select></el-form-item>
    <el-form-item label="发票金额" required><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.amount)" @update:model-value="form.amount=$event"/></el-form-item>
    <el-form-item label="发票号码"><el-input v-model="form.invoicenum" placeholder="选填"/></el-form-item>
    <el-form-item label="关联单号"><el-input v-model="form.billnum" :placeholder="itype==='客户发票'?'销售出库单号（选填）':'采购入库单号（选填）'"/></el-form-item>
    <el-form-item label="备注"><el-input v-model="form.memo" placeholder="选填"/></el-form-item>
  </el-form>
  <el-alert v-if="problem" :title="problem" :type="uncertain?'warning':'error'" :closable="!uncertain" show-icon @close="problem=''"/>
  <div v-if="canQuery" class="vinv-table" v-loading="loading">
    <el-table :data="rows" highlight-current-row border stripe size="small" height="100%" empty-text="暂无发票记录">
      <el-table-column prop="num" label="单号" width="150"/>
      <el-table-column prop="mdate" label="日期" width="120"/>
      <el-table-column prop="partner" :label="partnerLabel" min-width="180"/>
      <el-table-column prop="amount" label="金额" width="120" align="right"><template #default="s">{{$decimal.money(s.row.amount)}}</template></el-table-column>
      <el-table-column prop="billnum" label="关联单号" width="150"/>
      <el-table-column prop="invoicenum" label="发票号码" width="150"/>
      <el-table-column prop="memo" label="备注" min-width="160"/>
      <el-table-column label="操作" width="90" align="center" fixed="right">
        <template #default="s"><el-button link type="danger" icon="Delete" :disabled="saving || uncertain || deleting" @click="del(s.row)">删除</el-button></template>
      </el-table-column>
    </el-table>
  </div>
</div>`;

  function mountInvoiceVue(itype, title, bar, grid) {
    const query = itype === '客户发票' ? 'q_c_inv' : 'q_s_inv';
    const emptyForm = () => ({mdate:jxcUI.today(),partner:'',amount:'',billnum:'',invoicenum:'',memo:''});
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-inv-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: TPL,
      data: function () {
        return {
          title: title, itype: itype,
          partnerLabel: itype === '客户发票' ? '客户' : '供应商',
          partners: [], rows: [], loading: false, saving: false, uncertain:false, deleting:false, sequence:0,
          form:emptyForm(), problem:'', canQuery:navGuard(query,true)
        };
      },
      methods: {
        reset() {
          if (this.saving || (this.uncertain && !confirm('上次登记结果未确认。已核对发票记录，仍要重置吗？'))) return;
          this.uncertain=false;
          this.problem='';
          this.form=emptyForm();
        },
        goQuery() { entryForms.openQuery(query); },
        async loadPartners() {
          try {
            this.partners = await apiGet((itype === '客户发票' ? '/api/customers' : '/api/suppliers') + '?for_bill=1');
          } catch (e) { ElementPlus.ElMessage.error('加载往来单位失败: ' + e.message); }
        },
        async loadRows() {
          if (!this.canQuery) return;
          const sequence = ++this.sequence;
          this.loading = true;
          try {
            const rows = await apiGet('/api/invoices?itype=' + encodeURIComponent(this.itype));
            if (sequence===this.sequence) this.rows=rows;
          } catch (e) {
            if (sequence!==this.sequence) return;
            this.rows=[];
            ElementPlus.ElMessage.error('加载发票失败: ' + e.message);
          } finally { if (sequence===this.sequence) this.loading=false; }
        },
        async save() {
          if (this.saving || this.uncertain || this.deleting) return;
          this.problem='';
          this.saving = true;
          try {
            const r = await entryForms.postInvoice({...this.form,itype:this.itype},this.canQuery);
            entryForms.success((r.replayed?'已核实原单 ':'已保存 ') + r.num);
            this.form.amount = ''; this.form.billnum = ''; this.form.invoicenum = ''; this.form.memo = '';
            await this.loadRows();
          } catch (e) {
            this.uncertain=!!e.uncertain;
            this.problem=e.message;
          }
          finally { this.saving=false; }
        },
        async del(r) {
          if (this.saving || this.uncertain || this.deleting) return;
          this.deleting=true;
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除发票 ' + r.num + ' ?', '提示', { type: 'warning' });
            await api('/api/invoices/' + r.num, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            await this.loadRows();
          } catch (e) { if (!['cancel','close'].includes(e)) ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
          finally { this.deleting=false; }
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
