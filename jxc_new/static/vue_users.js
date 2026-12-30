/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 操作员管理: Vue3 + Element Plus + 菜单级权限 ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var TPL = `
<div class="vuser-wrap">
  <div class="vuser-toolbar">
    <span class="vuser-title">操作员管理</span>
    <el-button type="primary" :icon="Plus" @click="openAdd">新增用户</el-button>
    <el-button :icon="Edit" @click="editAlias">管理员别名</el-button>
    <el-button :icon="Key" :disabled="!current || current.is_admin || current.perms_invalid" @click="openPerm(current)">修改权限</el-button>
    <el-button :icon="Refresh" :disabled="loading" @click="load">刷新</el-button>
    <el-input v-model="kw" placeholder="按用户名 / 姓名查询" clearable style="width:240px;margin-left:auto"/>
    <span class="vuser-count">共 {{ filtered.length }} 个操作员</span>
  </div>
  <div class="vuser-table" v-loading="loading">
    <el-table :data="filtered" border stripe size="small" height="100%" highlight-current-row @current-change="r => current = r">
      <el-table-column prop="username" label="用户名" width="150"/>
      <el-table-column prop="realname" label="姓名" min-width="160"/>
      <el-table-column label="管理员" width="100" align="center">
        <template #default="s"><el-tag v-if="s.row.is_admin" type="warning" size="small">管理员</el-tag><span v-else>-</span></template>
      </el-table-column>
      <el-table-column label="状态" width="90" align="center">
        <template #default="s"><el-tag v-if="s.row.stop" type="info" size="small">停用</el-tag><el-tag v-else type="success" size="small">正常</el-tag></template>
      </el-table-column>
      <el-table-column label="菜单权限" min-width="200">
        <template #default="s"><span class="vuser-perm">{{ permSummary(s.row) }}</span></template>
      </el-table-column>
      <el-table-column label="操作" width="220" align="center" fixed="right">
        <template #default="s">
          <el-button link type="primary" :icon="Edit" @click="openEdit(s.row)">修改</el-button>
          <el-button link type="primary" :icon="Key" :disabled="s.row.is_admin || s.row.perms_invalid" @click="openPerm(s.row)">权限</el-button>
          <el-button link type="danger" :icon="Delete" @click="delRow(s.row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>

  <el-dialog v-model="dlg" :title="form.id ? '修改操作员' : '新增操作员'" width="520px" destroy-on-close
             :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving" @closed="editorClosed">
    <el-alert v-if="conflict" type="warning" :closable="false" :title="conflict" show-icon/>
    <el-form ref="fref" :model="form" :rules="rules" label-width="90px" :disabled="saving || !!conflict">
      <el-form-item label="用户名" prop="username"><el-input v-model="form.username" :disabled="!!form.id"/></el-form-item>
      <el-form-item label="密码"><el-input v-model="form.password" type="password" autocomplete="new-password" show-password :placeholder="form.id ? '留空不修改' : '必填，6 至 256 个字符'"/></el-form-item>
      <el-form-item label="姓名"><el-input v-model="form.realname"/></el-form-item>
      <el-form-item label="管理员"><el-switch v-model="form.is_admin" :active-value="1" :inactive-value="0"/></el-form-item>
      <el-form-item label="状态"><el-switch v-model="form.stop" :active-value="1" :inactive-value="0" active-text="停用" inactive-text="正常"/></el-form-item>
    </el-form>
    <template #footer><el-button :disabled="saving" @click="dlg=false">{{ conflict ? '关闭并刷新' : '取消' }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!!conflict" @click="save">保存</el-button></template>
  </el-dialog>

  <el-dialog v-model="permDlg" :title="'操作员权限 · ' + (permUserRow?.username || '') + (permUserRow?.realname ? ' (' + permUserRow.realname + ')' : '')"
             width="min(780px, 96vw)" top="4vh" destroy-on-close :show-close="!savingPerm"
             :close-on-click-modal="false" :close-on-press-escape="!savingPerm" @closed="editorClosed">
    <el-alert v-if="conflict" type="warning" :closable="false" :title="conflict" show-icon/>
    <el-tabs v-model="permissionTab">
      <el-tab-pane label="菜单权限" name="menus">
        <div :inert="savingPerm || !!conflict ? '' : null">
        <div class="vperm-head">
          <span class="vperm-tip">{{checkedKeys.length}} 个菜单已启用</span>
          <el-button text type="primary" @click="toggleAll(true)">全选</el-button>
          <el-button text @click="toggleAll(false)">全不选</el-button>
        </div>
        <div class="vperm-tree">
          <el-tree ref="permTree" :data="menuTree" show-checkbox node-key="key" :default-checked-keys="checkedKeys"
                   @check="syncMenus" :props="{ label: 'label', children: 'children' }" default-expand-all/>
        </div>
        </div>
      </el-tab-pane>
      <el-tab-pane label="生产单据" name="production">
        <div class="vperm-docs" :inert="savingPerm || !!conflict ? '' : null">
          <section v-for="d in production" :key="d.key" class="vperm-doc">
            <div class="vperm-line">
              <strong>{{d.label}}</strong>
              <el-checkbox v-model="d.read" :disabled="!d.stock" @change="updateMenu(d,'read')">查询</el-checkbox>
              <el-checkbox v-model="d.rule.create" :disabled="!d.entry" @change="updateMenu(d,'create')">新建</el-checkbox>
            </div>
            <div class="vperm-line">
              <span>查看范围</span>
              <el-radio-group v-model="d.rule.scope" :disabled="!d.read" size="small">
                <el-radio-button label="self">本人制单</el-radio-button>
                <el-radio-button label="department">本部门</el-radio-button>
                <el-radio-button label="all">全部</el-radio-button>
              </el-radio-group>
              <el-select v-if="d.rule.scope==='department'" v-model="d.rule.department" placeholder="选择授权部门" filterable style="width:170px">
                <el-option v-for="dept in departments" :key="dept.id" :value="dept.id" :label="dept.name"/>
              </el-select>
            </div>
            <div class="vperm-line">
              <label v-for="item in [['edit','修改待审单'],['delete','删除待审单']]" :key="item[0]">
                {{item[1]}}
                <el-select v-model="d.rule[item[0]]" :disabled="!d.read || (item[0]==='edit' && !d.entry)" style="width:135px">
                  <el-option value="none" label="不允许"/>
                  <el-option value="self" label="仅本人制单"/>
                  <el-option value="scope" label="查看范围内"/>
                </el-select>
              </label>
            </div>
            <div class="vperm-line">
              <el-checkbox v-model="d.rule.audit" :disabled="!d.read" @change="v=>{if(!v)d.rule.self_audit=false}">审核</el-checkbox>
              <el-checkbox v-model="d.rule.reverse" :disabled="!d.read">反审核</el-checkbox>
              <el-checkbox v-model="d.rule.self_audit" :disabled="!d.read || !d.rule.audit">允许审核本人单据</el-checkbox>
            </div>
            <div v-if="d.read && d.rule.scope==='self' && d.rule.audit && !d.rule.self_audit" class="vperm-warning">仅能查看本人单据且未允许自审，当前没有可审核的单据。</div>
          </section>
        </div>
      </el-tab-pane>
    </el-tabs>
    <template #footer><el-button :disabled="savingPerm" @click="permDlg=false">{{ conflict ? '关闭并刷新' : '取消' }}</el-button>
      <el-button type="primary" :loading="savingPerm" :disabled="!!conflict" @click="savePerm">保存权限</el-button></template>
  </el-dialog>
</div>`;

  function parsePerms(v) {
    if (!v) return {};
    try {
      const result = typeof v === 'object' ? v : JSON.parse(v);
      return result && typeof result === 'object' && !Array.isArray(result) ? result : null;
    } catch (e) { return null; }
  }
  function moduleFor(pg) {
    if (typeof PAGE_MODULE !== 'undefined' && PAGE_MODULE[pg]) return PAGE_MODULE[pg];
    if (typeof REP2_LIST !== 'undefined' && REP2_LIST[pg]) return 'reports';
    if (typeof Q2_CFG !== 'undefined' && Q2_CFG[pg] && Q2_CFG[pg].mod) return Q2_CFG[pg].mod;
    return '';
  }
  function buildMenuTree() {
    var groups = [], seen = {};
    (window.jxcMenuGroups || []).forEach(function (group, gi) {
      var children = [];
      group.items.forEach(function (item) {
        var pg = item.pg;
        if (!pg || seen[pg] || ['users','backup','custauth','migrate','sysinit'].includes(pg)) return;
        seen[pg] = true;
        children.push({ key: 'menu:' + pg, label: item.label, pg: pg });
      });
      if (children.length) groups.push({ key: 'group:' + gi, label: group.title, children: children });
    });
    return groups;
  }

  function mountUsersVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-users-app" style="height:100%"></div>';
    var app = Vue.createApp({
      template: TPL,
      data: function () {
        return {
          rows: [], kw: '', current: null, loading: false, saving: false, conflict: '', loadId: 0,
          dlg: false, form: {}, rules: { username: [{ required: true, message: '用户名必填', trigger: 'blur' }] },
          permDlg: false, permUserRow: null, menuTree: [], checkedKeys: [], savingPerm: false,
          permissionTab: 'menus', production: [], departments: []
        };
      },
      computed: {
        filtered: function () {
          var k = (this.kw || '').trim().toLowerCase();
          if (!k) return this.rows;
          return this.rows.filter(function (r) {
            return String(r.username || '').toLowerCase().indexOf(k) >= 0 || String(r.realname || '').toLowerCase().indexOf(k) >= 0;
          });
        }
      },
      methods: {
        async load() {
          const id = ++this.loadId;
          this.loading = true;
          this.current = null;
          try {
            const [rows, departments] = await Promise.all([apiGet('/api/users'), apiGet('/api/departments')]);
            if (id !== this.loadId) return;
            this.rows = rows;
            this.departments = departments;
          } catch (e) {
            if (id !== this.loadId) return;
            this.rows = [];
            this.departments = [];
            ElementPlus.ElMessage.error('加载失败: ' + e.message);
          } finally {
            if (id === this.loadId) this.loading = false;
          }
        },
        editorClosed() {
          this.form.password = '';
          if (this.conflict) {
            this.conflict = '';
            this.load();
          }
        },
        saveError(e) {
          if (e.uncertain || e.stale) this.conflict = e.message;
          else ElementPlus.ElMessage.error('保存失败: ' + e.message);
        },
        emptyForm() { return { id: 0, username: '', password: '', realname: '', is_admin: 0, stop: 0 }; },
        openAdd() { this.form = this.emptyForm(); this.dlg = true; this.$nextTick(function () { this.$refs.fref && this.$refs.fref.clearValidate(); }.bind(this)); },
        openEdit(r) { this.form = Object.assign(this.emptyForm(), r, { password: '' }); this.dlg = true; this.$nextTick(function () { this.$refs.fref && this.$refs.fref.clearValidate(); }.bind(this)); },
        async save() {
          if (this.saving || this.conflict) return;
          var self = this;
          await this.$refs.fref.validate(async function (ok) {
            if (!ok || self.saving || self.conflict || !self.dlg) return;
            if (!self.form.id && !self.form.password) { ElementPlus.ElMessage.warning('请为新操作员设置密码'); return; }
            self.saving = true;
            var body = { username: self.form.username.trim(), realname: self.form.realname || '', is_admin: self.form.is_admin ? 1 : 0, stop: self.form.stop ? 1 : 0 };
            if (self.form.password) body.password = self.form.password;
            try {
              if (self.form.id) await api('/api/users/' + self.form.id, 'PUT', body, self.form.expected);
              else await api('/api/users', 'POST', body);
              ElementPlus.ElMessage.success('操作员已保存');
              self.dlg = false;
              self.form.password = '';
              if (body.password && body.username === ME.username) passwordChanged();
              else await self.load();
            } catch (e) { self.saveError(e); }
            self.saving = false;
          });
        },
        async editAlias() {
          var admin = this.rows.find(function (x) { return x.is_admin; });
          if (!admin) { ElementPlus.ElMessage.warning('未找到管理员账号'); return; }
          try {
            var res = await ElementPlus.ElMessageBox.prompt('管理员显示别名', '管理员别名', { inputValue: admin.realname || admin.username });
            if (!res || !res.value) return;
            await api('/api/users/' + admin.id, 'PUT', { username: admin.username, realname: res.value.trim(), is_admin: admin.is_admin, stop: admin.stop ? 1 : 0, password: '' }, admin.expected);
            ElementPlus.ElMessage.success('已保存');
            await this.load();
          } catch (e) {
            if (e !== 'cancel') ElementPlus.ElMessage.error('保存失败: ' + (e.message || e));
            if (e.uncertain || e.stale) await this.load();
          }
        },
        async delRow(r) {
          try {
            await ElementPlus.ElMessageBox.confirm('确定删除操作员「' + r.username + (r.realname ? ' (' + r.realname + ')' : '') + '」?', '提示', { type: 'warning' });
            await api('/api/users/' + r.id, 'DELETE', null, r.expected);
            ElementPlus.ElMessage.success('已删除');
            this.current = null;
            await this.load();
          } catch (e) {
            if (e !== 'cancel') ElementPlus.ElMessage.error('删除失败: ' + (e.message || e));
            if (e.uncertain || e.stale) await this.load();
          }
        },
        parsePerms: parsePerms,
        permSummary(r) {
          var p = parsePerms(r.perms);
          if (!p || r.perms_invalid) return '权限配置异常，请核对';
          var keys = Object.keys(p).filter(function (k) { return k.indexOf('menu:') === 0; });
          if (!keys.length) return '全部菜单（未单独限制）';
          var off = keys.filter(function (k) { return p[k] === false; }).length;
          return off ? ('已限制 ' + off + ' 个菜单') : '全部菜单可用';
        },
        openPerm(r) {
          if (this.savingPerm || this.loading || this.permDlg) return;
          if (!r) { ElementPlus.ElMessage.warning('请先选择操作员'); return; }
          if (!this.menuTree.length) return ElementPlus.ElMessage.error('菜单加载失败，请刷新后再设置权限');
          var p = parsePerms(r.perms);
          if (!p || r.perms_invalid) return ElementPlus.ElMessage.error('权限配置异常，请核对');
          this.permUserRow = r;
          var checked = [];
          this.menuTree.forEach(function (g) {
            g.children.forEach(function (c) {
              var ok = p[c.key] !== false;
              var mod = moduleFor(c.pg);
              if (mod && p[mod] === false) ok = false;
              if (ok) checked.push(c.key);
            });
          });
          this.permissionTab = 'menus';
          this.production = [['prod_out','生产领料'],['prod_in','生产入库']].map(([key,label]) => {
            const stock = p.stock !== false;
            const entry = stock && p.products !== false;
            const read = stock && p['menu:q_' + key] !== false;
            const enabled = entry && p['menu:' + key] !== false && p.production?.[key]?.create !== false;
            const change = enabled ? 'self' : 'none';
            const rule = Object.assign({scope:'self',department:null,edit:change,delete:change,
                audit:false,reverse:false,self_audit:false}, p.production?.[key]);
            rule.create = enabled;
            if (!rule.create) checked = checked.filter(k=>k!=='menu:'+key);
            return {key,label,stock,entry,read,rule};
          });
          this.checkedKeys = checked;
          this.permDlg = true;
          var self = this;
          this.$nextTick(function () { if (self.$refs.permTree) self.$refs.permTree.setCheckedKeys(checked); });
        },
        syncMenus() {
          this.checkedKeys = this.$refs.permTree.getCheckedKeys(true);
          this.production.forEach(d => {
            d.read = d.stock && this.checkedKeys.includes('menu:q_' + d.key);
            d.rule.create = d.entry && this.checkedKeys.includes('menu:' + d.key);
          });
        },
        updateMenu(d, action) {
          const query = action === 'read';
          this.$refs.permTree.setChecked('menu:' + (query ? 'q_' : '') + d.key,
                                        query ? d.read : d.rule.create, false);
          this.syncMenus();
        },
        toggleAll(on) {
          var all = [];
          this.menuTree.forEach(function (g) { g.children.forEach(function (c) { all.push(c.key); }); });
          this.$refs.permTree.setCheckedKeys(on ? all : []);
          this.syncMenus();
        },
        async savePerm() {
          if (this.savingPerm || this.conflict || !this.permUserRow || !this.menuTree.length || !this.$refs.permTree) return;
          var checked = this.$refs.permTree.getCheckedKeys();
          var on = {};
          checked.forEach(function (k) { if (k.indexOf('menu:') === 0) on[k] = true; });
          var old = parsePerms(this.permUserRow.perms);
          if (!old) return ElementPlus.ElMessage.error('权限配置异常，请核对');
          var perms = {...old};
          this.menuTree.forEach(function (g) {
            g.children.forEach(function (c) { perms[c.key] = !!on[c.key]; });
          });
          perms.production = {};
          for (const d of this.production) {
            const rule = {...d.rule};
            if (rule.scope === 'department' && !this.departments.some(x=>x.id===rule.department)) {
              this.permissionTab = 'production';
              return ElementPlus.ElMessage.warning('请选择' + d.label + '的授权部门');
            }
            if (rule.scope !== 'department') rule.department = null;
            perms['menu:q_' + d.key] = d.read;
            perms['menu:' + d.key] = rule.create;
            perms.production[d.key] = rule;
          }
          this.savingPerm = true;
          try {
            await api('/api/users/' + this.permUserRow.id + '/perms', 'PUT', { perms: perms }, this.permUserRow.expected);
            ElementPlus.ElMessage.success('操作员权限已保存');
            this.permDlg = false;
            await this.load();
          } catch (e) { this.saveError(e); }
          this.savingPerm = false;
        }
      },
      async mounted() {
        this.menuTree = buildMenuTree();
        await this.load();
      }
    });
    app.use(ElementPlus);
    if (window.ElementPlusIconsVue) Object.keys(ElementPlusIconsVue).forEach(function (k) { app.component(k, ElementPlusIconsVue[k]); });
    app.mount('#vue-users-app');
    return true;
  }

  window.mountUsersVue = mountUsersVue;
})();
