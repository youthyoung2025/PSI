/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local. Shared desktop paging in vue_stock.js. */
/* ================= 通用基础资料: Vue3 + Element Plus CRUD 组件 ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var NUM_KEYS = (typeof NUMF !== 'undefined') ? NUMF : [];
  function fieldFromPair(p) {
    var k = p[0], l = p[1];
    var type = k === 'stop' ? 'switch' : (NUM_KEYS.indexOf(k) >= 0 ? 'number' : 'text');
    return { key: k, label: l, type: type, required: k === 'name' };
  }
  function fieldsFromPairs(arr) { return arr.map(fieldFromPair); }

  var CFG = {
    customers: {
      title: '客户资料', api: '/api/customers', canDelete: true,
      fields: (typeof FIELDS !== 'undefined' && FIELDS.customers) ? fieldsFromPairs(FIELDS.customers) : [],
      columns: [
        { key: 'name', label: '客户名称', width: 160 }, { key: 'pym', label: '拼音码', width: 90 },
        { key: 'person', label: '联系人', width: 100 }, { key: 'phone', label: '电话', width: 130 },
        { key: 'mobile', label: '手机', width: 120 }, { key: 'sort', label: '类别', width: 100 },
        { key: 'address', label: '地址', minWidth: 180 }, { key: 'money', label: '应收款', width: 110, align: 'right' },
        { key: 'stop', label: '状态', width: 80, align: 'center', tag: true }
      ]
    },
    suppliers: {
      title: '供应商资料', api: '/api/suppliers', canDelete: true,
      fields: (typeof FIELDS !== 'undefined' && FIELDS.suppliers) ? fieldsFromPairs(FIELDS.suppliers) : [],
      columns: [
        { key: 'name', label: '供应商名称', width: 170 }, { key: 'pym', label: '拼音码', width: 90 },
        { key: 'person', label: '联系人', width: 100 }, { key: 'phone', label: '电话', width: 130 },
        { key: 'mobile', label: '手机', width: 120 }, { key: 'sort', label: '类别', width: 100 },
        { key: 'address', label: '地址', minWidth: 180 }, { key: 'money', label: '应付款', width: 110, align: 'right' },
        { key: 'stop', label: '状态', width: 80, align: 'center', tag: true }
      ]
    },
    categories: {
      title: '产品类别设置', api: '/api/categories', canDelete: true,
      fields: [
        { key: 'name', label: '类别名称', type: 'text', required: true },
        { key: 'parent', label: '上级类别', type: 'text' },
        { key: 'sortcode', label: '排序码', type: 'number' }
      ],
      columns: [
        { key: 'id', label: 'ID', width: 70 }, { key: 'name', label: '类别名称', minWidth: 180 },
        { key: 'parent', label: '上级类别', width: 150 }, { key: 'sortcode', label: '排序码', width: 100, align: 'right' }
      ]
    },
    customers_sort: {
      title: '客户类别设置', api: '/api/csort/customers', canDelete: true,
      fields: [{ key: 'name', label: '类别名称', type: 'text', required: true }],
      columns: [{ key: 'id', label: 'ID', width: 80 }, { key: 'name', label: '类别名称', minWidth: 220 }]
    },
    suppliers_sort: {
      title: '供应商类别设置', api: '/api/csort/suppliers', canDelete: true,
      fields: [{ key: 'name', label: '类别名称', type: 'text', required: true }],
      columns: [{ key: 'id', label: 'ID', width: 80 }, { key: 'name', label: '类别名称', minWidth: 220 }]
    },
    bank_accounts: {
      title: '银行账户设置', api: '/api/bank/accounts', canDelete: false,
      fields: [
        { key: 'name', label: '账户名称', type: 'text', required: true },
        { key: 'person', label: '经手人', type: 'text' },
        { key: 'bankname', label: '银行名称', type: 'text' },
        { key: 'accountno', label: '银行账号', type: 'text' },
        { key: 'balance', label: '期初余额', type: 'number' },
        { key: 'stop', label: '停用', type: 'switch' }
      ],
      columns: [
        { key: 'name', label: '账户名称', minWidth: 180 }, { key: 'person', label: '经手人', width: 110 },
        { key: 'bankname', label: '银行名称', width: 150 }, { key: 'accountno', label: '银行账号', width: 170 },
        { key: 'balance', label: '当前余额', width: 120, align: 'right' },
        { key: 'stop', label: '状态', width: 80, align: 'center', tag: true }
      ]
    }
  };

  var TPL = `
<div class="vcrud-wrap">
  <div class="vcrud-toolbar list-head">
    <span class="vcrud-title">{{ cfg.title }}</span>
    <span v-if="!loadError" class="list-count">共 {{ filtered.length }} 条</span>
    <div class="list-tools">
      <el-input v-model="kw" :prefix-icon="icons.Search" placeholder="搜索关键字" clearable style="width:240px"/>
      <el-button :icon="icons.Refresh" aria-label="刷新" title="刷新" @click="load"/>
      <el-button v-if="canAdd" type="primary" :icon="icons.Plus" :disabled="!available" @click="openAdd">新增</el-button>
    </div>
  </div>
  <div class="vcrud-table" v-loading="loading">
    <el-table ref="listTable" :data="pageRows" @sort-change="sortList" stripe size="small" height="100%" highlight-current-row @current-change="r => current = r">
      <template #empty><div class="list-empty" :role="loadError?'alert':null"><el-icon><Warning v-if="loadError"/><FolderOpened v-else/></el-icon>{{loadError || '暂无符合条件的记录'}}</div></template>
      <el-table-column v-for="c in cfg.columns" :key="c.key" :prop="c.key" :label="c.label" :width="c.width" :min-width="c.minWidth" :align="c.align || 'left'">
        <template #default="s">
          <el-tag v-if="c.tag && s.row[c.key]" type="info" size="small">停用</el-tag>
          <el-tag v-else-if="c.tag" type="success" size="small">正常</el-tag>
          <span v-else>{{ $decimal.cell(s.row[c.key]) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="cfg.canDelete ? 150 : 90" align="center" fixed="right">
        <template #default="s">
          <el-button link type="primary" :icon="icons.Edit" @click="openEdit(s.row)">修改</el-button>
          <el-button v-if="cfg.canDelete" link type="danger" :icon="icons.Delete" @click="delRow(s.row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
  ${JXC_LIST_FOOT}
  <el-dialog v-if="available" v-model="dlg" :title="form.id ? '修改' + cfg.title : '新增' + cfg.title" :width="cfg.fields.length>6?'930px':'620px'" class="vcrud-dlg" destroy-on-close>
    <el-form ref="fref" :model="form" :rules="rules" label-width="92px" scroll-to-error>
      <template v-for="section in fieldGroups" :key="section.name">
      <h3 v-if="section.name">{{section.name}}</h3>
      <el-row :gutter="12">
        <el-col :span="!section.name ? 12 : f.key==='address' ? 16 : 8" v-for="f in section.fields" :key="f.key">
          <el-form-item :label="fieldLabel(f)" :prop="f.key">
            <el-switch v-if="f.type==='switch'" v-model="form[f.key]" :active-value="1" :inactive-value="0"/>
            <el-input v-else-if="f.key==='credit'" readonly :model-value="form.credit_limit ? $decimal.cell(form.credit_limit) : '不限'"/>
            <el-input v-else-if="f.key==='money' && form.id" readonly :model-value="$decimal.cell(form.money)"/>
            <el-input inputmode="decimal" class="decimal-field" v-else-if="f.type==='number'" :model-value="$decimal.cell(form[f.key])" @update:model-value="form[f.key]=$event" style="width:100%"/>
            <el-input v-else v-model="form[f.key]" :type="f.type==='password'?'password':'text'" clearable/>
          </el-form-item>
        </el-col>
      </el-row>
      </template>
    </el-form>
    <template #footer>
      <el-button @click="dlg=false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="save">保存</el-button>
    </template>
  </el-dialog>
</div>`;

  function mountCrudVue(kind, bar, grid) {
    var cfg = CFG[kind];
    const partner = ['customers','suppliers'].includes(kind);
    let request = 0;
    if (!cfg) return false;
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-crud-app" style="height:100%"></div>';
    var app = Vue.createApp({
      mixins: [jxcPagedList('filtered')],
      template: TPL,
      data: function () {
        var rules = {};
        cfg.fields.forEach(function (f) {
          if (f.required) rules[f.key] = [{ required: true, message: f.label + '必填', trigger: 'blur' }];
        });
        return { icons: Vue.markRaw(ElementPlusIconsVue), cfg: cfg, rows: [], kw: '', current: null, loading: false,
          available: !partner, loadError: '', canAdd: kind !== 'customers' || !ME?.restricted_customers, dlg: false, form: {}, original: {}, saving:false, rules: rules };
      },
      watch: { kw() { this.pageNo = 1; } },
      computed: {
        fieldGroups: function () {
          if (!partner) return [{name:'',fields:cfg.fields}];
          const groups = {'基本信息':[], '联系方式':[], '财务与结算':[], '备注':[]};
          for (const f of cfg.fields) {
            const name = f.key.startsWith('memo') ? '备注' :
              ['person','phone','fax','mobile','email','web','address'].includes(f.key) ? '联系方式' :
              ['bankname','banknum','taxnum','paytype','credit','payday','stmtmonth','money'].includes(f.key) ? '财务与结算' : '基本信息';
            groups[name].push(f);
          }
          return Object.entries(groups).map(([name,fields])=>({name,fields}));
        },
        filtered: function () {
          var k = (this.kw || '').trim().toLowerCase();
          if (!k) return this.rows;
          var cols = cfg.columns.map(function (c) { return c.key; });
          return Vue.markRaw(this.rows.filter(function (r) {
            return cols.some(function (key) { return String(r[key] == null ? '' : r[key]).toLowerCase().indexOf(k) >= 0; });
          }));
        }
      },
      methods: {
        fieldLabel(f) {
          if (f.key === 'stop') return '停用';
          if (f.key === 'credit') return '信用额度';
          if (f.key === 'money') return (this.form.id ? '当前' : '期初') + f.label;
          return f.label;
        },
        async load() {
          const id = ++request;
          this.loading = true;
          this.loadError = '';
          if (partner) {
            this.available = false;
            this.rows = [];
            this.current = null;
            ElementPlus.ElMessageBox.close();
          }
          try {
            const [rows, user] = await Promise.all([apiGet(cfg.api), kind==='customers' ? apiGet('/api/current_user') : null]);
            if (id !== request) return;
            if (partner) {
              this.canAdd = !user?.restricted_customers;
              // 同一条档案仍有权限时保留未保存的输入，不能将草稿交给另一条记录。
              if (this.dlg && !(this.form.id ? rows.some(r=>r.id===this.form.id && r.name===this.original.name) : this.canAdd)) {
                this.dlg = false;
                this.form = {};
                this.original = {};
                ElementPlus.ElMessage.warning('资料已变化或不在当前权限范围内');
              }
              this.available = true;
            }
            this.rows = Vue.markRaw(rows);
          } catch (e) {
            if (id !== request) return;
            if (partner) this.loadError = '加载失败: ' + e.message;
            else ElementPlus.ElMessage.error('加载失败: ' + e.message);
          } finally { if (id === request) this.loading = false; }
        },
        emptyForm() {
          var f = { id: 0 };
          cfg.fields.forEach(function (x) { f[x.key] = x.type === 'number' ? 0 : (x.type === 'switch' ? 0 : ''); });
          return f;
        },
        openAdd() { this.form = this.emptyForm(); this.dlg = true; this.$nextTick(function () { this.$refs.fref && this.$refs.fref.clearValidate(); }.bind(this)); },
        openEdit(r) { this.form = Object.assign(this.emptyForm(), r); this.original = {...this.form}; this.dlg = true; this.$nextTick(function () { this.$refs.fref && this.$refs.fref.clearValidate(); }.bind(this)); },
        async save() {
          if (this.saving || !this.available) return;
          var self = this;
          await this.$refs.fref.validate(async function (ok) {
            if (!ok || self.saving || !self.available) return;
            self.saving = true;
            var body = {};
            try {
              cfg.fields.forEach(function (x) {
                var v = self.form[x.key];
                if (partner && (x.key === 'credit' || (self.form.id &&
                    (x.key === 'money' || v === self.original[x.key])))) return;
                if (x.type === 'number') v = jxcAmount.check(v);
                else if (x.type === 'switch') v = v ? 1 : 0;
                body[x.key] = v;
              });
              if (self.form.id) await api(cfg.api + '/' + self.form.id, 'PUT', body);
              else await api(cfg.api, 'POST', body);
              ElementPlus.ElMessage.success('保存成功');
              self.dlg = false;
              await self.load();
            } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
            finally { self.saving = false; }
          });
        },
        async delRow(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除「' + r.name + '」?', '提示', { type: 'warning' });
            if (partner && !this.rows.includes(r)) return;
            await api(cfg.api + '/' + r.id, 'DELETE');
            ElementPlus.ElMessage.success('已删除');
            this.current = null;
            await this.load();
          } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
        }
      },
      mounted() {
        if (partner) document.addEventListener('jxc-pane-show',this.load);
        this.load();
      },
      beforeUnmount() {
        if (partner) document.removeEventListener('jxc-pane-show',this.load);
      }
    });
    app.config.globalProperties.$decimal = jxcUI;
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) {
      Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    }
    app.mount('#vue-crud-app');
    return true;
  }

  window.mountCrudVue = mountCrudVue;
})();
