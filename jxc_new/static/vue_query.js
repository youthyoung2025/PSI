/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Shared desktop paging in vue_stock.js. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 单据查询通用 Element Plus 组件 (覆盖 q2Page, 覆盖全部 q_* 查询页) ================= */
const __VUE_Q_TPL = `
<div class="vp-wrap query-page">
  <div class="vp-toolbar list-head">
    <h2>{{cfg.title}}</h2><span v-if="!loadError" class="list-count">共 {{filtered.length}} 条</span>
    <el-radio-group v-if="production" v-model="view" size="small" aria-label="生产单据范围" @change="changeView">
      <el-radio-button label="list">单据查询</el-radio-button>
      <el-radio-button label="mine">我制单的待审单据{{counts.mine==null?'':' · '+counts.mine}}</el-radio-button>
      <el-radio-button v-if="counts.review!=null" label="review">待我审核 · {{counts.review}}</el-radio-button>
    </el-radio-group>
    <div class="list-tools">
      <el-button :icon="icons.Printer" :disabled="loading || !!loadError" @click="doPrint">打印</el-button>
      <el-button v-if="canExport" :disabled="loading || !!loadError" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="keyword" clearable :prefix-icon="icons.Search" @keyup.enter="load"
      :placeholder="cfg.cols.some(c=>c[0]==='pcode')?'单号、产品或仓库':'搜索单号或单据内容'" aria-label="搜索单据" class="filter-key"/>
    <el-select-v2 v-if="canPickPartner" v-model="partner" filterable clearable class="filter-party" :options="partners" :disabled="!!flow && loading"
      :placeholder="cfg.partnerSrc==='suppliers'?'全部供应商':'全部客户'" @visible-change="(customerQuery || flow) && $event && refreshPartners()" @change="load"/>
    <span v-if="acrossDates" class="list-count">{{exactNum?'完整单号':flow?audit:'待审核'}} · 不限日期</span>
    <div v-else class="date-pair">
      <el-date-picker v-model="d1" type="date" placeholder="开始日期" value-format="YYYY-MM-DD"/>
      <span>至</span><el-date-picker v-model="d2" type="date" placeholder="结束日期" value-format="YYYY-MM-DD"/>
    </div>
    <el-select v-if="flow" v-model="audit" clearable placeholder="转单状态" class="filter-status" @change="load">
      <el-option v-for="state in flow.states" :key="state" :label="state" :value="state"/>
    </el-select>
    <el-select v-else-if="cfg.audit && view==='list'" v-model="audit" clearable placeholder="审核状态" class="filter-status" @change="production && load()">
      <el-option label="待审核" value="待审核"/><el-option v-if="cfgKey==='q_cg_in' || cfgKey==='q_xs_out'" label="审批中" value="审批中"/><el-option label="已审核" value="已审核"/>
    </el-select>
    <div class="filter-actions">
      <el-button type="primary" aria-label="查询(Q)" :icon="icons.Search" @click="load">查询</el-button>
      <el-button :icon="icons.RefreshLeft" @click="reset">重置</el-button>
    </div>
  </div>
  <div class="vp-table" :class="{'issue-table':cfgKey==='q_prod_out'}" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" highlight-current-row @sort-change="sortList" stripe size="small" height="100%" :show-summary="!!cfg.totals" :summary-method="summary" @row-dblclick="showDetail">
      <template #empty><div class="list-empty" :role="loadError?'alert':null"><el-icon><component :is="loadError?icons.Warning:icons.FolderOpened"/></el-icon>{{loadError || '暂无符合条件的单据'}}</div></template>
      <el-table-column v-if="cfgKey!=='q_prod_out' && !flow" type="index" :index="listIndex" label="#" width="64" align="center" fixed="left"/>
      <el-table-column v-for="c in displayCols" :key="c[0]" :prop="c[0]" :label="c[1]" :min-width="colWidth(c)"
        :align="c[2]==='r'?'right':'left'" sortable="custom" :fixed="c[0]==='num' && !flow?'left':false">
        <template #default="{row}">
          <span v-if="(c[0]==='audit'||c[0]==='status') && row[c[0]]" class="state-label" :class="{complete:String(row[c[0]]).startsWith('已'),progress:row[c[0]]==='审批中'}">{{row[c[0]]}}</span>
          <span v-else :class="{'numeric-value':c[0]==='total'||c[0]==='amount','ref-no':c[0]==='num'}">{{fmt(row,c[0])}}</span>
          <template v-if="compactOrder && c[0]==='num' && row.status">
            <br><span class="state-label" :class="{complete:row.status===flow.states[1]}">{{row.status}}</span>
          </template>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="actionWidth" fixed="right" class-name="query-actions" align="center">
        <template #default="s">
          <el-button size="small" @click="showDetail(s.row)">查看</el-button>
          <span v-if="s.row.period_closed" class="list-count"> 已结账</span>
          <template v-if="flow?.edit && s.row.status===flow.states[0]">
            <el-button v-if="flow.convert" size="small" type="success" plain :disabled="changing || unresolved.has(s.row.num)" @click="convertRow(s.row)">{{unresolved.has(s.row.num)?'待核对':flow.label}}</el-button>
            <el-button size="small" type="danger" plain :disabled="changing || unresolved.has(s.row.num)" @click="deleteRow(s.row)">删除</el-button>
          </template>
          <template v-if="production && !s.row.mobile_posted && !s.row.period_closed">
            <el-button v-if="s.row.actions?.includes('edit')" size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
            <el-button v-if="s.row.actions?.includes('delete')" size="small" type="danger" plain @click="showDetail(s.row)">删除</el-button>
            <el-button v-if="s.row.actions?.includes('audit')" size="small" type="success" plain @click="showDetail(s.row)">审核</el-button>
            <el-button v-if="s.row.actions?.includes('reverse')" size="small" type="warning" plain @click="showDetail(s.row)">反审</el-button>
          </template>
          <template v-if="canManageMisc && !s.row.period_closed">
            <template v-if="s.row.audit==='待审核'">
              <el-button size="small" type="primary" plain @click="editRow(s.row)">修改</el-button>
              <el-button size="small" type="danger" plain @click="showDetail(s.row)">删除</el-button>
              <el-button size="small" type="success" plain @click="showDetail(s.row)">审核</el-button>
            </template>
            <el-button v-else-if="s.row.audit==='已审核'" size="small" type="warning" plain @click="showDetail(s.row)">反审</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
</div>

<el-dialog v-model="dlg" :title="'单据明细: ' + (curNum||'')" :width="production || misc?'min(900px,96%)':'min(840px,96%)'">
  <el-alert v-if="curHead?.period_closed" title="已结账 · 原单只读" type="info" :closable="false"/>
  <el-descriptions v-if="curHead" :column="detailColumns" border size="small">
    <el-descriptions-item v-for="k in headKeys()" :key="k" :label="headLabel(k)">{{ headValue(k, curHead[k]) }}</el-descriptions-item>
  </el-descriptions>
  <el-table v-if="curItems.length" :data="curItems" highlight-current-row size="small" border style="margin-top:10px" max-height="320">
    <el-table-column prop="pcode" label="编码" width="110"/>
    <el-table-column prop="pname" label="名称" min-width="140"/>
    <el-table-column v-if="production || misc" prop="unit" label="单位" width="78"/>
    <el-table-column prop="qty" label="数量" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="price" label="单价" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="total" label="金额" width="135" align="right" :formatter="$decimal.column"/>
    <el-table-column prop="memo" label="备注" min-width="100"/>
  </el-table>
  <sale-batch-list v-if="cfgKey==='q_xs_out'" :moves="batchMoves"/>
  <div v-if="curLogs.length" style="margin-top:14px">
    <div style="font-weight:bold;margin-bottom:6px">审核记录</div>
    <el-table :data="curLogs" highlight-current-row size="small" border max-height="220">
      <el-table-column label="时间" width="170"><template #default="s">{{ s.row.created_at || s.row.ts }}</template></el-table-column>
      <el-table-column label="操作人" width="120"><template #default="s">{{ s.row.realname || s.row.username }}</template></el-table-column>
      <el-table-column prop="action" label="操作" width="130"/>
      <el-table-column v-if="curLogs.some(row=>row.to_status || row.status)" label="状态" min-width="150"><template #default="s">{{ s.row.from_status ? s.row.from_status + ' → ' : '' }}{{ s.row.to_status || s.row.status }}</template></el-table-column>
    </el-table>
  </div>
  <template #footer>
    <el-button v-if="directKey && inventoryActions.includes('edit')" type="primary" plain :disabled="changing" @click="editRow(curHead)">修改</el-button>
    <el-button v-if="inventoryActions.includes('delete')" type="danger" plain :disabled="changing" @click="changeInventory('delete')">删除单据</el-button>
    <el-button v-if="inventoryActions.includes('audit')" type="success" :disabled="changing" @click="changeInventory('audit')">确认审核</el-button>
    <el-button v-if="inventoryActions.includes('reverse')" type="warning" :disabled="changing" @click="changeInventory('reverse')">确认反审</el-button>
    <el-button v-if="tradeDelete" type="danger" plain :disabled="changing" @click="removeTrade">删除单据</el-button>
    <el-button @click="dlg=false">关闭</el-button>
  </template>
</el-dialog>`;

const __Q_DETAIL_API = {
  q_cg_order: '/api/porder/purchase/', q_cg_in: '/api/purchase/', q_cg_ret: '/api/purchase/',
  q_xs_quote: '/api/quote/', q_xs_order: '/api/porder/sale/', q_xs_out: '/api/sale/', q_xs_ret: '/api/purchase/',
  q_prod_in: '/api/production/', q_prod_out: '/api/production/', q_sc_ret: '/api/misc/scrt/', q_ww_in: '/api/misc/wairu/', q_ww_tui: '/api/misc/watui/', q_ww_ling: '/api/misc/wailiao/',
  q_qt_in: '/api/misc/misc_in/', q_qt_out: '/api/misc/misc_out/'
};

function mountQueryVue(key, bar, grid) {
  const cfg = {...Q2_CFG[key]};
  const flow = entryForms.orderFlow(key);
  const directKey = Object.keys(editableDirectQueries).find(type=>editableDirectQueries[type]===key);
  // 这里的总额包含运杂费并扣减优惠，不改动传统页面的商品金额列。
  if ((key === 'q_cg_in' || key === 'q_xs_out') && cfg.cols.some(([field]) => field === 'freight')) {
    const label = key === 'q_cg_in' ? '应付金额' : '应收金额';
    const relabel = col => col[0] === 'total' ? ['total', label, ...col.slice(2)] : col;
    cfg.cols = cfg.cols.map(relabel);
    cfg.totals = cfg.totals?.map(relabel);
  }
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-q-app" style="height:100%"></div>';
  const now = new Date();
  const today = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const searchFields = [...new Set([...cfg.cols.map(c=>c[0]),'num','pcode','pname','name','dept','receiver','warehouse','status','audit'])];
  let request = 0, detailRequest = 0, partnerRequest = 0, orderResize;
  const app = Vue.createApp({
    mixins: [jxcPagedList('filtered')],
    template: __VUE_Q_TPL,
    components: { SaleBatchList },
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), cfg, cfgKey: key, rows: [], partners: [], partner: '', d1: today.slice(0,8)+'01', d2: today, audit: '', keyword: '', loading: false, loadError:'',
      production: ['q_prod_out','q_prod_in'].includes(key), view:'list', counts:{}, changing:false, flow, orderWidth:grid.clientWidth, unresolved:new Set(),
      canExport:navGuard('export_all',true), customerQuery:cfg.partnerSrc==='customers',
      canPickPartner:!!cfg.partnerField && (ME?.is_admin || ME?.perms?.[cfg.partnerSrc]!==false),
      directKey, misc: !!directKey || ['q_qt_in','q_qt_out'].includes(key),
      canManageMisc: (ME?.is_admin || ME?.perms?.products!==false) &&
        ((key==='q_qt_in' && navGuard('misc_in',true)) || (key==='q_qt_out' && navGuard('misc_out',true))),
      dlg: false, detailColumns:3, curNum: '', curHead: null, curItems: [], batchMoves: null, curLogs: [], tradeDelete:'' }; },
    watch: {
      exactNum() { this.load(); },
      keyword() { this.pageNo = 1; },
      partner() { this.pageNo = 1; },
      audit() { this.pageNo = 1; },
      d1() { this.pageNo = 1; },
      d2() { this.pageNo = 1; }
    },
    computed: {
      inventoryActions() {
        const h=this.curHead;
        if (directKey) return this.dlg && h?.num===this.curNum && this.curItems.length &&
          navGuard(directKey,true) ? directStockActions(h) : [];
        return (this.production || this.canManageMisc) && this.dlg && h?.num===this.curNum && !h.period_closed && !h.mobile_posted &&
          this.curItems.length && Array.isArray(h.actions) && /^[0-9a-f]{64}$/.test(h.expected) ? h.actions : [];
      },
      exactNum() {
        const num = this.keyword.trim().toUpperCase();
        if (flow) return /^(?:CGD|XSD|BJ)\d{11,}$/.test(num) ? num : '';
        return this.production && /^SC[QLR][0-9]{11,}$/.test(num) ? num : '';
      },
      acrossDates() {
        if (flow) return this.audit===flow.states[0] || !!this.exactNum;
        return this.production && (this.view!=='list' || this.audit==='待审核' || !!this.exactNum);
      },
      compactOrder() { return !!flow && this.orderWidth < 460; },
      displayCols() {
        return this.compactOrder ? this.cfg.cols.filter(c=>c[0]!=='status') : this.cfg.cols;
      },
      actionWidth() {
        if (this.compactOrder && flow.convert) return Math.min(195, Math.max(170, this.orderWidth - 160));
        if (flow?.edit) return flow.convert ? 195 : 112;
        if (this.production || this.canManageMisc) return 186;
        return __Q_DETAIL_API[key] && !flow ? 112 : 74;
      },
      filtered() {
        const {keyword, partner, audit, d1, d2} = this;
        const kw = keyword.trim().toLowerCase();
        return Vue.markRaw(this.rows.filter(row => {
          if (cfg.ptype && row.ptype !== cfg.ptype) return false;
          if (cfg.partnerField && partner && row[cfg.partnerField] !== partner) return false;
          if (flow && audit && row.status!==audit) return false;
          if (flow && this.exactNum && row.num!==this.exactNum) return false;
          if (cfg.audit && audit && (row.audit || '待审核') !== audit) return false;
          const day = String(row[cfg.dateKey] || '').slice(0,10);
          if (!this.acrossDates && ((d1 && day < d1) || (d2 && day > d2))) return false;
          return !kw || searchFields.some(k => String(row[k] ?? '').toLowerCase().includes(kw));
        }));
      },
      listTotals() {
        const out = {num:'合计'};
        for (const [key] of (cfg.totals || [])) {
          out[key] = jxcUI.preview(() => jxcUI.sumText(this.filtered,row=>perNum(row,key,cfg), true));
        }
        return out;
      }
    },
    methods: {
      async refreshPartners() {
        if (!this.canPickPartner) return;
        const id = ++partnerRequest;
        this.partners = [];
        const rows = await api('/api/' + cfg.partnerSrc + '?for_query=1').catch(()=>null);
        if (id !== partnerRequest || !rows) return;
        this.partners = Vue.markRaw(rows.map(p=>({label:p.name,value:p.name})));
        return rows;
      },
      async resumeOrderQuery() {
        // 切回标签时，先让旧列表、详情和下拉请求失效，包括尚未返回的请求。
        const id=++request, selected=this.partner;
        ++detailRequest;
        ++partnerRequest;
        this.loading=false;
        this.loadError='';
        this.rows=[];
        this.partner='';
        this.partners=[];
        this.dlg=false;
        this.curHead=null;
        this.curNum='';
        this.curItems=[];
        this.curLogs=[];
        if (selected) {
          this.loading=true;
          const options=await this.refreshPartners();
          if (id!==request) return;
          this.loading=false;
          if (!options) {
            this.loadError='无法核对往来单位，请重新查询';
            return;
          }
          if (options.some(p=>p.name===selected)) this.partner=selected;
          else ElementPlus.ElMessage.warning('原往来单位已不在可选范围内，已清除该筛选');
        }
        this.load();
      },
      colWidth(c) {
        if (this.compactOrder && c[0]==='num') return Math.max(144, this.orderWidth - this.actionWidth);
        if (flow) return {num:160,status:92,mdate:112,total:125,operator:88,keyman:95}[c[0]] || 120;
        if (c[0] === 'plan_num') return 150;
        if (this.cfgKey === 'q_prod_out') {
          return { num:150, mdate:112, audit:98, dept:78, receiver:84, pcode:104, pname:110, warehouse:80, qty:76, operator:84 }[c[0]] || 110;
        }
        if (c[0] === 'num') return 165;
        return c[2] === 'r' ? 142 : 115;
      },
      changeView() {
        this.pageNo = 1;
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
        if (k === 'total' && row.freight !== undefined) return jxcUI.preview(() => jxcUI.money(perNum(row,k,cfg)));
        if (/(total|amount|paid|freight|discount|misc_fee)$/.test(k) && row[k] !== undefined && row[k] !== null && row[k] !== '') return jxcUI.money(row[k]);
        return jxcUI.cell(row[k]);
      },
      async load(mode) {
        if (!this.acrossDates && this.d1 && this.d2 && this.d1>this.d2) {
          ElementPlus.ElMessage.warning('开始日期不能晚于结束日期');
          return;
        }
        const id = ++request;
        this.loading = true;
        this.loadError = '';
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
          const [rows, counts] = await Promise.all([mode==='csv' ? jxcCsvRows(url) : api(url), this.production ? api('/api/production_pending') : null]);
          if (id === request) {
            this.rows = Vue.markRaw(cfg.returned ? rows.map(returnSummary) : rows);
            this.counts = counts?.[key.slice(2)] || {};
            if (this.view==='review' && this.counts.review==null) this.view='list';
            return true;
          }
        } catch(e) {
          if (id === request) {
            this.rows=[]; this.counts={};
            if (flow) this.loadError='加载失败: '+e.message;
            else ElementPlus.ElMessage.error('加载失败: '+e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      summary({columns}) {
        const totals = this.listTotals;
        return columns.map(({property}) => totals[property] ?? '');
      },
      sortValue(row, key) {
        return key === 'total' ? perNum(row,key,cfg) : row[key];
      },
      async doPrint() {
        if (!this.orderedRows.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const id = request;
        const cols = this.cfg.cols.map(c => [c[0], c[1], c[2]]);
        let tpl = {};
        try { tpl = await api('/api/report_tpl/query:' + this.cfgKey) || {}; } catch (e) {}
        if (flow && id !== request) return;
        if ((flow || this.customerQuery || this.production) && !await jxcCheckPrintRows(this,cols.map(c=>c[0]))) return;
        const rows = this.orderedRows;
        printGrid({ title: this.cfg.title, subtitle: this.acrossDates ? '不限日期' : '从 ' + (this.d1||'') + ' 至 ' + (this.d2||''), cols: cols, rows: rows.map(r=>r.freight===undefined ? r : {...r,total:perNum(r,'total',cfg)}), tpl: tpl });
      },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        if (!this.filtered.length) { ElementPlus.ElMessage.warning('无数据'); return; }
        const head = this.cfg.cols.map(c => c[1]), keys = this.cfg.cols.map(c => c[0]);
        jxcListCsv(this.cfg.title, head, this.orderedRows, keys, this.fmt);
      },
      headLabel(k) {
        if (k === 'plan_num') return '材料领用计划';
        if (flow && k === 'custom_num') return '自定义单号';
        if (cfg.returned && k === 'supplier') return cfg.partnerSrc==='customers' ? '客户' : '供应商';
        if (cfg.returned && k === 'total') return '退货金额';
        if (this.misc && k==='btype') return '单据类型';
        if (this.misc && k==='auditor') return miscAuditLabel(this.curHead,this.curLogs);
        if (this.misc && k==='reason') return directKey==='scrt'?'业务原因':
          (key==='q_qt_out' || directKey==='wailiao')?'发往单位':'来源单位';
        if (this.misc && k==='custom_num') return '自定义单号';
        if (key==='q_cg_in' || key==='q_xs_out') {
          const trade = {paid:key==='q_xs_out'?'已收':'已付',paytype:'结算方式',custom_num:'自定义单号',pay_date:'收付日期',
            invoice_type:'开票状态',deal_type:'交易类型',contact:'联系人',mobile:'手机',pay_account:'收付账户',
            freight:'运费',misc_fee:'杂费',discount:'优惠',total:'商品金额'};
          if (trade[k]) return trade[k];
        }
        const m = {num:'单号',mdate:'日期',ptype:'单据类型',wid:'仓库',wid_name:'仓库',dept:'部门',receiver:'领料人',keyman:'经手人',memo:'备注',audit:'审核',auditor:'审核人',operator:'制单',makedate:'制单时间',supplier:'供应商',customer:'客户',partner:'往来单位',total:'金额',status:'状态',qty:'数量',price:'单价',amount:'金额',code:'编号',name:'名称',pcode:'编码',pname:'名称',warehouse:'仓库',created_at:'创建时间',updated_at:'更新时间'};
        return m[k] || k;
      },
      headValue(k, v) {
        if (k === 'wid') return this.curHead?.wid_name || WAREHOUSES.find(w=>w.id===v)?.name || v;
        if ((cfg.returned || this.misc) && k === 'total') return jxcUI.money(v);
        return jxcUI.cell(v);
      },
      headKeys() {
        if (!this.curHead) return [];
        if (this.misc) {
          const h=this.curHead;
          return ['num','mdate','btype','wid',...(key==='q_sc_ret' && h.plan_num?['plan_num']:[]),'reason','keyman','operator','audit',
            ...(miscAuditLabel(h,this.curLogs)?['auditor']:[]),'total',
            ...(h.partner && h.partner!==h.reason?['partner']:[]),...(h.custom_num?['custom_num']:[])];
        }
        return Object.keys(this.curHead).filter(function(k){ return ['id','wid_name','dept_name','makedate','items','logs','dept_id','warehouse_id','mobile_posted','actions','expected','inventory_tracked','period_closed'].indexOf(k) < 0; });
      },
      editRow(row) {
        if (row.period_closed) return;
        if (this.cfgKey === 'q_prod_out') { if ((row.audit || '待审核') !== '已审核') editProdIssue(row.num); }
        else if (this.cfgKey === 'q_prod_in') { if ((row.audit || '待审核') !== '已审核') editProdIn(row.num); }
        else if (this.cfgKey === 'q_qt_in') editMisc('misc_in', row.num);
        else if (this.cfgKey === 'q_qt_out') editMisc('misc_out', row.num);
        else if (directKey && !this.changing && this.inventoryActions.includes('edit'))
          editMisc(directKey, row.num, row.expected);
      },
      async convertRow(row) {
        if (this.changing || this.unresolved.has(row.num)) return;
        this.changing=true;
        try {
          if (await entryForms.convertOrder(flow,row)) await this.load();
        } catch(e) {
          if (e.uncertain) this.unresolved.add(row.num);
          ElementPlus.ElMessage.error(e.message);
          await this.load();
        } finally { this.changing=false; }
      },
      async deleteRow(row) {
        if (key==='q_cg_in' || key==='q_xs_out') return this.showDetail(row);
        if (row.period_closed || this.changing || this.unresolved.has(row.num) || !confirm('删除单据 ' + row.num + ' ?')) return;
        this.changing=true;
        try {
          await api(__Q_DETAIL_API[key] + encodeURIComponent(row.num), 'DELETE');
          entryForms.documentChanged(__Q_DETAIL_API[key],row.num,'delete');
          ElementPlus.ElMessage.success('已删除');
        } catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { await this.load(); this.changing=false; }
      },
      async removeTrade() {
        const num=this.curNum, expected=this.tradeDelete, base=__Q_DETAIL_API[key];
        if (this.changing || !this.dlg || !expected || this.curHead?.num!==num ||
            !confirm('删除单据 '+num+'？库存、往来和随单收付将回冲，删除后不可恢复。')) return;
        this.changing=true;
        this.tradeDelete='';
        try {
          const result=await api(base+encodeURIComponent(num),'DELETE',null,expected);
          if (result?.ok!==1) throw new Error('删除结果未确认，请重新查单');
          entryForms.documentChanged(base,num,'delete');
          entryForms.success('已删除 '+num);
        } catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally {
          if (this.curNum===num) this.dlg=false;
          this.changing=false;
          await this.load();
        }
      },
      async changeInventory(action) {
        if (this.changing || !this.inventoryActions.includes(action)) return;
        const {num,expected}=this.curHead, base=__Q_DETAIL_API[key], path=base+encodeURIComponent(num);
        const remove=action==='delete', status=action==='audit'?'已审核':'待审核';
        if (remove && !confirm('删除'+(this.production?'生产单':this.curHead.btype+'单')+' '+num+'？'+
            (directKey?'库存将回冲，':'')+'删除后不可恢复。')) return;
        this.changing=true;
        try {
          const result=remove ? await api(path,'DELETE',null,expected) :
            await api(path+'/audit','POST',{status},expected);
          if (result?.ok!==1 || ((directKey || 'num' in result) && result.num!==num) ||
              (this.misc && !remove && result.unchanged!==true && !stockAuditMatches(result,num,expected,status,false)))
            throw Object.assign(new Error('操作结果未确认，请重新查单'),{uncertain:true});
          entryForms.documentChanged(base,num,remove?'delete':'audit');
          if (result.unchanged) ElementPlus.ElMessage.warning('单据状态已变化，未重复操作');
          else entryForms.success((remove?'已删除 ':action==='audit'?'已审核 ':'已反审 ')+num);
        } catch(e) {
          if (e.stale || e.uncertain) entryForms.documentChanged(base,num,'edit');
          ElementPlus.ElMessage.error(e.message);
        } finally {
          this.dlg=false;
          this.changing=false;
          await this.load();
        }
      },
      async showDetail(row) {
        if (this.changing) return;
        const id = ++detailRequest;
        this.tradeDelete='';
        this.detailColumns = window.innerWidth < 560 ? 1 : window.innerWidth < 800 ? 2 : 3;
        const apiBase = __Q_DETAIL_API[this.cfgKey];
        this.curNum = row.num;
        this.batchMoves = null;
        if (!apiBase || !row.num) {
          // 收款和发票没有独立详情接口，重新核对原单，不能沿用改权前的行。
          if (this.customerQuery) {
            this.dlg = false;
            this.curHead = null;
            if (!await this.load() || id !== detailRequest) return;
            const current = this.rows.find(r=>r.num===row.num);
            if (!current) return ElementPlus.ElMessage.warning('单据已不存在或不在当前查询范围内');
            row = current;
          }
          this.curHead = row;
          this.curItems = [];
          this.curLogs = [];
          this.dlg = true;
          return;
        }
        try {
          const d = await api(apiBase + encodeURIComponent(row.num));
          if (id !== detailRequest) return;
          if (this.production && (d.head?.num!==row.num || d.head.ptype!==(key==='q_prod_out'?'生产领料':'生产入库') ||
              !Array.isArray(d.items) || !d.items.length)) throw new Error('原单不匹配，请重新查询');
          if (this.misc) checkMiscDetail(d,directKey ? stockLabels[directKey] : key==='q_qt_in'?'其它入库':'其它出库',row.num,row);
          if (key==='q_cg_in' || key==='q_xs_out') {
            if (d.head?.num!==row.num || !Array.isArray(d.items)) throw new Error('原单不匹配，请重新查询');
            if (/^[0-9a-f]{64}$/.test(d.changes?.delete)) this.tradeDelete=d.changes.delete;
          }
          this.curHead = cfg.returned ? returnSummary(d.head) : d.head || (d.rows ? null : d);
          this.curItems = this.production ? d.items.map(item=>({...item,total:jxcAmount.line(item.qty,item.price ?? 0)})) : d.items || [];
          this.batchMoves = d.batch_moves || null;
          this.curLogs = d.logs || [];
        } catch(e) {
          if (id !== detailRequest) return;
          if (flow || this.production || this.misc || ['q_cg_in','q_cg_ret','q_xs_out','q_xs_ret'].includes(this.cfgKey)) {
            this.dlg=false; this.curHead=null; this.curItems=[]; this.curLogs=[];
            this.load();
            return ElementPlus.ElMessage.error(e.message);
          }
          this.curHead = Object.assign({}, row); this.curItems = []; this.curLogs = [];
        }
        this.dlg = true;
      }
    },
    beforeUnmount() {
      orderResize?.disconnect();
      if (flow) document.removeEventListener('jxc-pane-show',this.resumeOrderQuery);
    },
    async mounted() {
      if (flow) {
        document.addEventListener('jxc-pane-show',this.resumeOrderQuery);
        orderResize = new ResizeObserver(([entry])=>{
          if (entry.contentRect.width) this.orderWidth = Math.floor(entry.contentRect.width);
        });
        orderResize.observe(this.$refs.listTable.$el.parentElement);
      }
      await Promise.all([this.load(), flow || this.customerQuery ? null : this.refreshPartners()]);
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-q-app');
  grid.refreshQuery = vm.load;
  window.__Q_VM = vm;
  status(cfg.title + ' (Element Plus 版)');
}
function perNum(r, k, cfg) {
  if (k === 'total' && r.freight !== undefined) return jxcAmount.net(r.total,r.freight,r.misc_fee,r.discount);
  return r[k] ?? 0;
}
async function q2Page(key, bar, grid) { return mountQueryVue(key, bar, grid); }
