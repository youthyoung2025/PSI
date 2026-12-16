/* ================= 统计报表 Element Plus 组件化 (覆盖 rep2Page, 覆盖全部 r2_* 报表) ================= */
const __VUE_REP_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>{{title}}</h2><span class="list-count">共 {{rows.length}} 行</span>
    <div class="list-tools">
      <el-button :icon="icons.Printer" @click="doPrint">打印</el-button>
      <el-button :icon="icons.Download" @click="exportCsv">导出</el-button>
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
    <el-table :data="rows" stripe size="small" height="100%" show-summary :summary-method="summary">
      <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>所选日期内暂无数据</div></template>
      <el-table-column v-for="(c,i) in cols" :key="c" :prop="c" :label="c" :min-width="colWidth(c)" :align="isNum(c)?'right':'left'" :sortable="true"/>
    </el-table>
  </div>
</div>`;

function mountReportVue(kind, bar, grid) {
  const info = (typeof REP2_LIST !== 'undefined' && REP2_LIST[kind]) ? REP2_LIST[kind] : [kind, kind];
  const apiKind = info[0], title = info[1];
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-rep-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const app = Vue.createApp({
    template: __VUE_REP_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), kind, apiKind, title, rows: [], cols: [], loading: false, d1: today.slice(0,8)+'01', d2: today }; },
    methods: {
      isNum(c) { return /金额|已付|已收|优惠|数量|单价|库存/.test(c); },
      colWidth(c) { return /单号|单据编号/.test(c) ? 158 : this.isNum(c) ? 100 : 110; },
      async load() {
        if (this.d1 && this.d2 && this.d1>this.d2) return ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
        this.loading = true;
        try {
          const r = await api('/api/report2/' + this.apiKind + '?d1=' + (this.d1||'') + '&d2=' + (this.d2||''));
          this.cols = r.cols; this.rows = r.rows;
        } catch(e) { ElementPlus.ElMessage.error('加载失败: ' + e.message); }
        this.loading = false;
      },
      summary() {
        const out = this.cols.map((c, i) => {
          if (i === 0) return '合计';
          if (!this.isNum(c)) return '';
          const s = this.rows.reduce((a, r) => a + (parseFloat(r[c]) || 0), 0);
          return s.toFixed(2);
        });
        return out;
      },
      exportCsv() {
        if (!this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const lines = [this.cols.join(',')].concat(this.rows.map(r => this.cols.map(c => '"' + String(r[c]==null?'':r[c]).replace(/"/g,'""') + '"').join(',')));
        const blob = new Blob(['\ufeff'+lines.join('\r\n')], { type:'text/csv;charset=utf-8' });
        const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = this.title + '.csv'; a.click();
      },
      async doPrint() {
        if (!this.rows || !this.rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        let tpl = {};
        try { tpl = await api('/api/report_tpl/report:' + this.apiKind) || {}; } catch (e) {}
        printGrid({ title: this.title, subtitle: '从 ' + this.d1 + ' 至 ' + this.d2, cols: this.cols, rows: this.rows, numeric: (l) => this.isNum(l), tpl: tpl });
      }
    },
    async mounted() { await this.load(); }
  });
  app.use(ElementPlus);
  const vm = app.mount('#vue-rep-app');
  window.__REP_VM = vm;
  status(title + ' (Element Plus 版)');
}
async function rep2Page(kind, bar, grid) { return mountReportVue(kind, bar, grid); }
