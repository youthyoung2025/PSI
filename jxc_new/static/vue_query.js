/* ================= 单据查询通用 Element Plus 组件 (覆盖 q2Page, 覆盖全部 q_* 查询页) ================= */
const __VUE_Q_TPL = `
<div class="vp-wrap query-page">
  <div class="vp-toolbar list-head">
    <h2>{{cfg.title}}</h2><span class="list-count">共 {{filtered.length}} 条</span>
    <el-radio-group v-if="production" v-model="view" size="small" aria-label="生产单据范围" @change="changeView">
      <el-radio-button label="list">单据查询</el-radio-button>
      <el-radio-button label="mine">我制单的待审单据{{counts.mine==null?'':' · '+counts.mine}}</el-radio-button>
      <el-radio-button v-if="counts.review!=null" label="review">待我审核 · {{counts.review}}</el-radio-button>
    </el-radio-group>
    <div class="list-tools">
      <el-button :icon="icons.Printer" @click="doPrint">打印</el-button>
      <el-button :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="keyword" clearable :prefix-icon="icons.Search" @keyup.enter="load"
      :placeholder="cfg.cols.some(c=>c[0]==='pcode')?'单号、产品或仓库':'搜索单号或单据内容'" aria-label="搜索单据" class="filter-key"/>
    <el-select v-if="cfg.partnerField" v-model="partner" filterable clearable class="filter-party"
      :placeholder="cfg.partnerSrc==='suppliers'?'全部供应商':'全部客户'" @change="load">
        <el-option v-for="p in partners" :key="p.name" :label="p.name" :value="p.name"/>
    </el-select>
    <span v-if="acrossDates" class="list-count">{{exactNum?'完整单号 · 不限日期':'待审核 · 不限日期'}}</span>
    <div v-else class="date-pair">
      <el-date-picker v-model="d1" type="date" placeholder="开始日期" value-format="YYYY-MM-DD"/>
      <span>至</span><el-date-picker v-model="d2" type="date" placeholder="结束日期" value-format="YYYY-MM-DD"/>
    </div>
    <el-select v-if="cfg.audit && view==='list'" v-model="audit" clearable placeholder="审核状态" class="filter-status" @change="production && load()">
      <el-option label="待审核" value="待审核"/><el-option v-if="cfgKey==='q_cg_in' || cfgKey==='q_xs_out'" label="审批中" value="审批中"/><el-option label="已审核" value="已审核"/>
    </el-select>
    <div class="filter-actions">
      <el-button type="primary" aria-label="查询(Q)" :icon="icons.Search" @click="load">查询</el-button>
      <el-button :icon="icons.RefreshLeft" @click="reset">重置</el-button>
    </div>
  </div>
  <div class="vp-table" :class="{'issue-table':cfgKey==='q_prod_out'}" v-loading="loading">
    <el-table :data="filtered" stripe size="small" height="100%" :show-summary="!!cfg.totals" :summary-method="summary" @row-dblclick="showDetail">
      <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>暂无符合条件的单据</div></template>
      <el-table-column v-if="cfgKey!=='q_prod_out'" type="index" label="#" width="48" align="center" fixed="left"/>
      <el-table-column v-for="c in cfg.cols" :key="c[0]" :prop="c[0]" :label="c[1]" :min-width="colWidth(c)"
        :align="c[2]==='r'?'right':'left'" sortable :fixed="c[0]==='num'?'left':false">
        <template #default="{row}">
          <span v-if="(c[0]==='audit'||c[0]==='status') && row[c[0]]" class="state-label" :class="{complete:String(row[c[0]]).startsWith('已'),progress:row[c[0]]==='审批中'}">{{row[c[0]]}}</span>
          <span v-else :class="{'numeric-value':c[0]==='total'||c[0]==='amount','ref-no':c[0]==='num'}">{{fmt(row,c[0])}}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="actionWidth" fixed="right" class-name="query-actions" align="center">
        <template #default="s">
          <el-button size="small" @click="showDetail(s.row)">查看</el-button>
          <template v-if="(cfgKey==='q_prod_in' || cfgKey==='q_prod_out') && !s.row.mobile_posted">
            <el-button v-if="s.row.actions?.includes('edit')" size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
            <el-button v-if="s.row.actions?.includes('delete')" size="small" type="danger" plain @click="deleteRow(s.row)">删除</el-button>
            <el-button v-if="s.row.actions?.includes('audit')" size="small" type="success" plain @click="auditRow(s.row)">审核</el-button>
            <el-button v-if="s.row.actions?.includes('reverse')" size="small" type="warning" plain @click="unauditRow(s.row)">反审</el-button>
          </template>
          <template v-if="cfgKey==='q_qt_in' || cfgKey==='q_qt_out'">
            <el-button v-if="cfgKey!=='q_qt_in' || (s.row.audit||'待审核')!=='已审核'" size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
            <el-button v-if="cfgKey!=='q_qt_in' || (s.row.audit||'待审核')!=='已审核'" size="small" type="danger" plain @click="deleteRow(s.row)">删除</el-button>
            <template v-if="cfgKey==='q_qt_in'">
              <el-button v-if="(s.row.audit||'待审核')!=='已审核'" size="small" type="success" plain @click="auditRow(s.row)">审核</el-button>
              <el-button v-else size="small" type="warning" plain @click="unauditRow(s.row)">反审</el-button>
            </template>
          </template>
        </template>
      </el-table-column>
    </el-table>
  </div>
</div>

<el-dialog v-model="dlg" :title="'单据明细: ' + (curNum||'')" width="720px">
  <el-descriptions v-if="curHead" :column="3" border size="small">
    <el-descriptions-item v-for="k in headKeys()" :key="k" :label="headLabel(k)">{{ headValue(k, curHead[k]) }}</el-descriptions-item>
  </el-descriptions>
  <el-table v-if="curItems.length" :data="curItems" size="small" border style="margin-top:10px" max-height="320">
    <el-table-column prop="pcode" label="编码" width="110"/>
    <el-table-column prop="pname" label="名称" min-width="140"/>
    <el-table-column prop="qty" label="数量" width="80" align="right"/>
    <el-table-column prop="price" label="单价" width="90" align="right"/>
    <el-table-column prop="total" label="金额" width="100" align="right"/>
    <el-table-column prop="memo" label="备注" min-width="100"/>
  </el-table>
  <div v-if="curLogs.length" style="margin-top:14px">
    <div style="font-weight:bold;margin-bottom:6px">审核记录</div>
    <el-table :data="curLogs" size="small" border max-height="220">
      <el-table-column prop="created_at" label="时间" width="150"/>
      <el-table-column label="操作人" width="120"><template #default="s">{{ s.row.realname || s.row.username }}</template></el-table-column>
      <el-table-column prop="action" label="操作" width="130"/>
      <el-table-column label="状态" min-width="150"><template #default="s">{{ s.row.from_status ? s.row.from_status + ' → ' : '' }}{{ s.row.to_status || s.row.status }}</template></el-table-column>
    </el-table>
  </div>
  <template #footer><el-button @click="dlg=false">关闭</el-button></template>
</el-dialog>`;

const __Q_DETAIL_API = {
  q_cg_order: '/api/porder/purchase/', q_cg_in: '/api/purchase/', q_cg_ret: '/api/purchase/',
  q_xs_quote: '/api/quote/', q_xs_order: '/api/porder/sale/', q_xs_out: '/api/sale/', q_xs_ret: '/api/purchase/',
  q_prod_in: '/api/production/', q_prod_out: '/api/production/', q_sc_ret: '/api/misc/scrt/', q_ww_in: '/api/misc/wairu/', q_ww_tui: '/api/misc/watui/', q_ww_ling: '/api/misc/wailiao/',
  q_qt_in: '/api/misc/misc_in/', q_qt_out: '/api/misc/misc_out/'
};

function mountQueryVue(key, bar, grid) {
  const cfg = Q2_CFG[key];
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-q-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  let request = 0;
  const app = Vue.createApp({
    template: __VUE_Q_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), cfg, cfgKey: key, rows: [], partners: [], partner: '', d1: today.slice(0,8)+'01', d2: today, audit: '', keyword: '', loading: false,
      production: ['q_prod_out','q_prod_in'].includes(key), view:'list', counts:{},
      dlg: false, curNum: '', curHead: null, curItems: [], curLogs: [] }; },
    watch: { exactNum() { this.load(); } },
    computed: {
      exactNum() {
        const num = this.keyword.trim().toUpperCase();
        return this.production && /^SC[QLR][0-9]{11,}$/.test(num) ? num : '';
      },
      acrossDates() {
        return this.production && (this.view!=='list' || this.audit==='待审核' || !!this.exactNum);
      },
      actionWidth() {
        if (['q_prod_in','q_prod_out','q_qt_in'].includes(key)) return 186;
        return key === 'q_qt_out' ? 142 : 74;
      },
      filtered() {
        let r = this.rows.slice();
        if (this.cfg.ptype) r = r.filter(x => (x.ptype||'') === this.cfg.ptype);
        if (this.keyword) {
          const kw = this.keyword.trim().toLowerCase();
          const fields = [...new Set([...this.cfg.cols.map(c=>c[0]),'num','pcode','pname','name','dept','receiver','warehouse','status','audit'])];
          r = r.filter(x => fields.some(k => String(x[k] ?? '').toLowerCase().includes(kw)));
        }
        if (this.cfg.partnerField && this.partner) r = r.filter(x => (x[this.cfg.partnerField]||'') === this.partner);
        if (!this.acrossDates && this.d1) r = r.filter(x => String(x[this.cfg.dateKey]||'').slice(0,10) >= this.d1);
        if (!this.acrossDates && this.d2) r = r.filter(x => String(x[this.cfg.dateKey]||'').slice(0,10) <= this.d2);
        if (this.cfg.audit && this.audit) r = r.filter(x => (x.audit||'待审核') === this.audit);
        return r;
      }
    },
    methods: {
      colWidth(c) {
        if (c[0] === 'plan_num') return 150;
        if (this.cfgKey === 'q_prod_out') {
          return { num:150, mdate:112, audit:98, dept:78, receiver:84, pcode:104, pname:110, warehouse:80, qty:76, operator:84 }[c[0]] || 110;
        }
        if (c[0] === 'num') return 165;
        return c[2] === 'r' ? 100 : 115;
      },
      changeView() {
        this.keyword = this.audit = '';
        this.rows = [];
        this.load();
      },
      reset() {
        this.keyword = this.audit = this.partner = '';
        this.d1 = today.slice(0,8)+'01';
        this.d2 = today;
        this.load();
      },
      fmt(row, k) {
        if (k === 'wid') return row.warehouse || row.wid;
        if (k === 'pid') return row.pcode || row.pid;
        if (k === 'total' && row.freight !== undefined) return (Number(row.total||0)+Number(row.freight||0)+Number(row.misc_fee||0)-Number(row.discount||0)).toFixed(2);
        if (/(total|amount|paid|freight|discount|misc_fee)$/.test(k) && row[k] !== undefined && row[k] !== null && row[k] !== '') return Number(row[k]).toFixed(2);
        return row[k];
      },
      async load() {
        if (!this.acrossDates && this.d1 && this.d2 && this.d1>this.d2) return ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
        const id = ++request;
        this.loading = true;
        try {
          const params = [];
          if (this.cfg.ptype) params.push('ptype=' + encodeURIComponent(this.cfg.ptype));
          if (!this.acrossDates && this.d1) params.push('d1=' + encodeURIComponent(this.d1));
          if (!this.acrossDates && this.d2) params.push('d2=' + encodeURIComponent(this.d2));
          if (this.view==='mine') params.push('mine=1');
          if (this.view==='review') params.push('pending=1');
          if (this.production && this.audit==='待审核') params.push('awaiting=1');
          if (this.exactNum) params.push('num=' + encodeURIComponent(this.exactNum));
          let url = this.cfg.api;
          if (params.length) url += (url.indexOf('?') >= 0 ? '&' : '?') + params.join('&');
          const [rows, counts] = await Promise.all([api(url), this.production ? api('/api/production_pending') : null]);
          if (id === request) {
            this.rows = rows;
            this.counts = counts?.[key.slice(2)] || {};
            if (this.view==='review' && this.counts.review==null) this.view='list';
          }
        } catch(e) { if (id === request) { this.rows=[]; this.counts={}; ElementPlus.ElMessage.error('加载失败: '+e.message); } }
        finally { if (id === request) this.loading = false; }
      },
      summary({columns}) {
        const numKeys = (this.cfg.totals || []).map(t => t[0]);
        return columns.map(({property}) => {
          if (property === 'num') return '合计';
          if (!numKeys.includes(property)) return '';
          const s = this.filtered.reduce((a, r) => a + (perNum(r, property, this.cfg) || 0), 0);
          return s.toFixed(2);
        });
      },
      async doPrint() {
        const rows = this.filtered || [];
        if (!rows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const cols = this.cfg.cols.map(c => [c[0], c[1], c[2]]);
        let tpl = {};
        try { tpl = await api('/api/report_tpl/query:' + this.cfgKey) || {}; } catch (e) {}
        printGrid({ title: this.cfg.title, subtitle: this.acrossDates ? '不限日期' : '从 ' + (this.d1||'') + ' 至 ' + (this.d2||''), cols: cols, rows: rows, tpl: tpl });
      },
      exportCsv() {
        if (!this.filtered.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const head = this.cfg.cols.map(c => c[1]), keys = this.cfg.cols.map(c => c[0]);
        const lines = [head.join(',')].concat(this.filtered.map(r => keys.map(k => '"' + String(this.fmt(r,k)==null?'':this.fmt(r,k)).replace(/"/g,'""') + '"').join(',')));
        const blob = new Blob(['\ufeff'+lines.join('\r\n')], {type:'text/csv;charset=utf-8'});
        const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = this.cfg.title + '.csv'; a.click();
      },
      headLabel(k) {
        if (k === 'plan_num') return '材料领用计划';
        const m = {num:'单号',mdate:'日期',ptype:'单据类型',wid:'仓库',wid_name:'仓库',dept:'部门',receiver:'领料人',keyman:'经手人',memo:'备注',audit:'审核',auditor:'审核人',operator:'制单',makedate:'制单时间',supplier:'供应商',customer:'客户',partner:'往来单位',total:'金额',status:'状态',qty:'数量',price:'单价',amount:'金额',code:'编号',name:'名称',pcode:'编码',pname:'名称',warehouse:'仓库',created_at:'创建时间',updated_at:'更新时间'};
        return m[k] || k;
      },
      headValue(k, v) {
        if (k === 'wid' && this.curHead && this.curHead.wid_name) return this.curHead.wid_name;
        return v;
      },
      headKeys() {
        if (!this.curHead) return [];
        return Object.keys(this.curHead).filter(function(k){ return ['id','wid_name','dept_name','makedate','items','logs','dept_id','warehouse_id','mobile_posted','actions'].indexOf(k) < 0; });
      },
      editRow(row) {
        if (this.cfgKey === 'q_prod_out') { if ((row.audit || '待审核') !== '已审核') editProdIssue(row.num); }
        else if (this.cfgKey === 'q_prod_in') { if ((row.audit || '待审核') !== '已审核') editProdIn(row.num); }
        else if (this.cfgKey === 'q_qt_in') editMisc('misc_in', row.num);
        else if (this.cfgKey === 'q_qt_out') editMisc('misc_out', row.num);
      },
      deleteRow(row) {
        if (!confirm('删除单据 ' + row.num + ' ?')) return;
        let url = '/api/production/' + encodeURIComponent(row.num);
        if (this.cfgKey === 'q_qt_in') url = '/api/misc/misc_in/' + encodeURIComponent(row.num);
        else if (this.cfgKey === 'q_qt_out') url = '/api/misc/misc_out/' + encodeURIComponent(row.num);
        api(url, 'DELETE').then(()=>{ this.load(); ElementPlus.ElMessage.success('已删除'); }).catch(e=>ElementPlus.ElMessage.error(e.message));
      },
      auditRow(row) {
        const base = this.cfgKey === 'q_qt_in' ? '/api/misc/misc_in/' : '/api/production/';
        api(base + encodeURIComponent(row.num) + '/audit', 'POST', { status: '已审核' }).then(()=>{ this.load(); ElementPlus.ElMessage.success('已审核'); }).catch(e=>ElementPlus.ElMessage.error(e.message));
      },
      unauditRow(row) {
        const base = this.cfgKey === 'q_qt_in' ? '/api/misc/misc_in/' : '/api/production/';
        api(base + encodeURIComponent(row.num) + '/audit', 'POST', { status: '待审核' }).then(()=>{ this.load(); ElementPlus.ElMessage.success('已反审，库存已回冲'); }).catch(e=>ElementPlus.ElMessage.error(e.message));
      },
      async showDetail(row) {
        const apiBase = __Q_DETAIL_API[this.cfgKey];
        this.curNum = row.num;
        if (!apiBase || !row.num) {
          this.curHead = row;
          this.curItems = [];
          this.curLogs = [];
          this.dlg = true;
          return;
        }
        try {
          const d = await api(apiBase + encodeURIComponent(row.num));
          this.curHead = d.head || (d.rows ? null : d);
          this.curItems = d.items || [];
          this.curLogs = d.logs || [];
        } catch(e) {
          if (['q_prod_in','q_prod_out'].includes(this.cfgKey)) {
            this.dlg=false; this.curHead=null; this.curItems=[]; this.curLogs=[];
            this.load();
            return ElementPlus.ElMessage.error(e.message);
          }
          this.curHead = Object.assign({}, row); this.curItems = []; this.curLogs = [];
        }
        this.dlg = true;
      }
    },
    async mounted() {
      if (this.cfg.partnerSrc) this.partners = await api('/api/' + this.cfg.partnerSrc).catch(()=>[]);
      await this.load();
    }
  });
  app.use(ElementPlus);
  const vm = app.mount('#vue-q-app');
  window.__Q_VM = vm;
  status(cfg.title + ' (Element Plus 版)');
}
function perNum(r, k, cfg) {
  if (k === 'total' && r.freight !== undefined) return Number(r.total||0)+Number(r.freight||0)+Number(r.misc_fee||0)-Number(r.discount||0);
  return Number(r[k] || 0);
}
async function q2Page(key, bar, grid) { return mountQueryVue(key, bar, grid); }
