/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Loaded before report, query and CRUD in the desktop bundle.
 * Lists are immutable snapshots. Only the table receives a slice; totals, sorting and exports use every match. */
const JXC_LIST_FOOT = `
  <div v-if="orderedRows.length > 50" style="display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:12px;padding:6px 12px">
    <label>每页 <select aria-label="每页行数" v-model.number="pageSize" style="color:inherit;background:inherit;padding:4px">
      <option :value="50">50</option><option :value="100">100</option><option :value="200">200</option><option :value="0">全部</option>
    </select></label>
    <span v-if="pageSize">{{ pageStart+1 }}–{{ pageStart+pageRows.length }} / {{ orderedRows.length }}</span>
    <el-pagination :key="orderedRows.length+'-'+pageSize" v-if="pageSize && orderedRows.length>pageSize" size="small" layout="prev, pager, next, jumper"
      :pager-count="5" :total="orderedRows.length" :page-size="pageSize" v-model:current-page="pageNo"/>
  </div>`;

// Element Plus compares a row with its current-row ref by identity. Keep raw
// snapshots raw at both levels, without changing existing reactive editors.
function jxcTableRows(rows) {
  if (Vue.isProxy(rows)) return rows;
  for (const row of rows) if (!Vue.isProxy(row)) Vue.markRaw(row);
  return Vue.markRaw(rows);
}

function jxcPagedList(source) {
  return {
    data() { return { pageNo: 1, pageSize: 50, sortKey: '', sortDirection: 0 }; },
    computed: {
      orderedRows() {
        const rows = this[source], key = this.sortKey, sign = this.sortDirection;
        if (!key || !sign) return rows;
        const value = this.sortValue || ((row, field) => row[field]);
        return Vue.markRaw(rows.slice().sort((a,b) => {
          const x = value(a,key), y = value(b,key);
          if (x == null || y == null) return sign * (Number(y == null) - Number(x == null));
          return (x < y ? -1 : x > y ? 1 : 0) * sign;
        }));
      },
      pageStart() { return (this.pageNo - 1) * this.pageSize; },
      pageRows() {
        return jxcTableRows(this.pageSize ? this.orderedRows.slice(this.pageStart, this.pageStart + this.pageSize) : this.orderedRows);
      }
    },
    watch: {
      pageSize() { this.pageNo = 1; },
      orderedRows(rows) {
        if (this.pageStart >= rows.length) this.pageNo = 1;
      },
      pageNo() { this.$nextTick(() => this.$refs.listTable?.setScrollTop?.(0)); }
    },
    methods: {
      sortList({prop, order}) {
        this.pageNo = 1;
        this.sortKey = prop;
        this.sortDirection = order === 'ascending' ? 1 : order === 'descending' ? -1 : 0;
      },
      listIndex(i) { return this.pageStart + i + 1; }
    }
  };
}

function jxcCsvRows(path) {
  return api(path + (path.includes('?') ? '&' : '?') + 'csv_export=1');
}

// A contact reassignment can replace a list with a different one of the same size.
async function jxcCheckPrintRows(vm, fields) {
  const shown = vm.orderedRows, {d1,d2} = vm;
  if (vm.loading || !await vm.load('print')) return false;
  const current = vm.orderedRows;
  if (vm.d1 !== d1 || vm.d2 !== d2 || shown.length !== current.length ||
      shown.some((row,i)=>fields.some(field=>row[field] !== current[i][field]))) {
    ElementPlus.ElMessage.warning('单据列表已变化，请核对后重新打印');
    return false;
  }
  return true;
}

// Keep the CSV in bounded chunks instead of retaining both an array of all lines and one huge string.
function jxcListCsv(title, head, rows, fields, read = (row,k) => row[k]) {
  const parts = ['\ufeff', head.join(',')];
  let chunk = '';
  for (const row of rows) {
    chunk += '\r\n' + fields.map(k => '"' + String(jxcUI.cell(read(row,k)) ?? '').replace(/"/g,'""') + '"').join(',');
    if (chunk.length >= 65536) { parts.push(chunk); chunk = ''; }
  }
  parts.push(chunk);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(parts, {type:'text/csv;charset=utf-8'}));
  a.download = title + '.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

/* ================= 产品库存 Element Plus 组件化 (覆盖 stockPage) ================= */
const __VUE_STOCK_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品库存</h2><span class="list-count">共 {{rows.length}} 条</span>
    <div class="list-tools">
      <el-button type="primary" :icon="icons.EditPen" :disabled="!canAdjust" @click="openAdj('qty')">调整库存</el-button>
      <el-button :icon="icons.Money" :disabled="!canAdjust" @click="openAdj('cost')">调整成本价</el-button>
      <el-button :icon="icons.Location" :disabled="!canAdjust" @click="openAdj('pos')">调整库位</el-button>
      <el-button type="warning" plain :icon="icons.Warning" @click="showWarn">库存预警</el-button>
      <el-button v-if="canExport" :disabled="loading" :icon="icons.Download" @click="exportCsv">导出</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="kw" :prefix-icon="icons.Search" placeholder="编号、名称、拼音码、条形码或规格" clearable class="filter-key product-key" @input="onKw" @keyup.enter="load"/>
    <el-select v-model="wid" class="filter-party" filterable @change="load">
      <el-option label="全部仓库" :value="0"/><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/>
    </el-select>
    <el-switch v-model="hide0" active-text="隐藏零库存" @change="load"/>
    <div class="list-tools"><el-button :icon="icons.Refresh" title="刷新" aria-label="刷新" @click="load"/></div>
  </div>
  <div class="vp-body">
    <div class="vp-tree">
      <div class="vp-tree-head">产品类别</div>
      <button :class="['vp-node', {on:!cat}]" @click="cat=''"><el-icon><component :is="icons.Grid"/></el-icon>所有类别</button>
      <button v-for="c in cats" :key="c.name" :class="['vp-node', {on:cat===c.name}]" @click="cat=c.name"><el-icon><component :is="icons.Folder"/></el-icon>{{c.name}}</button>
    </div>
    <div class="vp-table" v-loading="loading">
      <el-table ref="listTable" :data="pageRows" @sort-change="sortList" stripe size="small" height="100%" highlight-current-row show-summary :summary-method="summary"
                @current-change="r=>cur=r" :row-class-name="({row})=> row.lowqty>0 && row.qty<row.lowqty ? 'row-low' : ''">
        <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>暂无符合条件的库存</div></template>
        <el-table-column type="index" :index="listIndex" label="#" width="64" align="center" fixed="left"/>
        <el-table-column prop="code" label="商品编号" width="114" fixed="left" sortable="custom"/>
        <el-table-column prop="name" label="商品名称" min-width="150" show-overflow-tooltip/>
        <el-table-column prop="warehouse" label="仓库" width="110"/>
        <el-table-column prop="qty" label="库存数量" width="134" align="right" sortable="custom">
          <template #default="s"><b :class="{'below-limit':s.row.lowqty>0 && s.row.qty<s.row.lowqty}">{{ $decimal.num(s.row.qty) }}</b></template>
        </el-table-column>
        <el-table-column prop="unit" label="单位" width="60" align="center"/>
        <el-table-column prop="cost" label="成本价" width="132" align="right"><template #default="s">{{ $decimal.money(s.row.cost) }}</template></el-table-column>
        <el-table-column prop="amount" label="库存金额" width="148" align="right"><template #default="s"><span class="numeric-value">{{ $decimal.money(s.row.amount) }}</span></template></el-table-column>
        <el-table-column prop="spec" label="规格" width="112" show-overflow-tooltip/>
        <el-table-column prop="color" label="颜色" width="70"/>
        <el-table-column prop="brand" label="品牌" width="90"/>
        <el-table-column prop="sort" label="类别" width="90"/>
        <el-table-column prop="price_in" label="预设进价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price_maxin" label="最高进价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price_min" label="最低售价" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="lowqty" label="库存下限" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="maxqty" label="库存上限" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="last_check" label="上次盘点" width="105"/>
        <el-table-column prop="last_sale" label="最后销售" width="105"/>
      </el-table>
    </div>
  </div>
  ${JXC_LIST_FOOT}

  <el-dialog v-model="dlg" :title="adjTitle" width="420px" :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <el-form v-if="reviewed" label-width="90px" :disabled="saving || !!blocked" @input="adjError=''">
      <el-form-item label="商品"><el-input :model-value="reviewed.code+' '+reviewed.name" readonly/></el-form-item>
      <el-form-item label="仓库"><el-input :model-value="reviewed.warehouse" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="当前库存"><el-input :model-value="$decimal.num(reviewed.qty)" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="调整方式"><el-radio-group v-model="adjMode"><el-radio value="add">增减</el-radio><el-radio value="set">设为</el-radio></el-radio-group></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="数量"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(adjVal)" @update:model-value="adjVal=$event"/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="当前成本"><el-input :model-value="$decimal.money(reviewed.cost)" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="新成本价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(adjVal)" @update:model-value="adjVal=$event"/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="当前库位"><el-input :model-value="reviewed.pos" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="新库位"><el-input v-model="adjPos"/></el-form-item>
    </el-form>
    <el-alert v-if="adjError" :title="adjError" type="warning" :closable="false" show-icon/>
    <template #footer>
      <el-button :disabled="saving" @click="dlg=false">{{blocked ? '关闭' : '取消'}}</el-button>
      <el-button type="primary" :disabled="!!blocked" :loading="saving" @click="doAdj">{{blocked || '确定'}}</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="warnDlg" title="库存预警 (低于下限)" width="640px">
    <el-table :data="warnRows.slice((warnPage-1)*50,warnPage*50)" highlight-current-row size="small" border max-height="420">
      <el-table-column prop="warehouse" label="仓库" width="100"/>
      <el-table-column prop="code" label="编号" width="110"/>
      <el-table-column prop="name" label="名称" min-width="140"/>
      <el-table-column prop="qty" label="库存" width="80" align="right"><template #default="s"><span style="color:#d9534f">{{$decimal.num(s.row.qty)}}</span></template></el-table-column>
      <el-table-column prop="lowqty" label="下限" width="80" align="right" :formatter="$decimal.column"/>
      <el-table-column label="缺口" width="80" align="right"><template #default="s">{{ shortage(s.row) }}</template></el-table-column>
    </el-table>
    <el-pagination v-if="warnRows.length>50" :total="warnRows.length" :page-size="50" v-model:current-page="warnPage" layout="total, prev, pager, next"/>
  </el-dialog>
</div>`;

function mountStockVue(bar, grid) {
  let request = 0;
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-stock-app" style="height:100%"></div>';
  const app = Vue.createApp({
    mixins: [jxcPagedList('rows')],
    template: __VUE_STOCK_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), allRows: [], cats: [], whs: [], cat: '', wid: 0, kw: '', hide0: true, loading: false, cur: null,
      canExport:navGuard('export_all',true), dlg:false, adjKind:'qty', adjMode:'add', adjVal:'', adjPos:'',
      reviewed:null, reviewing:false, saving:false, blocked:'', adjError:'', warnDlg:false, warnPage:1, warnRows:[] }; },
    watch: {
      cat() { this.$refs.listTable.setCurrentRow(); this.pageNo = 1; },
      dlg(open) { if (!open && this.blocked) this.load(); },
      wid() { this.pageNo = 1; },
      kw() { this.pageNo = 1; },
      hide0() { this.pageNo = 1; }
    },
    beforeUnmount() { clearTimeout(this._t); request++; },
    computed: {
      rows() {
        const cat = this.cat;
        return cat ? Vue.markRaw(this.allRows.filter(r => r.sort === cat)) : this.allRows;
      },
      canAdjust() { return !!this.cur && !this.loading && !this.reviewing && !this.dlg && !this.saving; },
      tq() { return jxcUI.preview(() => jxcUI.sumText(this.rows,r=>r.qty)); },
      ta() { return jxcUI.preview(() => jxcUI.sumText(this.rows,r=>r.amount, true)); },
      adjTitle() { return this.adjKind === 'qty' ? '调整库存' : this.adjKind === 'cost' ? '调整成本价' : '调整库位'; }
    },
    methods: {
      async load(mode) {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        this.$refs.listTable.setCurrentRow();
        try {
          const path = '/api/stock2?wid=' + this.wid + '&kw=' + encodeURIComponent(this.kw) + '&hide0=' + (this.hide0?1:0);
          const rows = await (mode==='csv' ? jxcCsvRows(path) : api(path));
          if (id !== request) return;
          this.allRows = Vue.markRaw(rows);
          return true;
        } catch(e) {
          if (id === request) {
            this.allRows = []; this.warnRows = []; this.warnDlg = false;
            ElementPlus.ElMessage.error('加载失败: ' + e.message);
          }
        }
        finally { if (id === request) this.loading = false; }
      },
      onKw() { this.$refs.listTable.setCurrentRow(); clearTimeout(this._t); this._t = setTimeout(() => this.load(), 300); },
      summary({columns}) {
        const totals = {code:'合计',qty:this.tq,amount:this.ta};
        return columns.map(c=>totals[c.property] ?? '');
      },
      shortage(row) { return jxcUI.preview(() => jxcUI.num(jxcAmount.net(row.lowqty, 0, 0, row.qty))); },
      async openAdj(kind) {
        if (!this.canAdjust) return;
        const selected = this.cur, id = request;
        this.reviewing = true;
        try {
          const row = await reviewStockAdjustment(selected);
          if (id !== request || selected !== this.cur) return;
          this.reviewed = row;
          this.blocked = this.adjError = '';
          this.adjKind = kind; this.adjMode = 'add';
          this.adjVal = kind === 'cost' ? row.cost : '';
          this.adjPos = row.pos;
          this.dlg = true;
        } catch(e) {
          if (id !== request || selected !== this.cur) return;
          ElementPlus.ElMessage.error(e.message);
          await this.load();
        } finally { this.reviewing = false; }
      },
      async doAdj() {
        if (!this.dlg || this.saving || this.blocked || !this.reviewed) return;
        this.saving = true;
        this.adjError = '';
        try {
          const value = this.adjKind === 'pos' ? this.adjPos : this.adjVal;
          await saveStockAdjustment(this.reviewed,this.adjKind,value,this.adjMode);
          this.dlg=false; ElementPlus.ElMessage.success('已保存'); await this.load();
        } catch(e) {
          if (e.uncertain || e.stale) this.blocked = e.uncertain ? '待核对' : '需刷新';
          this.adjError = e.message;
        } finally { this.saving = false; }
      },
      showWarn() { this.warnPage = 1; this.warnRows = jxcTableRows(this.rows.filter(r => r.lowqty > 0 && r.qty < r.lowqty)); this.warnDlg = true; },
      async exportCsv() {
        if (!this.canExport || this.loading || !await this.load('csv')) return;
        const cols=['warehouse','code','name','unit','spec','color','brand','sort','price_in','qty','cost','amount','lowqty','maxqty'];
        const head=['仓库','商品编号','商品名称','单位','规格','颜色','品牌','类别','预设进价','库存数量','成本价','库存金额','库存下限','库存上限'];
        jxcListCsv('产品库存',head,this.orderedRows,cols);
      }
    },
    async mounted() {
      await Promise.all([
        api('/api/categories').then(rows => { this.cats = Vue.markRaw(rows); }).catch(()=>{}),
        api('/api/warehouses').then(rows => { this.whs = Vue.markRaw(rows); }).catch(()=>{}),
        this.load()
      ]);
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-stock-app');
  window.__STOCK_VM = vm;
  status('产品库存 (Element Plus 版)');
}
async function stockPage(bar, grid) { return mountStockVue(bar, grid); }
