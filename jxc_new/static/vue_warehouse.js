/* ================= 仓库设置: Vue3 + Element Plus 组件化 ================= */
const __VUE_WH_TPL = `
<div class="vw-wrap">
  <div class="vw-toolbar">
    <span class="vw-title">仓库设置</span>
    <el-button type="primary" :icon="Plus" :disabled="busy || loading" @click="openEdit()">新增仓库</el-button>
    <el-button :icon="Refresh" :disabled="busy || loading" @click="load">刷新</el-button>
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
          <el-button link type="primary" :icon="Edit" :disabled="busy || loading" @click="openEdit(s.row)">修改</el-button>
          <el-button link type="danger" :icon="Delete" :disabled="busy || loading" @click="delRow(s.row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
  <el-dialog v-model="dlg" :title="form.id ? '修改仓库' : '新增仓库'" width="540px" destroy-on-close
             :show-close="!busy" :close-on-click-modal="!busy" :close-on-press-escape="!busy">
    <el-alert v-if="notice" type="warning" :title="notice" :closable="false" show-icon/>
    <el-form ref="fref" :model="form" :rules="rules" label-width="86px" :disabled="busy || !!notice">
      <el-form-item label="仓库编号"><el-input v-model="form.code" placeholder="可空"/></el-form-item>
      <el-form-item label="仓库名称" prop="name"><el-input v-model="form.name" placeholder="必填"/></el-form-item>
      <el-form-item label="地址"><el-input v-model="form.address"/></el-form-item>
      <el-form-item label="电话"><el-input v-model="form.phone"/></el-form-item>
      <el-form-item label="联系人"><el-input v-model="form.person"/></el-form-item>
      <el-form-item label="状态"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0" active-text="停用" inactive-text="正常"/></el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="dlg=false">取消</el-button>
      <el-button type="primary" :disabled="busy || !!notice" @click="save">保存</el-button>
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
        form: {}, busy: false, notice: '',
        rules: { name: [{ required: true, whitespace: true, message: '仓库名称必填', trigger: 'blur' }] }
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
        if (this.loading) return;
        this.loading = true;
        this.current = null;
        try { this.rows = await apiGet('/api/warehouses?review=1'); }
        catch (e) { this.rows = []; ElementPlus.ElMessage.error('加载仓库失败: ' + e.message); }
        finally { this.loading = false; }
      },
      emptyForm() { return { id: 0, code: '', name: '', address: '', phone: '', person: '', stop: 0 }; },
      openEdit(r) {
        if (this.busy || this.loading || this.dlg) return;
        this.notice = '';
        this.form = Object.assign(this.emptyForm(), r);
        this.dlg = true;
        this.$nextTick(() => this.$refs.fref && this.$refs.fref.clearValidate());
      },
      async save() {
        if (this.busy || this.notice) return;
        this.busy = true;
        try {
          if (!await this.$refs.fref.validate().catch(()=>false)) return;
          const body = {
            name: (this.form.name || '').trim(), code: (this.form.code || '').trim(),
            address: this.form.address || '', phone: this.form.phone || '',
            person: this.form.person || '', stop: this.form.stop ? 1 : 0
          };
          if (this.form.id) await api('/api/warehouses/' + this.form.id, 'PUT', body, this.form.expected);
          else await api('/api/warehouses', 'POST', body);
          ElementPlus.ElMessage.success(this.form.id ? '仓库已修改' : '仓库已新增');
          this.dlg = false;
          await this.load();
        } catch (e) {
          if (e.stale || e.uncertain) {
            this.notice = e.message;
            await this.load();
          } else ElementPlus.ElMessage.error('保存失败: ' + e.message);
        } finally { this.busy = false; }
      },
      async delRow(r) {
        if (this.busy || this.loading || this.dlg) return;
        this.busy = true;
        try {
          await ElementPlus.ElMessageBox.confirm('确定删除仓库「' + r.name + '」? 有库存的仓库会被拒绝。', '提示', { type: 'warning' });
          await api('/api/warehouses/' + r.id, 'DELETE', null, r.expected);
          ElementPlus.ElMessage.success('已删除');
          await this.load();
        } catch (e) {
          if (e === 'cancel' || e === 'close') return;
          ElementPlus.ElMessage.error(e.message || e);
          if (e.stale || e.uncertain) await this.load();
        } finally { this.busy = false; }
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
