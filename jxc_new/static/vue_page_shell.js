/* ================= 全站页面壳: Vue3 + Element Plus =================
   作用: 所有仍走旧渲染函数的页面, 统一套上 Element Plus 页面容器(el-card + 面包屑)。
   通过移动真实 #bar / #grid 节点实现, 原有按钮事件、表格、业务逻辑全部保留。
   已经是完整 Vue 组件页(带 .el-table/.vp-wrap/.vb-wrap/.vw-wrap)的页面不再重复包裹。 */
(function () {
  if (!window.Vue || !window.ElementPlus || !window.nav) return;
  var originalNav = window.nav;
  var currentApp = null;

  function cleanupShell() {
    var shell = document.getElementById('vue-page-shell');
    if (!shell) return;
    var content = document.getElementById('content');
    var bar = document.getElementById('bar');
    var grid = document.getElementById('grid');
    var status = document.getElementById('status');
    // 先把真实业务节点搬回 #content, 避免卸载 Vue 时被一起移除
    if (content && bar && status) content.insertBefore(bar, status);
    if (content && grid && status) content.insertBefore(grid, status);
    try { if (currentApp) currentApp.unmount(); } catch (e) {}
    currentApp = null;
    if (shell.parentNode) shell.parentNode.removeChild(shell);
  }

  function pageTitle() {
    var act = document.querySelector('#menu .el-menu-item.is-active');
    if (act && (act.innerText || '').trim()) return act.innerText.trim();
    var b = document.querySelector('#bar > b');
    return b ? (b.innerText || '').trim() : '业务页面';
  }

  function isVuePage(grid) {
    return !!(grid && grid.querySelector('.el-table,.vp-wrap,.vb-wrap,.vw-wrap,.vcfg-wrap,.vcrud-wrap,.vset-wrap'));
  }

  function wrapPage() {
    var grid = document.getElementById('grid');
    var bar = document.getElementById('bar');
    var content = document.getElementById('content');
    if (!grid || !bar || !content) return;
    if (isVuePage(grid) || document.body.classList.contains('tabhost') || document.getElementById('vue-page-shell')) return;
    entryForms.setup(bar, grid);
    var shell = document.createElement('div');
    shell.id = 'vue-page-shell';
    content.insertBefore(shell, bar);
    var app = Vue.createApp({
      template: `
<div class="vpage">
  <div class="vpage-head" v-if="!hasHeading">
    <span class="vpage-title">{{ title }}</span>
  </div>
  <el-card shadow="never" class="vpage-card">
    <div ref="body" class="vpage-body"></div>
  </el-card>
</div>`,
      data: function () { return { title: pageTitle(), hasHeading: !!bar.querySelector('b') }; },
      mounted: function () {
        this.$refs.body.appendChild(bar);
        this.$refs.body.appendChild(grid);
      }
    });
    app.use(ElementPlus);
    currentApp = app;
    app.mount('#vue-page-shell');
  }

  window.nav = function (pg) {
    if (!navGuard(pg)) return;
    cleanupShell();
    const grid = document.getElementById('grid');
    grid.oninput = grid.onchange = grid.onentrychange = grid.refreshQuery = null;
    grid.canLeaveEntry = grid.onDocumentChange = null;
    var r = originalNav.apply(this, arguments);
    Promise.resolve(r).then(function () {
      setTimeout(wrapPage, 0);
    }).catch(function (e) {
      if (window.console) console.error('[page-shell]', e);
    });
    return r;
  };
})();
