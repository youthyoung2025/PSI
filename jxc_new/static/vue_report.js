/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Shared desktop paging in vue_stock.js. */
/* ================= 统计报表 Element Plus 组件化 (覆盖 rep2Page, 覆盖全部 r2_* 报表) ================= */
const __VUE_REP_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>{{title}}</h2><span class="list-count">共 {{rows.length}} 行</span>
    <div class="list-tools">
      <el-button :icon="icons.Printer" :disabled="loading" @click="doPrint">打印</el-button>
      <el-button v-if="canExport" :disabled="loading" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <div class="date-pair">
      <el-date-picker v-model="d1" type="date" value-format="YYYY-MM-DD" placeholder="开始日期"/>
      <span>至</span>
      <el-date-picker v-model="d2" type="date" value-format="YYYY-MM-DD" placeholder="结束日期"/>
    </div>
    <el-button type="primary" :icon="icons.Search" aria-label="查询(Q)" :loading="loading" @click="load">查询</el-button>
  </div>
  <div class="vp-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" highlight-current-row @sort-change="sortList" stripe size="small" height="100%" show-summary :summary-method="summary">
      <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>所选日期内暂无数据</div></template>
      <el-table-column v-for="(c,i) in cols" :key="c" :prop="c" :label="c" :min-width="colWidth(c)" :align="isNum(c)?'right':'left'" sortable="custom" :formatter="$decimal.column"/>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>`;

function mountReportVue(kind, bar, grid) {
  const info = (typeof REP2_LIST !== 'undefined' && REP2_LIST[kind]) ? REP2_LIST[kind] : [kind, kind];
  const apiKind = info[0], title = info[1];
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-rep-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  let request = 0;
  const app = Vue.createApp({
    mixins: [jxcPagedList('rows')],
    template: __VUE_REP_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), kind, apiKind, title, canExport:navGuard('export_all',true), rows: [], cols: [], loading: false, d1: today.slice(0,8)+'01', d2: today }; },
    computed: {
      fullSummary() {
        return this.cols.map((c,i) => {
          if (!i) return '合计';
          if (!this.isNum(c)) return '';
          return jxcUI.preview(() => jxcUI.sumText(this.rows,r => r[c], true));
        });
      }
    },
    methods: {
      isNum(c) { return /金额|已付|已收|优惠|数量|单价|库存|期初|本期收入|本期发出|期末结存/.test(c); },
      colWidth(c) { return /单号|单据编号/.test(c) ? 158 : this.isNum(c) ? 142 : 110; },
      async load(mode) {
        if (this.d1 && this.d2 && this.d1>this.d2) {
          ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
          return;
        }
        const id = ++request;
        this.loading = true;
        try {
          const path = '/api/report2/' + this.apiKind + '?d1=' + (this.d1||'') + '&d2=' + (this.d2||'');
          const r = await (mode==='csv' ? jxcCsvRows(path) : api(path));
          if (id !== request) return;
          if (mode!=='csv' && mode!=='print') this.pageNo = 1;
          this.cols = Vue.markRaw(r.cols);
          // 部分统计接口返回英文键，列标题为中文。依照接口列序映射，保留原始数值。
          const keys = r.rows.length ? Object.keys(r.rows[0]) : [];
          const map = r.cols.map((label,i) => keys.includes(label) ? label : keys[i]);
          const remap = map.some((k,i) => k !== r.cols[i]);
          this.rows = Vue.markRaw(remap ? r.rows.map(row => {
            const out = {};
            r.cols.forEach((label,i) => { out[label] = row[map[i]]; });
            return out;
          }) : r.rows);
          return true;
        } catch(e) {
          if (id === request) {
            this.rows = [];
            ElementPlus.ElMessage.error('加载失败: ' + e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      summary() { return this.fullSummary; },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        if (!this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        jxcListCsv(this.title,this.cols,this.orderedRows,this.cols);
      },
      async doPrint() {
        if (!this.rows || !this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        let tpl = {};
        try { tpl = await api('/api/report_tpl/report:' + this.apiKind) || {}; } catch (e) {}
        if (['sale_order','sale_quote','sale_out'].includes(this.apiKind) && !await jxcCheckPrintRows(this,this.cols)) return;
        printGrid({ title: this.title, subtitle: '从 ' + this.d1 + ' 至 ' + this.d2, cols: this.cols, rows: this.orderedRows, numeric: (l) => this.isNum(l), tpl: tpl });
      }
    },
    async mounted() { await this.load(); }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-rep-app');
  window.__REP_VM = vm;
  status(title + ' (Element Plus 版)');
}
async function rep2Page(kind, bar, grid) { return mountReportVue(kind, bar, grid); }
