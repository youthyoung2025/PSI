/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
/* ================= 左侧导航: Vue3 + Element Plus 菜单 ================= */
/* 读取现有 #menu 的分组与菜单项, 用 el-menu / el-sub-menu 重新渲染,
   保留原有 nav(pg) / lockSystem() / location.reload() 行为. */
(function () {
  var src = document.getElementById('menu');
  if (!src || !window.Vue || !window.ElementPlus) return;

  var ICON_MAP = {
    '基本信息': 'OfficeBuilding',
    '入库管理': 'Download',
    '出库管理': 'Upload',
    '生产管理': 'SetUp',
    '库存管理': 'Box',
    '报表中心': 'DataAnalysis',
    '财务管理': 'Money',
    '系统管理': 'Setting',
    '全部导出': 'Grid'
  };

  var groups = [];
  var cur = null;
  var seq = 0;

  Array.prototype.forEach.call(src.children, function (el) {
    if (el.classList.contains('grp')) {
      var title = (el.textContent || '').trim();
      cur = { title: title, icon: ICON_MAP[title] || 'Menu', items: [] };
      groups.push(cur);
      return;
    }
    if (!el.classList.contains('item') || !cur) return;
    var pg = el.getAttribute('data-pg') || '';
    var oc = el.getAttribute('onclick') || '';
    var action = oc.indexOf('lockSystem') >= 0 ? 'lock' : (oc.indexOf('reload') >= 0 ? 'reload' : '');
    cur.items.push({
      key: 'm' + (seq++),
      label: (el.textContent || '').trim(),
      pg: pg,
      action: action
    });
  });

  if (!groups.length) return;
  // 子标签不渲染侧栏，但操作员授权仍需完整菜单，不能依赖已渲染的导航节点。
  window.jxcMenuGroups = groups;
  if (window.EMBED) return;

  var flat = {};
  groups.forEach(function (g, gi) {
    g.index = 'g' + gi;
    g.items.forEach(function (it) { flat[it.key] = it; });
  });

  src.innerHTML = '<div id="vue-menu-app" class="jxc-vue-menu"></div>';

  var app = Vue.createApp({
    template: `
<el-menu ref="menu" class="jxc-el-menu" :default-active="active" :default-openeds="openeds" unique-opened
         background-color="#1e2c3f" text-color="#c8d6e8" active-text-color="#ffffff" @select="onSelect">
  <el-sub-menu v-for="g in groups" :key="g.index" :index="g.index">
    <template #title>
      <el-icon class="jxc-menu-ico"><component :is="g.icon"></component></el-icon>
      <span class="jxc-menu-title">{{ g.title }}</span>
    </template>
    <el-menu-item v-for="it in g.items" :key="it.key" :index="it.key" :data-pg="it.pg || undefined" class="item">
      <span>{{ it.label }}</span>
    </el-menu-item>
  </el-sub-menu>
</el-menu>`,
    data: function () {
      return {
        groups: groups,
        active: '',
        openeds: [groups[0] ? groups[0].index : 'g0']
      };
    },
    methods: {
      onSelect: function (idx) {
        var it = flat[idx];
        if (!it) return;
        this.active = idx;
        if (it.pg && typeof nav === 'function') {
          nav(it.pg);
        } else if (it.action === 'lock' && typeof lockSystem === 'function') {
          lockSystem();
        } else if (it.action === 'reload') {
          location.reload();
        }
      },
      focusPg: function (pg) {
        for (var i = 0; i < groups.length; i++) {
          var g = groups[i];
          for (var j = 0; j < g.items.length; j++) {
            if (g.items[j].pg === pg) {
              this.active = g.items[j].key;
              this.$refs.menu.open(g.index);
              return;
            }
          }
        }
      }
    },
    mounted: function () {
      var self = this;
      window.addEventListener('jxc-nav', function (e) {
        if (e && e.detail && e.detail.pg) self.focusPg(e.detail.pg);
      });
      if (window.__JXC_CUR_PG) self.focusPg(window.__JXC_CUR_PG);
    }
  });

  app.use(ElementPlus);
  if (window.ElementPlusIconsVue) {
    Object.keys(ElementPlusIconsVue).forEach(function (k) {
      app.component(k, ElementPlusIconsVue[k]);
    });
  }
  app.mount('#vue-menu-app');
})();
