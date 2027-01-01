/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 产品资料 Element Plus 组件化页面 ================= */
/* 覆盖 productsPage: 用 Vue3 + Element Plus 渲染, 保留 增/改/删/导入/导出/条码打印/搜索/类别/分页 */

const __VUE_PROD_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar list-head">
    <h2>产品资料</h2><span class="list-count">共 {{total}} 个产品</span>
    <div class="list-tools">
    <el-button type="primary" :icon="icons.Plus" @click="openEdit()">新增</el-button>
    <el-button :disabled="!current || loading || deleting" :icon="icons.Edit" @click="openEdit(current)">修改</el-button>
    <el-button type="danger" plain :disabled="!current || loading || deleting" :icon="icons.Delete" @click="delRow">删除</el-button>
    <el-button v-if="canImport" :icon="icons.Upload" :disabled="importing" @click="$refs.file.click()">导入</el-button>
    <input v-if="canImport" ref="file" type="file" accept=".csv" style="display:none" @change="doImport">
    <el-button v-if="canExport" :icon="icons.Download" @click="exportCsv">导出</el-button>
    <el-button :icon="icons.Printer" :disabled="!current || loading || deleting || printing" @click="printBarcode">条码打印</el-button>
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
      <el-table :data="rows" @sort-change="changeOrder" stripe size="small" height="100%" highlight-current-row
                @current-change="selectRow" @row-dblclick="openEdit" :row-class-name="()=>'vp-row'">
        <template #empty><div class="list-empty"><el-icon><FolderOpened/></el-icon>{{listError || '暂无符合条件的产品'}}</div></template>
        <el-table-column type="index" :index="i=>(page-1)*pageSize+i+1" label="#" width="46" align="center" fixed="left"/>
        <el-table-column v-for="(col,i) in columns" :key="col.field" :prop="col.field" :label="col.label"
          :fixed="i===0 && col.width<=200 ? 'left':false" :align="col.align" :width="col.width"
          :sortable="['code','name'].includes(col.field)?'custom':false" show-overflow-tooltip>
          <template #default="{row}">
            <span v-if="col.field==='stop'" class="state-label" :class="{complete:!row.stop}">{{row.stop?'停用':'正常'}}</span>
            <span v-else :class="{'ref-no':col.field==='code','numeric-value':col.field==='price_sale'}">{{displayValue(row,col.field)}}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
  <div class="vp-foot">
    <span class="vp-sum" role="status">{{printNotice || (current ? '已选中　'+current.code+'　'+current.name : '第 '+page+' 页')}}</span>
    <el-select v-model="pageSize" aria-label="每页条数" @change="firstPage">
      <el-option v-for="n in [50,100,200,500]" :key="n" :value="n" :label="n+' 条 / 页'"/>
    </el-select>
    <el-pagination background layout="prev,pager,next" :pager-count="5" :total="total" :page-size="pageSize" :current-page="page" @current-change="goPage"/>
  </div>

  <el-dialog v-model="dlg" :title="form.id ? '修改产品' : '新增产品'" width="930px" class="product-dialog" destroy-on-close
             :show-close="!saving" :close-on-click-modal="!saving" :close-on-press-escape="!saving">
    <el-alert v-if="notice" type="warning" :title="notice" :closable="false" show-icon/>
    <el-form ref="fref" :model="form" :rules="rules" label-width="92px" class="vp-form" scroll-to-error :disabled="saving || !!notice">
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
        <el-col :span="8"><el-form-item label="库存下限"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.lowqty)" @update:model-value="form.lowqty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="库存上限"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.maxqty)" @update:model-value="form.maxqty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设进价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_in)" @update:model-value="form.price_in=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最高进价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_maxin)" @update:model-value="form.price_maxin=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="最低售价"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_min)" @update:model-value="form.price_min=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价1"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale)" @update:model-value="form.price_sale=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价2"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale2)" @update:model-value="form.price_sale2=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价3"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale3)" @update:model-value="form.price_sale3=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="预设售价4"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.price_sale4)" @update:model-value="form.price_sale4=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="停用"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0"/></el-form-item></el-col>
      </el-row>
      <details class="extra-memos"><summary>补充备注</summary>
      <el-row :gutter="14">
        <el-col :span="8" v-for="(m,i) in ['memo','memo2','memo3']" :key="m"><el-form-item :label="'备注'+(i+1)"><el-input v-model="form[m]"/></el-form-item></el-col>
        <el-col :span="8" v-for="(m,i) in ['memo4','memo5','memo6']" :key="m"><el-form-item :label="'备注'+(i+4)"><el-input v-model="form[m]"/></el-form-item></el-col>
      </el-row>
      </details>
      <h3 v-if="!form.id && canOpenStock">期初信息</h3>
      <el-row :gutter="14" v-if="!form.id && canOpenStock">
        <el-col :span="8"><el-form-item label="期初仓库"><el-select v-model="form.init_wid" placeholder="请选择" style="width:100%"><el-option v-for="w in whs" :key="w.id" :label="w.name" :value="w.id"/></el-select></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初库存"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.init_qty)" @update:model-value="form.init_qty=$event" style="width:100%"/></el-form-item></el-col>
        <el-col :span="8"><el-form-item label="期初成本"><el-input inputmode="decimal" class="decimal-field" :model-value="$decimal.cell(form.init_price)" @update:model-value="form.init_price=$event" style="width:100%"/></el-form-item></el-col>
      </el-row>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="dlg=false">取消</el-button>
      <el-button v-if="!form.id" type="success" plain :disabled="saving" @click="save(true)">保存并继续新增</el-button>
      <el-button type="primary" :disabled="saving || !!notice" @click="save(false)">保存</el-button>
    </template>
  </el-dialog>
</div>`;

function mountProductsVue(bar, grid) {
  let request = 0, selection = 0, editorData = null;
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-prod-app" style="height:100%"></div>';
  const { createApp } = Vue;
  const app = createApp({
    template: __VUE_PROD_TPL,
    data() {
      return {
        icons: Vue.markRaw(ElementPlusIconsVue), columns: [], canConfigure:navGuard('categories',true), canExport:navGuard('export_all',true),
        canOpenStock:navGuard('stock',true), canImport:navGuard('dataimport',true), saving:false, importing:false,
        rows: [], cats: [], suppliers: [], whs: [], dicts: { unit: [], spec: [], color: [], brand: [] },
        kw: '', cat: '', current: null, loading: false, dlg: false, page: 1, pageSize: 50, total: 0, orderBy: '', descending: false,
        form: {}, notice:'', deleting:false, printing:false, printNotice:'', listError:'',
        rules: { code: [{ required: true, message: '产品编号必填', trigger: 'blur' }], name: [{ required: true, message: '产品名称必填', trigger: 'blur' }], pym: [{ required: true, message: '拼音码必填', trigger: 'blur' }], unit: [{ required: true, message: '计量单位必填', trigger: 'change' }], sort: [{ required: true, message: '产品类别必填', trigger: 'change' }] }
      };
    },
    methods: {
      displayValue(row,key) {
        const value = row[key];
        return key.startsWith('price_') && typeof value==='number' ? jxcUI.money(value) : jxcUI.cell(value);
      },
      openCategories() {
        const host = document.body.classList.contains('embed') ? window.parent : window;
        host.nav('categories');
      },
      changeCategory(category) {
        this.cat = category || '';
        this.firstPage();
      },
      firstPage() { this.page = 1; return this.load(); },
      goPage(page) {
        if (page === this.page) return;
        this.page = page;
        this.load();
      },
      changeOrder({prop, order}) {
        this.orderBy = order ? prop : '';
        this.descending = order === 'descending';
        this.firstPage();
      },
      listPath(page) {
        const params = new URLSearchParams({kw:this.kw, category:this.cat, order_by:this.orderBy,
          descending:this.descending ? '1' : '0'});
        if (page) {
          params.set('page',page);
          params.set('page_size',this.pageSize);
          params.set('review','1');
        }
        return '/api/products?' + params;
      },
      clearList(error) {
        this.current = null;
        this.rows = [];
        this.total = 0;
        this.listError = error;
        this.printNotice = '';
      },
      async load() {
        clearTimeout(this._t);
        const id = ++request;
        this.loading = true;
        this.printNotice = this.listError = '';
        try {
          const data = await api(this.listPath(this.page));
          if (id !== request) return;
          this.current = null;
          this.total = data.total;
          this.page = data.page;
          this.rows = jxcTableRows(data.rows);
        } catch (e) {
          if (id !== request) return;
          this.clearList('加载失败: ' + e.message);
        }
        finally { if (id === request) this.loading = false; }
      },
      onKw() {
        ++request;
        this.loading = true;
        clearTimeout(this._t);
        this._t = setTimeout(() => this.firstPage(), 200);
      },
      emptyForm() {
        return { id: 0, code: '', name: '', pym: '', barcode: '', cas: '', unit: '', spec: '', color: '', brand: '', sort: this.cat || '',
          supplier: '', position: '', lowqty: 0, maxqty: 0, price_in: 0, price_maxin: 0, price_min: 0,
          price_sale: 0, price_sale2: 0, price_sale3: 0, price_sale4: 0, memo: '', memo2: '', memo3: '', memo4: '', memo5: '', memo6: '',
          stop: 0, init_wid: this.whs[0]?.id, init_qty: 0, init_price: 0 };
      },
      async openEdit(r) {
        if (this.dlg || this.saving || this.deleting || (r && this.loading)) return;
        // 列表和查询不依赖编辑器用的供应商、仓库和四类字典。
        if (!editorData) {
          const keys = ['unit','spec','color','brand'];
          editorData = Promise.all([
            api('/api/suppliers?for_bill=1').catch(() => []),
            this.canOpenStock ? api('/api/warehouses') : [],
            ...keys.map(k => api('/api/dict/' + k).catch(() => []))
          ]).then(([suppliers,whs,...dicts]) => {
            this.suppliers = Vue.markRaw(suppliers);
            this.whs = whs.filter(w=>!w.stop);
            keys.forEach((k,i) => this.dicts[k] = dicts[i].map(x => x.name));
          });
        }
        try { await editorData; }
        catch (e) { editorData = null; ElementPlus.ElMessage.error('载入仓库失败，请重试'); return; }
        if (this.dlg || this.deleting || (r && !this.rows.some(row=>row.id===r.id && row.expected===r.expected))) return;
        this.notice = '';
        this.form = r ? Object.assign(this.emptyForm(), r) : this.emptyForm();
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      async save(keep) {
        if (this.saving || this.notice) return;
        this.saving = true;
        try {
          if (!await this.$refs.fref.validate().catch(()=>false)) return;
          const fields = ['lowqty','maxqty','price_in','price_maxin','price_min','price_sale','price_sale2',
            'price_sale3','price_sale4','init_qty','init_price'];
          const body = {...this.form, ...jxcUI.checkedFields(this.form,fields)};
          if (body.id || !this.canOpenStock) {
            for (const key of ['init_wid','init_qty','init_price']) delete body[key];
          } else if (+body.init_qty && !body.init_wid) {
            throw new Error('请选择可用的期初仓库');
          }
          if (body.id) {
            delete body.expected;
            await changeProduct(this.form, body);
          }
          else { await api('/api/products', 'POST', body); }
          ElementPlus.ElMessage.success('保存成功');
          if (keep) { this.form = this.emptyForm(); }
          else { this.dlg = false; }
          await this.load();
        } catch (e) {
          if (this.form.id && (e.stale || e.uncertain)) {
            this.notice = e.message;
            await this.load();
          } else ElementPlus.ElMessage.error('保存失败: ' + e.message);
        }
        finally { this.saving = false; }
      },
      async delRow() {
        if (!this.current || this.loading || this.deleting) return;
        const row = this.current;
        this.deleting = true;
        try {
          await ElementPlus.ElMessageBox.confirm('确定删除产品 ' + row.code + ' ' + row.name + '？', '提示', {type:'warning'});
          if (this.current?.id !== row.id || this.current.expected !== row.expected) {
            ElementPlus.ElMessage.warning('选中产品已变化，未删除');
            return;
          }
          await changeProduct(row, null);
          ElementPlus.ElMessage.success('已删除');
          await this.load();
        } catch (e) {
          if (e === 'cancel' || e === 'close') return;
          ElementPlus.ElMessage.error(e.message || e);
          if (e.stale || e.uncertain) await this.load();
        } finally { this.deleting = false; }
      },
      async exportCsv() {
        // 用相同查询条件导出全部匹配结果，避免只导出当前页。
        if (!this.canExport) return;
        let all;
        try { all = await jxcCsvRows(this.listPath(0)); }
        catch (e) { ElementPlus.ElMessage.error('导出失败: ' + e.message); return; }
        const cols = ['code','name','pym','barcode','unit','spec','color','brand','sort','supplier','lowqty','maxqty','price_in','price_maxin','price_min','price_sale','price_sale2','price_sale3','price_sale4','memo'];
        const head = ['产品编号','产品名称','拼音码','条形码','单位','规格','颜色','品牌','类别','默认供应商','库存下限','库存上限','预设进价','最高进价','最低售价','预设售价1','预设售价2','预设售价3','预设售价4','备注1'];
        jxcListCsv('产品资料', head, all, cols);
      },
      async doImport(ev) {
        const f = ev.target.files[0]; if (!f || this.importing) return;
        this.importing = true;
        try {
          const r = await importCatalogFile('products', f, ev.target);
          ElementPlus.ElMessage.success('导入完成: 新增 ' + (r.added||0) + ' 跳过 ' + (r.skipped||0));
          await this.load();
        } catch (e) { ElementPlus.ElMessage.error('导入失败: ' + e.message); }
        finally { ev.target.value = ''; this.importing = false; }
      },
      selectRow(row) {
        ++selection;
        this.current = row;
        if (row) this.printNotice = '';
      },
      async printBarcode() {
        const row = this.current, id = request, selected = selection;
        if (!row || this.loading || this.deleting || this.printing) return;
        this.printing = true;
        try {
          await printProductBarcode(row,
            () => this.$el.isConnected && id===request && selected===selection && this.current===row && !this.deleting,
            async message => {
              await this.load();
              if (id+1===request && !this.listError && !this.current) this.printNotice = message;
            },
            error => this.clearList('核对失败: ' + error.message));
        } finally { this.printing = false; }
      },
      openTblCfg() {
        if (typeof tblSettingsDialog === 'function') tblSettingsDialog();
        else ElementPlus.ElMessage.info('表格设置请使用经典模式');
      }
    },
    async mounted() {
      const [response, cats] = await Promise.all([
        api('/api/tblcfg?page=products').catch(()=>({})), api('/api/categories').catch(()=>[])
      ]);
      const allowed = new Set(PROD_DEFAULT_COLS.map(c=>c[0]));
      const custom = Array.isArray(response.cfg) ? response.cfg.filter(c=>c && allowed.has(c.field)) : [];
      PROD_COLS_CFG = custom.some(c=>c.show) ? custom : null;
      this.columns = prodCols().filter(c=>c.show).sort((a,b)=>a.order-b.order)
        .map(c=>({...c,width:Math.max(48,Math.min(600,Number(c.width)||100))}));
      this.cats = cats;
      this.load();
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  if (window.ElementPlusIconsVue) { for (const [k, v] of Object.entries(ElementPlusIconsVue)) app.component(k, v); }
  app.mount('#vue-prod-app');
  status('产品资料');
}

/* 覆盖原产品资料页 */
async function productsPage(bar, grid) { return mountProductsVue(bar, grid); }
