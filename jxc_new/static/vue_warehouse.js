/* ================= 仓库设置: Vue3 + Element Plus 组件化 ================= */
const __VUE_WH_TPL = `
<div class="vw-wrap">
  <div class="vw-toolbar">
    <span class="vw-title">仓库设置</span>
    <el-button type="primary" :icon="Plus" @click="openAdd">新增仓库</el-button>
    <el-button :icon="Refresh" @click="load">刷新</el-button>
    <el-input v-model="kw" placeholder="按仓库编号 / 名称 / 联系人查询" clearable style="width:280px;margin-left:auto"/>
    <span class="vw-count">共 {{ filtered.length }} 个仓库</span>
  </div>
  <div class="vw-table" v-loading="loading">
    <el-table :data="filtered" border stripe size="small" height="100%" highlight-current-row @current-change="r => current = r">
      <el-table-column prop="code" label="仓库编号" width="120"/>
      <el-table-column prop="name" label="仓库名称" min-width="180"/>
      <el-table-column prop="address" label="地址" min-width="220"/>
      <el-table-column prop="phone" label="电话" width="150"/>
      <el-table-column prop="person" label="联系人" width="120"/>
      <el-table-column label="状态" width="90" align="center">
        <template #default="s"><el-tag v-if="s.row.stop" type="info" size="small">停用</el-tag><el-tag v-else type="success" size="small">正常</el-tag></template>
      </el-table-column>
      <el-table-column label="操作" width="140" align="center">
        <template #default="s">
          <el-button link type="primary" :icon="Edit" @click="openEdit(s.row)">修改</el-button>
          <el-button link type="danger" :icon="Delete" @click="delRow(s.row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
  <el-dialog v-model="dlg" :title="form.id ? '修改仓库' : '新增仓库'" width="540px" destroy-on-close>
    <el-form ref="fref" :model="form" :rules="rules" label-width="86px">
      <el-form-item label="仓库编号"><el-input v-model="form.code" placeholder="可空"/></el-form-item>
      <el-form-item label="仓库名称" prop="name"><el-input v-model="form.name" placeholder="必填"/></el-form-item>
      <el-form-item label="地址"><el-input v-model="form.address"/></el-form-item>
      <el-form-item label="电话"><el-input v-model="form.phone"/></el-form-item>
      <el-form-item label="联系人"><el-input v-model="form.person"/></el-form-item>
      <el-form-item label="状态"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0" active-text="停用" inactive-text="正常"/></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="dlg=false">取消</el-button>
      <el-button type="primary" @click="save">保存</el-button>
    </template>
  </el-dialog>
</div>`;

function mountWarehouseVue(bar, grid) {
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-wh-app" style="height:100%"></div>';
  const { createApp } = Vue;
  const app = createApp({
    template: __VUE_WH_TPL,
    data() {
      return {
        rows: [], kw: '', current: null, loading: false, dlg: false,
        form: {},
        rules: { name: [{ required: true, message: '仓库名称必填', trigger: 'blur' }] }
      };
    },
    computed: {
      filtered() {
        const k = (this.kw || '').trim().toLowerCase();
        if (!k) return this.rows;
        return this.rows.filter(r => [r.code, r.name, r.person, r.address, r.phone].some(v => String(v || '').toLowerCase().indexOf(k) >= 0));
      }
    },
    methods: {
      async load() {
        this.loading = true;
        try { this.rows = await apiGet('/api/warehouses'); }
        catch (e) { ElementPlus.ElMessage.error('加载仓库失败: ' + e.message); }
        this.loading = false;
      },
      emptyForm() { return { id: 0, code: '', name: '', address: '', phone: '', person: '', stop: 0 }; },
      openAdd() {
        this.form = this.emptyForm();
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      openEdit(r) {
        this.form = Object.assign(this.emptyForm(), r);
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      async save() {
        await this.$refs.fref.validate(async ok => {
          if (!ok) return;
          const body = {
            name: (this.form.name || '').trim(), code: (this.form.code || '').trim(),
            address: this.form.address || '', phone: this.form.phone || '',
            person: this.form.person || '', stop: this.form.stop ? 1 : 0
          };
          try {
            if (this.form.id) await api('/api/warehouses/' + this.form.id, 'PUT', body);
            else await api('/api/warehouses', 'POST', body);
            ElementPlus.ElMessage.success(this.form.id ? '仓库已修改' : '仓库已新增');
            this.dlg = false;
            await this.load();
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
        });
      },
      async delRow(r) {
        try {
          await ElementPlus.ElMessageBox.confirm('确定删除仓库「' + r.name + '」? 有库存的仓库会被拒绝。', '提示', { type: 'warning' });
          await api('/api/warehouses/' + r.id, 'DELETE');
          ElementPlus.ElMessage.success('已删除');
          this.current = null;
          await this.load();
        } catch (e) { if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e)); }
      }
    },
    mounted() { this.load(); }
  });
  app.use(ElementPlus);
  if (window.ElementPlusIconsVue) {
    Object.keys(ElementPlusIconsVue).forEach(k => app.component(k, ElementPlusIconsVue[k]));
  }
  app.mount('#vue-wh-app');
}
