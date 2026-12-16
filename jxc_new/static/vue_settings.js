/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 公司信息 / 综合信息 / 个性化 / 快递设置: Vue3 + Element Plus ================= */
(function () {
  if (!window.Vue || !window.ElementPlus) return;

  var SET_TPL = `
<div class="vset-wrap">
  <div class="vset-head"><span class="vset-title">{{ title }}</span><span class="vset-sub">{{ sub }}</span></div>
  <el-card shadow="never" class="vset-card">
    <el-form :model="form" label-width="150px" class="vset-form">
      <el-form-item v-for="f in fields" :key="f.key" :label="f.label">
        <el-input v-model="form[f.key]" :placeholder="f.placeholder || '未设置'" clearable class="vset-input"/>
      </el-form-item>
    </el-form>
    <div class="vset-actions"><el-button type="primary" :loading="saving" @click="save">保存</el-button></div>
  </el-card>
</div>`;

  var COMPANY_FIELDS = [
    { key: 'company_name', label: '公司名称', placeholder: '用于打印单据抬头' },
    { key: 'company_addr', label: '地址', placeholder: '未设置' },
    { key: 'company_phone', label: '电话', placeholder: '未设置' },
    { key: 'company_bank', label: '开户银行', placeholder: '未设置' },
    { key: 'company_banknum', label: '银行账号', placeholder: '未设置' },
    { key: 'company_taxnum', label: '税号', placeholder: '未设置' },
    { key: 'company_footer', label: '打印脚注', placeholder: '如: 谢谢惠顾' },
    { key: 'company_province', label: '省份', placeholder: '未设置' },
    { key: 'company_city', label: '城市', placeholder: '未设置' },
    { key: 'company_town', label: '区县', placeholder: '未设置' },
    { key: 'company_person', label: '联系人', placeholder: '未设置' }
  ];

  var SYS_CFG = {
    general: {
      title: '综合信息设置', sub: '单号前缀、打印份数、单据行数等全局参数',
      fields: [
        { key: 'sys_bill_prefix_sale', label: '销售单号前缀', placeholder: '未设置' },
        { key: 'sys_bill_prefix_purchase', label: '采购单号前缀', placeholder: '未设置' },
        { key: 'sys_print_copies', label: '打印份数', placeholder: '例: 2' },
        { key: 'sys_bill_rows', label: '单据默认行数', placeholder: '例: 10' },
        { key: 'sys_auto_pym', label: '自动拼音码(1开/0关)', placeholder: '1 或 0' },
        { key: 'sys_warn_days', label: '库存预警天数', placeholder: '未设置' }
      ]
    },
    personal: {
      title: '个性化设置', sub: '界面主题与默认仓库',
      fields: [
        { key: 'ui_theme', label: '主题色(蓝/绿/紫)', placeholder: 'blue' },
        { key: 'ui_default_wid', label: '默认仓库ID', placeholder: '未设置' }
      ]
    },
    express: {
      title: '快递设置', sub: '快递公司列表，多个用逗号分隔',
      fields: [
        { key: 'express_list', label: '快递公司', placeholder: '顺丰,中通,圆通,申通,韵达,京东' }
      ]
    }
  };

  function baseApp(title, sub, fields, load, save) {
    return Vue.createApp({
      template: SET_TPL,
      data: function () {
        var f = {};
        fields.forEach(function (x) { f[x.key] = ''; });
        return { title: title, sub: sub, fields: fields, form: f, saving: false };
      },
      methods: {
        async save() {
          this.saving = true;
          try {
            await save(this.form);
            ElementPlus.ElMessage.success('已保存');
          } catch (e) {
            ElementPlus.ElMessage.error('保存失败: ' + e.message);
          }
          this.saving = false;
        }
      },
      async mounted() {
        try {
          var data = await load();
          for (var i = 0; i < this.fields.length; i++) {
            var k = this.fields[i].key;
            if (data[k] !== undefined && data[k] !== null) this.form[k] = String(data[k]);
          }
        } catch (e) { ElementPlus.ElMessage.error('加载失败: ' + e.message); }
      }
    });
  }

  function mountCompanyVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-company-app" class="vset-host" style="height:100%"></div>';
    var app = baseApp('公司信息设置', '用于打印单据抬头', COMPANY_FIELDS,
      function () { return apiGet('/api/company'); },
      function (f) {
        return api('/api/company', 'POST', {
          name: f.company_name || '', address: f.company_addr || '', phone: f.company_phone || '',
          bank: f.company_bank || '', banknum: f.company_banknum || '', taxnum: f.company_taxnum || '',
          footer: f.company_footer || '', province: f.company_province || '', city: f.company_city || '',
          town: f.company_town || '', person: f.company_person || ''
        });
      });
    app.use(ElementPlus);
    app.mount('#vue-company-app');
    return true;
  }

  function mountSysConfigVue(kind, bar, grid) {
    var cfg = SYS_CFG[kind];
    if (!cfg) return false;
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-syscfg-app" class="vset-host" style="height:100%"></div>';
    var app = baseApp(cfg.title, cfg.sub, cfg.fields,
      function () { return apiGet('/api/sysconfig'); },
      function (f) {
        var kv = {};
        cfg.fields.forEach(function (x) { kv[x.key] = f[x.key] || ''; });
        return api('/api/sysconfig', 'POST', { kv: kv });
      });
    app.use(ElementPlus);
    app.mount('#vue-syscfg-app');
    return true;
  }

  var THEMES = [
    { key: 'blue', label: '经典蓝', color: '#1d62d6' },
    { key: 'green', label: '森系绿', color: '#087c59' },
    { key: 'purple', label: '优雅紫', color: '#7a4fb3' },
    { key: 'dark', label: '深色模式', color: '#1f2937', dark: true },
    { key: 'glass', label: '浅色透明玻璃', color: 'linear-gradient(135deg,#8ec5ff,#c4b5fd)', glass: true },
    { key: 'glass-dark', label: '深色透明玻璃', color: 'linear-gradient(135deg,#1f2937,#7c5a3a)', dark: true }
  ];
  function applyJxcTheme(theme) {
    theme = theme || 'blue';
    if (theme === '绿') theme = 'green';
    if (theme === '紫') theme = 'purple';
    if (theme === '蓝') theme = 'blue';
    if (theme === '透明玻璃' || theme === '玻璃') theme = 'glass';
    if (theme === '深色透明玻璃' || theme === '深色玻璃') theme = 'glass-dark';
    ['theme-green', 'theme-purple', 'theme-dark', 'theme-glass', 'theme-glass-dark'].forEach(function (c) { document.body.classList.remove(c); });
    if (theme === 'green') document.body.classList.add('theme-green');
    if (theme === 'purple') document.body.classList.add('theme-purple');
    if (theme === 'dark') document.body.classList.add('theme-dark');
    if (theme === 'glass') document.body.classList.add('theme-glass');
    if (theme === 'glass-dark') document.body.classList.add('theme-glass-dark');
    localStorage.setItem('jxc_theme', theme);
  }
  window.applyJxcTheme = applyJxcTheme;

  function mountPersonalVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-personal-app" class="vset-host" style="height:100%"></div>';
    var app = Vue.createApp({
      template: `
<div class="vset-wrap">
  <div class="vset-head"><span class="vset-title">个性化设置</span><span class="vset-sub">界面主题与默认仓库</span></div>
  <el-card shadow="never" class="vset-card">
    <el-form label-width="150px" class="vset-form">
      <el-form-item label="主题风格">
        <div class="theme-grid">
          <button type="button" v-for="t in themes" :key="t.key" :aria-pressed="theme === t.key" :class="['theme-card', {on: theme === t.key, dark: t.dark}]" @click="theme = t.key">
            <span class="theme-swatch" :style="{ background: t.color }"></span>
            <span class="theme-name">{{ t.label }}</span>
          </button>
        </div>
      </el-form-item>
      <el-form-item label="默认仓库ID"><el-input v-model="form.ui_default_wid" class="vset-input" placeholder="未设置"/></el-form-item>
      <el-form-item label="登录默认标签页">
        <div style="width:100%">
          <el-input v-model.trim="pageSearch" placeholder="查找页面" clearable class="vset-input" aria-label="查找页面"/>
          <el-checkbox-group v-model="selectedTabs" class="default-pages">
            <el-checkbox v-for="p in pageOptions.filter(p=>p.label.toLowerCase().includes(pageSearch.toLowerCase()))" :key="p.key" :label="p.key">{{ p.label }}</el-checkbox>
          </el-checkbox-group>
        </div>
      </el-form-item>
    </el-form>
    <div class="vset-actions"><el-button type="primary" :loading="saving" @click="save">保存设置</el-button></div>
  </el-card>
</div>`,
      data: function () {
        return { themes: THEMES, theme: 'blue', form: { ui_default_wid: '' }, selectedTabs: [], pageOptions: [], pageSearch:'', saving: false };
      },
      methods: {
        async save() {
          this.saving = true;
          try {
            await api('/api/sysconfig', 'POST', { kv: { ui_theme: this.theme, ui_default_wid: this.form.ui_default_wid || '' } });
            await api('/api/userprefs', 'POST', { kv: { ui_home_tabs: JSON.stringify(this.selectedTabs) } });
            applyJxcTheme(this.theme);
            ElementPlus.ElMessage.success('个性化设置已保存');
          } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
          this.saving = false;
        }
      },
      async mounted() {
        try {
          var d = await apiGet('/api/sysconfig');
          var up = await apiGet('/api/userprefs');
          var t = d.ui_theme || localStorage.getItem('jxc_theme') || 'blue';
          if (t === '绿') t = 'green';
          if (t === '紫') t = 'purple';
          if (t === '蓝') t = 'blue';
          if (t === '透明玻璃' || t === '玻璃') t = 'glass';
          if (t === '深色透明玻璃' || t === '深色玻璃') t = 'glass-dark';
          this.theme = t;
          this.form.ui_default_wid = d.ui_default_wid || '';
          try { this.selectedTabs = JSON.parse(up.ui_home_tabs || '[]'); if (!Array.isArray(this.selectedTabs)) this.selectedTabs = []; } catch (e) { this.selectedTabs = []; }
          var seen = {};
          var opts = [];
          document.querySelectorAll('#menu .item[data-pg], #menubar .item[data-pg]').forEach(function(el) {
            var pg = el.dataset.pg;
            if (pg && !seen[pg] && navGuard(pg,true)) { seen[pg] = 1; opts.push({ key: pg, label: el.textContent.trim() }); }
          });
          this.pageOptions = opts;
          applyJxcTheme(t);
        } catch (e) { applyJxcTheme(localStorage.getItem('jxc_theme') || 'blue'); }
      }
    });
    app.use(ElementPlus);
    app.mount('#vue-personal-app');
    return true;
  }

  function mountChangepwVue(bar, grid) {
    bar.innerHTML = '';
    grid.innerHTML = '<div id="vue-changepw-app" class="vset-host" style="height:100%"></div>';
    var app = Vue.createApp({
      template: `
<div class="vset-wrap">
  <div class="vset-head"><span class="vset-title">修改密码</span><span class="vset-sub">修改当前登录账号的密码</span></div>
  <el-card shadow="never" class="vset-card">
    <el-form :model="form" label-width="150px" class="vset-form">
      <el-form-item label="原密码"><el-input v-model="form.old" type="password" autocomplete="current-password" show-password class="vset-input"/></el-form-item>
      <el-form-item label="新密码"><el-input v-model="form.new1" type="password" autocomplete="new-password" placeholder="12 至 256 个字符" show-password class="vset-input"/></el-form-item>
      <el-form-item label="确认新密码"><el-input v-model="form.new2" type="password" autocomplete="new-password" show-password class="vset-input"/></el-form-item>
    </el-form>
    <div class="vset-actions"><el-button type="primary" :loading="saving" @click="save">保存</el-button></div>
  </el-card>
</div>`,
      data: function () { return { form: { old: '', new1: '', new2: '' }, saving: false }; },
      methods: {
        async save() {
          if (!this.form.new1) { ElementPlus.ElMessage.warning('请输入新密码'); return; }
          if (this.form.new1 !== this.form.new2) { ElementPlus.ElMessage.warning('两次新密码不一致'); return; }
          this.saving = true;
          try {
            await api('/api/changepassword', 'POST', { old: this.form.old, new: this.form.new1 });
            this.form = { old: '', new1: '', new2: '' };
            passwordChanged();
          } catch (e) { ElementPlus.ElMessage.error('修改失败: ' + e.message); }
          this.saving = false;
        }
      }
    });
    app.use(ElementPlus);
    app.mount('#vue-changepw-app');
    return true;
  }

  window.mountCompanyVue = mountCompanyVue;
  window.mountSysConfigVue = mountSysConfigVue;
  window.mountPersonalVue = mountPersonalVue;
  window.mountChangepwVue = mountChangepwVue;
  applyJxcTheme(localStorage.getItem('jxc_theme') || 'blue');
})();
