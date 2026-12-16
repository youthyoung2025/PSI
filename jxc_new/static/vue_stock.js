/* ================= 产品库存 Element Plus 组件化 (覆盖 stockPage) ================= */
const __VUE_STOCK_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品库存</h2><span class="list-count">共 {{rows.length}} 条</span>
    <div class="list-tools">
      <el-button type="primary" :icon="icons.EditPen" :disabled="!cur" @click="openAdj('qty')">调整库存</el-button>
      <el-button :icon="icons.Money" :disabled="!cur" @click="openAdj('cost')">调整成本价</el-button>
      <el-button :icon="icons.Location" :disabled="!cur" @click="openAdj('pos')">调整库位</el-button>
      <el-button type="warning" plain :icon="icons.Warning" @click="showWarn">库存预警</el-button>
      <el-button :icon="icons.Download" @click="exportCsv">导出</el-button>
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
      <button :class="['vp-node', {on:!cat}]" @click="cat='';load()"><el-icon><component :is="icons.Grid"/></el-icon>所有类别</button>
      <button v-for="c in cats" :key="c.name" :class="['vp-node', {on:cat===c.name}]" @click="cat=c.name;load()"><el-icon><component :is="icons.Folder"/></el-icon>{{c.name}}</button>
    </div>
    <div class="vp-table" v-loading="loading">
      <el-table :data="rows" stripe size="small" height="100%" highlight-current-row show-summary :summary-method="summary"
                @current-change="r=>cur=r" :row-class-name="({row})=> row.lowqty>0 && row.qty<row.lowqty ? 'row-low':''">
        <template #empty><div class="list-empty"><el-icon><component :is="icons.FolderOpened"/></el-icon>暂无符合条件的库存</div></template>
        <el-table-column type="index" label="#" width="46" align="center" fixed="left"/>
        <el-table-column prop="code" label="商品编号" width="114" fixed="left" sortable/>
        <el-table-column prop="name" label="商品名称" min-width="150" show-overflow-tooltip/>
        <el-table-column prop="warehouse" label="仓库" width="110"/>
        <el-table-column prop="qty" label="库存数量" width="110" align="right" sortable>
          <template #default="s"><b :class="{'below-limit':s.row.lowqty>0 && s.row.qty<s.row.lowqty}">{{ s.row.qty }}</b></template>
        </el-table-column>
        <el-table-column prop="unit" label="单位" width="60" align="center"/>
        <el-table-column prop="cost" label="成本价" width="90" align="right"><template #default="s">{{ Number(s.row.cost||0).toFixed(2) }}</template></el-table-column>
        <el-table-column prop="amount" label="库存金额" width="118" align="right"><template #default="s"><span class="numeric-value">{{ Number(s.row.amount||0).toFixed(2) }}</span></template></el-table-column>
        <el-table-column prop="spec" label="规格" width="112" show-overflow-tooltip/>
        <el-table-column prop="color" label="颜色" width="70"/>
        <el-table-column prop="brand" label="品牌" width="90"/>
        <el-table-column prop="sort" label="类别" width="90"/>
        <el-table-column prop="price_in" label="预设进价" width="90" align="right"/>
        <el-table-column prop="price_maxin" label="最高进价" width="90" align="right"/>
        <el-table-column prop="price_min" label="最低售价" width="90" align="right"/>
        <el-table-column prop="lowqty" label="库存下限" width="90" align="right"/>
        <el-table-column prop="maxqty" label="库存上限" width="90" align="right"/>
        <el-table-column prop="last_check" label="上次盘点" width="105"/>
        <el-table-column prop="last_sale" label="最后销售" width="105"/>
      </el-table>
    </div>
  </div>

  <el-dialog v-model="dlg" :title="adjTitle" width="420px">
    <el-form label-width="90px">
      <el-form-item label="商品"><el-input :model-value="cur ? cur.code+' '+cur.name : ''" readonly/></el-form-item>
      <el-form-item label="仓库"><el-input :model-value="cur ? cur.warehouse : ''" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="当前库存"><el-input :model-value="cur ? cur.qty : ''" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="调整方式"><el-radio-group v-model="adjMode"><el-radio value="add">增减</el-radio><el-radio value="set">设为</el-radio></el-radio-group></el-form-item>
      <el-form-item v-if="adjKind==='qty'" label="数量"><el-input-number v-model="adjVal" :controls="false"/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="当前成本"><el-input :model-value="cur ? Number(cur.cost).toFixed(2) : ''" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='cost'" label="新成本价"><el-input-number v-model="adjVal" :controls="false"/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="当前库位"><el-input :model-value="cur ? (cur.pos||'') : ''" readonly/></el-form-item>
      <el-form-item v-if="adjKind==='pos'" label="新库位"><el-input v-model="adjPos"/></el-form-item>
    </el-form>
    <template #footer><el-button @click="dlg=false">取消</el-button><el-button type="primary" @click="doAdj">确定</el-button></template>
  </el-dialog>

  <el-dialog v-model="warnDlg" title="库存预警 (低于下限)" width="640px">
    <el-table :data="warnRows" size="small" border max-height="420">
      <el-table-column prop="warehouse" label="仓库" width="100"/>
      <el-table-column prop="code" label="编号" width="110"/>
      <el-table-column prop="name" label="名称" min-width="140"/>
      <el-table-column prop="qty" label="库存" width="80" align="right"><template #default="s"><span style="color:#d9534f">{{s.row.qty}}</span></template></el-table-column>
      <el-table-column prop="lowqty" label="下限" width="80" align="right"/>
      <el-table-column label="缺口" width="80" align="right"><template #default="s">{{ (s.row.lowqty - s.row.qty).toFixed(0) }}</template></el-table-column>
    </el-table>
  </el-dialog>
</div>`;

function mountStockVue(bar, grid) {
  let request = 0;
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-stock-app" style="height:100%"></div>';
  const app = Vue.createApp({
    template: __VUE_STOCK_TPL,
    data() { return { icons:Vue.markRaw(ElementPlusIconsVue), rows: [], cats: [], whs: [], cat: '', wid: 0, kw: '', hide0: true, loading: false, cur: null,
      dlg: false, adjKind: 'qty', adjMode: 'add', adjVal: 0, adjPos: '', warnDlg: false, warnRows: [] }; },
    computed: {
      tq() { return Number(this.rows.reduce((s,r)=>s+(Number(r.qty)||0),0).toFixed(6)); },
      ta() { return this.rows.reduce((s,r)=>s+(Number(r.amount)||0),0).toFixed(2); },
      adjTitle() { return this.adjKind === 'qty' ? '调整库存' : this.adjKind === 'cost' ? '调整成本价' : '调整库位'; }
    },
    methods: {
      async load() {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        try {
          let rows = await api('/api/stock2?wid=' + this.wid + '&kw=' + encodeURIComponent(this.kw) + '&hide0=' + (this.hide0?1:0));
          if (id !== request) return;
          if (this.cat) rows = rows.filter(r => r.sort === this.cat);
          this.rows = rows;
        } catch(e) { if (id === request) ElementPlus.ElMessage.error('加载失败: ' + e.message); }
        finally { if (id === request) this.loading = false; }
      },
      onKw() { clearTimeout(this._t); this._t = setTimeout(() => this.load(), 300); },
      summary({columns}) {
        const totals = {code:'合计',qty:this.tq,amount:this.ta};
        return columns.map(c=>totals[c.property] ?? '');
      },
      openAdj(kind) { if (!this.cur) { ElementPlus.ElMessage.warning('请先点击选择一行'); return; } this.adjKind = kind; this.adjMode='add'; this.adjVal = kind==='cost' ? Number(this.cur.cost||0) : (kind==='pos' ? 0 : 0); this.adjPos = this.cur.pos||''; this.dlg = true; },
      async doAdj() {
        const r = this.cur;
        try {
          if (this.adjKind === 'qty') { await api('/api/stock/adjust','POST',{ wid:r.wid, pid:r.pid, value:Number(this.adjVal), mode:this.adjMode }); }
          else if (this.adjKind === 'cost') { await api('/api/stock/adjcost','POST',{ wid:r.wid, pid:r.pid, cost:Number(this.adjVal) }); }
          else { await api('/api/stock/adjpos','POST',{ wid:r.wid, pid:r.pid, pos:this.adjPos }); }
          this.dlg=false; ElementPlus.ElMessage.success('已保存'); await this.load();
        } catch(e) { ElementPlus.ElMessage.error('失败: ' + e.message); }
      },
      showWarn() { this.warnRows = this.rows.filter(r => r.lowqty > 0 && r.qty < r.lowqty); this.warnDlg = true; },
      exportCsv() {
        const cols=['warehouse','code','name','unit','spec','color','brand','sort','price_in','qty','cost','amount','lowqty','maxqty'];
        const head=['仓库','商品编号','商品名称','单位','规格','颜色','品牌','类别','预设进价','库存数量','成本价','库存金额','库存下限','库存上限'];
        const lines=[head.join(',')].concat(this.rows.map(r=>cols.map(c=>'"'+String(r[c]==null?'':r[c]).replace(/"/g,'""')+'"').join(',')));
        const blob=new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'});
        const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='产品库存.csv'; a.click();
      }
    },
    async mounted() {
      this.cats = await api('/api/categories').catch(()=>[]);
      this.whs = await api('/api/warehouses').catch(()=>[]);
      await this.load();
    }
  });
  app.use(ElementPlus);
  const vm = app.mount('#vue-stock-app');
  window.__STOCK_VM = vm;
  status('产品库存 (Element Plus 版)');
}
async function stockPage(bar, grid) { return mountStockVue(bar, grid); }
