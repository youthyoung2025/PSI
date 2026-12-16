/* reporttpl.js — 报表/查询 打印模板设计(表单式: 标题/字号/列/合计/页眉页脚 + 预览) */
(function () {
  function reportKeys() {
    var out = [];
    try {
      for (var k in REP2_LIST) { if (REP2_LIST.hasOwnProperty(k)) out.push(['report:' + REP2_LIST[k][0], '报表: ' + REP2_LIST[k][1], REP2_LIST[k][0], 'report']); }
    } catch (e) {}
    try {
      for (var q in Q2_CFG) { if (Q2_CFG.hasOwnProperty(q)) out.push(['query:' + q, '查询: ' + Q2_CFG[q].title, q, 'query']); }
    } catch (e) {}
    return out;
  }
  var CUR = { key: '', tpl: { titleMode: 'company', title: '', fontPx: 12, landscape: 1, showTotal: 1, headerText: '', footerText: '', colKeys: [] }, cols: [] };

  async function loadCols() {
    var kind = CUR.key.split(':')[0], k2 = CUR.key.split(':')[1];
    try {
      if (kind === 'report') {
        var r = await api('/api/report2/' + k2 + '?d1=2000-01-01&d2=2099-12-31');
        CUR.cols = r.cols || [];
      } else {
        var cfg = Q2_CFG[k2];
        CUR.cols = (cfg && cfg.cols || []).map(function (c) { return c[0]; });
      }
    } catch (e) { CUR.cols = []; }
  }
  function labelsFor() {
    var kind = CUR.key.split(':')[0], k2 = CUR.key.split(':')[1];
    if (kind === 'query') { var cfg = Q2_CFG[k2]; return (cfg && cfg.cols || []).map(function (c) { return [c[0], c[1]]; }); }
    return CUR.cols.map(function (c) { return [c, c]; });
  }

  async function reportTplPage(bar, grid) {
    var keys = reportKeys();
    bar.innerHTML = '<b style="color:#2b528c">报表/查询 打印模板设计</b> <span style="font-size:12px;color:#888">选报表 → 设置标题/字号/列/合计 → 保存；打印时自动套用</span>';
    grid.innerHTML =
      '<div style="display:flex;gap:14px;padding:10px;height:100%;box-sizing:border-box">' +
      '  <div style="width:260px;border-right:1px solid #e3e6eb;overflow:auto">' +
      '    <div style="font-size:12px;color:#888;padding:4px 6px">报表清单(' + keys.length + ')</div>' +
      '    <div id="rt_list"></div></div>' +
      '  <div style="flex:1;overflow:auto">' +
      '    <div class="frm" style="max-width:720px">' +
      '      <label>标题方式</label><select id="rt_mode" style="width:200px"><option value="company">公司名称</option><option value="custom">自定义</option></select>' +
      '      <label>自定义标题</label><input id="rt_title" placeholder="仅自定义时生效">' +
      '      <label>字号(px)</label><input id="rt_font" type="number" value="12" style="width:90px">' +
      '      <label>纸张</label><select id="rt_land" style="width:120px"><option value="1">横向A4</option><option value="0">纵向A4</option></select>' +
      '      <label>显示合计</label><select id="rt_total" style="width:120px"><option value="1">显示</option><option value="0">不显示</option></select>' +
      '      <label>页眉文字</label><input id="rt_head" placeholder="可选, 显示在标题下方">' +
      '      <label>页脚文字</label><input id="rt_foot" placeholder="可选, 替代地址电话">' +
      '    </div>' +
      '    <div style="margin:8px 0 4px;font-weight:600">打印列(勾选+排序)</div>' +
      '    <div id="rt_cols" style="border:1px solid #e3e6eb;border-radius:6px;padding:6px;max-height:230px;overflow:auto"></div>' +
      '    <div style="margin-top:10px"><button class="btn green" id="rt_save">保存模板</button> ' +
      '      <button class="btn" id="rt_prev">预览</button> <button class="btn gray" onclick="nav(\'reports\')">关闭</button></div>' +
      '  </div></div>';

    var curSel = '';
    function renderList() {
      var h = '';
      keys.forEach(function (k) {
        h += '<div class="rt-item" data-k="' + k[0] + '" style="padding:5px 8px;cursor:pointer;font-size:13px;border-radius:4px;' + (curSel === k[0] ? 'background:#e8f1fb;color:#2b528c;font-weight:600' : '') + '">' + k[1] + '</div>';
      });
      document.getElementById('rt_list').innerHTML = h;
      Array.prototype.forEach.call(document.querySelectorAll('#rt_list .rt-item'), function (el) {
        el.onclick = function () { selectKey(el.getAttribute('data-k')); };
      });
    }
    function renderCols() {
      var labs = labelsFor(); var chosen = CUR.tpl.colKeys || [];
      var h = '';
      labs.forEach(function (p) {
        var on = chosen.length === 0 || chosen.indexOf(p[0]) >= 0;
        h += '<label style="display:inline-block;width:150px;margin:2px 0;font-size:13px"><input type="checkbox" data-col="' + p[0] + '" ' + (on ? 'checked' : '') + '> ' + p[1] + '</label>';
      });
      document.getElementById('rt_cols').innerHTML = h || '<span style="color:#999">(该报表无列信息)</span>';
      // 已选顺序控制
      if (chosen.length) {
        var oh = '<div style="margin-top:6px;font-size:12px;color:#666">已选顺序(点箭头调整):</div>';
        chosen.forEach(function (k, i) {
          oh += '<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 6px;background:#f2f5fa;border-radius:4px;font-size:12px">' + k +
            ' <a href="javascript:;" data-up="' + i + '">↑</a> <a href="javascript:;" data-down="' + i + '">↓</a></span>';
        });
        var d = document.createElement('div'); d.innerHTML = oh; document.getElementById('rt_cols').appendChild(d);
        Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-up]'), function (a) {
          a.onclick = function () { var i = +a.getAttribute('data-up'); if (i > 0) { var x = CUR.tpl.colKeys.splice(i, 1)[0]; CUR.tpl.colKeys.splice(i - 1, 0, x); renderCols(); } };
        });
        Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-down]'), function (a) {
          a.onclick = function () { var i = +a.getAttribute('data-down'); if (i < CUR.tpl.colKeys.length - 1) { var x = CUR.tpl.colKeys.splice(i, 1)[0]; CUR.tpl.colKeys.splice(i + 1, 0, x); renderCols(); } };
        });
      }
    }
    function fillForm() {
      document.getElementById('rt_mode').value = CUR.tpl.titleMode || 'company';
      document.getElementById('rt_title').value = CUR.tpl.title || '';
      document.getElementById('rt_font').value = CUR.tpl.fontPx || 12;
      document.getElementById('rt_land').value = String(CUR.tpl.landscape === 0 ? 0 : 1);
      document.getElementById('rt_total').value = String(CUR.tpl.showTotal === 0 ? 0 : 1);
      document.getElementById('rt_head').value = CUR.tpl.headerText || '';
      document.getElementById('rt_foot').value = CUR.tpl.footerText || '';
    }
    async function selectKey(k) {
      curSel = k; renderList();
      try { CUR.tpl = await api('/api/report_tpl/' + encodeURIComponent(k)) || {}; } catch (e) { CUR.tpl = {}; }
      if (!CUR.tpl.colKeys) CUR.tpl.colKeys = [];
      await loadCols(); fillForm(); renderCols();
    }
    function collect() {
      CUR.tpl.titleMode = document.getElementById('rt_mode').value;
      CUR.tpl.title = document.getElementById('rt_title').value;
      CUR.tpl.fontPx = +document.getElementById('rt_font').value || 12;
      CUR.tpl.landscape = +document.getElementById('rt_land').value;
      CUR.tpl.showTotal = +document.getElementById('rt_total').value;
      CUR.tpl.headerText = document.getElementById('rt_head').value;
      CUR.tpl.footerText = document.getElementById('rt_foot').value;
      var sel = [];
      Array.prototype.forEach.call(document.querySelectorAll('#rt_cols [data-col]'), function (cb) { if (cb.checked) sel.push(cb.getAttribute('data-col')); });
      // 保持已有顺序优先
      var ordered = (CUR.tpl.colKeys || []).filter(function (k) { return sel.indexOf(k) >= 0; });
      sel.forEach(function (k) { if (ordered.indexOf(k) < 0) ordered.push(k); });
      CUR.tpl.colKeys = ordered;
      return CUR.tpl;
    }
    document.getElementById('rt_save').onclick = async function () {
      if (!curSel) { alert('请先选择报表'); return; }
      var tpl = collect();
      try {
        await api('/api/report_tpl', 'POST', { btype: curSel, layout: JSON.stringify(tpl), name: curSel });
        ElementPlus.ElMessage.success('模板已保存: ' + curSel);
      } catch (e) { ElementPlus.ElMessage.error('保存失败: ' + e.message); }
    };
    document.getElementById('rt_prev').onclick = async function () {
      if (!curSel) { alert('请先选择报表'); return; }
      collect();
      var kind = curSel.split(':')[0], k2 = curSel.split(':')[1];
      try {
        var cols = [], rows = [], title = k2;
        if (kind === 'report') {
          var r = await api('/api/report2/' + k2 + '?d1=2000-01-01&d2=2099-12-31');
          cols = r.cols; rows = r.rows; title = (REP2_LIST[k2] ? REP2_LIST[k2][1] : k2);
        } else {
          var cfg = Q2_CFG[k2]; title = cfg.title;
          cols = (cfg.cols || []).map(function (c) { return [c[0], c[1], c[2]]; });
          // 查询预览用空行示例
          rows = [];
        }
        printGrid({ title: title, subtitle: '（预览）', cols: cols, rows: rows, tpl: CUR.tpl });
      } catch (e) { alert('预览失败: ' + e.message); }
    };
    renderList();
    if (keys.length) selectKey(keys[0][0]);
  }
  window.reportTplPage = reportTplPage;
})();
