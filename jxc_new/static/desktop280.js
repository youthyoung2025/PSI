/* Keep keyboard search reachable while focus is inside a same-origin bill tab. */
(() => {
  const embedded = document.body.classList.contains('embed');
  const search = embedded ? null : document.getElementById('menu-search');
  if (search) {
    const mac = /Mac/.test(navigator.platform);
    const hint = document.createElement('kbd');
    hint.textContent = mac ? '⌘ K' : 'Ctrl K';
    hint.setAttribute('aria-hidden', 'true');
    search.setAttribute('aria-keyshortcuts', mac ? 'Meta+K' : 'Control+K');
    search.after(hint);
    let origin;
    window.addEventListener('jxc-search-focus', () => {
      if (!search.getClientRects().length) return;
      const active = document.activeElement;
      if (active !== search) {
        origin = active?.matches('#tab-panes iframe') ? active.contentDocument?.activeElement : active;
      }
      search.focus();
      search.select();
    });
    search.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.isComposing || event.keyCode === 229) return;
      const previous = origin;
      search.blur();
      if (previous?.isConnected) previous.focus({preventScroll:true});
    });
    search.addEventListener('blur', () => { origin = null; });
    window.addEventListener('jxc-nav', () => {
      const menu = document.getElementById('menu');
      // Switching from long menu groups can leave just the first label clipped.
      requestAnimationFrame(() => {
        if (menu && menu.scrollTop > 0 && menu.scrollTop < 36) menu.scrollTop = 0;
      });
    });
  }
  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
        !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return;
    if (document.getElementById('dlg_bg')?.getClientRects().length ||
        [...document.querySelectorAll('.el-overlay,dialog[open]')].some(el => el.getClientRects().length)) return;
    const host = embedded ? window.parent : window;
    try {
      if (!host.document.getElementById('menu-search')?.getClientRects().length) return;
      event.preventDefault();
      host.dispatchEvent(new CustomEvent('jxc-search-focus'));
    } catch { /* Third-party frames retain their own shortcuts. */ }
  });
})();
