(() => {
  // Personal settings live in their own tab. Keep the other open pages in sync.
  window.addEventListener('storage', event => {
    if (event.key && event.key === window.jxcThemeKey?.() && event.newValue === localStorage.getItem(event.key)) {
      applyJxcTheme(event.newValue);
    }
  });
  if (document.body.classList.contains('embed')) return;

  const {icon} = entryForms;
  const body = document.body;
  const tools = $('workspace-tools');
  tools.innerHTML = `
    <button id="fold-menu" aria-controls="menu"></button>
    <div class="menu-finder">
      ${icon('Search')}
      <input id="menu-search" role="combobox" autocomplete="off" aria-label="搜索功能"
        aria-expanded="false" aria-autocomplete="list" aria-controls="menu-results" placeholder="搜索功能或单据">
      <div id="menu-results" role="listbox" aria-label="功能菜单" hidden></div>
    </div>
    <div class="spacer"></div>
    <button id="style_btn"></button>
    <button id="preferences" aria-label="个性化设置" title="个性化设置" hidden>${icon('Setting')}</button>
    <i class="user-symbol">${icon('User')}</i>`;
  const classicIcons = ['Goods','Download','Upload','Box','Wallet','CreditCard','DataAnalysis','User'];
  document.querySelectorAll('#toolbar .ico').forEach((node,i) => node.innerHTML = icon(classicIcons[i] || 'Grid'));
  const search = $('menu-search'), results = $('menu-results');
  const fold = $('fold-menu'), style = $('style_btn');
  const compact = window.matchMedia('(max-width:600px)');
  const tabs = $('tabs'), empty = $('empty-tabs');
  let entries = [], matches = [], cursor = 0;

  function setIcon(button, name, title) {
    button.innerHTML = icon(name);
    button.title = title;
    button.setAttribute('aria-label',title);
  }
  setIcon($('sign-out'),'SwitchButton','注销');
  function syncLayout() {
    const folded = body.classList.contains('menu-folded');
    const classic = body.classList.contains('et');
    fold.hidden = classic;
    fold.setAttribute('aria-expanded',String(!folded));
    setIcon(fold,folded?'Expand':'Fold',folded?'展开侧栏':'收起侧栏');
    setIcon(style,classic?'Menu':'Grid',classic?'切换到侧栏菜单':'切换到顶部菜单');
  }
  fold.onclick = () => {
    const folded = body.classList.toggle('menu-folded');
    if (!compact.matches) localStorage.setItem('jxc_folded',folded?'1':'0');
    syncLayout();
  };
  style.onclick = () => { toggleStyle(); syncLayout(); };
  $('preferences').onclick = () => nav('personal');
  function fitMenu() {
    body.classList.toggle('menu-folded',compact.matches || localStorage.getItem('jxc_folded') === '1');
    syncLayout();
  }
  compact.addEventListener('change',fitMenu);
  fitMenu();

  function closeSearch() {
    results.hidden = true;
    search.setAttribute('aria-expanded','false');
    search.removeAttribute('aria-activedescendant');
  }
  function choose(index) {
    const item = matches[index];
    if (!item) return;
    search.value = '';
    search.blur();
    nav(item.pg);
  }
  function highlight(index) {
    if (!matches.length) return;
    results.children[cursor].setAttribute('aria-selected','false');
    cursor = (index + matches.length) % matches.length;
    const selected = results.children[cursor];
    selected.setAttribute('aria-selected','true');
    search.setAttribute('aria-activedescendant',selected.id);
    selected.scrollIntoView({block:'nearest'});
  }
  function find() {
    const words = search.value.trim().toLowerCase().split(/\s+/);
    matches = entries.filter(item => words.every(w => item.text.includes(w)));
    results.innerHTML = matches.map(({label,group},i) =>
      `<div id="result-${i}" role="option" data-index="${i}">${esc(label)}<small>${esc(group)}</small></div>`
    ).join('') || '<p>没有匹配的功能</p>';
    results.hidden = false;
    search.setAttribute('aria-expanded','true');
    search.removeAttribute('aria-activedescendant');
    cursor = 0;
    results.scrollTop = 0;
    highlight(0);
  }
  results.onmousedown = event => event.preventDefault();
  results.onclick = event => {
    const option = event.target.closest('[data-index]');
    if (option) choose(Number(option.dataset.index));
  };
  search.oninput = search.onfocus = find;
  search.onblur = closeSearch;
  search.onclick = () => { if (results.hidden) find(); };
  search.onkeydown = event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Escape') { closeSearch(); return; }
    if (!['ArrowDown','ArrowUp','Enter'].includes(event.key)) return;
    event.preventDefault();
    if (results.hidden) find();
    else if (event.key === 'Enter') choose(cursor);
    else highlight(cursor + (event.key === 'ArrowDown' ? 1 : -1));
  };

  window.addEventListener('jxc-workspace', () => {
    closeSearch();
    search.value = '';
    results.replaceChildren();
    const pages = new Map();
    const groups = [...document.querySelectorAll('#menu .el-sub-menu'), ...document.querySelectorAll('#menubar .topmenu')];
    for (const group of groups) {
      const title = (group.querySelector('.jxc-menu-title') || group.firstChild).textContent.trim();
      const allowed = [...group.querySelectorAll('.item')].filter(el => el.style.display !== 'none');
      group.hidden = !allowed.length;
      for (const el of allowed) {
        const pg = el.dataset.pg;
        if (!pg || pages.has(pg)) continue;
        const label = el.textContent.trim();
        pages.set(pg,{pg,label,group:title,text:(title+label).toLowerCase()});
      }
    }
    entries = [...pages.values()];
    $('preferences').hidden = !pages.has('personal');
    if (!empty) return;
    const popular = ['products','stock','purchase','sale','prod_out','q_prod_out'].filter(pg => pages.has(pg));
    empty.innerHTML = `${icon('FolderOpened')}<b>${entries.length?'打开业务页面':'当前账号没有可用菜单'}</b><div></div>`;
    for (const pg of (popular.length ? popular : [...pages.keys()]).slice(0,5)) {
      const button = document.createElement('button');
      button.textContent = pages.get(pg).label;
      button.onclick = () => nav(pg);
      empty.lastElementChild.append(button);
    }
  });
  window.addEventListener('jxc-nav', () => {
    if (compact.matches) fitMenu();
    const menu = $('menu');
    const reveal = () => {
      const selected = menu.querySelector('.el-menu-item.is-active');
      if (selected && menu.offsetWidth) selected.scrollIntoView({block:'nearest'});
    };
    Vue.nextTick(reveal);
  });

  if (!tabs) return;
  const prev = $('tabs-prev'), next = $('tabs-next');
  prev.innerHTML = icon('ArrowLeft');
  next.innerHTML = icon('ArrowRight');
  prev.onclick = () => tabs.scrollBy({left:-tabs.clientWidth * .75});
  next.onclick = () => tabs.scrollBy({left:tabs.clientWidth * .75});
  function syncScroll() {
    prev.disabled = tabs.scrollLeft <= 1;
    next.disabled = tabs.scrollLeft + tabs.clientWidth >= tabs.scrollWidth - 1;
  }
  function syncTabs() {
    prev.hidden = next.hidden = true;
    if (tabs.scrollWidth > tabs.clientWidth + 1) prev.hidden = next.hidden = false;
    tabs.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
    syncScroll();
  }
  tabs.onscroll = syncScroll;
  window.addEventListener('jxc-tabs',syncTabs);
  new ResizeObserver(syncTabs).observe($('tab-strip'));
})();
