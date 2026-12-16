/* ================= 产品资料 Element Plus 组件化页面 ================= */
/* 覆盖 productsPage: 用 Vue3 + Element Plus 渲染, 保留 增/改/删/导入/导出/条码打印/搜索/类别/分页 */

const __VUE_PROD_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品资料</h2><span class="list-count">共 {{rows.length}} 个产品</span>
    <div class="list-tools">
    <el-button type="primary" :icon="icons.Plus" @click="openEdit()">新增</el-button>
    <el-button :disabled="!current" :icon="icons.Edit" @click="openEdit(current)">修改</el-button>
    <el-button type="danger" plain :disabled="!current" :icon="icons.Delete" @click="delRow">删除</el-button>
    <el-button :icon="icons.Upload" @click="$refs.file.click()">导入</el-button>
    <input ref="file" type="file" accept=".csv,.xlsx" style="display:none" @change="doImport">
    <el-button :icon="icons.Download" @click="exportCsv">导出</el-button>
    <el-button :icon="icons.Printer" :disabled="!current" @click="printBarcode">条码打印</el-button>
    </div>
  </div>
  <div class="vp-toolbar list-filters">
    <el-input v-model="kw" :prefix-icon="icons.Search" placeholder="产品编号、名称、拼音码或条形码" clearable class="filter-key product-key" @input="onKw" @keyup.enter="load"/>
    <el-select v-model="cat" placeholder="全部类别" filterable clearable class="filter-party" @change="changeCategory">
      <el-option v-for="c in cats" :key="c.name" :label="c.name" :value="c.name"/>
    </el-select>
    <div class="list-tools">
      <el-button :icon="icons.Refresh" aria-label="刷新" title="刷新" @click="load"/>
      <el-button :icon="icons.SetUp" @click="openTblCfg">表格设置</el-button>
    </div>
  </div>
  <div class="vp-body">
    <div class="vp-tree">
      <div class="vp-tree-head">产品类别
        <button v-if="canConfigure" title="产品类别设置" aria-label="产品类别设置" @click="openCategories"><el-icon><Setting/></el-icon></button>
      </div>
      <button :class="['vp-node', {on:!cat}]" @click="changeCategory('')"><el-icon><Grid/></el-icon>所有类别</button>
      <button v-for="c in cats" :key="c.name" :class="['vp-node',{on:cat===c.name}]" @click="changeCategory(c.name)">
        <el-icon><Folder/></el-icon>{{ c.name }}
      </button>
    </div>
    <div class="vp-table" v-loading="loading">
      <el-table :data="pageRows" stripe size="small" height="100%" highlight-current-row
                @current-change="r => current = r" @row-dblclick="openEdit" :row-class-name="()=>'vp-row'">
        <template #empty><div class="list-empty"><el-icon><FolderOpened/></el-icon>暂无符合条件的产品</div></template>
        <el-table-column type="index" :index="i=>(page-1)*pageSize+i+1" label="#" width="46" align="center" fixed="left"/>
        <el-table-column v-for="(col,i) in columns" :key="col.field" :prop="col.field" :label="col.label"
          :fixed="i===0 && col.width<=200 ? 'left':false" :align="col.align" :width="col.width"
          :sortable="['code','name'].includes(col.field)" show-overflow-tooltip>
          <template #default="{row}">
            <span v-if="col.field==='stop'" class="state-label" :class="{complete:!row.stop}">{{row.stop?'停用':'正常'}}</span>
            <span v-else :class="{'ref-no':col.field==='code','numeric-value':col.field==='price_sale'}">{{displayValue(row,col.field)}}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
  <div class="vp-foot">
    <span class="vp-sum">{{current ? '已选中　'+current.code+'　'+current.name : '第 '+page+' 页'}}</span>
    <el-select v-model="pageSize" aria-label="每页条数" @change="page=1">
      <el-option v-for="n in [50,100,200,500]" :key="n" :value="n" :label="n+' 条 / 页'"/>
    </el-select>
    <el-pagination background layout="prev,pager,next" :pager-count="5" :total="rows.length" :page-size="pageSize" v-model:current-page="page"/>
  </div>

  <el-dialog v-model="dlg" :title="form.id ? '修改产品' : '新增产品'" width="930px" class="product-dialog" destroy-on-close>
    <el-form ref="fref" :model="form" :rules="rules" label-width="92px" class="vp-form" scroll-to-error>
      <h3>基本信息</h3>
      <el-row :gutter="14">
        <el-col :span="8"><el-form-item label="产品编号" prop="code"><el-input v-model="form.code" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="产品名称" prop="name"><el-input v-model="form.name" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="拼音码" prop="pym"><el-input v-model="form.pym" placeholder="必填"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="条形码"><el-input v-model="form.barcode"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="CAS号"><el-input v-model="form.cas"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="计量单位" prop="unit"><el-select v-model="form.unit" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.unit" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="规格"><el-select v-model="form.spec" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.spec" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="颜色"><el-select v-model="form.color" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.color" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="品牌"><el-select v-model="form.brand" placeholder="选择或输入" filterable allow-create clearable style="width:100%"><el-option v-for="d in dicts.brand" :key="d" :label="d" :value="d"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="产品类别" prop="sort"><el-select v-model="form.sort" placeholder="请选择" clearable style="width:100%"><el-option v-for="c in cats" :key="c.name" :label="c.name" :value="c.name"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="默认供应商"><el-select v-model="form.supplier" placeholder="请选择" clearable filterable style="width:100%"><el-option v-for="s in suppliers" :key="s.name" :label="s.name" :value="s.name"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="仓位"><el-input v-model="form.position"/></el-form-item></el-col>
      </el-row>
      <h3>库存与价格</h3>
      <el-row :gutter="14">
        <el-col :span="8"><el-form-item label="库存下限"><el-input-number v-model="form.lowqty" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="库存上限"><el-input-number v-model="form.maxqty" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设进价"><el-input-number v-model="form.price_in" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最高进价"><el-input-number v-model="form.price_maxin" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最低售价"><el-input-number v-model="form.price_min" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价1"><el-input-number v-model="form.price_sale" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价2"><el-input-number v-model="form.price_sale2" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价3"><el-input-number v-model="form.price_sale3" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价4"><el-input-number v-model="form.price_sale4" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="停用"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0"/></el-form-item></el-col>
      </el-row>
      <details class="extra-memos"><summary>补充备注</summary>
      <el-row :gutter="14">
        <el-col :span="8" v-for="(m,i) in ['memo','memo2','memo3']" :key="m"><el-form-item :label="'备注'+(i+1)"><el-input v-model="form[m]"/></el-form-item></el-col>
        <el-col :span="8" v-for="(m,i) in ['memo4','memo5','memo6']" :key="m"><el-form-item :label="'备注'+(i+4)"><el-input v-model="form[m]"/></el-form-item></el-col>
      </el-row>
      </details>
      <h3 v-if="!form.id">期初信息</h3>
      <el-row :gutter="14" v-if="!form.id">
        <el-col :span="8"><el-form-item label="期初仓库"><el-select v-model="form.init_wid" placeholder="请选择" style="width:100%"><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初库存"><el-input-number v-model="form.init_qty" :controls="false" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初成本"><el-input-number v-model="form.init_price" :controls="false" style="width:100%"/></el-form-item></el-col>
      </el-row>
    </el-form>
    <template #footer>
      <el-button @click="dlg=false">取消</el-button>
      <el-button v-if="!form.id" type="success" plain @click="save(true)">保存并继续新增</el-button>
      <el-button type="primary" @click="save(false)">保存</el-button>
    </template>
  </el-dialog>
</div>`;

function mountProductsVue(bar, grid) {
  let request = 0;
  const price = new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6});
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-prod-app" style="height:100%"></div>';
  const { createApp } = Vue;
  const app = createApp({
    template: __VUE_PROD_TPL,
    data() {
      return {
        icons: Vue.markRaw(ElementPlusIconsVue), columns: [], canConfigure:navGuard('categories',true),
        rows: [], cats: [], suppliers: [], whs: [], dicts: { unit: [], spec: [], color: [], brand: [] },
        kw: '', cat: '', current: null, loading: false, dlg: false, page: 1, pageSize: 100,
        form: {},
        rules: { code: [{ required: true, message: '产品编号必填', trigger: 'blur' }], name: [{ required: true, message: '产品名称必填', trigger: 'blur' }], pym: [{ required: true, message: '拼音码必填', trigger: 'blur' }], unit: [{ required: true, message: '计量单位必填', trigger: 'change' }], sort: [{ required: true, message: '产品类别必填', trigger: 'change' }] }
      };
    },
    computed: {
      pageRows() { const s = (this.page - 1) * this.pageSize; return this.rows.slice(s, s + this.pageSize); }
    },
    methods: {
      displayValue(row,key) {
        const value = row[key];
        return key.startsWith('price_') && typeof value==='number' ? price.format(value) : value;
      },
      openCategories() {
        const host = document.body.classList.contains('embed') ? window.parent : window;
        host.nav('categories');
      },
      changeCategory(category) {
        this.cat = category || '';
        this.page = 1;
        this.load();
      },
      async load() {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        try {
          const q = '/api/products' + (this.kw ? '?kw=' + encodeURIComponent(this.kw) : '');
          let rows = await api(q);
          if (id !== request) return;
          if (this.cat) rows = rows.filter(r => r.sort === this.cat);
          this.rows = rows;
          this.page = Math.min(this.page,Math.max(1,Math.ceil(rows.length / this.pageSize)));
        } catch (e) { if (id === request) ElementPlus.ElMessage.error('加载失败: ' + e.message); }
        finally { if (id === request) this.loading = false; }
      },
      onKw() { clearTimeout(this._t); this._t = setTimeout(() => { this.page = 1; this.load(); }, 300); },
      emptyForm() {
        return { id: 0, code: '', name: '', pym: '', barcode: '', cas: '', unit: '', spec: '', color: '', brand: '', sort: this.cat || '',
          supplier: '', position: '', lowqty: 0, maxqty: 0, price_in: 0, price_maxin: 0, price_min: 0,
          price_sale: 0, price_sale2: 0, price_sale3: 0, price_sale4: 0, memo: '', memo2: '', memo3: '', memo4: '', memo5: '', memo6: '',
          stop: 0, init_wid: this.whs[0] ? this.whs[0].id : 1, init_qty: 0, init_price: 0 };
      },
      openEdit(r) {
        this.form = r ? Object.assign(this.emptyForm(), r) : this.emptyForm();
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      async save(keep) {
        await this.$refs.fref.validate(async ok => {
          if (!ok) return;
          try {
            const body = Object.assign({}, this.form);
            if (body.id) { await api('/api/products/' + body.id, 'PUT', body); }
            else { await api('/api/products', 'POST', body); }
            ElementPlus.ElMessage.success('保存成功');
            if (keep) { this.form = this.emptyForm(); }
            else { this.dlg = false; }
            await this.load();
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        });
      },
      async delRow() {
        if (!this.current) return;
        try {
          await ElementPlus.ElMessageBox.confirm('确定删除产品 ' + this.current.code + ' ?', '提示', { type: 'warning' });
          await api('/api/products/' + this.current.id, 'DELETE');
          this.current = null; ElementPlus.ElMessage.success('已删除'); this.load();
        } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
      },
      exportCsv() {
        const cols = ['code','name','pym','barcode','unit','spec','color','brand','sort','supplier','lowqty','maxqty','price_in','price_maxin','price_min','price_sale','price_sale2','price_sale3','price_sale4','memo'];
        const head = ['产品编号','产品名称','拼音码','条形码','单位','规格','颜色','品牌','类别','默认供应商','库存下限','库存上限','预设进价','最高进价','最低售价','预设售价1','预设售价2','预设售价3','预设售价4','备注1'];
        const lines = [head.join(',')].concat(this.rows.map(r => cols.map(c => '"' + String(r[c] == null ? '' : r[c]).replace(/"/g,'""') + '"').join(',')));
        const blob = new Blob(['\ufeff' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
        const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = '产品资料.csv'; a.click();
      },
      async doImport(ev) {
        const f = ev.target.files[0]; if (!f) return;
        const text = await f.text();
        const rows = text.split(/\r?\n/).filter(x => x.trim()).slice(1).map(line => {
          const cells = line.split(',');
          return { code: (cells[0]||'').replace(/"/g,''), name: (cells[1]||'').replace(/"/g,''), pym: (cells[2]||'').replace(/"/g,''),
                   sort: (cells[3]||'').replace(/"/g,''), spec: (cells[4]||'').replace(/"/g,''), unit: (cells[5]||'').replace(/"/g,''),
                   price_in: parseFloat(cells[6])||0, price_sale: parseFloat(cells[7])||0 };
        });
        try {
          const r = await api('/api/import', 'POST', { kind: 'products', rows: rows });
          ElementPlus.ElMessage.success('导入完成: 新增 ' + (r.added||0) + ' 跳过 ' + (r.skipped||0));
          this.load();
        } catch (e) { ElementPlus.ElMessage.error('导入失败: ' + e.message); }
        ev.target.value = '';
      },
      printBarcode() {
        if (!this.current) { ElementPlus.ElMessage.warning('请先选择一行产品'); return; }
        if (typeof printBarcode === 'function') { PROD_SELECTED = this.current; printBarcode(); }
      },
      openTblCfg() {
        if (typeof tblSettingsDialog === 'function') tblSettingsDialog();
        else ElementPlus.ElMessage.info('表格设置请使用经典模式');
      }
    },
    async mounted() {
      const response = await api('/api/tblcfg?page=products').catch(()=>({}));
      const allowed = new Set(PROD_DEFAULT_COLS.map(c=>c[0]));
      const custom = Array.isArray(response.cfg) ? response.cfg.filter(c=>c && allowed.has(c.field)) : [];
      PROD_COLS_CFG = custom.some(c=>c.show) ? custom : null;
      this.columns = prodCols().filter(c=>c.show).sort((a,b)=>a.order-b.order)
        .map(c=>({...c,width:Math.max(48,Math.min(600,Number(c.width)||100))}));
      this.cats = await api('/api/categories');
      this.suppliers = await api('/api/suppliers').catch(() => []);
      this.whs = await api('/api/warehouses').catch(() => []);
      for (const t of ['unit','spec','color','brand']) {
        this.dicts[t] = (await api('/api/dict/' + t).catch(() => [])).map(x => x.name);
      }
      this.load();
    }
  });
  app.use(ElementPlus);
  if (window.ElementPlusIconsVue) { for (const [k, v] of Object.entries(ElementPlusIconsVue)) app.component(k, v); }
  app.mount('#vue-prod-app');
  status('产品资料');
}

/* 覆盖原产品资料页 */
async function productsPage(bar, grid) { return mountProductsVue(bar, grid); }
