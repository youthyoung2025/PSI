/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* printx.js — 统一表格打印(独立打印窗口)
 * 表头 = 公司名称(来自 公司信息设置), 副标题 = 报表名 + 日期区间 + 行数
 * 支持横向A4 / 跨页表头 / 自动合计 / 打印时间
 */
(function () {
  function esc(v) {
    return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function token() {
    try { return localStorage.getItem('jxc_token') || ''; } catch (e) { return ''; }
  }
  var _compCache = null, _compAt = 0;
  async function getCompany() {
    if (_compCache && Date.now() - _compAt < 300000) return _compCache;
    try {
      var r = await fetch('/api/company', { headers: { 'Authorization': 'Bearer ' + token() } });
      if (r.ok) {
        var d = await r.json();
        _compCache = { name: d.company_name || '', addr: d.company_addr || '', phone: d.company_phone || '', footer: d.company_footer || '' };
        _compAt = Date.now();
        return _compCache;
      }
    } catch (e) {}
    return { name: '', addr: '', phone: '', footer: '' };
  }

  window.printGrid = async function (opts) {
    opts = opts || {};
    // 同步打开空白打印窗口(避免异步后被浏览器拦截)
    var w = opts.preview || window.open('', '_blank');
    if (!w) { alert('浏览器拦截了打印窗口，请允许本页弹出窗口后重试'); return; }
    try { w.document.write('<!DOCTYPE html><html><head><meta charset="utf-8"><title>准备打印...</title></head><body style="font-family:sans-serif;padding:20px;color:#333">正在准备打印数据...</body></html>'); } catch (e) {}
    var comp = opts.companyObj || await getCompany();
    var T = opts.tpl || {};
    var companyName = opts.company || (T.titleMode === 'custom' ? (T.title || '') : (comp.name || ''));
    var fontPx = T.fontPx || 12;
    var showTotal = (T.showTotal === 0 || T.showTotal === false) ? false : true;
    var landscape = (T.landscape === 0 || T.landscape === false) ? false : true;
    var headerText = T.headerText || '';
    var footerText = T.footerText || '';
    var cols = opts.cols || [];
    var isPair = cols.length && Array.isArray(cols[0]);
    var keys = isPair ? cols.map(function (c) { return c[0]; }) : cols.slice();
    var labels = isPair ? cols.map(function (c) { return c[1]; }) : cols.slice();
    var aligns = isPair ? cols.map(function (c) { return c[2] === 'r' ? 'right' : 'left'; })
      : cols.map(function (l) { return /金额|已付|已收|优惠|数量|单价|库存|应收|应付|余额/.test(l) ? 'right' : 'left'; });
    var rows = opts.rows || [];
    if (T.colKeys && T.colKeys.length) {
      var idxMap = {};
      for (var ci = 0; ci < keys.length; ci++) idxMap[keys[ci]] = ci;
      var ok2 = [], ol2 = [], oa2 = [];
      T.colKeys.forEach(function (k) {
        if (idxMap[k] !== undefined) { ok2.push(k); ol2.push(labels[idxMap[k]]); oa2.push(aligns[idxMap[k]]); }
      });
      if (ok2.length) { keys = ok2; labels = ol2; aligns = oa2; }
    }
    var numeric = opts.numeric || function (l) { return /金额|已付|已收|优惠|数量|单价|库存|应收|应付|余额/.test(l); };

    var totalRow = '<tr>' + labels.map(function (l, i) {
      if (i === 0) return '<td><b>合计</b></td>';
      if (!numeric(l)) return '<td></td>';
      var total = jxcUI.preview(() => jxcUI.sumText(rows, row => row[keys[i]], true));
      return '<td style="text-align:right"><b>' + esc(total) + '</b></td>';
    }).join('') + '</tr>';

    var body = rows.map(function (row) {
      return '<tr>' + keys.map(function (k, i) {
        var v = jxcUI.cell(row[k]);
        return '<td style="text-align:' + aligns[i] + '">' + esc(v == null ? '' : v) + '</td>';
      }).join('') + '</tr>';
    }).join('');

    var docTitle = (companyName || opts.title || '打印');   // 浏览器页眉只显示公司名称
    var titleLine = (opts.title || '');                     // 第二行: 报表名称
    var dateLine = (opts.subtitle || '') + (opts.showCount !== false ? (opts.subtitle ? '　' : '') + '共 ' + rows.length + ' 行' : '');
    var contact = [comp.addr, comp.phone].filter(Boolean).join('　');
    var html = '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + esc(docTitle) + '</title><style>' +
      '@page{size:A4 ' + (landscape ? 'landscape' : 'portrait') + ';margin:10mm}' +
      'body{font-family:"Microsoft YaHei",SimSun,Arial;color:#000;margin:0}' +
      'h1{font-size:19px;text-align:center;margin:0 0 3px;font-weight:700;letter-spacing:1px}' +
      '.sub{text-align:center;font-size:12.5px;color:#333;margin-bottom:8px}' +
      'table{border-collapse:collapse;width:100%;font-size:' + fontPx + 'px}' +
      'table{margin-left:auto;margin-right:auto}' +
      'th,td{border:1px solid #444;padding:4px 6px;word-break:break-all;text-align:center!important}' +
      'th{background:#eaeaea;font-weight:700}' +
      'tfoot td{background:#f5f5f5}' +
      '.foot{margin-top:8px;font-size:11px;color:#555;display:flex;justify-content:space-between}' +
      '@media print{thead{display:table-header-group}}' +
      '</style></head><body>' +
      '<h1>' + esc(companyName || '　') + '</h1>' +
      '<div class="sub" style="font-size:15px;font-weight:700;color:#000;margin-bottom:2px">' + esc(titleLine) + '</div>' +
      '<div class="sub">' + esc(dateLine) + '</div>' +
      (headerText ? '<div class="sub">' + esc(headerText) + '</div>' : '') +
      '<table><thead><tr>' + labels.map(function (l) { return '<th>' + esc(l) + '</th>'; }).join('') + '</tr></thead>' +
      '<tbody>' + (body || '<tr><td colspan="' + Math.max(labels.length, 1) + '" style="text-align:center">无数据</td></tr>') + '</tbody>' +
      '<tfoot>' + (showTotal ? totalRow : '') + '</tfoot></table>' +
      '<div class="foot"><span>' + esc(footerText || contact || comp.footer || '') + '</span><span>打印时间: ' + new Date().toLocaleString() + '</span></div>' +
      '<script>window.onload=function(){setTimeout(function(){window.print();},250);};<\/script>' +
      '</body></html>';
    w.document.open(); w.document.write(html); w.document.close();
  };
})();
